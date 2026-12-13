"""Isolated tests for durable jobs queue, resource locks, and desired/observed state."""
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from panel import jobs_queue


@pytest.fixture
def env(tmp_path):
    db_path = tmp_path / 'jobs_test.sqlite'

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
        connection.execute("INSERT INTO accounts VALUES('acc_alice_susp','Alice Susp','alice-susp.test','u_alice','suspended',?)", (now,))
        connection.execute("INSERT INTO accounts VALUES('acc_bob','Bob','bob.test','u_bob','active',?)", (now,))

    jobs_queue.migrate(database)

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
    app.include_router(jobs_queue.build_router(database, identity, csrf_check))
    return database, app


def _client(app: FastAPI, role: str) -> TestClient:
    client = TestClient(app)
    client.cookies.set('session', f'tok_{role}')
    client.headers['X-CSRF-Token'] = f'csrf_{role}'
    return client


def test_migration_is_idempotent(env):
    database, _ = env
    jobs_queue.migrate(database)
    with database() as connection:
        versions = [r['version'] for r in connection.execute('SELECT version FROM schema_migrations').fetchall()]
        assert versions == ['003_jobs_queue']


def test_enqueue_idempotency_deduplicates_and_rejects_mismatch(env):
    database, _ = env
    with database() as connection:
        first = jobs_queue.enqueue_job(
            connection, 'backup.create', 'account:acc_alice', {'target': 'full'},
            actor='u_alice', account_id='acc_alice', idempotency_key='req-1', now=1000,
        )
        assert first['state'] == 'queued'
        assert 'deduplicated' not in first

        same = jobs_queue.enqueue_job(
            connection, 'backup.create', 'account:acc_alice', {'target': 'full'},
            actor='u_alice', account_id='acc_alice', idempotency_key='req-1', now=1001,
        )
        assert same['id'] == first['id']
        assert same['deduplicated'] is True

        with pytest.raises(HTTPException) as exc:
            jobs_queue.enqueue_job(
                connection, 'backup.create', 'account:acc_alice', {'target': 'incremental'},
                actor='u_alice', account_id='acc_alice', idempotency_key='req-1', now=1002,
            )
        assert exc.value.status_code == 409


def test_exclusive_resource_locks_and_concurrent_claiming(env):
    database, _ = env
    with database() as connection:
        j1 = jobs_queue.enqueue_job(connection, 'vhost.sync', 'account:acc_alice', {'v': 1}, 'u_admin', 'acc_alice', now=100)
        j2 = jobs_queue.enqueue_job(connection, 'vhost.sync', 'account:acc_alice', {'v': 2}, 'u_admin', 'acc_alice', now=101)
        j3 = jobs_queue.enqueue_job(connection, 'vhost.sync', 'account:acc_bob', {'v': 1}, 'u_admin', 'acc_bob', now=102)

    def claim(worker_name: str):
        with database() as connection:
            return jobs_queue.claim_next_job(connection, worker_name, lease_seconds=60, now=110)

    with ThreadPoolExecutor(max_workers=3) as pool:
        claimed = list(pool.map(claim, ['w1', 'w2', 'w3']))

    claimed_jobs = [item for item in claimed if item is not None]
    assert len(claimed_jobs) == 2
    claimed_resources = sorted(item['resource_key'] for item in claimed_jobs)
    assert claimed_resources == ['account:acc_alice', 'account:acc_bob']

    alice_job = next(item for item in claimed_jobs if item['resource_key'] == 'account:acc_alice')
    assert alice_job['id'] == j1['id']
    assert alice_job['lease_owner'] is not None

    with database() as connection:
        jobs_queue.complete_job(connection, alice_job['id'], alice_job['lease_owner'], result={'ok': True}, now=120)
        next_job = jobs_queue.claim_next_job(connection, 'w4', lease_seconds=60, now=121)
        assert next_job is not None and next_job['id'] == j2['id']


