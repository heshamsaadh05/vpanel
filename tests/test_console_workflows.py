"""Contracts used by the shared VHM/Vpanel operations pages; isolated state only."""
import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from test_workflow import create_account, environment


def user(client, email, role):
    credentials = {'email': email, 'password': 'isolated-console-password-42'}
    response = client.post('/api/users', json={**credentials, 'role': role})
    assert response.status_code == 200
    return response.json()['id'], credentials


def plan(client):
    response = client.post('/api/packages', json={
        'name': 'Console Plan', 'slug': 'console-plan', 'disk_mb': 50,
        'bandwidth_mb': 500, 'max_domains': 3, 'max_databases': 3,
        'max_emails': 5, 'max_backups': 5,
    })
    assert response.status_code == 200
    return response.json()['id']


def test_console_allocation_assignment_and_measurement(environment):
    module, admin, overview = environment
    rid, _ = user(admin, 'pool@example.test', 'reseller')
    account = create_account(admin, overview['user']['id'], 'resources.example.test')
    pool = f'/api/resellers/{rid}/allocation'
    assert admin.get(pool).status_code == 404
    limits = {'max_accounts': 2, 'max_disk_mb': 100, 'max_bandwidth_mb': 1000, 'status': 'active'}
    assert admin.put(pool, json=limits).status_code == 200
    assert admin.put(f'/api/accounts/{account}/package', json={'package_id': plan(admin), 'reseller_id': rid}).status_code == 200
    measured = admin.get(pool).json()
    assert measured['accounts_used'] == 1 and measured['disk_mb_allocated'] == 50
    assert admin.put(pool, json={**limits, 'max_disk_mb': 49}).status_code == 409
    assert admin.get(pool).json() == measured  # Failed save cannot erase allocation.
    assert admin.put(f'/api/accounts/{account}/files', json={'path': 'public_html/proof.txt', 'content': 'persisted'}).status_code == 200
    response = admin.post(f'/api/accounts/{account}/quota/refresh', json={})
    assert response.status_code == 200 and response.json()['disk_bytes_used'] == len(b'persisted')
    with module.database() as connection:
        assert connection.execute('SELECT disk_bytes_used FROM account_quotas WHERE account_id=?', (account,)).fetchone()[0] == len(b'persisted')


def test_console_jobs_filter_cancel_and_tenant_boundary(environment):
    module, admin, overview = environment
    uid, credentials = user(admin, 'owner@example.test', 'customer')
    own = create_account(admin, uid, 'owned.example.test')
    other = create_account(admin, overview['user']['id'], 'private.example.test')
    owner = TestClient(module.app)
    assert owner.post('/api/login', json=credentials).status_code == 200
    owner.headers['X-CSRF-Token'] = owner.get('/api/overview').json()['csrf']
    def enqueue(account, key):
        response = admin.post('/api/jobs', json={
            'job_type': 'backup.create', 'account_id': account,
            'resource_key': f'account:{account}', 'payload': {'scope': 'files'},
            'idempotency_key': key,
        })
        assert response.status_code == 200
        return response.json()['id']
    jid, private = enqueue(own, 'own-job'), enqueue(other, 'private-job')
    assert [j['id'] for j in owner.get('/api/jobs', params={'account_id': own, 'state': 'queued'}).json()['items']] == [jid]
    assert owner.get(f'/api/jobs/{private}').status_code == 404
    assert owner.post(f'/api/jobs/{private}/cancel', json={}).status_code == 404
    assert owner.get('/api/jobs', params={'account_id': other}).status_code == 404
    assert owner.post(f'/api/jobs/{jid}/cancel', json={}).json()['state'] == 'cancelled'
    assert owner.post(f'/api/jobs/{jid}/cancel', json={}).status_code == 409
    assert owner.get('/api/jobs', params={'state': 'queued'}).json()['items'] == []
    with module.database() as connection:
        assert connection.execute('SELECT state FROM durable_jobs WHERE id=?', (jid,)).fetchone()[0] == 'cancelled'
        assert connection.execute('SELECT state FROM durable_jobs WHERE id=?', (private,)).fetchone()[0] == 'queued'


def test_console_resource_drift_csrf_and_worker_result(environment):
    module, admin, overview = environment
    aid = create_account(admin, overview['user']['id'], 'drift.example.test')
    response = admin.put('/api/resource-states/account-proof', json={
        'resource_type': 'account', 'account_id': aid, 'desired': {'enabled': True},
    })
    assert response.status_code == 200 and not response.json()['state']['in_sync']
    rows = admin.get('/api/resource-states', params={'account_id': aid}).json()['items']
    assert len(rows) == 1 and rows[0]['desired_version'] == 1
    uid, credentials = user(admin, 'stranger@example.test', 'customer')
    stranger = TestClient(module.app)
    assert stranger.post('/api/login', json=credentials).status_code == 200
    stranger.headers['X-CSRF-Token'] = stranger.get('/api/overview').json()['csrf']
    assert stranger.get('/api/resource-states', params={'account_id': aid}).status_code == 404
    assert stranger.put(f'/api/resellers/{uid}/allocation', json={
        'max_accounts': 1, 'max_disk_mb': 100, 'max_bandwidth_mb': 1000,
    }).status_code == 403
    job = admin.post('/api/jobs', json={
        'job_type': 'backup.create', 'account_id': aid, 'resource_key': f'account:{aid}',
        'idempotency_key': 'console-worker', 'payload': {'scope': 'files'},
    }).json()
    no_csrf = TestClient(module.app); no_csrf.cookies.update(admin.cookies)
    assert no_csrf.post(f"/api/jobs/{job['id']}/cancel", json={}).status_code == 403
    done = module.job_worker.run_one()
    assert done['state'] == 'succeeded'
    result = admin.get(f"/api/jobs/{job['id']}").json()
    assert result['result']['backup_id']
    assert admin.post(f"/api/jobs/{job['id']}/cancel", json={}).status_code == 409
