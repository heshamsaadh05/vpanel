"""Recovery tests use private SQLite/files, including a hard child-process exit."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from test_workflow import create_account, environment


def setup_job(environment):
    module, client, overview = environment
    account = create_account(client, overview['user']['id'])
    assert client.put(f'/api/accounts/{account}/files', json={
        'path': 'public_html/proof.txt', 'content': 'checkpoint proof',
    }).status_code == 200
    with module.database() as db:
        job = module.jobs_queue.enqueue_job(db, 'backup.create', 'account:' + account,
            {}, actor=overview['user']['id'], account_id=account, max_attempts=3)
    return module, client, account, job


def crash_after_archive_commit(module):
    code = "from panel import app as m; import os; m.jobs_queue.complete_job=lambda *a,**k: os._exit(23); m.job_worker.run_one()"
    result = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parent.parent,
        env={**os.environ, 'MADAR_STATE': str(module.STATE)}, capture_output=True, timeout=30)
    assert result.returncode == 23, result.stderr.decode(errors='replace')
    with module.database() as db:
        row = db.execute('SELECT state,result_json FROM durable_jobs').fetchone()
        assert row['state'] == 'running'
        receipt = json.loads(row['result_json'])
        assert receipt['_checkpoint'] == 'backup.create.v1'
        db.execute('UPDATE durable_jobs SET lease_expires_at=0')
        db.execute('UPDATE resource_locks SET expires_at=0')
    return receipt


def test_process_exit_after_commit_reuses_same_archive(environment):
    module, client, account, job = setup_job(environment)
    receipt = crash_after_archive_commit(module)
    result = module.job_worker.run_one()
    assert result['state'] == 'succeeded' and result['attempts'] == 2
    assert result['result']['backup_id'] == receipt['backup_id']
    assert '_checkpoint' not in result['result']
    assert client.get(f"/api/accounts/{account}/backup-archives/{receipt['backup_id']}/manifest").status_code == 200
    with module.database() as db:
        assert db.execute('SELECT count(*) FROM backup_archives').fetchone()[0] == 1
        assert db.execute('SELECT count(*) FROM resource_locks').fetchone()[0] == 0
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    assert len(list((module.STATE / 'backup-vault').rglob('*.zip'))) == 1


@pytest.mark.parametrize('damage', ['archive', 'receipt', 'suspended'])
def test_recovery_fails_closed_without_replacement(environment, damage):
    module, client, account, job = setup_job(environment)
    receipt = crash_after_archive_commit(module)
    if damage == 'archive':
        next((module.STATE / 'backup-vault').rglob('*.zip')).write_bytes(b'damaged')
    else:
        with module.database() as db:
            if damage == 'receipt': db.execute("UPDATE durable_jobs SET result_json='{}'")
            else: db.execute("UPDATE accounts SET status='suspended'")
    result = module.job_worker.run_one()
    assert result['state'] != 'succeeded'
    with module.database() as db:
        assert db.execute('SELECT count(*) FROM backup_archives').fetchone()[0] == 1
    assert len(list((module.STATE / 'backup-vault').rglob('*.zip'))) == 1


def test_long_work_renews_lease_before_releasing_transaction(environment, monkeypatch):
    module, client, account, job = setup_job(environment)
    future = int(time.time()) + 120
    original_create = module.backup_engine.create_backup
    original_complete = module.jobs_queue.complete_job
    def slow_create(*args, **kwargs):
        result = original_create(*args, **kwargs)
        monkeypatch.setattr(module.worker_guard, 'clock', lambda: future)
        return result
    def check_complete(connection, job_id, *args, **kwargs):
        row = connection.execute('SELECT lease_expires_at FROM durable_jobs WHERE id=?', (job_id,)).fetchone()
        lock = connection.execute('SELECT expires_at FROM resource_locks WHERE job_id=?', (job_id,)).fetchone()
        assert row[0] >= future + 60 and lock[0] == row[0]
        return original_complete(connection, job_id, *args, **kwargs)
    monkeypatch.setattr(module.backup_engine, 'create_backup', slow_create)
    monkeypatch.setattr(module.jobs_queue, 'complete_job', check_complete)
    assert module.job_worker.run_one()['state'] == 'succeeded'


def test_stale_attempt_with_same_worker_name_is_rejected(environment):
    module, client, account, job = setup_job(environment)
    with module.database() as db:
        stale = module.jobs_queue.claim_next_job(db, 'same-name')
        db.execute('UPDATE durable_jobs SET attempts=attempts+1 WHERE id=?', (job['id'],))
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as error:
            module.worker_guard.authorize(db, stale, 'same-name')
        assert error.value.status_code == 409


def test_process_exit_before_commit_preserves_orphan_and_blocks_duplicate(environment):
    module, client, account, job = setup_job(environment)
    code = '''from panel import app as m
import os
original = m.backup_engine.create_backup
def interrupted(*args, **kwargs):
    original(*args, **kwargs)
    os._exit(24)
m.backup_engine.create_backup = interrupted
m.job_worker.run_one()
'''
    result = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parent.parent,
        env={**os.environ, 'MADAR_STATE': str(module.STATE)}, capture_output=True, timeout=30)
    assert result.returncode == 24, result.stderr.decode(errors='replace')
    files = list((module.STATE / 'backup-vault').rglob('*.zip'))
    assert len(files) == 1
    before = files[0].read_bytes()
    with module.database() as db:
        assert db.execute('SELECT count(*) FROM backup_archives').fetchone()[0] == 0
        assert db.execute('SELECT result_json FROM durable_jobs').fetchone()[0] is None
        db.execute('UPDATE durable_jobs SET lease_expires_at=0')
        db.execute('UPDATE resource_locks SET expires_at=0')
    retried = module.job_worker.run_one()
    assert retried['state'] != 'succeeded'
    assert list((module.STATE / 'backup-vault').rglob('*.zip')) == files
    assert files[0].read_bytes() == before
    # It cannot be downloaded through the authenticated archive API either.
    assert client.get(f'/api/accounts/{account}/backup-archives/{files[0].stem}/download').status_code == 404
