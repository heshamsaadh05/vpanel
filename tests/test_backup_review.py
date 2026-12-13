"""Admin recovery contracts with persisted SQLite and real private ZIP files."""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from test_workflow import create_account, environment


def seed(environment, checkpoint=False):
    module, client, overview = environment
    account = create_account(client, overview['user']['id'])
    with module.database() as db:
        job = module.jobs_queue.enqueue_job(db, 'backup.create', 'account:' + account, {},
            actor=overview['user']['id'], account_id=account, max_attempts=1)
        db.execute("UPDATE durable_jobs SET state='failed',attempts=1 WHERE id=?", (job['id'],))
        backup = None
        if checkpoint:
            backup = module.backup_engine.create_backup(module.STATE, db, account, overview['user']['id'])
            receipt = {'_checkpoint': 'backup.create.v1', 'backup_id': backup['id'], 'archive_digest': backup['archive_digest']}
            db.execute('UPDATE durable_jobs SET result_json=? WHERE id=?', (json.dumps(receipt), job['id']))
    base = f'/api/admin/backup-recovery/{account}'
    return module, client, account, job['id'], backup, base


def approval(plan):
    return {'plan_digest': plan['plan_digest'], 'confirm_domain': plan['domain'], 'confirm_job_id': plan['job_id']}


def test_completed_checkpoint_after_exhaustion_without_new_backup(environment):
    module, client, account, job, backup, base = seed(environment, True)
    with module.database() as db:
        before = db.execute('SELECT count(*) FROM audit').fetchone()[0]
    plan = client.get(f'{base}/jobs/{job}/plan').json()
    assert plan['mode'] == 'complete_checkpoint'
    with module.database() as db:
        assert db.execute('SELECT count(*) FROM audit').fetchone()[0] == before
        assert db.execute('SELECT state FROM durable_jobs WHERE id=?', (job,)).fetchone()[0] == 'failed'
    response = client.post(f'{base}/jobs/{job}/resolve', json=approval(plan))
    assert response.status_code == 200 and response.json()['job']['state'] == 'succeeded'
    assert response.json()['backup_id'] == backup['id']
    assert client.post(f'{base}/jobs/{job}/resolve', json=approval(plan)).status_code == 409
    with module.database() as db:
        row = db.execute('SELECT attempts,result_json FROM durable_jobs WHERE id=?', (job,)).fetchone()
        assert row['attempts'] == 1 and '_checkpoint' not in json.loads(row['result_json'])
        assert db.execute('SELECT count(*) FROM backup_archives').fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM audit WHERE action='backup.recovery_checkpoint_completed'").fetchone()[0] == 1
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    assert len(list((module.STATE / 'backup-vault').rglob('*.zip'))) == 1


def test_explicit_one_attempt_preserves_count_and_does_not_execute(environment):
    module, client, account, job, backup, base = seed(environment)
    plan = client.get(f'{base}/jobs/{job}/plan').json()
    assert plan['mode'] == 'retry_once'
    result = client.post(f'{base}/jobs/{job}/resolve', json=approval(plan))
    assert result.status_code == 200
    assert result.json()['job'] == {'id': job, 'state': 'queued', 'attempts': 1, 'max_attempts': 2}
    assert client.get(f'/api/accounts/{account}/backup-archives').json()['items'] == []
    assert client.post(f'{base}/jobs/{job}/resolve', json=approval(plan)).status_code == 409
    assert module.job_worker.run_one()['state'] == 'succeeded'


@pytest.mark.parametrize('change', ['confirmation', 'job_confirmation', 'job_changed', 'suspended', 'active_lock', 'corrupt', 'unknown_receipt'])
def test_stale_or_unsafe_plan_cannot_write(environment, change):
    module, client, account, job, backup, base = seed(environment, True)
    plan = client.get(f'{base}/jobs/{job}/plan').json()
    body = approval(plan)
    if change == 'confirmation': body['confirm_domain'] = 'wrong.example'
    elif change == 'job_confirmation': body['confirm_job_id'] = 'another-job'
    elif change == 'corrupt':
        next((module.STATE / 'backup-vault').rglob('*.zip')).write_bytes(b'corrupted')
    else:
        with module.database() as db:
            if change == 'job_changed': db.execute('UPDATE durable_jobs SET updated=updated+1 WHERE id=?', (job,))
            elif change == 'suspended': db.execute("UPDATE accounts SET status='suspended' WHERE id=?", (account,))
            elif change == 'unknown_receipt': db.execute("UPDATE durable_jobs SET result_json='{}' WHERE id=?", (job,))
            elif change == 'active_lock':
                now = int(time.time())
                db.execute('INSERT INTO resource_locks(resource_key,job_id,owner,acquired_at,expires_at) VALUES(?,?,?,?,?)',
                    ('account:' + account, job, 'another-worker', now, now + 600))
    response = client.post(f'{base}/jobs/{job}/resolve', json=body)
    assert response.status_code == 409, response.text
    with module.database() as db:
        assert db.execute('SELECT state FROM durable_jobs WHERE id=?', (job,)).fetchone()[0] == 'failed'
        assert db.execute("SELECT count(*) FROM audit WHERE action LIKE 'backup.recovery_%'").fetchone()[0] == 0