def test_stale_lease_recovery_and_split_brain_fence(env):
    database, _ = env
    with database() as connection:
        job = jobs_queue.enqueue_job(connection, 'dns.apply', 'dns:alice.test', {'records': 2}, 'u_admin', 'acc_alice', max_attempts=2, now=200)
        claimed = jobs_queue.claim_next_job(connection, 'crashed-worker', lease_seconds=10, now=200)
        assert claimed['attempts'] == 1

    # Before expiry: another worker cannot steal or complete.
    with database() as connection:
        assert jobs_queue.claim_next_job(connection, 'worker-2', lease_seconds=30, now=205) is None
        with pytest.raises(HTTPException) as exc:
            jobs_queue.complete_job(connection, job['id'], 'worker-2', now=205)
        assert exc.value.status_code == 409

    # After lease expires at 210: stale lock is reclaimed and job is re-queued then claimed by worker-2.
    with database() as connection:
        reclaimed = jobs_queue.claim_next_job(connection, 'worker-2', lease_seconds=30, now=210)
        assert reclaimed is not None and reclaimed['id'] == job['id'] and reclaimed['attempts'] == 2

        # Old crashed worker is fenced out even if it tries to renew or complete now.
        with pytest.raises(HTTPException):
            jobs_queue.renew_lease(connection, job['id'], 'crashed-worker', now=215)
        with pytest.raises(HTTPException):
            jobs_queue.complete_job(connection, job['id'], 'crashed-worker', now=215)

        renewed = jobs_queue.renew_lease(connection, job['id'], 'worker-2', lease_seconds=45, now=215)
        assert renewed['lease_expires_at'] == 260
        done = jobs_queue.complete_job(connection, job['id'], 'worker-2', result={'applied': 2}, now=220)
        assert done['state'] == 'succeeded'

    # If a job expires on its final attempt, reclaim_stale_leases marks it failed.
    with database() as connection:
        final_job = jobs_queue.enqueue_job(connection, 'dns.apply', 'dns:bob.test', {}, 'u_admin', 'acc_bob', max_attempts=1, now=300)
        jobs_queue.claim_next_job(connection, 'crashed-2', lease_seconds=5, now=300)
        stats = jobs_queue.reclaim_stale_leases(connection, now=306)
        assert stats['failed'] == 1 and stats['locks_released'] == 1
        row = connection.execute('SELECT state FROM durable_jobs WHERE id=?', (final_job['id'],)).fetchone()
        assert row['state'] == 'failed'


def test_worker_runner_retries_and_rollback_safety(env):
    database, _ = env
    clock_box = {'now': 1000}

    with database() as connection:
        jobs_queue.set_desired_state(
            connection, 'vhost', 'vhost:alice.test', {'php': '8.2'}, 'u_admin',
            account_id='acc_alice', enqueue_reconcile=False, now=clock_box['now'],
        )
        retry_job = jobs_queue.enqueue_job(
            connection, 'php.switch', 'vhost:alice.test', {'php': '8.2'}, 'u_admin', 'acc_alice',
            max_attempts=2, now=clock_box['now'],
        )

    attempts_seen = []

    def flaky_handler(job):
        attempts_seen.append(job['attempts'])
        if job['attempts'] == 1:
            raise RuntimeError('temporary socket timeout')
        return {'result': {'switched': True}, 'observed_state': {'php': '8.2'}}

    runner = jobs_queue.WorkerRunner(database, worker_id='runner-1')
    runner.register('php.switch', flaky_handler)

    first_run = runner.run_one(now_fn=lambda: clock_box['now'])
    assert first_run['state'] == 'queued' and first_run['attempts'] == 1

    # Backoff prevents immediate re-claim at +1s.
    clock_box['now'] = 1001
    assert runner.run_one(now_fn=lambda: clock_box['now']) is None

    # After backoff (+5s), succeeds and converges resource_state.
    clock_box['now'] = 1005
    second_run = runner.run_one(now_fn=lambda: clock_box['now'])
    assert second_run['state'] == 'succeeded'
    assert attempts_seen == [1, 2]
    with database() as connection:
        assert jobs_queue.detect_drift(connection, account_id='acc_alice') == []

    # Rollback handler: successful rollback transitions to rolled_back.
    rollback_calls = []
    runner.register(
        'ssl.install',
        lambda job: (_ for _ in ()).throw(RuntimeError('nginx reload failed')),
        rollback=lambda job, err: rollback_calls.append((job['id'], str(err))),
    )
    with database() as connection:
        rb_job = jobs_queue.enqueue_job(connection, 'ssl.install', 'vhost:alice.test', {}, 'u_admin', 'acc_alice', now=1010)
    clock_box['now'] = 1010
    rb_result = runner.run_one(now_fn=lambda: clock_box['now'])
    assert rb_result['state'] == 'rolled_back'
    assert len(rollback_calls) == 1 and rollback_calls[0][0] == rb_job['id']

    # Failed rollback must NOT claim rolled_back.
    runner.register(
        'ssl.broken',
        lambda job: (_ for _ in ()).throw(RuntimeError('apply error')),
        rollback=lambda job, err: (_ for _ in ()).throw(RuntimeError('revert error')),
    )
    with database() as connection:
        broken_job = jobs_queue.enqueue_job(connection, 'ssl.broken', 'vhost:bob.test', {}, 'u_admin', 'acc_bob', max_attempts=1, now=1020)
    clock_box['now'] = 1020
    broken_result = runner.run_one(now_fn=lambda: clock_box['now'])
    assert broken_result['id'] == broken_job['id']
    assert broken_result['state'] == 'failed'
    assert 'فشل التنفيذ والتراجع' in broken_result['error_message']


