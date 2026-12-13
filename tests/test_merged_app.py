"""End-to-end integration tests for the merged panel.app (001..005 migrations + routers)."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_workflow import create_account, environment


def test_merged_migrations_and_health(environment):
    module, client, _ = environment
    health = client.get('/health')
    assert health.status_code == 200 and health.json()['version'] == '0.5.0'
    with module.database() as connection:
        versions = {r['version'] for r in connection.execute('SELECT version FROM schema_migrations').fetchall()}
    assert {
        '001_file_history',
        '002_auth_security',
        '003_jobs_queue',
        '004_backup_engine',
        '005_packages_quotas',
        '006_hosting_controls',
        '007_whm_cpanel_parity',
    }.issubset(versions)


def test_merged_routers_end_to_end(environment):
    module, client, overview = environment
    admin_id = overview['user']['id']
    account_id = create_account(client, admin_id, 'merged.example.test')

    # 1. Put a real file via app.py, then create & verify a backup archive via backup_engine router.
    assert client.put(
        f'/api/accounts/{account_id}/files',
        json={'path': 'public_html/hello.txt', 'content': 'merged hello'},
    ).status_code == 200

    arch = client.post(f'/api/accounts/{account_id}/backup-archives', json={'note': 'merged-e2e'})
    assert arch.status_code == 200
    backup_id = arch.json()['id']
    assert arch.json()['file_count'] == 1

    # 2. Enqueue async backup.create job via jobs_queue router and execute with module.job_worker.
    job_res = client.post('/api/jobs', json={
        'job_type': 'backup.create',
        'resource_key': f'account:{account_id}',
        'account_id': account_id,
        'payload': {'scope': 'files', 'note': 'worker-job'},
        'idempotency_key': 'merged-job-1',
    })
    assert job_res.status_code == 200
    done = module.job_worker.run_one()
    assert done is not None and done['state'] == 'succeeded' and 'backup_id' in done['result']

    # 3. Overwrite file, then restore the first backup archive safely via merged router.
    current = client.get(f'/api/accounts/{account_id}/files', params={'path': 'public_html/hello.txt'}).json()
    assert client.put(
        f'/api/accounts/{account_id}/files',
        json={'path': 'public_html/hello.txt', 'content': 'changed', 'expected_revision': current['revision']},
    ).status_code == 200

    restored = client.post(
        f'/api/accounts/{account_id}/backup-archives/{backup_id}/restore',
        json={'confirm_domain': 'merged.example.test', 'mode': 'replace'},
    )
    assert restored.status_code == 200 and restored.json()['status'] == 'succeeded'
    assert client.get(
        f'/api/accounts/{account_id}/files', params={'path': 'public_html/hello.txt'}
    ).json()['content'] == 'merged hello'

    # 4. Packages, reseller allocation, account quota refresh, and scoped token via packages_quotas router.
    reseller = client.post('/api/users', json={
        'email': 'reseller-merged@example.test',
        'password': 'very-long-reseller-password',
        'role': 'reseller',
    })
    assert reseller.status_code == 200
    reseller_id = reseller.json()['id']

    assert client.put(f'/api/resellers/{reseller_id}/allocation', json={
        'max_accounts': 5, 'max_disk_mb': 2000, 'max_bandwidth_mb': 20000, 'status': 'active',
    }).status_code == 200

    pkg = client.post('/api/packages', json={
        'name': 'Merged Plan', 'slug': 'merged-plan', 'disk_mb': 500, 'bandwidth_mb': 5000,
        'max_domains': 3, 'max_databases': 3, 'max_emails': 10, 'max_backups': 5,
    })
    assert pkg.status_code == 200
    assert client.put(f'/api/accounts/{account_id}/package', json={
        'package_id': pkg.json()['id'], 'reseller_id': reseller_id,
    }).status_code == 200

    quota = client.post(f'/api/accounts/{account_id}/quota/refresh')
    assert quota.status_code == 200 and quota.json()['disk_bytes_used'] == len(b'merged hello')

    tok = client.post('/api/scoped-tokens', json={
        'name': 'CI Reader', 'account_id': account_id, 'scopes': ['backups:read'],
    })
    assert tok.status_code == 200 and tok.json()['token'].startswith('mdr_')
