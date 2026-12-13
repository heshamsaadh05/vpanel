"""Isolated tests for P0-B Linux adapters, validation, rollback, and WorkerRunner integration."""
import sqlite3
import sys
import time
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from linux_adapters import (
    AdapterError,
    BindDnsAdapter,
    DryRunRunner,
    MariaDbAdapter,
    NginxPhpFpmAdapter,
    UnixAccountAdapter,
    register_linux_handlers,
)
from panel import jobs_queue


@pytest.fixture
def linux_env(tmp_path):
    runner = DryRunRunner()
    nginx_dir = tmp_path / 'etc' / 'nginx' / 'conf.d'
    fpm_dir = tmp_path / 'etc' / 'php-fpm.d'
    zone_dir = tmp_path / 'var' / 'named'
    home_base = tmp_path / 'home'
    accounts = UnixAccountAdapter(runner, home_base=home_base)
    web = NginxPhpFpmAdapter(runner, nginx_dir=nginx_dir, fpm_pool_dir=fpm_dir, home_base=home_base)
    dns = BindDnsAdapter(runner, zone_dir=zone_dir, ns1='ns1.example.test')
    dbs = MariaDbAdapter(runner)
    return runner, accounts, web, dns, dbs, nginx_dir, fpm_dir, zone_dir


def test_input_validation_blocks_injection_and_reserved_names(linux_env):
    _, accounts, web, dns, dbs, *_ = linux_env

    for bad_user in ('root', 'www-data', 'alice;rm -rf /', 'AB', '../etc'):
        with pytest.raises(AdapterError):
            accounts.provision(bad_user, 100)

    for bad_domain in ('example.test;id', 'bad..domain.com', 'localhost', 'http://evil.test'):
        with pytest.raises(AdapterError):
            web.apply_vhost(bad_domain, 'alice1', '8.2')

    with pytest.raises(AdapterError):
        web.apply_vhost('alice.test', 'alice1', '5.6')

    with pytest.raises(AdapterError):
        dns.apply_zone('alice.test', 1, [{'type': 'A', 'name': '@', 'value': '999.1.1.1'}])

    with pytest.raises(AdapterError):
        dbs.create_database_and_user('db;drop', 'user_1', 'Str0ngPass!123')
    with pytest.raises(AdapterError):
        dbs.create_database_and_user('app_db', 'app_user', "bad'quote12345")


def test_nginx_and_bind_rollback_on_validation_failure(linux_env):
    runner, _, web, dns, _, nginx_dir, fpm_dir, zone_dir = linux_env

    # First apply valid vhost and zone.
    web.apply_vhost('alice.test', 'alice1', '8.2')
    vhost_file = nginx_dir / 'alice.test.conf'
    pool_file = fpm_dir / 'alice1.conf'
    v1_vhost = vhost_file.read_text(encoding='utf-8')
    v1_pool = pool_file.read_text(encoding='utf-8')
    assert 'fastcgi_pass unix:/run/php-fpm/alice1-8.2.sock;' in v1_vhost
    assert 'open_basedir' in v1_pool

    dns.apply_zone('alice.test', 2026112101, [{'type': 'TXT', 'name': '@', 'value': 'v=spf1 ~all'}], default_ip='203.0.113.10')
    zone_file = zone_dir / 'alice.test.db'
    v1_zone = zone_file.read_text(encoding='utf-8')
    assert '2026112101 ; serial' in v1_zone

    # Fail nginx -t on PHP 8.3 update -> both vhost and pool files must roll back to 8.2!
    runner.fail_on['nginx -t'] = (1, 'emerg: invalid directive')
    with pytest.raises(AdapterError):
        web.apply_vhost('alice.test', 'alice1', '8.3')
    assert vhost_file.read_text(encoding='utf-8') == v1_vhost
    assert pool_file.read_text(encoding='utf-8') == v1_pool

    # Fail named-checkzone on serial 2 -> zone file must roll back to serial 1!
    runner.fail_on['named-checkzone'] = (1, 'syntax error')
    with pytest.raises(AdapterError):
        dns.apply_zone('alice.test', 2026112102, [], default_ip='203.0.113.20')
    assert zone_file.read_text(encoding='utf-8') == v1_zone


def test_unix_account_and_mariadb_commands(linux_env):
    runner, accounts, _, _, dbs, *_ = linux_env
    accounts.provision('alice1', 500)
    accounts.suspend('alice1')
    accounts.unsuspend('alice1')
    dbs.create_database_and_user('alice_wp', 'alice_db', 'VeryStr0ng!Pass99')
    dbs.dump_database('alice_wp', '/var/backups/alice_wp.sql')

    cmds = [c.argv for c in runner.history]
    assert any(c[:2] == ['useradd', '--create-home'] and c[-1] == 'alice1' for c in cmds)
    assert any(c[:2] == ['setquota', '-u'] for c in cmds)
    assert any(c[:2] == ['usermod', '--lock'] for c in cmds)
    assert any(c[:2] == ['usermod', '--unlock'] for c in cmds)
    assert any(c[0] == 'mariadb' for c in cmds)
    assert any(c[0] == 'mariadb-dump' for c in cmds)


