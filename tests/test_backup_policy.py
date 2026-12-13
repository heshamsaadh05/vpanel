"""Application-bound direct/scheduled backup policy; vendor modules stay intact."""
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from test_workflow import create_account, environment


def owned(environment, domain='policy.example.test'):
    module, admin, overview = environment
    credentials = {'email': 'policy-owner@example.test', 'password': 'isolated-policy-password'}
    owner_id = admin.post('/api/users', json={**credentials, 'role': 'customer'}).json()['id']
    account = create_account(admin, owner_id, domain)
    owner = TestClient(module.app); assert owner.post('/api/login', json=credentials).status_code == 200
    owner.headers['X-CSRF-Token'] = owner.get('/api/overview').json()['csrf']
    return module, admin, overview, owner, owner_id, account


def schedule(client, account, enabled=True):
    response = client.put(f'/api/accounts/{account}/backup-schedule', json={
        'enabled': enabled, 'cadence_hours': 24, 'retain_count': 1, 'scope': 'files'})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize('endpoint', ['backups', 'backup-archives'])
@pytest.mark.parametrize('blocked', ['suspended', 'transferred', 'locked', 'orphan'])
def test_direct_creation_rechecks_current_authority_and_storage(environment, endpoint, blocked):
    module, admin, overview, owner, uid, account = owned(environment)
    with module.database() as db:
        if blocked == 'suspended': db.execute("UPDATE accounts SET status='suspended' WHERE id=?", (account,))
        if blocked == 'transferred': db.execute('UPDATE accounts SET owner=? WHERE id=?', (overview['user']['id'], account))
        if blocked == 'locked':
            job = module.jobs_queue.enqueue_job(db, 'backup.create', 'account:' + account, {}, actor=uid, account_id=account)
            module.jobs_queue.claim_next_job(db, 'other-worker')
    if blocked == 'orphan':
        folder = module.STATE / 'backup-vault' / account; folder.mkdir(parents=True, exist_ok=True)
        (folder / ('f' * 24 + '.zip')).write_bytes(b'preserved orphan')
    response = owner.post(f'/api/accounts/{account}/{endpoint}', json={})
    assert response.status_code == (404 if blocked == 'transferred' else 409)
    with module.database() as db:
        assert db.execute('SELECT count(*) FROM backup_archives').fetchone()[0] == 0
    assert list((module.STATE / 'backups').glob('*.zip')) == []


def test_schedule_enqueues_once_uses_original_actor_and_does_not_prune(environment):
    module, admin, overview, owner, uid, account = owned(environment)
    original = owner.post(f'/api/accounts/{account}/backup-archives', json={}).json()['id']
    assert schedule(owner, account)['authorization_state'] == 'approved'
    first = module.backup_policy.enqueue_due(module.STATE, module.database, overview['user']['id'])
    assert len(first['queued']) == 1 and first['created'] == [] and first['pruned'] == []
    second = module.backup_policy.enqueue_due(module.STATE, module.database, overview['user']['id'])
    assert second['queued'] == []
    with module.database() as db:
        row = db.execute('SELECT actor,state,payload_json FROM durable_jobs').fetchone()
        assert row['actor'] == uid and row['state'] == 'queued'
        assert json.loads(row['payload_json'])['_schedule']['owner'] == uid
        assert db.execute('SELECT count(*) FROM backup_archives').fetchone()[0] == 1
    result = module.job_worker.run_one()
    assert result['state'] == 'succeeded' and result['result']['backup_id'] != original
    with module.database() as db:
        assert db.execute('SELECT last_backup_id FROM backup_schedules').fetchone()[0] == result['result']['backup_id']
        assert db.execute("SELECT count(*) FROM backup_archives WHERE status!='deleted'").fetchone()[0] == 2
    assert len(list((module.STATE / 'backup-vault').rglob('*.zip'))) == 2


@pytest.mark.parametrize('change', ['suspended', 'transferred', 'disabled', 'reapproved', 'removed_approval'])
def test_schedule_revalidated_between_enqueue_and_execution(environment, change):
    module, admin, overview, owner, uid, account = owned(environment)
    schedule(owner, account)
    assert len(module.backup_policy.enqueue_due(module.STATE, module.database, overview['user']['id'])['queued']) == 1
    if change == 'disabled': schedule(owner, account, False)
    elif change == 'reapproved': schedule(owner, account)
    else:
        with module.database() as db:
            if change == 'suspended': db.execute("UPDATE accounts SET status='suspended' WHERE id=?", (account,))
            if change == 'transferred': db.execute('UPDATE accounts SET owner=? WHERE id=?', (overview['user']['id'], account))
            if change == 'removed_approval': db.execute("DELETE FROM audit WHERE action='backup.schedule_authorized'")
    assert module.job_worker.run_one()['state'] != 'succeeded'
    assert list((module.STATE / 'backup-vault').rglob('*.zip')) == []


def test_stale_admin_approval_cannot_follow_account_to_new_owner(environment):
    module, admin, overview, owner, uid, account = owned(environment)
    schedule(admin, account)
    with module.database() as db: db.execute('UPDATE accounts SET owner=? WHERE id=?', (overview['user']['id'], account))
    result = admin.post('/api/whm/run-worker', json={})
    assert result.status_code == 200
    assert result.json()['schedules']['queued'] == [] and len(result.json()['schedules']['blocked']) == 1
    assert admin.get(f'/api/accounts/{account}/backup-schedule').json()['authorization_state'] == 'needs_reapproval'
    schedule(admin, account)
    result = admin.post('/api/whm/run-worker', json={}).json()
    assert len(result['schedules']['created']) == 1


