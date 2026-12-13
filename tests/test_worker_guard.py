"""Application-wired execution checks against real isolated SQLite/files."""
import sys
import sqlite3
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from test_workflow import create_account, environment


def enqueue(module, account, actor, payload=None, resource=None):
    with module.database() as db:
        return module.jobs_queue.enqueue_job(db, 'backup.create', resource or 'account:' + account,
            payload or {}, actor=actor, account_id=account, max_attempts=1)


@pytest.mark.parametrize('mutation', ['suspend', 'transfer', 'demote', 'payload', 'lock', 'fallback'])
def test_execution_denies_stale_or_mismatched_authority(environment, mutation):
    module, client, overview = environment
    admin = overview['user']['id']
    user = client.post('/api/users', json={'email': 'worker-owner@example.test', 'password': 'worker-test-password-42', 'role': 'customer'}).json()['id']
    account = create_account(client, user)
    actor = admin if mutation == 'demote' else user
    payload = {'account_id': 'different-account'} if mutation == 'payload' else {}
    job = enqueue(module, account, actor, payload, 'unrelated-lock' if mutation == 'lock' else None)
    with module.database() as db:
        if mutation == 'suspend': db.execute("UPDATE accounts SET status='suspended' WHERE id=?", (account,))
        if mutation == 'transfer': db.execute('UPDATE accounts SET owner=? WHERE id=?', (admin, account))
        if mutation == 'demote': db.execute("UPDATE users SET role='customer' WHERE id=?", (admin,))
        if mutation == 'fallback':
            db.execute('UPDATE durable_jobs SET account_id=NULL,payload_json=? WHERE id=?', ('{"account_id":"' + account + '"}', job['id']))
    result = module.job_worker.run_one()
    assert result['state'] == 'failed'
    with module.database() as db:
        assert db.execute('SELECT count(*) FROM backup_archives').fetchone()[0] == 0
        assert db.execute('SELECT count(*) FROM resource_locks').fetchone()[0] == 0
    assert not list((module.STATE / 'backup-vault').rglob('*.zip'))


def test_valid_job_creates_verifiable_persisted_archive(environment):
    module, client, overview = environment
    account = create_account(client, overview['user']['id'])
    assert client.put(f'/api/accounts/{account}/files', json={'path': 'public_html/proof.txt', 'content': 'guarded proof'}).status_code == 200
    enqueue(module, account, overview['user']['id'])
    result = module.job_worker.run_one()
    assert result['state'] == 'succeeded'
    backup_id = result['result']['backup_id']
    response = client.get(f'/api/accounts/{account}/backup-archives/{backup_id}/manifest')
    assert response.status_code == 200
    assert response.json()['manifest']['file_count'] == 1
    with module.database() as db:
        assert db.execute('SELECT count(*) FROM resource_locks').fetchone()[0] == 0
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'


@pytest.mark.parametrize('change', ['expired', 'worker', 'lock'])
def test_guard_rejects_invalid_execution_lease(environment, change):
    module, client, overview = environment
    account = create_account(client, overview['user']['id'])
    enqueue(module, account, overview['user']['id'])
    with module.database() as db:
        job = module.jobs_queue.claim_next_job(db, 'lease-test', now=int(time.time()))
        if change == 'expired':
            db.execute('UPDATE durable_jobs SET lease_expires_at=0 WHERE id=?', (job['id'],))
        if change == 'lock':
            db.execute("UPDATE resource_locks SET owner='other-worker' WHERE job_id=?", (job['id'],))
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as error:
            module.worker_guard.authorize(db, job, 'other-worker' if change == 'worker' else 'lease-test')
        assert error.value.status_code == 409


def test_suspension_cannot_commit_during_authorized_backup(environment, monkeypatch):
    module, client, overview = environment
    account = create_account(client, overview['user']['id'])
    enqueue(module, account, overview['user']['id'])
    original = module.backup_engine.create_backup
    def probe(*args, **kwargs):
        other = sqlite3.connect(module.STATE / 'panel.sqlite', timeout=0)
        try:
            with pytest.raises(sqlite3.OperationalError, match='locked'):
                other.execute("UPDATE accounts SET status='suspended' WHERE id=?", (account,))
        finally:
            other.close()
        return original(*args, **kwargs)
    monkeypatch.setattr(module.backup_engine, 'create_backup', probe)
    assert module.job_worker.run_one()['state'] == 'succeeded'