def test_desired_observed_drift_and_http_isolation(env):
    database, app = env
    admin = _client(app, 'admin')
    alice = _client(app, 'alice')
    bob = _client(app, 'bob')
    guest = TestClient(app)

    assert guest.get('/api/jobs').status_code == 401
    no_csrf = TestClient(app)
    no_csrf.cookies.set('session', 'tok_alice')
    assert no_csrf.post('/api/jobs', json={'job_type': 'backup.create', 'resource_key': 'account:acc_alice', 'account_id': 'acc_alice'}).status_code == 403

    # Non-admin cannot enqueue system job or suspended account job or cross-tenant job.
    assert alice.post('/api/jobs', json={'job_type': 'node.gc', 'resource_key': 'node:local'}).status_code == 403
    assert alice.post('/api/jobs', json={'job_type': 'backup.create', 'resource_key': 'account:acc_alice_susp', 'account_id': 'acc_alice_susp'}).status_code == 409
    assert alice.post('/api/jobs', json={'job_type': 'backup.create', 'resource_key': 'account:acc_bob', 'account_id': 'acc_bob'}).status_code == 404

    # Alice sets desired state with enqueue_reconcile=True.
    put_res = alice.put('/api/resource-states/vhost:alice.test', json={
        'resource_type': 'vhost',
        'account_id': 'acc_alice',
        'desired': {'docroot': '/home/alice/public_html', 'php': '8.2'},
        'enqueue_reconcile': True,
        'idempotency_key': 'desired-alice-1',
    })
    assert put_res.status_code == 200
    body = put_res.json()
    assert body['state']['sync_status'] == 'pending'
    job_id = body['job']['id']

    # Bob cannot see or cancel Alice's job or read Alice's drift.
    assert bob.get('/api/jobs').json()['items'] == []
    assert bob.get('/api/jobs/' + job_id).status_code == 404
    assert bob.post('/api/jobs/' + job_id + '/cancel').status_code == 404
    assert bob.get('/api/resource-states/drift').json()['items'] == []

    # Alice sees drift until observed matches desired; mismatch stays drifted.
    assert len(alice.get('/api/resource-states/drift').json()['items']) == 1
    with database() as connection:
        drifted = jobs_queue.record_observed_state(connection, 'vhost:alice.test', {'docroot': '/home/alice/public_html', 'php': '8.1'})
        assert drifted['sync_status'] == 'drifted'
    assert len(alice.get('/api/resource-states/drift').json()['items']) == 1

    # Reconcile worker converges state.
    runner = jobs_queue.WorkerRunner(database, worker_id='reconciler')
    runner.register('state.reconcile', lambda j: {'result': {'ok': True}, 'observed_state': j['payload']['desired']})
    done = runner.run_one()
    assert done['state'] == 'succeeded'
    assert alice.get('/api/resource-states/drift').json()['items'] == []
    assert alice.post('/api/jobs/' + job_id + '/cancel').status_code == 409

    # Admin can create system-wide jobs and cancel queued ones.
    sys_job = admin.post('/api/jobs', json={'job_type': 'node.gc', 'resource_key': 'node:local'}).json()
    assert admin.post('/api/jobs/' + sys_job['id'] + '/cancel').json()['state'] == 'cancelled'
