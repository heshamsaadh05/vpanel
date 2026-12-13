"""End-to-end tests for WHM & cPanel Pro parity controls (007_whm_cpanel_parity)."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from test_workflow import create_account, environment


def test_files_domains_wordpress_sitebuilder_and_ddns(environment):
    module, client, overview = environment
    acc = create_account(client, overview['user']['id'], 'pro-site.example.test')

    # Git repo + Images + WebDisk.
    assert client.post(f'/api/accounts/{acc}/git-repos', json={
        'name': 'frontend', 'repo_url': 'https://github.com/example/site.git', 'branch': 'main', 'deploy_path': 'public_html',
    }).status_code == 200
    (module.STATE / 'homes' / acc / 'public_html' / 'logo.png').write_bytes(b'\x89PNG\r\n\x1a\n')
    fpro = client.get(f'/api/accounts/{acc}/files-pro').json()
    assert len(fpro['git_repos']) == 1 and fpro['images'][0]['path'] == 'public_html/logo.png'

    # DDNS token + live public update endpoint.
    ddns = client.post(f'/api/accounts/{acc}/ddns', json={'hostname': 'home.pro-site.example.test'})
    assert ddns.status_code == 200
    tok = ddns.json()['update_token']
    assert client.post('/api/ddns/update', params={'token': tok, 'ip': '203.0.113.44'}).status_code == 200
    assert client.post('/api/ddns/update', params={'token': 'bad-token', 'ip': '203.0.113.44'}).status_code == 401

    # WordPress scaffold + toggle maintenance mode.
    wp = client.post(f'/api/accounts/{acc}/wordpress', json={
        'domain': 'pro-site.example.test', 'rel_path': 'public_html', 'site_title': 'Pro Blog', 'admin_email': 'wp@pro-site.example.test',
    })
    assert wp.status_code == 200
    assert client.put(f"/api/accounts/{acc}/wordpress/{wp.json()['id']}", json={'wp_debug': True, 'maintenance_mode': True}).json()['maintenance_mode'] == 1

    # Site builder creates real public_html/index.html via file_history.
    sb = client.post(f'/api/accounts/{acc}/site-builder', json={
        'site_title': 'شركة مدار', 'tagline': 'استضافة موثوقة', 'cta_label': 'اطلب الآن', 'accent_color': '#256b79',
    })
    assert sb.status_code == 200
    assert 'شركة مدار' in client.get(f'/api/accounts/{acc}/files', params={'path': 'public_html/index.html'}).json()['content']


def test_mail_pro_security_pro_software_pro_and_subusers(environment):
    module, client, overview = environment
    acc = create_account(client, overview['user']['id'], 'pro-ops.example.test')

    # DB Studio.
    assert client.get(f'/api/accounts/{acc}/db-studio').status_code == 200

    # Mail Pro: lists, filters, CSV import, PGP, BoxTrapper, delivery test.
    assert client.post(f'/api/accounts/{acc}/mail/lists', json={'list_name': 'news', 'domain': 'pro-ops.example.test', 'members': ['a@example.org']}).status_code == 200
    assert client.post(f'/api/accounts/{acc}/mail/filters', json={
        'scope': 'account', 'rule_name': 'Block spam', 'match_field': 'subject', 'match_op': 'contains', 'match_value': 'lottery', 'action': 'discard',
    }).status_code == 200
    imp = client.post(f'/api/accounts/{acc}/mail/import', json={
        'kind': 'accounts', 'csv_text': 'hi@pro-ops.example.test,PassWord1234,250\nsales@pro-ops.example.test,PassWord1234,500',
    })
    assert imp.status_code == 200 and imp.json()['imported'] == 2
    assert client.post(f'/api/accounts/{acc}/mail/pgp', json={'email': 'hi@pro-ops.example.test', 'public_key_armored': '-----BEGIN PGP PUBLIC KEY BLOCK-----\nTEST\n-----END PGP PUBLIC KEY BLOCK-----'}).status_code == 200
    assert client.put(f'/api/accounts/{acc}/mail/boxtrapper', json={'enabled': True, 'whitelist': ['vip@example.org']}).json()['enabled'] is True
    assert client.post(f'/api/accounts/{acc}/mail/delivery-test').status_code == 200
    mpro = client.get(f'/api/accounts/{acc}/mail-pro').json()
    assert len(mpro['lists']) == 1 and len(mpro['filters']) == 1 and len(mpro['delivery_logs']) == 1 and len(mpro['disk_usage']) == 2

    # Security Pro: WAF + Hotlink.
    assert client.put(f'/api/accounts/{acc}/waf', json={'mode': 'detection', 'paranoia_level': 2, 'disabled_rules': ['942100']}).status_code == 200
    assert client.put(f'/api/accounts/{acc}/hotlink', json={'enabled': True, 'allowed_domains': ['pro-ops.example.test'], 'extensions': 'png,jpg', 'allow_direct': True}).status_code == 200
    spro = client.get(f'/api/accounts/{acc}/security-pro').json()
    assert spro['waf']['mode'] == 'detection' and spro['hotlink']['enabled'] is True

    # Software Pro: Apps, Packages, Indexes, Handlers, MIME.
    assert client.post(f'/api/accounts/{acc}/apps', json={'name': 'api', 'runtime': 'nodejs', 'app_root': 'nodeapp', 'startup_file': 'index.js', 'domain': 'pro-ops.example.test'}).status_code == 200
    assert client.post(f'/api/accounts/{acc}/runtime-packages', json={'ecosystem': 'php_pear', 'package_name': 'Mail_Mime', 'version': '1.10'}).status_code == 200
    assert client.put(f'/api/accounts/{acc}/indexes', json={'rel_path': 'public_html', 'index_type': 'none'}).status_code == 200
    assert client.post(f'/api/accounts/{acc}/handlers', json={'extension': '.cgi', 'handler': 'cgi-script'}).status_code == 200
    assert client.post(f'/api/accounts/{acc}/mime-types', json={'extension': '.webp', 'mime_type': 'image/webp'}).status_code == 200
    sw = client.get(f'/api/accounts/{acc}/software-pro').json()
    assert len(sw['apps']) == 1 and len(sw['packages']) == 1 and len(sw['indexes']) == 1 and len(sw['handlers']) == 1 and len(sw['mime_types']) == 1

    # Sub-users & Metrics config.
    assert client.post(f'/api/accounts/{acc}/subusers', json={'username': 'dev1', 'email': 'dev1@example.org', 'role_label': 'developer', 'services': ['files', 'ftp'], 'password': 'SubUserPass123'}).status_code == 200
    assert len(client.get(f'/api/accounts/{acc}/subusers').json()['items']) == 1
    assert client.put(f'/api/accounts/{acc}/metrics-config', json={'awstats_enabled': True, 'webalizer_enabled': False, 'analog_enabled': True, 'retention_days': 60}).json()['analog_enabled'] == 1


def test_whm_server_controls_rbac_and_assets(environment):
    module, client, overview = environment

    srv = client.get('/api/whm/server')
    assert srv.status_code == 200 and len(srv.json()['services']) >= 4
    assert client.put('/api/whm/settings', json={
        'contact_email': 'ops@madar.local', 'hostname': 's1.madar.local', 'ns1': 'ns1.madar.local', 'ns2': 'ns2.madar.local',
        'default_php': '8.3', 'max_upload_mb': 128, 'session_ttl_hours': 12, 'backup_retention_days': 14,
    }).status_code == 200
    assert client.post('/api/whm/ips', json={'ip_address': '192.0.2.10', 'netmask': '255.255.255.0', 'interface_name': 'eth0', 'kind': 'shared', 'notes': 'primary'}).status_code == 200
    assert client.post('/api/whm/dns-cluster', json={'hostname': 'ns2.madar.local', 'ip_address': '192.0.2.11', 'role': 'synchronize'}).status_code == 200
    assert client.post('/api/whm/run-worker', json={}).status_code == 200

    # Non-admin customer blocked from WHM endpoints (403).
    assert client.post('/api/users', json={'email': 'cust-whm@example.test', 'password': 'customer-whm-password', 'role': 'customer'}).status_code == 200
    cust = TestClient(module.app)
    assert cust.post('/api/login', json={'email': 'cust-whm@example.test', 'password': 'customer-whm-password'}).status_code == 200
    cust.headers['X-CSRF-Token'] = cust.get('/api/overview').json()['csrf']
    assert cust.get('/api/whm/server').status_code == 403
    assert cust.post('/api/whm/run-worker', json={}).status_code == 403

    # UI serves whm-cpanel-pro.js.
    assert '/assets/whm-cpanel-pro.js' in client.get('/').text
    assert client.get('/assets/whm-cpanel-pro.js').status_code == 200


def test_cpanel_jupiter_depth_fileops_sqlstudio_summary_and_presets(environment):
    module, client, overview = environment
    acc = create_account(client, overview['user']['id'], 'jupiter.example.test')

    # 1. File Manager mkdir, rename, delete.
    assert client.post(f'/api/accounts/{acc}/files/mkdir', json={'path': 'public_html/assets'}).status_code == 200
    assert client.put(f'/api/accounts/{acc}/files', json={'path': 'public_html/assets/a.txt', 'content': 'ok'}).status_code == 200
    assert client.post(f'/api/accounts/{acc}/files/rename', json={'old_path': 'public_html/assets/a.txt', 'new_path': 'public_html/assets/b.txt'}).status_code == 200
    assert client.delete(f'/api/accounts/{acc}/files', params={'path': 'public_html/assets/b.txt'}).status_code == 200
    assert client.delete(f'/api/accounts/{acc}/files', params={'path': 'public_html/assets'}).status_code == 200
    assert client.delete(f'/api/accounts/{acc}/files', params={'path': 'public_html'}).status_code == 422

    # 2. Isolated SQL Studio / phpMyAdmin per-account database sandbox.
    db = client.post(f'/api/accounts/{acc}/databases', json={'db_name': 'jupiter_app'}).json()
    assert client.post(f"/api/accounts/{acc}/db-studio/{db['id']}/query", json={'sql': 'CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)'}).status_code == 200
    assert client.post(f"/api/accounts/{acc}/db-studio/{db['id']}/query", json={'sql': "INSERT INTO notes(body) VALUES ('hello')"}).status_code == 200
    qres = client.post(f"/api/accounts/{acc}/db-studio/{db['id']}/query", json={'sql': 'SELECT id, body FROM notes'}).json()
    assert qres['columns'] == ['id', 'body'] and qres['rows'] == [[1, 'hello']]
    tinfo = client.get(f"/api/accounts/{acc}/db-studio/{db['id']}/tables").json()
    assert len(tinfo['tables']) == 1 and len(tinfo['tables'][0]['column_details']) == 2
    assert client.post(f"/api/accounts/{acc}/db-studio/{db['id']}/query", json={'sql': "ATTACH DATABASE 'x.db' AS x"}).status_code == 422

    # 2b. phpMyAdmin parity: server_info, create table, insert row, export (sql/json/csv), import, truncate & drop.
    studio = client.get(f'/api/accounts/{acc}/db-studio').json()
    assert studio['server_info']['pma_version'] == '5.2.3'
    assert studio['server_info']['server_type'] == 'MariaDB'
    assert studio['databases'][0]['table_count'] == 1

    ct_res = client.post(f"/api/accounts/{acc}/db-studio/{db['id']}/tables/create", json={
        'table_name': 'articles',
        'columns': [
            {'name': 'id', 'col_type': 'INTEGER', 'primary_key': True, 'auto_increment': True, 'nullable': False},
            {'name': 'title', 'col_type': 'TEXT', 'nullable': False},
        ],
    })
    assert ct_res.status_code == 200 and ct_res.json()['table_name'] == 'articles'
    ins_res = client.post(f"/api/accounts/{acc}/db-studio/{db['id']}/tables/articles/insert", json={'values': {'title': 'First Article'}})
    assert ins_res.status_code == 200 and ins_res.json()['lastrowid'] == 1

    exp_sql = client.get(f"/api/accounts/{acc}/db-studio/{db['id']}/export", params={'fmt': 'sql'}).json()
    assert 'CREATE TABLE' in exp_sql['content'] and 'First Article' in exp_sql['content']
    exp_json = client.get(f"/api/accounts/{acc}/db-studio/{db['id']}/export", params={'fmt': 'json', 'table': 'articles'}).json()
    assert '"First Article"' in exp_json['content']
    exp_csv = client.get(f"/api/accounts/{acc}/db-studio/{db['id']}/export", params={'fmt': 'csv', 'table': 'articles'}).json()
    assert 'id,title' in exp_csv['content']

    imp_res = client.post(f"/api/accounts/{acc}/db-studio/{db['id']}/import", json={
        'sql': "CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT);\nINSERT INTO tags(name) VALUES ('pma');\nINSERT INTO tags(name) VALUES ('sql');"
    })
    assert imp_res.status_code == 200 and imp_res.json()['executed'] == 3
    assert client.post(f"/api/accounts/{acc}/db-studio/{db['id']}/import", json={'sql': 'PRAGMA user_version=1;'}).status_code == 422

    assert client.post(f"/api/accounts/{acc}/db-studio/{db['id']}/tables/tags/action", json={'action': 'truncate'}).status_code == 200
    assert client.post(f"/api/accounts/{acc}/db-studio/{db['id']}/query", json={'sql': 'SELECT COUNT(*) FROM tags'}).json()['rows'] == [[0]]
    assert client.post(f"/api/accounts/{acc}/db-studio/{db['id']}/tables/tags/action", json={'action': 'drop'}).status_code == 200

    # 3. DNS Mail preset, SSL PEM retrieval, Mailbox PATCH, Cron toggle, and Account Summary.
    assert client.post(f'/api/accounts/{acc}/dns/mail-preset', json={}).json()['added'] == 3
    cert = client.post(f'/api/accounts/{acc}/ssl', json={'domain': 'jupiter.example.test', 'mode': 'self-signed'}).json()
    assert 'BEGIN CERTIFICATE' in client.get(f"/api/accounts/{acc}/ssl/{cert['id']}/pem").json()['cert_pem']

    mb = client.post(f'/api/accounts/{acc}/mail/accounts', json={'local_part': 'admin', 'domain': 'jupiter.example.test', 'password': 'MailPassword123', 'quota_mb': 200}).json()
    assert client.patch(f"/api/accounts/{acc}/mail/accounts/{mb['id']}", json={'quota_mb': 1024}).json()['quota_mb'] == 1024

    cron = client.post(f'/api/accounts/{acc}/cron-jobs', json={'schedule': '*/5 * * * *', 'command': 'php cron.php', 'enabled': True}).json()
    assert client.patch(f"/api/accounts/{acc}/cron-jobs/{cron['id']}", json={}).json()['enabled'] == 0

    summary = client.get(f'/api/accounts/{acc}/summary').json()
    assert summary['domain'] == 'jupiter.example.test' and summary['mail_count'] == 1 and summary['ssl_count'] == 1 and summary['databases_count'] == 1