def test_orphan_read_only_inspection_blocks_retry_and_download(environment):
    module, client, account, job, backup, base = seed(environment)
    class Abort(Exception): pass
    with pytest.raises(Abort):
        with module.database() as db:
            orphan = module.backup_engine.create_backup(module.STATE, db, account, 'fixture')
            raise Abort()
    path = next((module.STATE / 'backup-vault').rglob('*.zip')); before = path.read_bytes()
    inventory = client.get(base).json()
    assert inventory['orphans'] == [{'filename': path.name, 'inspectable': True}]
    inspection = client.get(base + '/artifacts/' + path.name)
    assert inspection.status_code == 200
    assert inspection.json()['sha256'] == hashlib.sha256(before).hexdigest()
    assert inspection.json()['contents_verified'] is False
    assert client.get(f'{base}/jobs/{job}/plan').status_code == 409
    assert client.get(f'/api/accounts/{account}/backup-archives/{path.stem}/download').status_code == 404
    with module.database() as db:
        assert db.execute('SELECT count(*) FROM backup_archives').fetchone()[0] == 0
    assert path.read_bytes() == before


def test_role_and_csrf_boundaries(environment):
    module, client, account, job, backup, base = seed(environment, True)
    plan = client.get(f'{base}/jobs/{job}/plan').json()
    anonymous = TestClient(module.app)
    assert anonymous.get(base).status_code == 401
    assert anonymous.post(f'{base}/jobs/{job}/resolve', json=approval(plan)).status_code == 401
    no_csrf = TestClient(module.app); no_csrf.cookies.update(client.cookies)
    assert no_csrf.post(f'{base}/jobs/{job}/resolve', json=approval(plan)).status_code == 403
    for role in ['customer', 'reseller']:
        credentials = {'email': f'{role}@example.test', 'password': 'review-test-password-42'}
        uid = client.post('/api/users', json={**credentials, 'role': role}).json()['id']
        own = create_account(client, uid, f'{role}.example.test')
        other = TestClient(module.app); other.post('/api/login', json=credentials)
        other.headers['X-CSRF-Token'] = other.get('/api/overview').json()['csrf']
        assert other.get(base).status_code == 403
        assert other.get(f'/api/admin/backup-recovery/{own}').status_code == 403
        assert other.get(f'{base}/jobs/{job}/plan').status_code == 403
        assert other.post(f'{base}/jobs/{job}/resolve', json=approval(plan)).status_code == 403


def test_hardlinked_artifact_and_wrong_account_job_rejected(environment):
    module, client, account, job, backup, base = seed(environment)
    folder = module.STATE / 'backup-vault' / account; folder.mkdir(parents=True, exist_ok=True)
    source = module.STATE / 'private-fixture'; source.write_text('private')
    linked = folder / ('f' * 24 + '.zip'); os.link(source, linked)
    assert client.get(base + '/artifacts/' + linked.name).status_code == 409
    assert client.get(base + '/artifacts/not-a-generated-name.zip').status_code == 404
    assert client.get('/api/admin/backup-recovery/..%5C..').status_code == 404
    other = create_account(client, environment[2]['user']['id'], 'another.example.test')
    assert client.get(f'/api/admin/backup-recovery/{other}/jobs/{job}/plan').status_code == 404


def test_incomplete_scan_and_attempt_ceiling_fail_closed(environment):
    module, client, account, job, backup, base = seed(environment)
    folder = module.STATE / 'backup-vault' / account; folder.mkdir(parents=True, exist_ok=True)
    for index in range(201): (folder / f'{index}.txt').write_text('')
    assert client.get(base).json()['truncated'] is True
    assert client.get(f'{base}/jobs/{job}/plan').status_code == 409
    with module.database() as db: db.execute('UPDATE durable_jobs SET attempts=20,max_attempts=20 WHERE id=?', (job,))
    assert client.get(f'{base}/jobs/{job}/plan').status_code == 409
