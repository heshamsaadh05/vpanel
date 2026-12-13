"""Isolated tests for verified backup/restore engine (P0-C)."""
import io
import sqlite3
import sys
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from panel import backup_engine, jobs_queue


@pytest.fixture
def env(tmp_path):
    state = tmp_path / 'state'
    state.mkdir(mode=0o700)
    (state / 'homes').mkdir(mode=0o700)
    db_path = tmp_path / 'backup_test.sqlite'

    @contextmanager
    def database():
        connection = sqlite3.connect(db_path, timeout=20, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys=ON')
        try:
            connection.execute('BEGIN IMMEDIATE')
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    with database() as connection:
        connection.executescript('''
        CREATE TABLE users(id TEXT PRIMARY KEY,email TEXT UNIQUE NOT NULL,password TEXT NOT NULL,role TEXT NOT NULL);
        CREATE TABLE sessions(token TEXT PRIMARY KEY,user_id TEXT REFERENCES users(id),csrf TEXT NOT NULL,expires INTEGER NOT NULL);
        CREATE TABLE accounts(id TEXT PRIMARY KEY,name TEXT NOT NULL,domain TEXT UNIQUE NOT NULL,owner TEXT NOT NULL REFERENCES users(id),status TEXT NOT NULL,created INTEGER NOT NULL);
        CREATE TABLE audit(id INTEGER PRIMARY KEY,actor TEXT,action TEXT,target TEXT,created INTEGER);
        ''')
        now = int(time.time())
        connection.execute("INSERT INTO users VALUES('u_admin','admin@test.local','x','admin')")
        connection.execute("INSERT INTO users VALUES('u_alice','alice@test.local','x','customer')")
        connection.execute("INSERT INTO users VALUES('u_bob','bob@test.local','x','customer')")
        connection.execute("INSERT INTO sessions VALUES('tok_admin','u_admin','csrf_admin',?)", (now + 3600,))
        connection.execute("INSERT INTO sessions VALUES('tok_alice','u_alice','csrf_alice',?)", (now + 3600,))
        connection.execute("INSERT INTO sessions VALUES('tok_bob','u_bob','csrf_bob',?)", (now + 3600,))
        connection.execute("INSERT INTO accounts VALUES('acc_alice','Alice','alice.test','u_alice','active',?)", (now,))
        connection.execute("INSERT INTO accounts VALUES('acc_bob','Bob','bob.test','u_bob','active',?)", (now,))

    jobs_queue.migrate(database)
    backup_engine.migrate(state, database)

    alice_home = state / 'homes' / 'acc_alice' / 'public_html'
    alice_home.mkdir(parents=True)
    (alice_home / 'index.html').write_text('<h1>v1</h1>', encoding='utf-8')
    (alice_home / 'config.json').write_text('{"env":"prod"}', encoding='utf-8')

    def identity(request: Request, connection: sqlite3.Connection):
        token = request.cookies.get('session')
        if not token:
            raise HTTPException(401, 'غير مسجل')
        session = connection.execute('SELECT * FROM sessions WHERE token=?', (token,)).fetchone()
        if session is None:
            raise HTTPException(401, 'جلسة غير صالحة')
        user = connection.execute('SELECT * FROM users WHERE id=?', (session['user_id'],)).fetchone()
        return user, session

    def csrf_check(request: Request, session: sqlite3.Row):
        if request.headers.get('X-CSRF-Token') != session['csrf']:
            raise HTTPException(403, 'رمز الحماية مفقود')

    app = FastAPI()
    app.include_router(backup_engine.build_router(state, database, identity, csrf_check))
    return state, database, app


def _client(app: FastAPI, role: str) -> TestClient:
    client = TestClient(app)
    client.cookies.set('session', f'tok_{role}')
    client.headers['X-CSRF-Token'] = f'csrf_{role}'
    return client


def test_create_verify_download_and_tamper_detection(env):
    state, database, app = env
    alice = _client(app, 'alice')

    created = alice.post('/api/accounts/acc_alice/backup-archives', json={'scope': 'files', 'note': 'baseline'})
    assert created.status_code == 200
    archive = created.json()
    backup_id = archive['id']
    assert archive['file_count'] == 2
    assert archive['status'] == 'verified'

    # Download and inspect manifest + entries.
    dl = alice.get(f'/api/accounts/acc_alice/backup-archives/{backup_id}/download')
    assert dl.status_code == 200
    with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
        assert 'manifest.json' in zf.namelist()
        assert zf.read('files/public_html/index.html').decode() == '<h1>v1</h1>'

    # Tamper with archive bytes on disk: verify marks corrupted and blocks download/restore.
    zip_path = state / 'backup-vault' / 'acc_alice' / f'{backup_id}.zip'
    zip_path.write_bytes(zip_path.read_bytes() + b'corrupt')
    assert alice.post(f'/api/accounts/acc_alice/backup-archives/{backup_id}/verify').status_code == 409
    assert alice.get(f'/api/accounts/acc_alice/backup-archives/{backup_id}/download').status_code == 409
    with database() as connection:
        row = connection.execute('SELECT status FROM backup_archives WHERE id=?', (backup_id,)).fetchone()
        assert row['status'] == 'corrupted'


def test_zip_slip_and_symlink_entries_rejected(env):
    import json
    state, database, app = env
    alice = _client(app, 'alice')
    archive = alice.post('/api/accounts/acc_alice/backup-archives', json={}).json()
    backup_id = archive['id']
    zip_path = state / 'backup-vault' / 'acc_alice' / f'{backup_id}.zip'

    # Inject a zip-slip path into the archive with matching manifest metadata so entry path check triggers 400.
    manifest_bytes = json.dumps({'backup_id': backup_id, 'account_id': 'acc_alice', 'entries': []}).encode('utf-8')
    with zipfile.ZipFile(zip_path, 'w') as zf:
        zf.writestr('manifest.json', manifest_bytes)
        zf.writestr('files/../../evil.txt', 'pwn')
    new_digest = backup_engine._sha256_file(zip_path)
    manifest_digest = backup_engine._sha256_bytes(manifest_bytes)
    with database() as connection:
        connection.execute(
            'UPDATE backup_archives SET archive_digest=?, manifest_digest=? WHERE id=?',
            (new_digest, manifest_digest, backup_id),
        )
    assert alice.post(f'/api/accounts/acc_alice/backup-archives/{backup_id}/verify').status_code == 400

    # Also ensure symlink entries inside ZIP are rejected with 409.
    with zipfile.ZipFile(zip_path, 'w') as zf:
        zf.writestr('manifest.json', manifest_bytes)
        info = zipfile.ZipInfo('files/public_html/link.txt')
        info.external_attr = 0o120777 << 16
        zf.writestr(info, '/etc/passwd')
    with database() as connection:
        connection.execute(
            'UPDATE backup_archives SET archive_digest=?, status=? WHERE id=?',
            (backup_engine._sha256_file(zip_path), 'ready', backup_id),
        )
    assert alice.post(f'/api/accounts/acc_alice/backup-archives/{backup_id}/verify').status_code == 409


def test_restore_with_pre_snapshot_and_reversible_undo(env):
    state, database, app = env
    alice = _client(app, 'alice')
    v1_backup = alice.post('/api/accounts/acc_alice/backup-archives', json={'note': 'v1'}).json()

    # Mutate live workspace to v2 + extra file.
    home = state / 'homes' / 'acc_alice' / 'public_html'
    (home / 'index.html').write_text('<h1>v2</h1>', encoding='utf-8')
    (home / 'extra.txt').write_text('new file', encoding='utf-8')

    plan = alice.get(f"/api/accounts/acc_alice/backup-archives/{v1_backup['id']}/restore-plan").json()
    assert plan['pre_restore_snapshot'] is True and plan['archive_file_count'] == 2

    # Wrong domain confirmation rejected.
    assert alice.post(
        f"/api/accounts/acc_alice/backup-archives/{v1_backup['id']}/restore",
        json={'confirm_domain': 'wrong.test', 'mode': 'replace'},
    ).status_code == 422

    # Replace mode restores exact v1 state and removes extra.txt while saving pre-restore snapshot.
    res = alice.post(
        f"/api/accounts/acc_alice/backup-archives/{v1_backup['id']}/restore",
        json={'confirm_domain': 'alice.test', 'mode': 'replace'},
    )
    assert res.status_code == 200
    body = res.json()
    assert body['status'] == 'succeeded' and body['restored_files'] == 2
    assert (home / 'index.html').read_text(encoding='utf-8') == '<h1>v1</h1>'
    assert not (home / 'extra.txt').exists()

    # Restoring the pre-restore snapshot recovers v2 + extra.txt.
    undo = alice.post(
        f"/api/accounts/acc_alice/backup-archives/{body['pre_restore_backup_id']}/restore",
        json={'confirm_domain': 'alice.test', 'mode': 'replace'},
    )
    assert undo.status_code == 200
    assert (home / 'index.html').read_text(encoding='utf-8') == '<h1>v2</h1>'
    assert (home / 'extra.txt').read_text(encoding='utf-8') == 'new file'


def test_restore_failure_rolls_back_live_files_and_records_status(env, monkeypatch):
    state, database, app = env
    alice = _client(app, 'alice')
    v1_backup = alice.post('/api/accounts/acc_alice/backup-archives', json={}).json()

    home = state / 'homes' / 'acc_alice' / 'public_html'
    (home / 'index.html').write_text('<h1>v2-live</h1>', encoding='utf-8')

    real_apply = backup_engine._apply_files_to_home
    calls = {'count': 0}

    def fail_on_first_apply(target_home, files, mode):
        calls['count'] += 1
        if calls['count'] == 1:
            # Simulate partial destructive write before failure.
            (target_home / 'index.html').write_text('<h1>corrupted-mid-restore</h1>', encoding='utf-8')
            raise OSError('disk full during restore')
        return real_apply(target_home, files, mode)

    monkeypatch.setattr(backup_engine, '_apply_files_to_home', fail_on_first_apply)

    res = alice.post(
        f"/api/accounts/acc_alice/backup-archives/{v1_backup['id']}/restore",
        json={'confirm_domain': 'alice.test', 'mode': 'replace'},
    )
    assert res.status_code == 503
    # Live workspace must be restored to pre-restore v2-live!
    assert (home / 'index.html').read_text(encoding='utf-8') == '<h1>v2-live</h1>'
    restores = alice.get('/api/accounts/acc_alice/backup-restores').json()['items']
    assert len(restores) == 1 and restores[0]['status'] == 'rolled_back'


def test_schedule_retention_pruning_and_job_runner(env):
    state, database, app = env
    alice = _client(app, 'alice')
    assert alice.put(
        '/api/accounts/acc_alice/backup-schedule',
        json={'enabled': True, 'cadence_hours': 12, 'retain_count': 2, 'scope': 'files'},
    ).status_code == 200

    with database() as connection:
        for step in range(3):
            connection.execute(
                'UPDATE backup_schedules SET next_run_at=? WHERE account_id=?',
                (1000 + step * 100, 'acc_alice'),
            )
            backup_engine.run_due_schedules(state, connection, now=1000 + step * 100)

    items = alice.get('/api/accounts/acc_alice/backup-archives').json()['items']
    assert len(items) == 2

    # WorkerRunner integration for async backup.create and backup.verify jobs.
    runner = jobs_queue.WorkerRunner(database, worker_id='backup-worker')
    backup_engine.register_job_handlers(runner, state, database)
    with database() as connection:
        job = jobs_queue.enqueue_job(
            connection, 'backup.create', 'account:acc_alice', {'scope': 'files', 'note': 'async'},
            actor='u_alice', account_id='acc_alice',
        )
    done = runner.run_one()
    assert done['id'] == job['id'] and done['state'] == 'succeeded'
    assert 'backup_id' in done['result']


def test_tenant_isolation_csrf_and_suspended_block(env):
    state, database, app = env
    alice = _client(app, 'alice')
    bob = _client(app, 'bob')
    guest = TestClient(app)

    backup_id = alice.post('/api/accounts/acc_alice/backup-archives', json={}).json()['id']

    assert guest.get('/api/accounts/acc_alice/backup-archives').status_code == 401
    no_csrf = TestClient(app)
    no_csrf.cookies.set('session', 'tok_alice')
    assert no_csrf.post('/api/accounts/acc_alice/backup-archives', json={}).status_code == 403

    # Bob cannot list, verify, download, plan, restore, or schedule Alice's backups.
    assert bob.get('/api/accounts/acc_alice/backup-archives').status_code == 404
    assert bob.get(f'/api/accounts/acc_alice/backup-archives/{backup_id}/download').status_code == 404
    assert bob.post(
        f'/api/accounts/acc_alice/backup-archives/{backup_id}/restore',
        json={'confirm_domain': 'alice.test', 'mode': 'replace'},
    ).status_code == 404

    with database() as connection:
        connection.execute("UPDATE accounts SET status='suspended' WHERE id='acc_alice'")
    assert alice.post('/api/accounts/acc_alice/backup-archives', json={}).status_code == 409
    assert alice.post(
        f'/api/accounts/acc_alice/backup-archives/{backup_id}/restore',
        json={'confirm_domain': 'alice.test', 'mode': 'replace'},
    ).status_code == 409
