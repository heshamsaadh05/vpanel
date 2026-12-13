"""End-to-end tests for hosting_controls (006) across domains, DBs, mail, SSL/SSH/IP, PHP/Cron/FTP, metrics, and UI assets."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from test_workflow import create_account, environment


def test_domains_dns_redirects_and_quota(environment):
    module, client, overview = environment
    acc = create_account(client, overview['user']['id'], 'ctrl-dom.example.test')

    # Assign a package with max_domains=2 (primary + 1 addon).
    pkg = client.post('/api/packages', json={
        'name': 'Dom Cap 2', 'slug': 'dom-cap-2', 'disk_mb': 500, 'bandwidth_mb': 2000,
        'max_domains': 2, 'max_databases': 1, 'max_emails': 1, 'max_backups': 2,
    }).json()
    assert client.put(f'/api/accounts/{acc}/package', json={'package_id': pkg['id']}).status_code == 200

    # Add addon domain -> succeeds; second addon exceeds max_domains=2 -> 409.
    d1 = client.post(f'/api/accounts/{acc}/domains', json={'domain': 'shop.ctrl-dom.example.test', 'kind': 'addon', 'docroot': 'public_html/shop'})
    assert d1.status_code == 200
    assert client.post(f'/api/accounts/{acc}/domains', json={'domain': 'blog.ctrl-dom.example.test', 'kind': 'subdomain', 'docroot': 'public_html/blog'}).status_code == 409

    # Add DNS records and verify BIND zone preview + desired state synced.
    assert client.post(f'/api/accounts/{acc}/dns', json={'domain': 'ctrl-dom.example.test', 'record_type': 'A', 'name': '@', 'value': '203.0.113.10', 'ttl': 3600}).status_code == 200
    assert client.post(f'/api/accounts/{acc}/dns', json={'domain': 'ctrl-dom.example.test', 'record_type': 'A', 'name': '@', 'value': 'not-an-ip', 'ttl': 3600}).status_code == 422
    assert client.post(f'/api/accounts/{acc}/redirects', json={'source_domain': 'ctrl-dom.example.test', 'source_path': '/old', 'target_url': 'https://ctrl-dom.example.test/new', 'status_code': 301}).status_code == 200

    dom_list = client.get(f'/api/accounts/{acc}/domains').json()
    assert len(dom_list['domains']) == 1
    assert len(dom_list['dns_records']) == 1
    assert len(dom_list['redirects']) == 1
    assert '203.0.113.10' in dom_list['zone_preview']


def test_databases_and_mail_deliverability(environment):
    module, client, overview = environment
    acc = create_account(client, overview['user']['id'], 'ctrl-dbmail.example.test')

    pkg = client.post('/api/packages', json={
        'name': 'DB Mail Cap 1', 'slug': 'db-mail-cap-1', 'disk_mb': 500, 'bandwidth_mb': 2000,
        'max_domains': 2, 'max_databases': 1, 'max_emails': 1, 'max_backups': 2,
    }).json()
    assert client.put(f'/api/accounts/{acc}/package', json={'package_id': pkg['id']}).status_code == 200

    # Database + user + grant; second DB blocked by quota (409).
    db = client.post(f'/api/accounts/{acc}/databases', json={'db_name': 'app_prod_db'})
    assert db.status_code == 200
    assert client.post(f'/api/accounts/{acc}/databases', json={'db_name': 'app_second_db'}).status_code == 409
    dbu = client.post(f'/api/accounts/{acc}/db-users', json={'db_user': 'app_db_user', 'password': 'VeryStrongPassword123', 'host': 'localhost'})
    assert dbu.status_code == 200 and 'password_hash' not in dbu.json()
    assert client.post(f'/api/accounts/{acc}/db-grants', json={'db_id': db.json()['id'], 'user_id': dbu.json()['id'], 'privileges': 'ALL PRIVILEGES'}).status_code == 200
    assert len(client.get(f'/api/accounts/{acc}/databases').json()['grants']) == 1

    # Mail account + forwarder + autoresponder + SPF/MX/DMARC deliverability check.
    mail = client.post(f'/api/accounts/{acc}/mail/accounts', json={'local_part': 'info', 'domain': 'ctrl-dbmail.example.test', 'password': 'MailPassword123', 'quota_mb': 500})
    assert mail.status_code == 200 and 'password_hash' not in mail.json()
    assert client.post(f'/api/accounts/{acc}/mail/accounts', json={'local_part': 'sales', 'domain': 'ctrl-dbmail.example.test', 'password': 'MailPassword123', 'quota_mb': 500}).status_code == 409
    assert client.post(f'/api/accounts/{acc}/mail/forwarders', json={'source_email': 'support@ctrl-dbmail.example.test', 'destination_email': 'ops@example.org'}).status_code == 200
    assert client.put(f'/api/accounts/{acc}/mail/autoresponders', json={'email': 'info@ctrl-dbmail.example.test', 'subject': 'Out of office', 'body': 'Back soon', 'enabled': True}).status_code == 200
    assert client.put(f'/api/accounts/{acc}/mail/settings', json={'spam_filter': True, 'spam_threshold': 4, 'catch_all_mode': 'reject', 'catch_all_target': '', 'dkim_enabled': True, 'spf_policy': 'v=spf1 +mx ~all'}).status_code == 200

    # Add MX + SPF + DMARC DNS records and verify deliverability flips to True.
    assert client.post(f'/api/accounts/{acc}/dns', json={'domain': 'ctrl-dbmail.example.test', 'record_type': 'MX', 'name': '@', 'value': 'mail.ctrl-dbmail.example.test.', 'priority': 10}).status_code == 200
    assert client.post(f'/api/accounts/{acc}/dns', json={'domain': 'ctrl-dbmail.example.test', 'record_type': 'TXT', 'name': '@', 'value': 'v=spf1 +mx ~all'}).status_code == 200
    assert client.post(f'/api/accounts/{acc}/dns', json={'domain': 'ctrl-dbmail.example.test', 'record_type': 'TXT', 'name': '_dmarc', 'value': 'v=DMARC1; p=quarantine'}).status_code == 200

    mail_state = client.get(f'/api/accounts/{acc}/mail').json()
    assert mail_state['deliverability']['has_mx'] is True
    assert mail_state['deliverability']['has_spf'] is True
    assert mail_state['deliverability']['has_dmarc'] is True


def test_security_software_metrics_preferences_and_ui_assets(environment):
    module, client, overview = environment
    acc = create_account(client, overview['user']['id'], 'ctrl-sec.example.test')

    # Self-signed X.509 SSL + invalid PEM rejected.
    ssl_res = client.post(f'/api/accounts/{acc}/ssl', json={'domain': 'ctrl-sec.example.test', 'mode': 'self-signed'})
    assert ssl_res.status_code == 200 and ssl_res.json()['status'] == 'active'
    assert client.post(f'/api/accounts/{acc}/ssl', json={'domain': 'ctrl-sec.example.test', 'mode': 'custom', 'cert_pem': 'bad-pem'}).status_code == 422

    # SSH key + IP block + Directory privacy.
    pub = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl user@host'
    ssh_res = client.post(f'/api/accounts/{acc}/ssh-keys', json={'label': 'laptop', 'public_key': pub})
    assert ssh_res.status_code == 200 and ssh_res.json()['fingerprint'].startswith('SHA256:')
    ip_res = client.post(f'/api/accounts/{acc}/ip-blocks', json={'cidr_or_ip': '198.51.100.0/24', 'reason': 'scanner'})
    assert ip_res.status_code == 200
    assert client.post(f'/api/accounts/{acc}/ip-blocks', json={'cidr_or_ip': '198.51.100.0/24'}).status_code == 409
    assert client.put(f'/api/accounts/{acc}/directory-privacy', json={'rel_path': 'public_html/admin', 'realm': 'Admin', 'username': 'adm', 'password': 'StrongDirPass99', 'enabled': True}).status_code == 200
    assert client.put(f'/api/accounts/{acc}/directory-privacy', json={'rel_path': '../escape', 'realm': 'Bad', 'username': 'adm', 'password': 'StrongDirPass99'}).status_code == 400

    # PHP config, Cron, FTP, Error page.
    assert client.put(f'/api/accounts/{acc}/php', json={'php_version': '8.3', 'memory_limit': '512M', 'upload_max_filesize': '128M', 'max_execution_time': 90, 'display_errors': False, 'compression_gzip': True}).status_code == 200
    assert client.post(f'/api/accounts/{acc}/cron-jobs', json={'schedule': '*/15 * * * *', 'command': 'php public_html/cron.php', 'enabled': True}).status_code == 200
    assert client.post(f'/api/accounts/{acc}/cron-jobs', json={'schedule': 'bad cron', 'command': 'id'}).status_code == 422
    assert client.post(f'/api/accounts/{acc}/ftp-accounts', json={'username': 'ftp_sec', 'rel_path': 'public_html', 'password': 'FtpPassword123', 'quota_mb': 1024}).status_code == 200
    assert client.put(f'/api/accounts/{acc}/error-pages', json={'status_code': 404, 'rel_path': 'public_html/404.html'}).status_code == 200
    sw = client.get(f'/api/accounts/{acc}/software').json()
    assert sw['php']['php_version'] == '8.3' and '8.3.sock' in sw['vhost_preview']

    # Metrics + Preferences.
    assert client.put(f'/api/accounts/{acc}/files', json={'path': 'public_html/index.html', 'content': 'hello metrics'}).status_code == 200
    metrics = client.get(f'/api/accounts/{acc}/metrics').json()
    assert metrics['home_bytes'] == len(b'hello metrics')
    assert any(s['resource_key'] == f'vhost:{ "ctrl-sec.example.test" }' for s in metrics['resource_states'])

    pref = client.put(f'/api/accounts/{acc}/preferences', json={'contact_email': 'alerts@ctrl-sec.example.test', 'language': 'ar', 'notify_backup': True})
    assert pref.status_code == 200 and pref.json()['contact_email'] == 'alerts@ctrl-sec.example.test'

    # Cross-tenant isolation check.
    assert client.post('/api/users', json={'email': 'other-ctrl@example.test', 'password': 'isolated-other-password', 'role': 'customer'}).status_code == 200
    other = TestClient(module.app)
    assert other.post('/api/login', json={'email': 'other-ctrl@example.test', 'password': 'isolated-other-password'}).status_code == 200
    other.headers['X-CSRF-Token'] = other.get('/api/overview').json()['csrf']
    assert other.get(f'/api/accounts/{acc}/domains').status_code == 404
    assert other.get(f'/api/accounts/{acc}/databases').status_code == 404
    assert other.get(f'/api/accounts/{acc}/mail').status_code == 404
    assert other.get(f'/api/accounts/{acc}/metrics').status_code == 404

    # Verify UI index & hosting-controls.js asset are served.
    html = client.get('/')
    assert html.status_code == 200 and '/assets/hosting-controls.js' in html.text
    assert client.get('/assets/hosting-controls.js').status_code == 200


def test_manage_my_databases_jupiter_operations(environment):
    _, client, overview = environment
    acc = create_account(client, overview['user']['id'], 'mmdb-test.example.test')

    db = client.post(f'/api/accounts/{acc}/databases', json={'db_name': 'algadeer_panel'}).json()
    usr = client.post(f'/api/accounts/{acc}/db-users', json={'db_user': 'algadeer_user', 'password': 'StrongPass!99', 'host': 'localhost'}).json()

    # Check & repair database + rename database
    assert client.post(f'/api/accounts/{acc}/databases/{db["id"]}/check', json={}).json()['status'] == 'OK'
    assert client.post(f'/api/accounts/{acc}/databases/{db["id"]}/repair', json={}).json()['status'] == 'Repaired'
    renamed = client.post(f'/api/accounts/{acc}/databases/{db["id"]}/rename', json={'new_name': 'algadeer_core'})
    assert renamed.status_code == 200 and renamed.json()['db_name'] == 'algadeer_core'

    # Granular SQL privileges + revoke
    gr = client.post(f'/api/accounts/{acc}/db-grants', json={'db_id': db['id'], 'user_id': usr['id'], 'privileges': 'SELECT, INSERT, UPDATE'})
    assert gr.status_code == 200 and gr.json()['privileges'] == 'SELECT, INSERT, UPDATE'
    assert client.post(f'/api/accounts/{acc}/db-grants', json={'db_id': db['id'], 'user_id': usr['id'], 'privileges': 'DROP TABLE HACK'}).status_code == 422

    listing = client.get(f'/api/accounts/{acc}/databases').json()
    assert 'prefix' in listing
    assert listing['databases'][0]['size_label'].endswith(('KB', 'MB'))
    assert len(listing['grants']) == 1

    assert client.delete(f'/api/accounts/{acc}/db-grants/{db["id"]}/{usr["id"]}').status_code == 200
    assert client.get(f'/api/accounts/{acc}/databases').json()['grants'] == []

    # User password change, rename, and delete
    assert client.post(f'/api/accounts/{acc}/db-users/{usr["id"]}/password', json={'password': 'NewStrongPass!88'}).status_code == 200
    u_ren = client.post(f'/api/accounts/{acc}/db-users/{usr["id"]}/rename', json={'new_user': 'algadeer_admin'})
    assert u_ren.status_code == 200 and u_ren.json()['db_user'] == 'algadeer_admin'
    assert client.delete(f'/api/accounts/{acc}/db-users/{usr["id"]}').status_code == 200
    assert client.get(f'/api/accounts/{acc}/databases').json()['users'] == []