def test_legacy_unapproved_schedule_is_not_adopted(environment):
    module, admin, overview, owner, uid, account = owned(environment)
    with module.database() as db: module.backup_engine.configure_schedule(db, account, uid, True)
    response = admin.post('/api/whm/run-worker', json={}).json()
    assert len(response['schedules']['blocked']) == 1 and response['schedules']['created'] == []
    assert owner.get(f'/api/accounts/{account}/backup-schedule').json()['authorization_state'] == 'needs_reapproval'
    schedule(owner, account)
    result = admin.post('/api/whm/run-worker', json={}).json()
    assert len(result['schedules']['created']) == 1 and result['schedules']['retention_applied'] is False


def test_one_blocked_account_does_not_rollback_other_schedule(environment):
    module, admin, overview, owner, uid, account = owned(environment)
    other = create_account(admin, uid, 'other-policy.example.test')
    schedule(owner, account); schedule(owner, other)
    with module.database() as db: db.execute("UPDATE accounts SET status='suspended' WHERE id=?", (account,))
    result = admin.post('/api/whm/run-worker', json={}).json()
    assert len(result['schedules']['blocked']) == 1 and len(result['schedules']['created']) == 1
    assert owner.get(f'/api/accounts/{other}/backup-archives').json()['items'][0]['account_id'] == other


def test_rbac_csrf_disabling_suspended_and_route_composition(environment):
    module, admin, overview, owner, uid, account = owned(environment)
    assert owner.post('/api/whm/run-worker', json={}).status_code == 403
    no_csrf = TestClient(module.app); no_csrf.cookies.update(admin.cookies)
    assert no_csrf.post('/api/whm/run-worker', json={}).status_code == 403
    assert no_csrf.put(f'/api/accounts/{account}/backup-schedule', json={'enabled': True}).status_code == 403
    schedule(owner, account)
    with module.database() as db: db.execute("UPDATE accounts SET status='suspended' WHERE id=?", (account,))
    assert schedule(owner, account, False)['enabled'] == 0
    replacements = {('/api/whm/run-worker', 'POST'), ('/api/accounts/{account_id}/backup-archives', 'POST'),
            ('/api/accounts/{account_id}/backup-archives/{backup_id}/restore', 'POST'),
            ('/api/accounts/{account_id}/backup-schedule', 'GET'), ('/api/accounts/{account_id}/backup-schedule', 'PUT')}
    own_router = module.backup_policy.build_router(module.STATE, module.database, module.identity, module.job_worker)
    for path, method in replacements:
        matches = [r for r in own_router.routes if r.path == path and method in r.methods]
        assert len(matches) == 1
        assert matches[0].endpoint.__module__ == 'panel.backup_policy'
    raw = module.backup_engine.build_router(module.STATE, module.database, module._router_identity, module._router_csrf)
    count = len(raw.routes)
    filtered = module.backup_policy.without_routes(raw, {r for r in replacements if r[0] != '/api/whm/run-worker'})
    assert len(filtered.routes) == count - 4
    assert all(not ({(r.path, m) for m in r.methods} & replacements) for r in filtered.routes)
    with pytest.raises(RuntimeError): module.backup_policy.without_routes(filtered, replacements)
    assert admin.get('/api/overview').json()['backup_policy']['retention_applied'] is False


def test_schedule_queue_and_due_advance_rollback_together(environment, monkeypatch):
    module, admin, overview, owner, uid, account = owned(environment)
    schedule(owner, account)
    before = owner.get(f'/api/accounts/{account}/backup-schedule').json()['next_run_at']
    original = module.jobs_queue.enqueue_job
    def interrupted(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError('isolated failure before due time update')
    monkeypatch.setattr(module.jobs_queue, 'enqueue_job', interrupted)
    with pytest.raises(RuntimeError): module.backup_policy.enqueue_due(module.STATE, module.database, overview['user']['id'])
    with module.database() as db:
        assert db.execute('SELECT count(*) FROM durable_jobs').fetchone()[0] == 0
        assert db.execute('SELECT next_run_at FROM backup_schedules').fetchone()[0] == before


@pytest.mark.parametrize('block', ['lock', 'orphan', 'suspended'])
def test_restore_safety_snapshot_obeys_same_creation_policy(environment, block):
    module, admin, overview, owner, uid, account = owned(environment)
    endpoint = f'/api/accounts/{account}'
    assert owner.put(endpoint + '/files', json={'path': 'public_html/proof.txt', 'content': 'before'}).status_code == 200
    backup = owner.post(endpoint + '/backup-archives', json={}).json()['id']
    revision = owner.get(endpoint + '/files', params={'path': 'public_html/proof.txt'}).json()['revision']
    assert owner.put(endpoint + '/files', json={'path': 'public_html/proof.txt', 'content': 'after', 'expected_revision': revision}).status_code == 200
    with module.database() as db:
        if block == 'suspended': db.execute("UPDATE accounts SET status='suspended' WHERE id=?", (account,))
        if block == 'lock':
            module.jobs_queue.enqueue_job(db, 'backup.create', 'account:' + account, {}, actor=uid, account_id=account)
            module.jobs_queue.claim_next_job(db, 'restore-conflict')
    if block == 'orphan': (module.STATE / 'backup-vault' / account / ('e' * 24 + '.zip')).write_bytes(b'preserved')
    response = owner.post(endpoint + f'/backup-archives/{backup}/restore', json={'confirm_domain': 'policy.example.test', 'mode': 'replace'})
    assert response.status_code == 409
    assert owner.get(endpoint + '/files', params={'path': 'public_html/proof.txt'}).json()['content'] == 'after'
    with module.database() as db:
        assert db.execute('SELECT count(*) FROM backup_archives').fetchone()[0] == 1
        assert db.execute('SELECT count(*) FROM backup_restores').fetchone()[0] == 0