def test_linux_reconcile_with_jobs_queue(tmp_path, linux_env):
    runner, accounts, web, dns, dbs, nginx_dir, *_ = linux_env
    db_path = tmp_path / 'reconcile.sqlite'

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
        CREATE TABLE accounts(id TEXT PRIMARY KEY,name TEXT NOT NULL,domain TEXT UNIQUE NOT NULL,owner TEXT NOT NULL REFERENCES users(id),status TEXT NOT NULL,created INTEGER NOT NULL);
        CREATE TABLE audit(id INTEGER PRIMARY KEY,actor TEXT,action TEXT,target TEXT,created INTEGER);
        ''')
        now = int(time.time())
        connection.execute("INSERT INTO users VALUES('u_admin','admin@test.local','x','admin')")
        connection.execute("INSERT INTO accounts VALUES('acc_1','Alice','alice.test','u_admin','active',?)", (now,))

    jobs_queue.migrate(database)
    worker = jobs_queue.WorkerRunner(database, worker_id='linux-worker')
    register_linux_handlers(worker, accounts, web, dns, dbs)

    with database() as connection:
        jobs_queue.set_desired_state(
            connection,
            resource_type='vhost',
            resource_key='vhost:alice.test',
            desired={'domain': 'alice.test', 'username': 'alice1', 'php_version': '8.2'},
            actor='u_admin',
            account_id='acc_1',
            enqueue_reconcile=True,
        )

    done = worker.run_one()
    assert done is not None and done['state'] == 'succeeded'
    assert (nginx_dir / 'alice.test.conf').exists()
    with database() as connection:
        assert jobs_queue.detect_drift(connection, account_id='acc_1') == []


def test_real_core_stack_ssl_mariadb_vhost_and_telemetry(tmp_path):
    from linux_adapters import CertbotSslAdapter, ExecutionRuntime, derive_unix_username

    runner = DryRunRunner()
    ssl = CertbotSslAdapter(runner, cert_root=tmp_path / 'ssl', letsencrypt_live=tmp_path / 'le')
    le_res = ssl.issue_letsencrypt('shop.example.com', webroot=tmp_path / 'public_html', email='admin@example.com')
    assert le_res['status'] == 'active' and 'fullchain.pem' in le_res['cert_path']

    pem_res = ssl.install_pem(
        'shop.example.com',
        '-----BEGIN CERTIFICATE-----\nFAKE\n-----END CERTIFICATE-----',
        '-----BEGIN PRIVATE KEY-----\nFAKE\n-----END PRIVATE KEY-----',
    )
    assert (tmp_path / 'ssl' / 'shop.example.com' / 'fullchain.pem').is_file()
    assert (tmp_path / 'ssl' / 'shop.example.com' / 'privkey.pem').is_file()
    assert pem_res['status'] == 'active'

    dbs = MariaDbAdapter(runner)
    assert dbs.create_database('shop_app')['status'] == 'active'
    assert dbs.create_user('shop_usr', 'StrongPass99!')['status'] == 'active'
    assert dbs.grant_privileges('shop_app', 'shop_usr', ['SELECT', 'INSERT', 'UPDATE'])['status'] == 'granted'
    assert dbs.check_or_repair_database('shop_app', repair=False)['action'] == 'check'
    assert dbs.check_or_repair_database('shop_app', repair=True)['action'] == 'repair'
    assert dbs.revoke_privileges('shop_app', 'shop_usr')['status'] == 'revoked'
    assert dbs.drop_database('shop_app')['status'] == 'deleted'

    web = NginxPhpFpmAdapter(runner, nginx_dir=tmp_path / 'nginx', fpm_pool_dir=tmp_path / 'fpm', home_base=tmp_path / 'home')
    res = web.apply_vhost(
        'shop.example.com', 'shopusr', php_version='8.2',
        docroot='public_html/shop',
        redirects=[{'source_path': '/old', 'target_url': 'https://shop.example.com/new', 'status_code': 301}],
        gzip_enabled=True,
    )
    vhost_txt = (tmp_path / 'nginx' / 'shop.example.com.conf').read_text(encoding='utf-8')
    assert 'public_html/shop' in vhost_txt and 'return 301 https://shop.example.com/new;' in vhost_txt and 'acme-challenge' in vhost_txt
    assert web.remove_vhost('shop.example.com')['status'] == 'deleted'
    assert not (tmp_path / 'nginx' / 'shop.example.com.conf').exists()

    rt = ExecutionRuntime(mode='local', runner=runner)
    tel = rt.collect_live_telemetry()
    assert tel['disk_total_gb'] > 0 and tel['cpu_count'] >= 1
    assert derive_unix_username('shop.example.com', 'acc12345') == 'shop'
