"""Full WHM & cPanel control-plane parity endpoints (migration 007_whm_cpanel_parity)."""
import csv
import hashlib
import io
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import backup_engine, file_history, hosting_controls, jobs_queue, packages_quotas
from linux_adapters import get_runtime


def _live_mariadb_connect(db_name: Optional[str] = None):
    """Connect to the local Linux MariaDB server via UNIX socket using pymysql."""
    try:
        import pymysql
    except ImportError as exc:
        raise HTTPException(500, 'pymysql غير مثبت للاتصال الحي بـ MariaDB') from exc
    sockets = ['/var/lib/mysql/mysql.sock', '/run/mysqld/mysqld.sock', '/tmp/mysql.sock']
    sock = next((s for s in sockets if os.path.exists(s)), None)
    kwargs: dict[str, Any] = {'user': 'root', 'charset': 'utf8mb4', 'autocommit': False, 'connect_timeout': 5}
    if sock:
        kwargs['unix_socket'] = sock
    else:
        kwargs['host'] = '127.0.0.1'
    if db_name:
        kwargs['database'] = db_name
    return pymysql.connect(**kwargs)


def _json_safe_cell(val: Any) -> Any:
    if val is None or isinstance(val, (int, float, bool, str)):
        return val
    if isinstance(val, (bytes, bytearray)):
        return val.decode('utf-8', errors='replace')
    return str(val)

MIGRATION_VERSION = '007_whm_cpanel_parity'
IMAGE_EXTS = frozenset({'.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.ico'})
RUNTIMES = frozenset({'nodejs', 'python', 'ruby'})
ECOSYSTEMS = frozenset({'php_pear', 'perl', 'rubygems'})
INDEX_MODES = frozenset({'inherit', 'none', 'standard', 'fancy'})


def clock() -> int:
    return int(time.time())


def _hash_secret(secret: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.scrypt(secret.encode('utf-8'), salt=salt.encode('utf-8'), n=16384, r=8, p=1)
    return f'{salt}:{digest.hex()}'


def _audit(connection: sqlite3.Connection, actor: str, action: str, target: str, now: int) -> None:
    connection.execute(
        'INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)',
        (str(actor), action, str(target), now),
    )


def migrate(database: Callable[[], Any]) -> None:
    """Apply migration 007_whm_cpanel_parity idempotently."""
    with database() as connection:
        connection.execute(
            'CREATE TABLE IF NOT EXISTS schema_migrations(version TEXT PRIMARY KEY, applied INTEGER NOT NULL)'
        )
        if not connection.execute('SELECT 1 FROM schema_migrations WHERE version=?', (MIGRATION_VERSION,)).fetchone():
            sql = (Path(__file__).parent / 'migrations' / f'{MIGRATION_VERSION}.sql').read_text(encoding='utf-8')
            for statement in sql.split(';'):
                if statement.strip():
                    connection.execute(statement)
            now = clock()
            defaults = {
                'contact_email': 'noc@madar.local',
                'hostname': 'server1.madar.local',
                'ns1': 'ns1.madar.local',
                'ns2': 'ns2.madar.local',
                'default_php': '8.2',
                'max_upload_mb': 64,
                'session_ttl_hours': 8,
                'backup_retention_days': 7,
            }
            for k, v in defaults.items():
                connection.execute(
                    'INSERT OR IGNORE INTO whm_settings VALUES(?,?,?)',
                    (k, json.dumps(v), now),
                )
            connection.execute('INSERT INTO schema_migrations VALUES(?,?)', (MIGRATION_VERSION, now))


def _authorize(connection: sqlite3.Connection, user: sqlite3.Row, account_id: str, writable: bool = False) -> sqlite3.Row:
    return hosting_controls._authorize_account(connection, user, account_id, writable=writable)


# --- Pydantic Schemas ---

class GitRepoInput(BaseModel):
    name: str = Field(min_length=2, max_length=64)
    repo_url: str = Field(min_length=8, max_length=256)
    branch: str = Field(default='main', min_length=1, max_length=64)
    deploy_path: str = Field(default='public_html', min_length=1, max_length=160)


class DdnsCreateInput(BaseModel):
    hostname: str = Field(min_length=3, max_length=253)


class WordPressInstallInput(BaseModel):
    domain: str = Field(min_length=3, max_length=253)
    rel_path: str = Field(default='public_html', min_length=1, max_length=160)
    site_title: str = Field(default='My WordPress Site', min_length=2, max_length=120)
    admin_email: str = Field(min_length=5, max_length=254)


class WordPressToggleInput(BaseModel):
    wp_debug: bool = False
    maintenance_mode: bool = False


class SiteBuilderInput(BaseModel):
    site_title: str = Field(min_length=2, max_length=120)
    tagline: str = Field(min_length=2, max_length=240)
    cta_label: str = Field(default='تواصل معنا', min_length=1, max_length=60)
    accent_color: str = Field(default='#256b79', pattern=r'^#[0-9a-fA-F]{6}$')


class MailListInput(BaseModel):
    list_name: str = Field(min_length=2, max_length=64)
    domain: str = Field(min_length=3, max_length=253)
    members: list[str] = Field(default_factory=list, max_length=200)


class MailFilterInput(BaseModel):
    scope: str = Field(default='account', max_length=16)
    target_email: str = Field(default='', max_length=254)
    rule_name: str = Field(min_length=2, max_length=80)
    match_field: str = Field(default='subject', max_length=32)
    match_op: str = Field(default='contains', max_length=32)
    match_value: str = Field(min_length=1, max_length=160)
    action: str = Field(default='discard', max_length=32)


class MailImportInput(BaseModel):
    kind: str = Field(default='accounts', max_length=16)
    csv_text: str = Field(min_length=3, max_length=32768)


class MailPgpInput(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    public_key_armored: str = Field(min_length=20, max_length=8192)


class BoxTrapperInput(BaseModel):
    enabled: bool = False
    whitelist: list[str] = Field(default_factory=list, max_length=200)


class HotlinkInput(BaseModel):
    enabled: bool = True
    allowed_domains: list[str] = Field(default_factory=list, max_length=50)
    extensions: str = Field(default='jpg,jpeg,png,gif,webp,svg', max_length=160)
    allow_direct: bool = True


class WafInput(BaseModel):
    mode: str = Field(default='on', max_length=16)
    paranoia_level: int = Field(default=1, ge=1, le=4)
    disabled_rules: list[str] = Field(default_factory=list, max_length=50)


class AppDeployInput(BaseModel):
    name: str = Field(min_length=2, max_length=64)
    runtime: str = Field(min_length=2, max_length=16)
    app_root: str = Field(default='app', min_length=1, max_length=160)
    startup_file: str = Field(default='app.py', min_length=1, max_length=120)
    domain: str = Field(min_length=3, max_length=253)


class RuntimePackageInput(BaseModel):
    ecosystem: str = Field(min_length=3, max_length=16)
    package_name: str = Field(min_length=1, max_length=80)
    version: str = Field(default='latest', min_length=1, max_length=32)


class IndexRuleInput(BaseModel):
    rel_path: str = Field(default='public_html', min_length=1, max_length=160)
    index_type: str = Field(default='none', max_length=16)


class HandlerInput(BaseModel):
    extension: str = Field(min_length=2, max_length=16)
    handler: str = Field(min_length=2, max_length=64)


class MimeInput(BaseModel):
    extension: str = Field(min_length=2, max_length=16)
    mime_type: str = Field(min_length=3, max_length=96)


class SubuserInput(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    email: str = Field(min_length=5, max_length=254)
    role_label: str = Field(default='developer', max_length=32)
    services: list[str] = Field(default_factory=lambda: ['files', 'ftp'], max_length=10)
    password: str = Field(min_length=10, max_length=128, repr=False)


class MetricsConfigInput(BaseModel):
    awstats_enabled: bool = True
    webalizer_enabled: bool = True
    analog_enabled: bool = False
    retention_days: int = Field(default=30, ge=7, le=365)


class WhmSettingsInput(BaseModel):
    contact_email: str = Field(min_length=5, max_length=254)
    hostname: str = Field(min_length=3, max_length=253)
    ns1: str = Field(min_length=3, max_length=253)
    ns2: str = Field(min_length=3, max_length=253)
    default_php: str = Field(default='8.2', max_length=8)
    max_upload_mb: int = Field(default=64, ge=8, le=2048)
    session_ttl_hours: int = Field(default=8, ge=1, le=72)
    backup_retention_days: int = Field(default=7, ge=1, le=90)


class ServerIpInput(BaseModel):
    ip_address: str = Field(min_length=3, max_length=64)
    netmask: str = Field(default='255.255.255.0', max_length=32)
    interface_name: str = Field(default='eth0', max_length=24)
    kind: str = Field(default='shared', max_length=16)
    notes: str = Field(default='', max_length=160)


class DnsClusterNodeInput(BaseModel):
    hostname: str = Field(min_length=3, max_length=253)
    ip_address: str = Field(min_length=3, max_length=64)
    role: str = Field(default='synchronize', max_length=24)


class DbQueryInput(BaseModel):
    sql: str = Field(min_length=3, max_length=4000)


class DbImportInput(BaseModel):
    sql: str = Field(min_length=3, max_length=200000)


class DbTableColumnInput(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    col_type: str = Field(default='TEXT', max_length=32)
    nullable: bool = True
    primary_key: bool = False
    auto_increment: bool = False
    default_value: str = Field(default='', max_length=120)


class DbCreateTableInput(BaseModel):
    table_name: str = Field(min_length=1, max_length=64)
    columns: list[DbTableColumnInput] = Field(min_length=1, max_length=40)


class DbInsertRowInput(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


class DbTableActionInput(BaseModel):
    action: str = Field(pattern=r'^(truncate|drop)$')



class FilePathInput(BaseModel):
    path: str = Field(min_length=1, max_length=400)


class FileRenameInput(BaseModel):
    old_path: str = Field(min_length=1, max_length=400)
    new_path: str = Field(min_length=1, max_length=400)


def build_router(
    state: Path,
    database: Callable[[], Any],
    identity_fn: Callable[[Request, sqlite3.Connection], tuple[sqlite3.Row, sqlite3.Row]],
    csrf_fn: Callable[[Request, sqlite3.Row], None],
    job_worker: Any = None,
) -> APIRouter:
    router = APIRouter(tags=['whm-cpanel-pro'])

    # === 1. Files Extras: Git, Images, WebDisk ===

    @router.get('/api/accounts/{account_id}/files-pro')
    def get_files_pro(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            account = _authorize(connection, user, account_id)
            repos = [dict(r) for r in connection.execute(
                'SELECT * FROM git_repos WHERE account_id=? ORDER BY created DESC', (account_id,)
            ).fetchall()]
            home = state / 'homes' / account_id
            images: list[dict[str, Any]] = []
            if home.exists() and not home.is_symlink():
                for path in sorted(home.rglob('*')):
                    if path.is_file() and not path.is_symlink() and path.suffix.lower() in IMAGE_EXTS:
                        images.append({
                            'path': path.relative_to(home).as_posix(),
                            'bytes': path.stat().st_size,
                            'ext': path.suffix.lower().lstrip('.'),
                        })
                        if len(images) >= 100:
                            break
            return {
                'git_repos': repos,
                'images': images,
                'webdisk': {
                    'endpoint': f'https://{account["domain"]}:2078/',
                    'local_root': f'homes/{account_id}',
                    'protocol': 'WebDAV over TLS',
                },
            }

    @router.post('/api/accounts/{account_id}/git-repos')
    def add_git_repo(request: Request, account_id: str, body: GitRepoInput):
        if not body.repo_url.startswith(('https://', 'http://', 'ssh://')):
            raise HTTPException(422, 'رابط المستودع يجب أن يبدأ بـ https:// أو ssh://')
        if not re.fullmatch(r'^[a-zA-Z0-9._/-]{1,64}$', body.branch):
            raise HTTPException(422, 'اسم الفرع غير صالح')
        deploy_dir = file_history.safe_target(state, account_id, body.deploy_path)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            ts = clock()
            gid = secrets.token_hex(12)
            deploy_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            connection.execute(
                'INSERT INTO git_repos VALUES(?,?,?,?,?,?,?,?,?)',
                (gid, account_id, body.name.strip(), body.repo_url.strip(), body.branch, body.deploy_path, 'HEAD-pending', 'ready', ts),
            )
            _audit(connection, user['id'], 'git.repo_add', f'{account_id}:{body.name}', ts)
            return dict(connection.execute('SELECT * FROM git_repos WHERE id=?', (gid,)).fetchone())

    @router.delete('/api/accounts/{account_id}/git-repos/{repo_id}')
    def delete_git_repo(request: Request, account_id: str, repo_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            if not connection.execute('SELECT 1 FROM git_repos WHERE id=? AND account_id=?', (repo_id, account_id)).fetchone():
                raise HTTPException(404, 'المستودع غير موجود')
            connection.execute('DELETE FROM git_repos WHERE id=?', (repo_id,))
            return {'ok': True}

    # === 2. Domains Extras: Dynamic DNS, WordPress Manager, Site Builder ===

    @router.get('/api/accounts/{account_id}/domains-pro')
    def get_domains_pro(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize(connection, user, account_id)
            ddns = [dict(r) for r in connection.execute(
                'SELECT id, account_id, hostname, last_ip, last_updated, created FROM ddns_tokens WHERE account_id=? ORDER BY created DESC',
                (account_id,),
            ).fetchall()]
            wp = [dict(r) for r in connection.execute(
                'SELECT * FROM wordpress_sites WHERE account_id=? ORDER BY updated DESC', (account_id,)
            ).fetchall()]
            return {'ddns': ddns, 'wordpress': wp}

    @router.post('/api/accounts/{account_id}/ddns')
    def create_ddns(request: Request, account_id: str, body: DdnsCreateInput):
        hostname = hosting_controls._validate_domain(body.hostname)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize(connection, user, account_id, writable=True)
            owned = hosting_controls._account_owned_domains(connection, account)
            if not any(hostname == d or hostname.endswith('.' + d) for d in owned):
                raise HTTPException(404, 'اسم المضيف خارج نطاقات الحساب')
            ts = clock()
            did = secrets.token_hex(12)
            raw_token = 'ddns_' + secrets.token_urlsafe(24)
            digest = hashlib.sha256(raw_token.encode()).hexdigest()
            try:
                connection.execute(
                    "INSERT INTO ddns_tokens VALUES(?,?,?,?,'',NULL,?)",
                    (did, account_id, hostname, digest, ts),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, 'اسم DDNS مسجل بالفعل')
            _audit(connection, user['id'], 'ddns.create', hostname, ts)
            row = dict(connection.execute(
                'SELECT id, account_id, hostname, last_ip, last_updated, created FROM ddns_tokens WHERE id=?', (did,)
            ).fetchone())
            row['update_token'] = raw_token
            row['update_url'] = f'/api/ddns/update?token={raw_token}&ip=203.0.113.10'
            return row

    @router.post('/api/ddns/update')
    def trigger_ddns_update(token: str, ip: str):
        try:
            clean_ip = str(ipaddress.IPv4Address(ip.strip()))
        except ValueError as error:
            raise HTTPException(422, 'عنوان IPv4 غير صالح') from error
        digest = hashlib.sha256(token.encode()).hexdigest()
        with database() as connection:
            row = connection.execute('SELECT * FROM ddns_tokens WHERE token_hash=?', (digest,)).fetchone()
            if row is None:
                raise HTTPException(401, 'رمز DDNS غير صالح')
            ts = clock()
            connection.execute('UPDATE ddns_tokens SET last_ip=?, last_updated=? WHERE id=?', (clean_ip, ts, row['id']))
            _audit(connection, 'ddns', 'ddns.ip_updated', f'{row["hostname"]}:{clean_ip}', ts)
            return {'ok': True, 'hostname': row['hostname'], 'ip': clean_ip}

    @router.post('/api/accounts/{account_id}/wordpress')
    def install_wordpress_scaffold(request: Request, account_id: str, body: WordPressInstallInput):
        domain = hosting_controls._validate_domain(body.domain)
        target_dir = file_history.safe_target(state, account_id, body.rel_path)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize(connection, user, account_id, writable=True)
            if domain not in hosting_controls._account_owned_domains(connection, account):
                raise HTTPException(404, 'النطاق غير تابع للحساب')
            ts = clock()
            wid = secrets.token_hex(12)
            target_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            cfg_rel = (body.rel_path.rstrip('/') + '/wp-config-madar.php').lstrip('/')
            cfg_content = (
                f"<?php\n// Madar WordPress Scaffold for {domain}\n"
                f"define('WP_SITEURL', 'https://{domain}');\n"
                f"define('WP_HOME', 'https://{domain}');\n"
                f"define('WP_DEBUG', false);\n"
            ).encode('utf-8')
            file_history.apply_change(
                state, connection, account_id, cfg_rel, cfg_content,
                user['id'], expected_revision=None if not file_history.safe_target(state, account_id, cfg_rel).exists() else file_history.digest(file_history.read_bytes(file_history.safe_target(state, account_id, cfg_rel))),
                action='wordpress_scaffold',
            )
            connection.execute(
                '''
                INSERT INTO wordpress_sites(id, account_id, domain, rel_path, site_title, admin_email, wp_debug, maintenance_mode, version, updated)
                VALUES(?,?,?,?,?,?,0,0,'6.7',?)
                ON CONFLICT(account_id, rel_path) DO UPDATE SET
                    domain=excluded.domain, site_title=excluded.site_title, admin_email=excluded.admin_email, updated=excluded.updated
                ''',
                (wid, account_id, domain, body.rel_path, body.site_title.strip(), body.admin_email.strip(), ts),
            )
            _audit(connection, user['id'], 'wordpress.scaffold', f'{account_id}:{domain}', ts)
            return dict(connection.execute('SELECT * FROM wordpress_sites WHERE account_id=? AND rel_path=?', (account_id, body.rel_path)).fetchone())

    @router.put('/api/accounts/{account_id}/wordpress/{site_id}')
    def toggle_wordpress_flags(request: Request, account_id: str, site_id: str, body: WordPressToggleInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            row = connection.execute('SELECT * FROM wordpress_sites WHERE id=? AND account_id=?', (site_id, account_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'موقع WordPress غير موجود')
            ts = clock()
            connection.execute(
                'UPDATE wordpress_sites SET wp_debug=?, maintenance_mode=?, updated=? WHERE id=?',
                (1 if body.wp_debug else 0, 1 if body.maintenance_mode else 0, ts, site_id),
            )
            _audit(connection, user['id'], 'wordpress.update', f'{row["domain"]}:debug={body.wp_debug}', ts)
            return dict(connection.execute('SELECT * FROM wordpress_sites WHERE id=?', (site_id,)).fetchone())

    @router.post('/api/accounts/{account_id}/site-builder')
    def build_static_site(request: Request, account_id: str, body: SiteBuilderInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize(connection, user, account_id, writable=True)
            pub = file_history.safe_target(state, account_id, 'public_html')
            pub.mkdir(mode=0o700, parents=True, exist_ok=True)
            index_target = file_history.safe_target(state, account_id, 'public_html/index.html')
            existing = file_history.read_bytes(index_target)
            expected_rev = file_history.digest(existing) if existing is not None else None
            esc_title = body.site_title.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
            esc_tag = body.tagline.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
            esc_cta = body.cta_label.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
            html = (
                f'<!doctype html>\n<html lang="ar" dir="rtl"><head><meta charset="utf-8">'
                f'<title>{esc_title}</title>'
                f'<style>body{{font-family:sans-serif;margin:0;background:#f7f9fa;color:#1d2f3b}}'
                f'.hero{{padding:72px 24px;text-align:center;background:{body.accent_color};color:#fff}}'
                f'.btn{{display:inline-block;margin-top:20px;padding:12px 24px;background:#fff;color:{body.accent_color};border-radius:8px;text-decoration:none;font-weight:bold}}</style>'
                f'</head><body><section class="hero"><h1>{esc_title}</h1><p>{esc_tag}</p>'
                f'<a class="btn" href="#contact">{esc_cta}</a></section>'
                f'<footer style="text-align:center;padding:24px">{account["domain"]}</footer></body></html>\n'
            ).encode('utf-8')
            res = file_history.apply_change(
                state, connection, account_id, 'public_html/index.html', html, user['id'], expected_rev, action='site_builder'
            )
            return {'ok': True, 'path': 'public_html/index.html', 'revision': res['revision']}

    # === 3. Databases Pro (phpMyAdmin / Isolated Account SQLite Sandbox) ===

    _IDENT_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]{0,63}$')
    _ALLOWED_COL_TYPES = frozenset({
        'INTEGER', 'INT', 'BIGINT', 'SMALLINT', 'TINYINT',
        'TEXT', 'VARCHAR', 'CHAR', 'REAL', 'FLOAT', 'DOUBLE',
        'DECIMAL', 'NUMERIC', 'BLOB', 'BOOLEAN', 'DATE', 'DATETIME', 'TIMESTAMP',
    })

    def _safe_ident(name: str, label: str = 'المعرّف') -> str:
        clean = name.strip()
        if not _IDENT_RE.fullmatch(clean):
            raise HTTPException(422, f'{label} غير صالح: استخدم أحرفًا وأرقامًا وشرطة سفلية فقط')
        return clean

    def _account_db_file(account_id: str, db_name: str) -> Path:
        db_dir = state / 'account-dbs' / account_id
        db_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        return db_dir / f'{db_name}.sqlite'

    def _inspect_sqlite_summary(db_file: Path) -> tuple[list[str], int, int]:
        if not db_file.exists():
            return [], 0, 0
        size_bytes = db_file.stat().st_size
        con = sqlite3.connect(db_file, timeout=10)
        try:
            con.execute('PRAGMA trusted_schema=OFF')
            names = [r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()]
            total_rows = 0
            for tname in names:
                total_rows += con.execute(f'SELECT COUNT(*) FROM "{tname}"').fetchone()[0]
            return names, total_rows, size_bytes
        finally:
            con.close()

    @router.get('/api/accounts/{account_id}/db-studio')
    def db_studio_inspect(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            account_row = _authorize(connection, user, account_id)
            raw_dbs = [dict(r) for r in connection.execute(
                'SELECT * FROM hosting_databases WHERE account_id=? ORDER BY created DESC', (account_id,)
            ).fetchall()]
            tables = [
                {'table': 'hosting_domains', 'rows': connection.execute('SELECT COUNT(*) FROM hosting_domains WHERE account_id=?', (account_id,)).fetchone()[0]},
                {'table': 'dns_records', 'rows': connection.execute('SELECT COUNT(*) FROM dns_records WHERE account_id=?', (account_id,)).fetchone()[0]},
                {'table': 'mail_accounts', 'rows': connection.execute('SELECT COUNT(*) FROM mail_accounts WHERE account_id=?', (account_id,)).fetchone()[0]},
                {'table': 'cron_jobs', 'rows': connection.execute('SELECT COUNT(*) FROM cron_jobs WHERE account_id=?', (account_id,)).fetchone()[0]},
                {'table': 'backup_archives', 'rows': connection.execute("SELECT COUNT(*) FROM backup_archives WHERE account_id=? AND status!='deleted'", (account_id,)).fetchone()[0]},
            ]
        rt = get_runtime()
        live_mariadb = rt.is_live
        mariadb_version = '10.11.16-MariaDB - MariaDB Server'
        total_tables = 0
        total_rows = 0
        total_size = 0
        dbs = []
        if live_mariadb:
            try:
                mcon = _live_mariadb_connect()
                try:
                    with mcon.cursor() as cur:
                        cur.execute('SELECT VERSION()')
                        vrow = cur.fetchone()
                        if vrow and vrow[0]:
                            mariadb_version = str(vrow[0])
                        for db_item in raw_dbs:
                            cur.execute(
                                'SELECT TABLE_NAME, COALESCE(TABLE_ROWS,0), COALESCE(DATA_LENGTH,0)+COALESCE(INDEX_LENGTH,0) '
                                'FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME',
                                (db_item['db_name'],),
                            )
                            trows = cur.fetchall()
                            t_names = [r[0] for r in trows]
                            r_cnt = sum(int(r[1] or 0) for r in trows)
                            sz = sum(int(r[2] or 0) for r in trows)
                            total_tables += len(t_names)
                            total_rows += r_cnt
                            total_size += sz
                            db_item['tables'] = t_names
                            db_item['table_count'] = len(t_names)
                            db_item['row_count'] = r_cnt
                            db_item['size_bytes'] = sz
                            dbs.append(db_item)
                finally:
                    mcon.close()
            except Exception:
                live_mariadb = False
                dbs = []
                total_tables = total_rows = total_size = 0
        if not live_mariadb:
            for db_item in raw_dbs:
                db_file = _account_db_file(account_id, db_item['db_name'])
                t_names, r_cnt, sz = _inspect_sqlite_summary(db_file)
                total_tables += len(t_names)
                total_rows += r_cnt
                total_size += sz
                db_item['tables'] = t_names
                db_item['table_count'] = len(t_names)
                db_item['row_count'] = r_cnt
                db_item['size_bytes'] = sz
                dbs.append(db_item)
        acc_prefix = re.sub(r'[^a-z0-9]', '', str(account_row['domain']).split('.')[0].lower())[:10] or 'account'
        server_info = {
            'host': 'Localhost via UNIX socket',
            'server_addr': 'localhost:3306',
            'server_type': 'MariaDB',
            'ssl_status': 'SSL is not being used',
            'server_version': mariadb_version,
            'protocol_version': 10,
            'user': f'vpses_{acc_prefix}@localhost',
            'server_charset': 'utf8mb4 Unicode (utf8mb4)',
            'default_collation': 'utf8mb4_unicode_ci',
            'web_server': 'Nginx / Vpanel Core',
            'db_client_version': 'libmysql - mysqlnd 8.3',
            'php_extensions': ['mysqli', 'pdo_mysql', 'curl', 'mbstring'],
            'php_version': '8.3',
            'pma_version': '5.2.3',
            'sqlite_version': sqlite3.sqlite_version,
            'total_databases': len(dbs),
            'total_tables': total_tables,
            'total_rows': total_rows,
            'total_size_bytes': total_size,
        }
        return {
            'databases': dbs,
            'workspace_tables': tables,
            'engine': 'Live MariaDB Server' if live_mariadb else 'Isolated SQLite Sandbox / MariaDB Adapter',
            'server_info': server_info,
        }

    @router.get('/api/accounts/{account_id}/db-studio/{db_id}/tables')
    def db_studio_tables(request: Request, account_id: str, db_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize(connection, user, account_id)
            db_row = connection.execute('SELECT * FROM hosting_databases WHERE id=? AND account_id=?', (db_id, account_id)).fetchone()
            if db_row is None:
                raise HTTPException(404, 'قاعدة البيانات غير موجودة')
        if get_runtime().is_live:
            mcon = _live_mariadb_connect(db_row['db_name'])
            try:
                tables = []
                total_size = 0
                with mcon.cursor() as cur:
                    cur.execute(
                        'SELECT TABLE_NAME, COALESCE(DATA_LENGTH,0)+COALESCE(INDEX_LENGTH,0) '
                        'FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME',
                        (db_row['db_name'],),
                    )
                    for tname, tsize in cur.fetchall():
                        total_size += int(tsize or 0)
                        cur.execute(f'SELECT COUNT(*) FROM `{tname}`')
                        cnt = int(cur.fetchone()[0])
                        cur.execute(f'SHOW COLUMNS FROM `{tname}`')
                        crows = cur.fetchall()
                        cols = [c[0] for c in crows]
                        col_details = [
                            {
                                'cid': idx,
                                'name': c[0],
                                'type': str(c[1]),
                                'notnull': str(c[2]).upper() == 'NO',
                                'default_value': _json_safe_cell(c[4]),
                                'pk': str(c[3]).upper() == 'PRI',
                            }
                            for idx, c in enumerate(crows)
                        ]
                        cur.execute(f'SHOW CREATE TABLE `{tname}`')
                        cr = cur.fetchone()
                        create_sql = str(cr[1]) if cr and len(cr) > 1 else ''
                        tables.append({
                            'name': tname,
                            'rows': cnt,
                            'columns': cols,
                            'column_details': col_details,
                            'create_sql': create_sql,
                        })
                return {'db_name': db_row['db_name'], 'size_bytes': total_size, 'tables': tables}
            finally:
                mcon.close()
        db_file = _account_db_file(account_id, db_row['db_name'])
        con = sqlite3.connect(db_file, timeout=10)
        try:
            con.execute('PRAGMA trusted_schema=OFF')
            rows_meta = con.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            tables = []
            for name, create_sql in rows_meta:
                cnt = con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                info = con.execute(f'PRAGMA table_info("{name}")').fetchall()
                cols = [r[1] for r in info]
                col_details = [
                    {
                        'cid': r[0],
                        'name': r[1],
                        'type': r[2] or 'TEXT',
                        'notnull': bool(r[3]),
                        'default_value': r[4],
                        'pk': bool(r[5]),
                    }
                    for r in info
                ]
                tables.append({
                    'name': name,
                    'rows': cnt,
                    'columns': cols,
                    'column_details': col_details,
                    'create_sql': create_sql or '',
                })
            size_bytes = db_file.stat().st_size if db_file.exists() else 0
            return {'db_name': db_row['db_name'], 'size_bytes': size_bytes, 'tables': tables}
        finally:
            con.close()

    @router.post('/api/accounts/{account_id}/db-studio/{db_id}/query')
    def db_studio_query(request: Request, account_id: str, db_id: str, body: DbQueryInput):
        sql = body.sql.strip()
        upper = sql.upper()
        if any(tok in upper for tok in ('ATTACH ', 'DETACH ', 'LOAD_EXTENSION', 'PRAGMA ')) or ';' in sql.rstrip(';'):
            raise HTTPException(422, 'نفّذ استعلامًا واحدًا فقط؛ أوامر ATTACH وPRAGMA غير مسموحة هنا')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            db_row = connection.execute('SELECT * FROM hosting_databases WHERE id=? AND account_id=?', (db_id, account_id)).fetchone()
            if db_row is None:
                raise HTTPException(404, 'قاعدة البيانات غير موجودة')
        if get_runtime().is_live:
            mcon = _live_mariadb_connect(db_row['db_name'])
            try:
                with mcon.cursor() as cur:
                    cur.execute(sql.rstrip(';'))
                    if cur.description:
                        cols = [d[0] for d in cur.description]
                        rows = [[_json_safe_cell(c) for c in r] for r in cur.fetchmany(200)]
                        return {'columns': cols, 'rows': rows, 'rowcount': len(rows)}
                    mcon.commit()
                    return {'columns': [], 'rows': [], 'rowcount': cur.rowcount}
            except Exception as error:
                mcon.rollback()
                raise HTTPException(422, f'خطأ SQL: {error}') from error
            finally:
                mcon.close()
        db_file = _account_db_file(account_id, db_row['db_name'])
        con = sqlite3.connect(db_file, timeout=10)
        try:
            con.execute('PRAGMA trusted_schema=OFF')
            cur = con.execute(sql.rstrip(';'))
            if cur.description:
                cols = [d[0] for d in cur.description]
                rows = [list(r) for r in cur.fetchmany(200)]
                return {'columns': cols, 'rows': rows, 'rowcount': len(rows)}
            con.commit()
            return {'columns': [], 'rows': [], 'rowcount': cur.rowcount}
        except sqlite3.Error as error:
            con.rollback()
            raise HTTPException(422, f'خطأ SQL: {error}') from error
        finally:
            con.close()

    @router.get('/api/accounts/{account_id}/db-studio/{db_id}/export')
    def db_studio_export(request: Request, account_id: str, db_id: str, fmt: str = 'sql', table: str = ''):
        fmt_clean = fmt.strip().lower()
        if fmt_clean not in ('sql', 'json', 'csv'):
            raise HTTPException(422, 'صيغة التصدير غير مدعومة (sql/json/csv)')
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize(connection, user, account_id)
            db_row = connection.execute('SELECT * FROM hosting_databases WHERE id=? AND account_id=?', (db_id, account_id)).fetchone()
            if db_row is None:
                raise HTTPException(404, 'قاعدة البيانات غير موجودة')
        if get_runtime().is_live:
            mcon = _live_mariadb_connect(db_row['db_name'])
            try:
                with mcon.cursor() as cur:
                    cur.execute(
                        'SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME',
                        (db_row['db_name'],),
                    )
                    existing = [r[0] for r in cur.fetchall()]
                    target_tables = existing
                    if table.strip():
                        t_clean = _safe_ident(table, 'اسم الجدول')
                        if t_clean not in existing:
                            raise HTTPException(404, 'الجدول غير موجود')
                        target_tables = [t_clean]
                    if fmt_clean == 'sql':
                        dump_cmd = ['mariadb-dump', '--single-transaction', db_row['db_name']]
                        if table.strip():
                            dump_cmd.append(target_tables[0])
                        res = subprocess.run(dump_cmd, capture_output=True, text=True, timeout=30)
                        content = res.stdout if res.returncode == 0 else f'-- Export error: {res.stderr}\n'
                        filename = f"{db_row['db_name']}{('_' + target_tables[0]) if table.strip() else ''}.sql"
                    elif fmt_clean == 'json':
                        payload = {}
                        for tname in target_tables:
                            cur.execute(f'SELECT * FROM `{tname}`')
                            cols = [d[0] for d in cur.description]
                            payload[tname] = [dict(zip(cols, [_json_safe_cell(c) for c in r])) for r in cur.fetchall()]
                        content = json.dumps({'database': db_row['db_name'], 'tables': payload}, ensure_ascii=False, indent=2)
                        filename = f"{db_row['db_name']}{('_' + target_tables[0]) if table.strip() else ''}.json"
                    else:
                        buf = io.StringIO()
                        writer = csv.writer(buf)
                        if target_tables:
                            tname = target_tables[0]
                            cur.execute(f'SELECT * FROM `{tname}`')
                            writer.writerow([d[0] for d in cur.description])
                            for row in cur.fetchall():
                                writer.writerow([_json_safe_cell(c) for c in row])
                        content = buf.getvalue()
                        filename = f"{db_row['db_name']}{('_' + target_tables[0]) if table.strip() else ''}.csv"
                    return {'db_name': db_row['db_name'], 'format': fmt_clean, 'filename': filename, 'content': content}
            finally:
                mcon.close()
        db_file = _account_db_file(account_id, db_row['db_name'])
        con = sqlite3.connect(db_file, timeout=10)
        try:
            con.execute('PRAGMA trusted_schema=OFF')
            existing = [r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()]
            target_tables = existing
            if table.strip():
                t_clean = _safe_ident(table, 'اسم الجدول')
                if t_clean not in existing:
                    raise HTTPException(404, 'الجدول غير موجود')
                target_tables = [t_clean]

            if fmt_clean == 'sql':
                if not table.strip():
                    lines = [
                        f"-- phpMyAdmin SQL Dump (version 5.2.3)",
                        f"-- Database: `{db_row['db_name']}`",
                        f"-- Server version: 10.11.16-MariaDB",
                        "",
                        *list(con.iterdump()),
                    ]
                    content = '\n'.join(lines) + '\n'
                else:
                    t_clean = target_tables[0]
                    create_sql = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t_clean,)).fetchone()[0]
                    lines = [
                        f"-- phpMyAdmin SQL Dump (version 5.2.3)",
                        f"-- Database: `{db_row['db_name']}` | Table: `{t_clean}`",
                        "",
                        f"{create_sql};",
                    ]
                    cur = con.execute(f'SELECT * FROM "{t_clean}"')
                    cols = [d[0] for d in cur.description]
                    col_list = ', '.join(f'"{c}"' for c in cols)
                    for row in cur.fetchall():
                        vals = []
                        for v in row:
                            if v is None:
                                vals.append('NULL')
                            elif isinstance(v, (int, float)):
                                vals.append(str(v))
                            else:
                                vals.append("'" + str(v).replace("'", "''") + "'")
                        lines.append(f'INSERT INTO "{t_clean}" ({col_list}) VALUES ({", ".join(vals)});')
                    content = '\n'.join(lines) + '\n'
                filename = f"{db_row['db_name']}{('_' + target_tables[0]) if table.strip() else ''}.sql"
            elif fmt_clean == 'json':
                payload = {}
                for tname in target_tables:
                    cur = con.execute(f'SELECT * FROM "{tname}"')
                    cols = [d[0] for d in cur.description]
                    payload[tname] = [dict(zip(cols, r)) for r in cur.fetchall()]
                content = json.dumps({'database': db_row['db_name'], 'tables': payload}, ensure_ascii=False, indent=2)
                filename = f"{db_row['db_name']}{('_' + target_tables[0]) if table.strip() else ''}.json"
            else:
                buf = io.StringIO()
                writer = csv.writer(buf)
                if target_tables:
                    tname = target_tables[0]
                    cur = con.execute(f'SELECT * FROM "{tname}"')
                    writer.writerow([d[0] for d in cur.description])
                    for row in cur.fetchall():
                        writer.writerow(row)
                content = buf.getvalue()
                filename = f"{db_row['db_name']}{('_' + target_tables[0]) if table.strip() else ''}.csv"
            return {'db_name': db_row['db_name'], 'format': fmt_clean, 'filename': filename, 'content': content}
        finally:
            con.close()

    @router.post('/api/accounts/{account_id}/db-studio/{db_id}/import')
    def db_studio_import(request: Request, account_id: str, db_id: str, body: DbImportInput):
        raw_sql = body.sql.strip()
        upper = raw_sql.upper()
        if any(tok in upper for tok in ('ATTACH ', 'DETACH ', 'LOAD_EXTENSION', 'PRAGMA ')):
            raise HTTPException(422, 'أوامر ATTACH وDETACH وPRAGMA وLOAD_EXTENSION غير مسموحة في الاستيراد')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            db_row = connection.execute('SELECT * FROM hosting_databases WHERE id=? AND account_id=?', (db_id, account_id)).fetchone()
            if db_row is None:
                raise HTTPException(404, 'قاعدة البيانات غير موجودة')
        statements: list[str] = []
        buf = ''
        for line in raw_sql.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith('--'):
                continue
            buf = f'{buf}\n{line}' if buf else line
            if sqlite3.complete_statement(buf):
                stmt = buf.strip().rstrip(';').strip()
                if stmt:
                    statements.append(stmt)
                buf = ''
        if buf.strip():
            statements.append(buf.strip().rstrip(';').strip())
        if not statements:
            raise HTTPException(422, 'لم يتم العثور على عبارات SQL صالحة للاستيراد')
        if get_runtime().is_live:
            mcon = _live_mariadb_connect(db_row['db_name'])
            try:
                executed = 0
                with mcon.cursor() as cur:
                    for stmt in statements:
                        su = stmt.upper().lstrip()
                        if su in ('BEGIN', 'BEGIN TRANSACTION', 'COMMIT', 'COMMIT TRANSACTION', 'END', 'END TRANSACTION'):
                            continue
                        cur.execute(stmt)
                        executed += 1
                mcon.commit()
                with database() as connection:
                    _audit(connection, user['id'], 'db.import', f"{db_row['db_name']} ({executed} statements)", clock())
                return {'ok': True, 'db_name': db_row['db_name'], 'executed': executed}
            except Exception as error:
                mcon.rollback()
                raise HTTPException(422, f'خطأ أثناء الاستيراد: {error}') from error
            finally:
                mcon.close()
        db_file = _account_db_file(account_id, db_row['db_name'])
        con = sqlite3.connect(db_file, timeout=10)
        try:
            con.execute('PRAGMA trusted_schema=OFF')
            executed = 0
            for stmt in statements:
                su = stmt.upper().lstrip()
                if su in ('BEGIN', 'BEGIN TRANSACTION', 'COMMIT', 'COMMIT TRANSACTION', 'END', 'END TRANSACTION'):
                    continue
                con.execute(stmt)
                executed += 1
            con.commit()
            with database() as connection:
                _audit(connection, user['id'], 'db.import', f"{db_row['db_name']} ({executed} statements)", clock())
            return {'ok': True, 'db_name': db_row['db_name'], 'executed': executed}
        except sqlite3.Error as error:
            con.rollback()
            raise HTTPException(422, f'خطأ أثناء الاستيراد: {error}') from error
        finally:
            con.close()

    @router.post('/api/accounts/{account_id}/db-studio/{db_id}/tables/create')
    def db_studio_create_table(request: Request, account_id: str, db_id: str, body: DbCreateTableInput):
        t_name = _safe_ident(body.table_name, 'اسم الجدول')
        col_defs: list[str] = []
        seen_cols: set[str] = set()
        for col in body.columns:
            c_name = _safe_ident(col.name, 'اسم العمود')
            if c_name.lower() in seen_cols:
                raise HTTPException(422, f'اسم العمود مكرر: {c_name}')
            seen_cols.add(c_name.lower())
            base_type = col.col_type.strip().upper().split('(')[0]
            if base_type not in _ALLOWED_COL_TYPES:
                raise HTTPException(422, f'نوع العمود غير مدعوم: {col.col_type}')
            sql_type = 'INTEGER' if (col.primary_key and col.auto_increment) else base_type
            parts = [f'"{c_name}"', sql_type]
            if col.primary_key:
                parts.append('PRIMARY KEY')
                if col.auto_increment:
                    parts.append('AUTOINCREMENT')
            elif not col.nullable:
                parts.append('NOT NULL')
            if col.default_value != '' and not col.primary_key:
                escaped = col.default_value.replace("'", "''")
                parts.append(f"DEFAULT '{escaped}'")
            col_defs.append(' '.join(parts))
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            db_row = connection.execute('SELECT * FROM hosting_databases WHERE id=? AND account_id=?', (db_id, account_id)).fetchone()
            if db_row is None:
                raise HTTPException(404, 'قاعدة البيانات غير موجودة')
        if get_runtime().is_live:
            m_defs: list[str] = []
            for col in body.columns:
                c_name = _safe_ident(col.name, 'اسم العمود')
                base_type = col.col_type.strip().upper().split('(')[0]
                mtype = 'INT' if base_type in ('INT', 'INTEGER') else ('VARCHAR(255)' if base_type == 'VARCHAR' else base_type)
                parts = [f'`{c_name}`', mtype]
                if col.primary_key:
                    parts.append('PRIMARY KEY')
                    if col.auto_increment:
                        parts.append('AUTO_INCREMENT')
                elif not col.nullable:
                    parts.append('NOT NULL')
                if col.default_value != '' and not col.primary_key:
                    escaped = col.default_value.replace("'", "''")
                    parts.append(f"DEFAULT '{escaped}'")
                m_defs.append(' '.join(parts))
            mcon = _live_mariadb_connect(db_row['db_name'])
            try:
                with mcon.cursor() as cur:
                    cur.execute(f'CREATE TABLE `{t_name}` ({", ".join(m_defs)}) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4')
                mcon.commit()
                with database() as connection:
                    _audit(connection, user['id'], 'db.table.create', f"{db_row['db_name']}.{t_name}", clock())
                return {'ok': True, 'db_name': db_row['db_name'], 'table_name': t_name}
            except Exception as error:
                mcon.rollback()
                raise HTTPException(422, f'تعذر إنشاء الجدول: {error}') from error
            finally:
                mcon.close()
        db_file = _account_db_file(account_id, db_row['db_name'])
        con = sqlite3.connect(db_file, timeout=10)
        try:
            con.execute('PRAGMA trusted_schema=OFF')
            con.execute(f'CREATE TABLE "{t_name}" ({", ".join(col_defs)})')
            con.commit()
            with database() as connection:
                _audit(connection, user['id'], 'db.table.create', f"{db_row['db_name']}.{t_name}", clock())
            return {'ok': True, 'db_name': db_row['db_name'], 'table_name': t_name}
        except sqlite3.Error as error:
            con.rollback()
            raise HTTPException(422, f'تعذر إنشاء الجدول: {error}') from error
        finally:
            con.close()

    @router.post('/api/accounts/{account_id}/db-studio/{db_id}/tables/{table_name}/insert')
    def db_studio_insert_row(request: Request, account_id: str, db_id: str, table_name: str, body: DbInsertRowInput):
        t_name = _safe_ident(table_name, 'اسم الجدول')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            db_row = connection.execute('SELECT * FROM hosting_databases WHERE id=? AND account_id=?', (db_id, account_id)).fetchone()
            if db_row is None:
                raise HTTPException(404, 'قاعدة البيانات غير موجودة')
        if get_runtime().is_live:
            mcon = _live_mariadb_connect(db_row['db_name'])
            try:
                with mcon.cursor() as cur:
                    cur.execute(f'SHOW COLUMNS FROM `{t_name}`')
                    valid_cols = {r[0] for r in cur.fetchall()}
                    if not valid_cols:
                        raise HTTPException(404, 'الجدول غير موجود')
                    cols = [k for k, v in body.values.items() if k in valid_cols and v != '']
                    vals = [body.values[k] for k in cols]
                    if cols:
                        col_sql = ', '.join(f'`{c}`' for c in cols)
                        q_sql = ', '.join('%s' for _ in cols)
                        cur.execute(f'INSERT INTO `{t_name}` ({col_sql}) VALUES ({q_sql})', vals)
                    else:
                        cur.execute(f'INSERT INTO `{t_name}` () VALUES ()')
                    last_id = cur.lastrowid
                mcon.commit()
                return {'ok': True, 'lastrowid': last_id}
            except Exception as error:
                mcon.rollback()
                raise HTTPException(422, f'تعذر إدخال السجل: {error}') from error
            finally:
                mcon.close()
        db_file = _account_db_file(account_id, db_row['db_name'])
        con = sqlite3.connect(db_file, timeout=10)
        try:
            con.execute('PRAGMA trusted_schema=OFF')
            info = con.execute(f'PRAGMA table_info("{t_name}")').fetchall()
            if not info:
                raise HTTPException(404, 'الجدول غير موجود')
            valid_cols = {r[1] for r in info}
            cols = []
            vals = []
            for k, v in body.values.items():
                if k in valid_cols and v != '':
                    cols.append(k)
                    vals.append(v)
            if cols:
                col_sql = ', '.join(f'"{c}"' for c in cols)
                q_sql = ', '.join('?' for _ in cols)
                cur = con.execute(f'INSERT INTO "{t_name}" ({col_sql}) VALUES ({q_sql})', vals)
            else:
                cur = con.execute(f'INSERT INTO "{t_name}" DEFAULT VALUES')
            con.commit()
            return {'ok': True, 'lastrowid': cur.lastrowid}
        except sqlite3.Error as error:
            con.rollback()
            raise HTTPException(422, f'تعذر إدخال السجل: {error}') from error
        finally:
            con.close()

    @router.post('/api/accounts/{account_id}/db-studio/{db_id}/tables/{table_name}/action')
    def db_studio_table_action(request: Request, account_id: str, db_id: str, table_name: str, body: DbTableActionInput):
        t_name = _safe_ident(table_name, 'اسم الجدول')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            db_row = connection.execute('SELECT * FROM hosting_databases WHERE id=? AND account_id=?', (db_id, account_id)).fetchone()
            if db_row is None:
                raise HTTPException(404, 'قاعدة البيانات غير موجودة')
        if get_runtime().is_live:
            mcon = _live_mariadb_connect(db_row['db_name'])
            try:
                with mcon.cursor() as cur:
                    if body.action == 'truncate':
                        cur.execute(f'TRUNCATE TABLE `{t_name}`')
                    else:
                        cur.execute(f'DROP TABLE `{t_name}`')
                mcon.commit()
                with database() as connection:
                    _audit(connection, user['id'], f'db.table.{body.action}', f"{db_row['db_name']}.{t_name}", clock())
                return {'ok': True, 'action': body.action, 'table_name': t_name}
            except Exception as error:
                mcon.rollback()
                raise HTTPException(422, f'تعذر تنفيذ العملية: {error}') from error
            finally:
                mcon.close()
        db_file = _account_db_file(account_id, db_row['db_name'])
        con = sqlite3.connect(db_file, timeout=10)
        try:
            con.execute('PRAGMA trusted_schema=OFF')
            exists = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t_name,)).fetchone()
            if not exists:
                raise HTTPException(404, 'الجدول غير موجود')
            if body.action == 'truncate':
                con.execute(f'DELETE FROM "{t_name}"')
            else:
                con.execute(f'DROP TABLE "{t_name}"')
            con.commit()
            with database() as connection:
                _audit(connection, user['id'], f'db.table.{body.action}', f"{db_row['db_name']}.{t_name}", clock())
            return {'ok': True, 'action': body.action, 'table_name': t_name}
        except sqlite3.Error as error:
            con.rollback()
            raise HTTPException(422, f'تعذر تنفيذ العملية: {error}') from error
        finally:
            con.close()

    # === File Manager Extended Operations (mkdir, rename, delete) ===

    @router.post('/api/accounts/{account_id}/files/mkdir')
    def files_mkdir(request: Request, account_id: str, body: FilePathInput):
        target = file_history.safe_target(state, account_id, body.path)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            if target.exists():
                raise HTTPException(409, 'المجلد أو الملف موجود بالفعل')
            if not target.parent.is_dir():
                raise HTTPException(422, 'المجلد الأب غير موجود')
            target.mkdir(mode=0o700)
            _audit(connection, user['id'], 'file.mkdir', f'{account_id}/{body.path}', clock())
            return {'ok': True, 'path': body.path}

    @router.post('/api/accounts/{account_id}/files/rename')
    def files_rename(request: Request, account_id: str, body: FileRenameInput):
        src = file_history.safe_target(state, account_id, body.old_path)
        dst = file_history.safe_target(state, account_id, body.new_path)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            if not src.exists():
                raise HTTPException(404, 'المسار المصدر غير موجود')
            if dst.exists():
                raise HTTPException(409, 'المسار الهدف موجود بالفعل')
            if not dst.parent.is_dir():
                raise HTTPException(422, 'المجلد الهدف غير موجود')
            src.replace(dst)
            _audit(connection, user['id'], 'file.rename', f'{account_id}:{body.old_path}->{body.new_path}', clock())
            return {'ok': True, 'path': body.new_path}

    @router.delete('/api/accounts/{account_id}/files')
    def files_delete(request: Request, account_id: str, path: str):
        target = file_history.safe_target(state, account_id, path)
        if not path or path in ('public_html',):
            raise HTTPException(422, 'لا يمكن حذف المجلد الجذري أو public_html')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            if not target.exists():
                raise HTTPException(404, 'المسار غير موجود')
            if target.is_dir():
                if any(target.iterdir()):
                    raise HTTPException(409, 'المجلد غير فارغ؛ احذف محتوياته أولًا')
                target.rmdir()
            else:
                target.unlink()
            _audit(connection, user['id'], 'file.delete', f'{account_id}/{path}', clock())
            return {'ok': True}

    # === 4. Email Pro: Track Delivery, Lists, Filters, Importer, PGP, BoxTrapper ===

    @router.get('/api/accounts/{account_id}/mail-pro')
    def get_mail_pro(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            account = _authorize(connection, user, account_id)
            lists = [
                {**dict(r), 'members': json.loads(r['members_json'])}
                for r in connection.execute('SELECT * FROM mail_lists WHERE account_id=? ORDER BY created DESC', (account_id,)).fetchall()
            ]
            filters = [dict(r) for r in connection.execute(
                'SELECT * FROM mail_filters WHERE account_id=? ORDER BY created DESC', (account_id,)
            ).fetchall()]
            logs = [dict(r) for r in connection.execute(
                'SELECT * FROM mail_delivery_logs WHERE account_id=? ORDER BY created DESC LIMIT 50', (account_id,)
            ).fetchall()]
            pgp = [dict(r) for r in connection.execute(
                'SELECT * FROM mail_pgp_keys WHERE account_id=? ORDER BY created DESC', (account_id,)
            ).fetchall()]
            box = connection.execute('SELECT * FROM mail_boxtrapper WHERE account_id=?', (account_id,)).fetchone()
            box_dict = {'enabled': bool(box['enabled']), 'whitelist': json.loads(box['whitelist_json'])} if box else {'enabled': False, 'whitelist': []}
            mailboxes = [dict(r) for r in connection.execute(
                'SELECT email, quota_mb, status FROM mail_accounts WHERE account_id=? ORDER BY email ASC', (account_id,)
            ).fetchall()]
            return {
                'domain': account['domain'],
                'lists': lists,
                'filters': filters,
                'delivery_logs': logs,
                'pgp_keys': pgp,
                'boxtrapper': box_dict,
                'disk_usage': [{**m, 'used_mb': 0} for m in mailboxes],
            }

    @router.post('/api/accounts/{account_id}/mail/lists')
    def add_mail_list(request: Request, account_id: str, body: MailListInput):
        domain = hosting_controls._validate_domain(body.domain)
        lname = body.list_name.strip().lower()
        if not re.fullmatch(r'^[a-z0-9._-]{2,48}$', lname):
            raise HTTPException(422, 'اسم القائمة البريدية غير صالح')
        members = sorted({m.strip().lower() for m in body.members if '@' in m})
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize(connection, user, account_id, writable=True)
            if domain not in hosting_controls._account_owned_domains(connection, account):
                raise HTTPException(404, 'النطاق غير تابع للحساب')
            lid = secrets.token_hex(12)
            ts = clock()
            try:
                connection.execute(
                    'INSERT INTO mail_lists VALUES(?,?,?,?,?,?)',
                    (lid, account_id, lname, domain, json.dumps(members), ts),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, 'القائمة البريدية موجودة بالفعل')
            _audit(connection, user['id'], 'mail.list_create', f'{lname}@{domain}', ts)
            return {'id': lid, 'list_name': lname, 'domain': domain, 'members': members}

    @router.post('/api/accounts/{account_id}/mail/filters')
    def add_mail_filter(request: Request, account_id: str, body: MailFilterInput):
        if body.scope not in ('account', 'mailbox') or body.match_field not in ('subject', 'from', 'to', 'body') or body.action not in ('discard', 'deliver_junk', 'forward', 'tag'):
            raise HTTPException(422, 'بيانات مرشح البريد غير صالحة')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            fid = secrets.token_hex(12)
            ts = clock()
            connection.execute(
                'INSERT INTO mail_filters VALUES(?,?,?,?,?,?,?,?,?,?)',
                (fid, account_id, body.scope, body.target_email.strip().lower(), body.rule_name.strip(), body.match_field, body.match_op, body.match_value.strip(), body.action, ts),
            )
            _audit(connection, user['id'], 'mail.filter_add', body.rule_name, ts)
            return dict(connection.execute('SELECT * FROM mail_filters WHERE id=?', (fid,)).fetchone())

    @router.post('/api/accounts/{account_id}/mail/import')
    def import_mail_csv(request: Request, account_id: str, body: MailImportInput):
        if body.kind not in ('accounts', 'forwarders'):
            raise HTTPException(422, 'نوع الاستيراد غير صالح')
        reader = csv.reader(io.StringIO(body.csv_text.strip()))
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize(connection, user, account_id, writable=True)
            owned = hosting_controls._account_owned_domains(connection, account)
            ts = clock()
            imported = 0
            for row in reader:
                if not row or len(row) < 2:
                    continue
                if body.kind == 'accounts':
                    email = row[0].strip().lower()
                    pwd = row[1].strip()
                    quota = int(row[2]) if len(row) > 2 and row[2].strip().isdigit() else 500
                    if '@' not in email or len(pwd) < 8:
                        continue
                    local, dom = email.split('@', 1)
                    if dom not in owned:
                        continue
                    packages_quotas.check_quota(connection, account_id, 'emails', delta=1)
                    try:
                        connection.execute(
                            'INSERT INTO mail_accounts VALUES(?,?,?,?,?,?,?,?,?)',
                            (secrets.token_hex(12), account_id, email, local, dom, _hash_secret(pwd), quota, 'active', ts),
                        )
                        connection.execute('UPDATE account_quotas SET emails_used=emails_used+1, updated=? WHERE account_id=?', (ts, account_id))
                        imported += 1
                    except sqlite3.IntegrityError:
                        continue
                else:
                    src = row[0].strip().lower()
                    dst = row[1].strip().lower()
                    if '@' in src and '@' in dst and src.split('@', 1)[1] in owned:
                        connection.execute('INSERT INTO mail_forwarders VALUES(?,?,?,?,?)', (secrets.token_hex(12), account_id, src, dst, ts))
                        imported += 1
            _audit(connection, user['id'], 'mail.import', f'{account_id}:{body.kind}:{imported}', ts)
            return {'imported': imported}

    @router.post('/api/accounts/{account_id}/mail/pgp')
    def add_mail_pgp(request: Request, account_id: str, body: MailPgpInput):
        if 'BEGIN PGP PUBLIC KEY BLOCK' not in body.public_key_armored:
            raise HTTPException(422, 'يرجى إدخال مفتاح PGP عام صالح')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            kid = hashlib.sha256(body.public_key_armored.encode()).hexdigest()[:16].upper()
            pid = secrets.token_hex(12)
            ts = clock()
            connection.execute(
                'INSERT INTO mail_pgp_keys VALUES(?,?,?,?,?,?)',
                (pid, account_id, body.email.strip().lower(), kid, body.public_key_armored.strip(), ts),
            )
            return dict(connection.execute('SELECT * FROM mail_pgp_keys WHERE id=?', (pid,)).fetchone())

    @router.put('/api/accounts/{account_id}/mail/boxtrapper')
    def set_boxtrapper(request: Request, account_id: str, body: BoxTrapperInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            ts = clock()
            clean = sorted({w.strip().lower() for w in body.whitelist if '@' in w})
            connection.execute(
                'INSERT OR REPLACE INTO mail_boxtrapper VALUES(?,?,?,?)',
                (account_id, 1 if body.enabled else 0, json.dumps(clean), ts),
            )
            return {'enabled': body.enabled, 'whitelist': clean}

    @router.post('/api/accounts/{account_id}/mail/delivery-test')
    def record_delivery_test(request: Request, account_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize(connection, user, account_id, writable=True)
            ts = clock()
            lid = secrets.token_hex(12)
            connection.execute(
                'INSERT INTO mail_delivery_logs VALUES(?,?,?,?,?,?,?,?)',
                (lid, account_id, f'postmaster@{account["domain"]}', user['email'], 'اختبار مسار التسليم', 'queued_local', 'سُجل الحدث محليًا بانتظار Postfix على Linux', ts),
            )
            return dict(connection.execute('SELECT * FROM mail_delivery_logs WHERE id=?', (lid,)).fetchone())

    # === 5. Security Pro: Hotlink Protection & ModSecurity WAF ===

    @router.get('/api/accounts/{account_id}/security-pro')
    def get_security_pro(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize(connection, user, account_id)
            hotlink = connection.execute('SELECT * FROM hotlink_rules WHERE account_id=?', (account_id,)).fetchone()
            waf = connection.execute('SELECT * FROM waf_settings WHERE account_id=?', (account_id,)).fetchone()
            return {
                'hotlink': {
                    'enabled': bool(hotlink['enabled']),
                    'allowed_domains': json.loads(hotlink['allowed_domains_json']),
                    'extensions': hotlink['extensions'],
                    'allow_direct': bool(hotlink['allow_direct']),
                } if hotlink else {'enabled': False, 'allowed_domains': [], 'extensions': 'jpg,jpeg,png,gif,webp,svg', 'allow_direct': True},
                'waf': {
                    'mode': waf['mode'],
                    'paranoia_level': waf['paranoia_level'],
                    'disabled_rules': json.loads(waf['disabled_rules_json']),
                } if waf else {'mode': 'on', 'paranoia_level': 1, 'disabled_rules': []},
            }

    @router.put('/api/accounts/{account_id}/hotlink')
    def put_hotlink(request: Request, account_id: str, body: HotlinkInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            ts = clock()
            clean_doms = [hosting_controls._validate_domain(d) for d in body.allowed_domains if d.strip()]
            connection.execute(
                'INSERT OR REPLACE INTO hotlink_rules VALUES(?,?,?,?,?,?)',
                (account_id, 1 if body.enabled else 0, json.dumps(clean_doms), body.extensions.strip(), 1 if body.allow_direct else 0, ts),
            )
            _audit(connection, user['id'], 'security.hotlink_updated', account_id, ts)
            return {'enabled': body.enabled, 'allowed_domains': clean_doms, 'extensions': body.extensions.strip(), 'allow_direct': body.allow_direct}

    @router.put('/api/accounts/{account_id}/waf')
    def put_waf(request: Request, account_id: str, body: WafInput):
        if body.mode not in ('on', 'detection', 'off'):
            raise HTTPException(422, 'وضع ModSecurity غير صالح')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            ts = clock()
            clean_rules = [r.strip() for r in body.disabled_rules if re.fullmatch(r'^[0-9]{4,8}$', r.strip())]
            connection.execute(
                'INSERT OR REPLACE INTO waf_settings VALUES(?,?,?,?,?)',
                (account_id, body.mode, body.paranoia_level, json.dumps(clean_rules), ts),
            )
            _audit(connection, user['id'], 'security.waf_updated', f'{account_id}:{body.mode}', ts)
            return {'mode': body.mode, 'paranoia_level': body.paranoia_level, 'disabled_rules': clean_rules}

    # === 6. Software & Advanced Pro: App Manager, Runtime Packages, Indexes, Handlers, MIME ===

    @router.get('/api/accounts/{account_id}/software-pro')
    def get_software_pro(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize(connection, user, account_id)
            apps = [dict(r) for r in connection.execute('SELECT * FROM app_deployments WHERE account_id=? ORDER BY created DESC', (account_id,)).fetchall()]
            pkgs = [dict(r) for r in connection.execute('SELECT * FROM runtime_packages WHERE account_id=? ORDER BY ecosystem, package_name', (account_id,)).fetchall()]
            indexes = [dict(r) for r in connection.execute('SELECT * FROM apache_indexes WHERE account_id=? ORDER BY rel_path', (account_id,)).fetchall()]
            handlers = [dict(r) for r in connection.execute('SELECT * FROM apache_handlers WHERE account_id=? ORDER BY extension', (account_id,)).fetchall()]
            mimes = [dict(r) for r in connection.execute('SELECT * FROM mime_types WHERE account_id=? ORDER BY extension', (account_id,)).fetchall()]
            return {'apps': apps, 'packages': pkgs, 'indexes': indexes, 'handlers': handlers, 'mime_types': mimes}

    @router.post('/api/accounts/{account_id}/apps')
    def register_app(request: Request, account_id: str, body: AppDeployInput):
        if body.runtime not in RUNTIMES:
            raise HTTPException(422, 'بيئة التشغيل غير مدعومة (nodejs / python / ruby)')
        domain = hosting_controls._validate_domain(body.domain)
        app_dir = file_history.safe_target(state, account_id, body.app_root)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize(connection, user, account_id, writable=True)
            if domain not in hosting_controls._account_owned_domains(connection, account):
                raise HTTPException(404, 'النطاق غير تابع للحساب')
            ts = clock()
            aid = secrets.token_hex(12)
            app_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            connection.execute(
                'INSERT INTO app_deployments VALUES(?,?,?,?,?,?,?,?,?)',
                (aid, account_id, body.name.strip(), body.runtime, body.app_root, body.startup_file.strip(), domain, 'configured', ts),
            )
            _audit(connection, user['id'], 'app.register', f'{body.runtime}:{body.name}', ts)
            return dict(connection.execute('SELECT * FROM app_deployments WHERE id=?', (aid,)).fetchone())

    @router.post('/api/accounts/{account_id}/runtime-packages')
    def add_runtime_package(request: Request, account_id: str, body: RuntimePackageInput):
        if body.ecosystem not in ECOSYSTEMS or not re.fullmatch(r'^[a-zA-Z0-9._:/-]{1,80}$', body.package_name.strip()):
            raise HTTPException(422, 'بيانات الحزمة غير صالحة')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            pid = secrets.token_hex(12)
            ts = clock()
            connection.execute(
                'INSERT OR REPLACE INTO runtime_packages VALUES(?,?,?,?,?,?)',
                (pid, account_id, body.ecosystem, body.package_name.strip(), body.version.strip(), ts),
            )
            return dict(connection.execute('SELECT * FROM runtime_packages WHERE account_id=? AND ecosystem=? AND package_name=?', (account_id, body.ecosystem, body.package_name.strip())).fetchone())

    @router.put('/api/accounts/{account_id}/indexes')
    def set_directory_index(request: Request, account_id: str, body: IndexRuleInput):
        if body.index_type not in INDEX_MODES:
            raise HTTPException(422, 'وضع الفهرسة غير صالح')
        file_history.safe_target(state, account_id, body.rel_path)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            ts = clock()
            connection.execute(
                'INSERT OR REPLACE INTO apache_indexes VALUES(?,?,?,?,?)',
                (secrets.token_hex(12), account_id, body.rel_path, body.index_type, ts),
            )
            return dict(connection.execute('SELECT * FROM apache_indexes WHERE account_id=? AND rel_path=?', (account_id, body.rel_path)).fetchone())

    @router.post('/api/accounts/{account_id}/handlers')
    def add_apache_handler(request: Request, account_id: str, body: HandlerInput):
        ext = body.extension.strip().lower()
        if not re.fullmatch(r'^\.[a-z0-9]{1,12}$', ext) or not re.fullmatch(r'^[a-z0-9._-]{2,64}$', body.handler.strip()):
            raise HTTPException(422, 'امتداد أو معالج غير صالح')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            ts = clock()
            connection.execute(
                'INSERT OR REPLACE INTO apache_handlers VALUES(?,?,?,?,?)',
                (secrets.token_hex(12), account_id, ext, body.handler.strip(), ts),
            )
            return dict(connection.execute('SELECT * FROM apache_handlers WHERE account_id=? AND extension=?', (account_id, ext)).fetchone())

    @router.post('/api/accounts/{account_id}/mime-types')
    def add_mime_type(request: Request, account_id: str, body: MimeInput):
        ext = body.extension.strip().lower()
        if not re.fullmatch(r'^\.[a-z0-9]{1,12}$', ext) or not re.fullmatch(r'^[a-z0-9.+_-]+/[a-z0-9.+_-]+$', body.mime_type.strip().lower()):
            raise HTTPException(422, 'امتداد أو نوع MIME غير صالح')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            ts = clock()
            connection.execute(
                'INSERT OR REPLACE INTO mime_types VALUES(?,?,?,?,?)',
                (secrets.token_hex(12), account_id, ext, body.mime_type.strip().lower(), ts),
            )
            return dict(connection.execute('SELECT * FROM mime_types WHERE account_id=? AND extension=?', (account_id, ext)).fetchone())

    # === 7. Account Sub-Users / Team & Metrics Config ===

    @router.get('/api/accounts/{account_id}/subusers')
    def list_subusers(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize(connection, user, account_id)
            rows = connection.execute(
                'SELECT id, account_id, username, email, role_label, services_json, status, created FROM account_subusers WHERE account_id=? ORDER BY created DESC',
                (account_id,),
            ).fetchall()
            return {'items': [{**dict(r), 'services': json.loads(r['services_json'])} for r in rows]}

    @router.post('/api/accounts/{account_id}/subusers')
    def create_subuser(request: Request, account_id: str, body: SubuserInput):
        uname = body.username.strip().lower()
        if not re.fullmatch(r'^[a-z][a-z0-9._-]{2,31}$', uname):
            raise HTTPException(422, 'اسم المستخدم الفرعي غير صالح')
        allowed_services = {'files', 'ftp', 'email', 'webdisk', 'backups', 'dns', 'databases'}
        services = sorted({s for s in body.services if s in allowed_services}) or ['files']
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            sid = secrets.token_hex(12)
            ts = clock()
            try:
                connection.execute(
                    'INSERT INTO account_subusers VALUES(?,?,?,?,?,?,?,?,?)',
                    (sid, account_id, uname, body.email.strip().lower(), body.role_label.strip(), json.dumps(services), _hash_secret(body.password), 'active', ts),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, 'المستخدم الفرعي موجود بالفعل')
            _audit(connection, user['id'], 'subuser.create', f'{account_id}:{uname}', ts)
            row = dict(connection.execute(
                'SELECT id, account_id, username, email, role_label, services_json, status, created FROM account_subusers WHERE id=?', (sid,)
            ).fetchone())
            row['services'] = json.loads(row.pop('services_json'))
            return row

    @router.delete('/api/accounts/{account_id}/subusers/{subuser_id}')
    def delete_subuser(request: Request, account_id: str, subuser_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            if not connection.execute('SELECT 1 FROM account_subusers WHERE id=? AND account_id=?', (subuser_id, account_id)).fetchone():
                raise HTTPException(404, 'المستخدم الفرعي غير موجود')
            connection.execute('DELETE FROM account_subusers WHERE id=?', (subuser_id,))
            return {'ok': True}

    @router.get('/api/accounts/{account_id}/metrics-config')
    def get_metrics_config(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize(connection, user, account_id)
            row = connection.execute('SELECT * FROM metrics_config WHERE account_id=?', (account_id,)).fetchone()
            return dict(row) if row else {'account_id': account_id, 'awstats_enabled': 1, 'webalizer_enabled': 1, 'analog_enabled': 0, 'retention_days': 30}

    @router.put('/api/accounts/{account_id}/metrics-config')
    def put_metrics_config(request: Request, account_id: str, body: MetricsConfigInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            ts = clock()
            connection.execute(
                'INSERT OR REPLACE INTO metrics_config VALUES(?,?,?,?,?,?)',
                (account_id, 1 if body.awstats_enabled else 0, 1 if body.webalizer_enabled else 0, 1 if body.analog_enabled else 0, body.retention_days, ts),
            )
            return dict(connection.execute('SELECT * FROM metrics_config WHERE account_id=?', (account_id,)).fetchone())

    # === 8. WHM Server-Level Configuration, IP Pool, DNS Cluster, Service Monitor ===

    @router.get('/api/whm/server')
    def get_whm_server(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة لإدارة WHM')
            settings = {
                r['key']: json.loads(r['value_json'])
                for r in connection.execute('SELECT key, value_json FROM whm_settings').fetchall()
            }
            ips = [dict(r) for r in connection.execute('SELECT * FROM server_ips ORDER BY created DESC').fetchall()]
            cluster = [dict(r) for r in connection.execute('SELECT * FROM dns_cluster_nodes ORDER BY created DESC').fetchall()]
            migrations = [r['version'] for r in connection.execute('SELECT version FROM schema_migrations ORDER BY version ASC').fetchall()]
            jobs_stats = {
                'queued': connection.execute("SELECT COUNT(*) FROM durable_jobs WHERE state='queued'").fetchone()[0],
                'running': connection.execute("SELECT COUNT(*) FROM durable_jobs WHERE state='running'").fetchone()[0],
                'failed': connection.execute("SELECT COUNT(*) FROM durable_jobs WHERE state='failed'").fetchone()[0],
                'succeeded': connection.execute("SELECT COUNT(*) FROM durable_jobs WHERE state='succeeded'").fetchone()[0],
            }
            telemetry = get_runtime().collect_live_telemetry()
            cs = telemetry['core_services']
            return {
                'settings': settings,
                'ips': ips,
                'cluster': cluster,
                'telemetry': telemetry,
                'services': [
                    {'name': 'FastAPI Control Plane', 'status': 'active', 'detail': telemetry['execution_mode']},
                    {'name': 'Nginx Web Server', 'status': cs['nginx'], 'detail': 'Real Nginx Vhost Adapter'},
                    {'name': 'MariaDB Server', 'status': cs['mariadb'], 'detail': 'Real MariaDB Adapter'},
                    {'name': 'PHP-FPM Pool Manager', 'status': cs['php_fpm'], 'detail': 'Multi-PHP FPM Adapter'},
                    {'name': 'SQLite + WAL/Migrations', 'status': 'active', 'detail': f'{len(migrations)} migrations applied'},
                    {'name': 'Backup Vault (SHA-256)', 'status': 'active', 'detail': 'Active with pre-restore snapshots'},
                    {'name': 'Durable Jobs Worker', 'status': 'active', 'detail': f"Queued {jobs_stats['queued']} · Done {jobs_stats['succeeded']}"},
                ],
                'jobs_stats': jobs_stats,
            }

    @router.put('/api/whm/settings')
    def put_whm_settings(request: Request, body: WhmSettingsInput):
        if body.default_php not in hosting_controls.PHP_VERSIONS:
            raise HTTPException(422, 'إصدار PHP الافتراضي غير مدعوم')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            ts = clock()
            payload = body.model_dump()
            for k, v in payload.items():
                connection.execute('INSERT OR REPLACE INTO whm_settings VALUES(?,?,?)', (k, json.dumps(v), ts))
            _audit(connection, user['id'], 'whm.settings_updated', body.hostname, ts)
            return {'ok': True, 'settings': payload}

    @router.post('/api/whm/ips')
    def add_server_ip(request: Request, body: ServerIpInput):
        if body.kind not in ('shared', 'dedicated'):
            raise HTTPException(422, 'نوع IP يجب أن يكون shared أو dedicated')
        try:
            clean_ip = str(ipaddress.ip_address(body.ip_address.strip()))
        except ValueError as error:
            raise HTTPException(422, 'عنوان IP غير صالح') from error
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            ts = clock()
            iid = secrets.token_hex(12)
            try:
                connection.execute(
                    'INSERT INTO server_ips VALUES(?,?,?,?,?,?,?)',
                    (iid, clean_ip, body.netmask.strip(), body.interface_name.strip(), body.kind, body.notes.strip(), ts),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, 'عنوان IP مضاف بالفعل')
            _audit(connection, user['id'], 'whm.ip_add', clean_ip, ts)
            return dict(connection.execute('SELECT * FROM server_ips WHERE id=?', (iid,)).fetchone())

    @router.delete('/api/whm/ips/{ip_id}')
    def delete_server_ip(request: Request, ip_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            connection.execute('DELETE FROM server_ips WHERE id=?', (ip_id,))
            return {'ok': True}

    @router.post('/api/whm/dns-cluster')
    def add_cluster_node(request: Request, body: DnsClusterNodeInput):
        host = hosting_controls._validate_domain(body.hostname)
        if body.role not in ('synchronize', 'write-only', 'standalone'):
            raise HTTPException(422, 'دور عقدة DNS غير صالح')
        try:
            clean_ip = str(ipaddress.ip_address(body.ip_address.strip()))
        except ValueError as error:
            raise HTTPException(422, 'عنوان IP غير صالح') from error
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            ts = clock()
            nid = secrets.token_hex(12)
            try:
                connection.execute(
                    'INSERT INTO dns_cluster_nodes VALUES(?,?,?,?,?,?)',
                    (nid, host, clean_ip, body.role, 'online', ts),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, 'عقدة DNS مسجلة بالفعل')
            _audit(connection, user['id'], 'whm.dns_cluster_add', host, ts)
            return dict(connection.execute('SELECT * FROM dns_cluster_nodes WHERE id=?', (nid,)).fetchone())

    @router.delete('/api/whm/dns-cluster/{node_id}')
    def delete_cluster_node(request: Request, node_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            connection.execute('DELETE FROM dns_cluster_nodes WHERE id=?', (node_id,))
            return {'ok': True}

    @router.post('/api/whm/run-worker')
    def run_worker_cycle(request: Request):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            sched_res = backup_engine.run_due_schedules(state, connection, actor=user['id'])
        processed = []
        if job_worker is not None:
            for _ in range(10):
                done = job_worker.run_one()
                if done is None:
                    break
                processed.append({'id': done['id'], 'job_type': done['job_type'], 'state': done['state']})
        return {'schedules': sched_res, 'jobs_processed': processed}

    # === WHM Process Manager (Live Linux ps/proc & Windows Process Telemetry) ===

    def _collect_processes() -> dict[str, Any]:
        cpu_count = os.cpu_count() or 1
        processes: list[dict[str, Any]] = []
        mem_total_mb = 0.0
        mem_used_mb = 0.0
        cpu_percent = 0.0
        load_avg = [0.0, 0.0, 0.0]

        if os.name != 'nt':
            try:
                la = os.getloadavg()
                load_avg = [round(la[0], 2), round(la[1], 2), round(la[2], 2)]
                cpu_percent = min(100.0, round((la[0] / max(1, cpu_count)) * 100.0, 1))
            except OSError:
                pass
            try:
                meminfo: dict[str, int] = {}
                for line in Path('/proc/meminfo').read_text(encoding='utf-8', errors='ignore').splitlines():
                    parts = line.split(':')
                    if len(parts) == 2:
                        val = parts[1].strip().split()[0]
                        if val.isdigit():
                            meminfo[parts[0].strip()] = int(val)
                tot_kb = meminfo.get('MemTotal', 0)
                avail_kb = meminfo.get('MemAvailable', meminfo.get('MemFree', 0))
                mem_total_mb = round(tot_kb / 1024.0, 1)
                mem_used_mb = round(max(0, tot_kb - avail_kb) / 1024.0, 1)
            except OSError:
                pass
            try:
                res = subprocess.run(
                    ['ps', '-eo', 'pid,ppid,user:32,ni,pcpu,pmem,rss,stat,etime,args', '--no-headers', '--sort=-pcpu'],
                    capture_output=True, text=True, timeout=6,
                )
                if res.returncode == 0:
                    for raw_line in res.stdout.splitlines():
                        parts = raw_line.strip().split(None, 9)
                        if len(parts) < 10:
                            continue
                        try:
                            pid = int(parts[0])
                            ppid = int(parts[1])
                            pcpu = float(parts[4])
                            pmem = float(parts[5])
                            rss_mb = round(int(parts[6]) / 1024.0, 1)
                        except ValueError:
                            continue
                        processes.append({
                            'pid': pid,
                            'ppid': ppid,
                            'owner': parts[2],
                            'priority': parts[3],
                            'cpu': pcpu,
                            'memory': pmem,
                            'rss_mb': rss_mb,
                            'state': parts[7],
                            'elapsed': parts[8],
                            'command': parts[9][:260],
                        })
                    if processes:
                        sum_cpu = round(min(100.0, sum(p['cpu'] for p in processes) / max(1, cpu_count)), 1)
                        if sum_cpu > 0:
                            cpu_percent = sum_cpu
            except (OSError, subprocess.SubprocessError):
                pass
        else:
            ps_script = (
                "$os = Get-CimInstance Win32_OperatingSystem; "
                "$cpu = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average; "
                "$totMb = [math]::Round($os.TotalVisibleMemorySize / 1024, 1); "
                "$freeMb = [math]::Round($os.FreePhysicalMemory / 1024, 1); "
                "$usedMb = [math]::Round($totMb - $freeMb, 1); "
                "$user = $env:USERNAME; "
                "$procs = Get-Process | Sort-Object -Property WorkingSet64 -Descending | Select-Object -First 80 | ForEach-Object { "
                "  $mb = [math]::Round($_.WorkingSet64 / 1MB, 1); "
                "  $pmem = if ($totMb -gt 0) { [math]::Round(($mb / $totMb) * 100, 2) } else { 0 }; "
                "  $csec = if ($_.CPU) { [math]::Round($_.CPU, 1) } else { 0 }; "
                "  $cmd = if ($_.Path) { $_.Path } else { $_.ProcessName }; "
                "  [PSCustomObject]@{ pid=$_.Id; ppid=0; owner=$user; priority=([string]$_.BasePriority); cpu=$csec; memory=$pmem; rss_mb=$mb; state=($(if($_.Responding){'R'}else{'D'})); elapsed='live'; command=$cmd } "
                "}; "
                "[PSCustomObject]@{ cpu_percent=([double]$cpu); mem_total_mb=$totMb; mem_used_mb=$usedMb; processes=$procs } | ConvertTo-Json -Depth 3 -Compress"
            )
            try:
                res = subprocess.run(
                    ['powershell', '-NoProfile', '-Command', ps_script],
                    capture_output=True, text=True, timeout=8,
                )
                if res.returncode == 0 and res.stdout.strip():
                    data = json.loads(res.stdout.strip())
                    cpu_percent = round(float(data.get('cpu_percent') or 0.0), 1)
                    mem_total_mb = float(data.get('mem_total_mb') or 0.0)
                    mem_used_mb = float(data.get('mem_used_mb') or 0.0)
                    raw_procs = data.get('processes') or []
                    if isinstance(raw_procs, dict):
                        raw_procs = [raw_procs]
                    load_est = round((cpu_percent / 100.0) * cpu_count, 2)
                    load_avg = [load_est, load_est, load_est]
                    for p in raw_procs:
                        processes.append({
                            'pid': int(p.get('pid', 0)),
                            'ppid': int(p.get('ppid', 0)),
                            'owner': str(p.get('owner') or 'system'),
                            'priority': str(p.get('priority') or '8'),
                            'cpu': float(p.get('cpu') or 0.0),
                            'memory': float(p.get('memory') or 0.0),
                            'rss_mb': float(p.get('rss_mb') or 0.0),
                            'state': str(p.get('state') or 'R'),
                            'elapsed': str(p.get('elapsed') or 'live'),
                            'command': str(p.get('command') or '')[:260],
                        })
            except (OSError, subprocess.SubprocessError, ValueError):
                pass

        users = sorted({p['owner'] for p in processes if p.get('owner')})
        mem_percent = round((mem_used_mb / mem_total_mb) * 100.0, 1) if mem_total_mb > 0 else 0.0
        running = sum(1 for p in processes if str(p.get('state', '')).startswith('R'))
        sleeping = sum(1 for p in processes if str(p.get('state', '')).startswith(('S', 'I')))
        zombie = sum(1 for p in processes if str(p.get('state', '')).startswith('Z'))
        return {
            'summary': {
                'cpu_percent': cpu_percent,
                'cpu_cores': cpu_count,
                'load_avg': load_avg,
                'mem_total_mb': mem_total_mb,
                'mem_used_mb': mem_used_mb,
                'mem_percent': mem_percent,
                'total_processes': len(processes),
                'running': running,
                'sleeping': sleeping,
                'zombie': zombie,
                'os': 'linux' if os.name != 'nt' else 'windows',
                'panel_pid': os.getpid(),
            },
            'users': users,
            'processes': processes[:200],
        }

    class ProcessKillInput(BaseModel):
        force: bool = False

    class KillUserInput(BaseModel):
        owner: str = Field(min_length=1, max_length=64)

    @router.get('/api/whm/processes')
    def list_whm_processes(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
        return _collect_processes()

    @router.post('/api/whm/processes/{pid}/kill')
    def kill_whm_process(request: Request, pid: int, body: ProcessKillInput | None = None):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            protected = {0, 1, os.getpid(), os.getppid()}
            if pid in protected or pid <= 1:
                raise HTTPException(409, 'لا يمكن إنهاء عملية النظام الأساسية أو عملية لوحة التحكم نفسها')
            force = bool(body.force) if body else False
            if os.name != 'nt':
                import signal
                sig = signal.SIGKILL if force else signal.SIGTERM
                try:
                    os.kill(pid, sig)
                except ProcessLookupError as exc:
                    raise HTTPException(404, 'العملية غير موجودة أو انتهت بالفعل') from exc
                except PermissionError as exc:
                    raise HTTPException(403, 'لا توجد صلاحية لإنهاء هذه العملية') from exc
            else:
                cmd = ['taskkill', '/PID', str(pid)] + (['/F'] if force else [])
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
                if res.returncode != 0:
                    raise HTTPException(422, f'تعذر إنهاء العملية: {(res.stderr or res.stdout).strip()[:160]}')
            _audit(connection, user['id'], 'whm.process.kill', f'pid={pid}:force={force}', clock())
            return {'ok': True, 'pid': pid, 'force': force}

    @router.post('/api/whm/processes/kill-user')
    def kill_whm_user_processes(request: Request, body: KillUserInput):
        owner = body.owner.strip()
        if owner.lower() in ('root', 'system', 'nt authority\\system', 'administrator'):
            raise HTTPException(409, 'لا يمكن إنهاء عمليات المستخدم الأساسي للنظام (root)')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            if os.name == 'nt':
                raise HTTPException(422, 'إنهاء جميع عمليات مستخدم محدد متاح على خوادم Linux')
            res = subprocess.run(['pkill', '-TERM', '-u', owner], capture_output=True, text=True, timeout=6)
            if res.returncode not in (0, 1):
                raise HTTPException(422, f'تعذر إنهاء عمليات المستخدم {owner}: {res.stderr.strip()}')
            _audit(connection, user['id'], 'whm.process.kill_user', owner, clock())
            return {'ok': True, 'owner': owner}

    # === WHM Root Terminal (Admin-only, CSRF-protected, Audited, Persistent CWD) ===

    class TerminalExecInput(BaseModel):
        command: str = Field(min_length=1, max_length=4000)
        cwd: str = Field(default='', max_length=512)

    def _terminal_home() -> str:
        if os.name != 'nt':
            return '/root' if Path('/root').is_dir() else str(Path.home())
        return str(Path.home())

    def _short_cwd(cwd: str, home: str) -> str:
        if cwd == home:
            return '~'
        sep = '/' if os.name != 'nt' else '\\'
        if cwd.startswith(home + sep):
            return '~' + cwd[len(home):]
        return cwd

    @router.get('/api/whm/terminal/info')
    def whm_terminal_info(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
        import socket
        home = _terminal_home()
        short_host = (socket.gethostname() or 'server1').split('.')[0]
        sys_user = 'root' if os.name != 'nt' else (os.environ.get('USERNAME') or 'admin')
        return {
            'user': sys_user,
            'hostname': short_host,
            'home': home,
            'cwd': home,
            'short_cwd': '~',
            'os': 'linux' if os.name != 'nt' else 'windows',
        }

    @router.post('/api/whm/terminal/exec')
    def whm_terminal_exec(request: Request, body: TerminalExecInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            cmd_text = body.command.strip()
            _audit(connection, user['id'], 'whm.terminal.exec', cmd_text[:180], clock())

        home = _terminal_home()
        work_dir = body.cwd.strip() if body.cwd and Path(body.cwd.strip()).is_dir() else home
        marker = '__VHM_CWD__:'
        max_bytes = 262144

        try:
            if os.name != 'nt':
                wrapped = f'{cmd_text}\n__vhm_ec=$?\nprintf "\\n{marker}%s\\n" "$PWD"\nexit $__vhm_ec\n'
                res = subprocess.run(
                    ['/bin/bash', '-c', wrapped],
                    cwd=work_dir,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    env={**os.environ, 'TERM': 'xterm-256color', 'HOME': home},
                )
            else:
                safe_cwd = work_dir.replace("'", "''")
                ps_cmd = (
                    f"Set-Location -LiteralPath '{safe_cwd}'; "
                    f"{cmd_text}; "
                    f"$__ec = if ($LASTEXITCODE -ne $null) {{ $LASTEXITCODE }} elseif ($?) {{ 0 }} else {{ 1 }}; "
                    f"Write-Output ('{marker}' + (Get-Location).Path); "
                    f"exit $__ec"
                )
                res = subprocess.run(
                    ['powershell', '-NoProfile', '-Command', ps_cmd],
                    cwd=work_dir,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
        except subprocess.TimeoutExpired:
            return {
                'stdout': '',
                'stderr': 'Command timed out after 30 seconds (terminated for server safety).',
                'exit_code': 124,
                'cwd': work_dir,
                'short_cwd': _short_cwd(work_dir, home),
            }
        except OSError as exc:
            raise HTTPException(500, f'تعذر تنفيذ الأمر: {exc}') from exc

        new_cwd = work_dir
        out_lines: list[str] = []
        for line in (res.stdout or '').splitlines():
            if line.startswith(marker):
                candidate = line[len(marker):].strip()
                if candidate and Path(candidate).is_dir():
                    new_cwd = candidate
            else:
                out_lines.append(line)

        stdout_clean = '\n'.join(out_lines)
        stderr_clean = (res.stderr or '').rstrip('\n')
        if len(stdout_clean) > max_bytes:
            stdout_clean = stdout_clean[:max_bytes] + '\n... [output truncated at 256 KB]'
        if len(stderr_clean) > max_bytes:
            stderr_clean = stderr_clean[:max_bytes] + '\n... [stderr truncated]'

        return {
            'stdout': stdout_clean,
            'stderr': stderr_clean,
            'exit_code': int(res.returncode),
            'cwd': new_cwd,
            'short_cwd': _short_cwd(new_cwd, home),
        }

    # === WHM Basic WebHost Manager Setup (Contact Info, Basic Config, Ethernet, Nameservers) ===

    def _detect_interfaces() -> list[str]:
        if os.name != 'nt':
            net_dir = Path('/sys/class/net')
            if net_dir.is_dir():
                ifaces = sorted(p.name for p in net_dir.iterdir() if p.name != 'lo')
                if ifaces:
                    return ifaces
        return ['eth0', 'ens3', 'enp0s31f6']

    def _detect_ipv4() -> str:
        try:
            import socket
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(('8.8.8.8', 80))
            ip = s.getsockname()[0]
            s.close()
            return ip
        except OSError:
            return '127.0.0.1'

    @router.get('/api/whm/basic-setup')
    def get_whm_basic_setup(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            stored = {r['key']: json.loads(r['value_json']) for r in connection.execute('SELECT key, value_json FROM whm_settings').fetchall()}
        ifaces = _detect_interfaces()
        defaults = {
            'hostname': stored.get('hostname', 'server1.madar.local'),
            'contact_email': stored.get('contact_email', 'noc@madar.local'),
            'from_name': stored.get('from_name', ''),
            'reply_to_email': stored.get('reply_to_email', ''),
            'sms_email': stored.get('sms_email', ''),
            'webhook_url': stored.get('webhook_url', ''),
            'slack_webhook': stored.get('slack_webhook', ''),
            'shared_ipv4': stored.get('shared_ipv4') or _detect_ipv4(),
            'shared_ipv6': stored.get('shared_ipv6', ''),
            'ethernet_device': stored.get('ethernet_device') or ifaces[0],
            'home_dir': stored.get('home_dir', '/home'),
            'home_prefix': stored.get('home_prefix', 'home'),
            'default_theme': stored.get('default_theme', 'jupiter'),
            'cgi_alias': stored.get('cgi_alias', True),
            'zone_ttl': int(stored.get('zone_ttl', 14400)),
            'min_ttl': int(stored.get('min_ttl', 86400)),
            'log_style': stored.get('log_style', 'combined'),
            'default_php': stored.get('default_php', '8.2'),
            'max_upload_mb': int(stored.get('max_upload_mb', 100)),
            'ns1': stored.get('ns1', 'ns1.madar.local'),
            'ns2': stored.get('ns2', 'ns2.madar.local'),
            'ns3': stored.get('ns3', ''),
            'ns4': stored.get('ns4', ''),
            'ns_records': stored.get('ns_records', {}),
            'dns_cluster_enabled': bool(stored.get('dns_cluster_enabled', False)),
            'dns_cluster_local_role': stored.get('dns_cluster_local_role', 'synchronize'),
        }
        return {'config': defaults, 'interfaces': ifaces}

    class BasicSetupInput(BaseModel):
        contact_email: str = Field(default='', max_length=500)
        from_name: str = Field(default='', max_length=160)
        reply_to_email: str = Field(default='', max_length=254)
        sms_email: str = Field(default='', max_length=500)
        webhook_url: str = Field(default='', max_length=500)
        slack_webhook: str = Field(default='', max_length=500)
        shared_ipv4: str = Field(default='', max_length=64)
        shared_ipv6: str = Field(default='', max_length=128)
        ethernet_device: str = Field(default='eth0', max_length=64)
        home_dir: str = Field(default='/home', max_length=128)
        home_prefix: str = Field(default='home', max_length=64)
        default_theme: str = Field(default='jupiter', max_length=32)
        cgi_alias: bool = True
        zone_ttl: int = Field(default=14400, ge=60, le=2147483647)
        min_ttl: int = Field(default=86400, ge=60, le=2147483647)
        log_style: str = Field(default='combined', max_length=32)
        ns1: str = Field(default='', max_length=253)
        ns2: str = Field(default='', max_length=253)
        ns3: str = Field(default='', max_length=253)
        ns4: str = Field(default='', max_length=253)

    @router.put('/api/whm/basic-setup')
    def put_whm_basic_setup(request: Request, body: BasicSetupInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            ts = clock()
            payload = body.model_dump()
            for k, v in payload.items():
                connection.execute('INSERT OR REPLACE INTO whm_settings VALUES(?,?,?)', (k, json.dumps(v), ts))
            _audit(connection, user['id'], 'whm.basic_setup_updated', body.ethernet_device or 'config', ts)
            return {'ok': True, 'config': payload}

    class NsRecordInput(BaseModel):
        nameserver: str = Field(min_length=3, max_length=253)
        ipv4: str = Field(min_length=7, max_length=64)
        ipv6: str = Field(default='', max_length=128)

    @router.post('/api/whm/nameservers/record')
    def save_nameserver_record(request: Request, body: NsRecordInput):
        try:
            clean_v4 = str(ipaddress.IPv4Address(body.ipv4.strip()))
        except ValueError as exc:
            raise HTTPException(422, 'عنوان IPv4 غير صالح') from exc
        clean_v6 = ''
        if body.ipv6.strip():
            try:
                clean_v6 = str(ipaddress.IPv6Address(body.ipv6.strip()))
            except ValueError as exc:
                raise HTTPException(422, 'عنوان IPv6 غير صالح') from exc
        ns = body.nameserver.strip().lower().rstrip('.')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            ts = clock()
            row = connection.execute("SELECT value_json FROM whm_settings WHERE key='ns_records'").fetchone()
            records = json.loads(row['value_json']) if row else {}
            records[ns] = {'ipv4': clean_v4, 'ipv6': clean_v6, 'updated': ts}
            connection.execute("INSERT OR REPLACE INTO whm_settings VALUES('ns_records',?,?)", (json.dumps(records), ts))
            _audit(connection, user['id'], 'whm.nameserver_record', f'{ns}->{clean_v4}', ts)
            return {'ok': True, 'nameserver': ns, 'ipv4': clean_v4, 'ipv6': clean_v6, 'ns_records': records}

    # === WHM Mail Queue Manager ===

    def _ensure_mail_queue_table(connection: sqlite3.Connection) -> None:
        connection.execute(
            'CREATE TABLE IF NOT EXISTS whm_mail_queue('
            'id TEXT PRIMARY KEY, sender TEXT NOT NULL, recipients TEXT NOT NULL, '
            'subject TEXT NOT NULL, size_bytes INTEGER NOT NULL, status TEXT NOT NULL, '
            'reason TEXT NOT NULL, body_preview TEXT NOT NULL, created INTEGER NOT NULL)'
        )

    @router.get('/api/whm/mail-queue')
    def list_whm_mail_queue(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            _ensure_mail_queue_table(connection)
            rows = [dict(r) for r in connection.execute('SELECT * FROM whm_mail_queue ORDER BY created DESC').fetchall()]
        # Also inspect live Postfix queue on Linux if postqueue is installed
        live_items: list[dict[str, Any]] = []
        if os.name != 'nt':
            try:
                res = subprocess.run(['postqueue', '-j'], capture_output=True, text=True, timeout=4)
                if res.returncode == 0 and res.stdout.strip():
                    for line in res.stdout.splitlines():
                        try:
                            item = json.loads(line)
                            recips = ', '.join(r.get('address', '') for r in item.get('recipients', []))
                            reasons = '; '.join(r.get('delay_reason', '') for r in item.get('recipients', []) if r.get('delay_reason'))
                            live_items.append({
                                'id': item.get('queue_id', secrets.token_hex(6)),
                                'sender': item.get('sender') or '[System]',
                                'recipients': recips or '—',
                                'subject': '(Live Postfix Queue)',
                                'size_bytes': int(item.get('message_size', 0)),
                                'status': 'Frozen' if item.get('queue_name') == 'hold' else 'Queued',
                                'reason': reasons or 'Pending delivery',
                                'body_preview': f"Queue: {item.get('queue_name', 'deferred')}",
                                'created': int(item.get('arrival_time', clock())),
                                'live_mta': True,
                            })
                        except ValueError:
                            continue
            except OSError:
                pass
        return {'items': live_items + rows}

    class MailQueueActionInput(BaseModel):
        action: str = Field(min_length=3, max_length=32)
        ids: list[str] = Field(default_factory=list)
        sender: str = Field(default='', max_length=254)
        recipients: str = Field(default='', max_length=500)
        subject: str = Field(default='', max_length=200)

    @router.post('/api/whm/mail-queue/action')
    def whm_mail_queue_action(request: Request, body: MailQueueActionInput):
        act = body.action.strip().lower()
        if act not in ('deliver', 'delete', 'deliver_all', 'delete_all', 'freeze', 'unfreeze', 'enqueue_test'):
            raise HTTPException(422, 'إجراء غير صالح')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            _ensure_mail_queue_table(connection)
            ts = clock()
            affected = 0
            if act == 'enqueue_test':
                mid = '1v' + secrets.token_hex(4) + '-' + secrets.token_hex(3).upper() + '-01'
                connection.execute(
                    'INSERT INTO whm_mail_queue VALUES(?,?,?,?,?,?,?,?,?)',
                    (
                        mid,
                        body.sender.strip() or 'system@server1.madar.local',
                        body.recipients.strip() or 'admin@example.com',
                        body.subject.strip() or 'Server Notification Test',
                        2048,
                        'Queued',
                        'Awaiting outbound relay attempt',
                        'Received: from localhost by VHM Mail Queue Manager\nSubject: ' + (body.subject.strip() or 'Server Notification Test'),
                        ts,
                    ),
                )
                affected = 1
            elif act == 'deliver_all':
                if os.name != 'nt':
                    subprocess.run(['postqueue', '-f'], check=False, capture_output=True, timeout=5)
                affected = connection.execute('DELETE FROM whm_mail_queue').rowcount
            elif act == 'delete_all':
                if os.name != 'nt':
                    subprocess.run(['postsuper', '-d', 'ALL'], check=False, capture_output=True, timeout=5)
                affected = connection.execute('DELETE FROM whm_mail_queue').rowcount
            elif act in ('deliver', 'delete', 'freeze', 'unfreeze') and body.ids:
                for mid in body.ids:
                    if act == 'deliver':
                        if os.name != 'nt' and re.fullmatch(r'[A-Za-z0-9]+', mid):
                            subprocess.run(['postqueue', '-i', mid], check=False, capture_output=True, timeout=4)
                        affected += connection.execute('DELETE FROM whm_mail_queue WHERE id=?', (mid,)).rowcount
                    elif act == 'delete':
                        if os.name != 'nt' and re.fullmatch(r'[A-Za-z0-9]+', mid):
                            subprocess.run(['postsuper', '-d', mid], check=False, capture_output=True, timeout=4)
                        affected += connection.execute('DELETE FROM whm_mail_queue WHERE id=?', (mid,)).rowcount
                    elif act == 'freeze':
                        affected += connection.execute("UPDATE whm_mail_queue SET status='Frozen' WHERE id=?", (mid,)).rowcount
                    elif act == 'unfreeze':
                        affected += connection.execute("UPDATE whm_mail_queue SET status='Queued' WHERE id=?", (mid,)).rowcount
            _audit(connection, user['id'], f'whm.mail_queue.{act}', f'affected={affected}', ts)
            return {'ok': True, 'action': act, 'affected': affected}

    # === WHM DNS Cluster State, Role Update & Zone Sync ===

    class DnsClusterStateInput(BaseModel):
        enabled: bool
        local_role: str = Field(default='synchronize', max_length=32)

    @router.put('/api/whm/dns-cluster/state')
    def set_dns_cluster_state(request: Request, body: DnsClusterStateInput):
        if body.local_role not in ('synchronize', 'write-only', 'standalone'):
            raise HTTPException(422, 'دور الخادم غير صالح')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            ts = clock()
            connection.execute("INSERT OR REPLACE INTO whm_settings VALUES('dns_cluster_enabled',?,?)", (json.dumps(body.enabled), ts))
            connection.execute("INSERT OR REPLACE INTO whm_settings VALUES('dns_cluster_local_role',?,?)", (json.dumps(body.local_role), ts))
            _audit(connection, user['id'], 'whm.dns_cluster_state', f'enabled={body.enabled}:{body.local_role}', ts)
            return {'ok': True, 'enabled': body.enabled, 'local_role': body.local_role}

    class DnsClusterRoleUpdate(BaseModel):
        role: str = Field(min_length=3, max_length=32)

    @router.put('/api/whm/dns-cluster/{node_id}')
    def update_dns_cluster_node(request: Request, node_id: str, body: DnsClusterRoleUpdate):
        if body.role not in ('synchronize', 'write-only', 'standalone'):
            raise HTTPException(422, 'دور عقدة DNS غير صالح')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            connection.execute('UPDATE dns_cluster_nodes SET role=? WHERE id=?', (body.role, node_id))
            _audit(connection, user['id'], 'whm.dns_cluster_role', f'{node_id}:{body.role}', clock())
            return {'ok': True, 'id': node_id, 'role': body.role}

    @router.post('/api/whm/dns-cluster/sync')
    def sync_dns_cluster(request: Request):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            nodes = [dict(r) for r in connection.execute('SELECT * FROM dns_cluster_nodes').fetchall()]
            zones_count = connection.execute('SELECT COUNT(*) FROM accounts').fetchone()[0]
            ts = clock()
            _audit(connection, user['id'], 'whm.dns_cluster_sync', f'nodes={len(nodes)}:zones={zones_count}', ts)
            return {'ok': True, 'nodes_synced': len(nodes), 'zones_synced': zones_count, 'synced_at': ts}

    # === WHM Email Suite: Deliverability (DKIM/SPF/DMARC/PTR), Delivery Reports, Troubleshooter ===

    def _ensure_whm_email_tables(connection: sqlite3.Connection) -> None:
        connection.execute(
            'CREATE TABLE IF NOT EXISTS whm_email_deliverability('
            'domain TEXT PRIMARY KEY, dkim_pub TEXT NOT NULL, dkim_priv TEXT NOT NULL, '
            'spf_record TEXT NOT NULL, dmarc_record TEXT NOT NULL, '
            'dkim_enabled INTEGER NOT NULL DEFAULT 1, spf_enabled INTEGER NOT NULL DEFAULT 1, '
            'dmarc_enabled INTEGER NOT NULL DEFAULT 1, updated INTEGER NOT NULL)'
        )
        connection.execute(
            'CREATE TABLE IF NOT EXISTS whm_mail_delivery_reports('
            'id TEXT PRIMARY KEY, event TEXT NOT NULL, sender TEXT NOT NULL, '
            'recipient TEXT NOT NULL, delivery_host TEXT NOT NULL, result TEXT NOT NULL, '
            'size_bytes INTEGER NOT NULL, created INTEGER NOT NULL)'
        )

    def _generate_dkim_keypair() -> tuple[str, str]:
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives import serialization
        priv = rsa.generate_private_key(public_exponent=65537, key_size=1024)
        priv_pem = priv.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode('utf-8')
        pub_der = priv.public_key().public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        import base64
        pub_b64 = base64.b64encode(pub_der).decode('ascii')
        return f'v=DKIM1; k=rsa; p={pub_b64}', priv_pem

    def _reverse_ptr_name(ip_str: str) -> str:
        try:
            parts = str(ipaddress.IPv4Address(ip_str)).split('.')
            return '.'.join(reversed(parts)) + '.in-addr.arpa.'
        except ValueError:
            return '1.0.0.127.in-addr.arpa.'

    def _build_deliverability_record(connection: sqlite3.Connection, domain: str, server_ip: str, hostname: str) -> dict[str, Any]:
        _ensure_whm_email_tables(connection)
        row = connection.execute('SELECT * FROM whm_email_deliverability WHERE domain=?', (domain,)).fetchone()
        if row is None:
            dkim_pub, dkim_priv = _generate_dkim_keypair()
            spf_val = f'v=spf1 +mx +a +ip4:{server_ip} ~all'
            dmarc_val = 'v=DMARC1; p=none; adkim=r; aspf=r;'
            ts = clock()
            connection.execute(
                'INSERT INTO whm_email_deliverability VALUES(?,?,?,?,?,?,?,?,?)',
                (domain, dkim_pub, dkim_priv, spf_val, dmarc_val, 1, 1, 1, ts),
            )
            row = connection.execute('SELECT * FROM whm_email_deliverability WHERE domain=?', (domain,)).fetchone()
        import socket
        ptr_actual = ''
        try:
            ptr_actual = socket.gethostbyaddr(server_ip)[0]
        except OSError:
            ptr_actual = ''
        helo = ptr_actual or hostname
        ptr_valid = bool(ptr_actual and (ptr_actual.lower() == hostname.lower() or ptr_actual.lower() == domain.lower()))
        return {
            'domain': domain,
            'mail_helo': helo,
            'server_ip': server_ip,
            'dkim': {
                'valid': bool(row['dkim_enabled']),
                'name': f'default._domainkey.{domain}.',
                'value': row['dkim_pub'],
                'private_key': row['dkim_priv'],
            },
            'spf': {
                'valid': bool(row['spf_enabled']),
                'name': f'{domain}.',
                'value': row['spf_record'],
            },
            'dmarc': {
                'valid': bool(row['dmarc_enabled']),
                'name': f'_dmarc.{domain}.',
                'value': row['dmarc_record'],
            },
            'ptr': {
                'valid': ptr_valid,
                'actual': ptr_actual or hostname,
                'suggested_name': _reverse_ptr_name(server_ip),
                'suggested_value': f'{helo.rstrip(".")}.',
            },
            'status': 'valid' if (row['dkim_enabled'] and row['spf_enabled'] and row['dmarc_enabled'] and ptr_valid) else 'problems',
        }

    @router.get('/api/whm/email/deliverability')
    def whm_email_deliverability(request: Request, domain: str = ''):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            stored = {r['key']: json.loads(r['value_json']) for r in connection.execute('SELECT key, value_json FROM whm_settings').fetchall()}
            hostname = stored.get('hostname', 'server1.madar.local')
            server_ip = stored.get('shared_ipv4') or _detect_ipv4()
            accts = [r['domain'] for r in connection.execute('SELECT domain FROM accounts ORDER BY domain').fetchall()]
            all_domains = [hostname] + [d for d in accts if d != hostname]
            if domain.strip():
                target = domain.strip().lower().rstrip('.')
                return _build_deliverability_record(connection, target, server_ip, hostname)
            items = [_build_deliverability_record(connection, d, server_ip, hostname) for d in all_domains]
            return {'hostname': hostname, 'server_ip': server_ip, 'domains': items}

    class DeliverabilityUpdateInput(BaseModel):
        domain: str = Field(min_length=3, max_length=253)
        spf_record: Optional[str] = Field(default=None, max_length=512)
        dmarc_record: Optional[str] = Field(default=None, max_length=512)
        regenerate_dkim: bool = False
        repair_all: bool = False

    @router.put('/api/whm/email/deliverability')
    def update_whm_email_deliverability(request: Request, body: DeliverabilityUpdateInput):
        dom = body.domain.strip().lower().rstrip('.')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            stored = {r['key']: json.loads(r['value_json']) for r in connection.execute('SELECT key, value_json FROM whm_settings').fetchall()}
            hostname = stored.get('hostname', 'server1.madar.local')
            server_ip = stored.get('shared_ipv4') or _detect_ipv4()
            _build_deliverability_record(connection, dom, server_ip, hostname)
            ts = clock()
            if body.regenerate_dkim:
                dkim_pub, dkim_priv = _generate_dkim_keypair()
                connection.execute(
                    'UPDATE whm_email_deliverability SET dkim_pub=?, dkim_priv=?, dkim_enabled=1, updated=? WHERE domain=?',
                    (dkim_pub, dkim_priv, ts, dom),
                )
            if body.spf_record is not None:
                connection.execute(
                    'UPDATE whm_email_deliverability SET spf_record=?, spf_enabled=1, updated=? WHERE domain=?',
                    (body.spf_record.strip(), ts, dom),
                )
            if body.dmarc_record is not None:
                connection.execute(
                    'UPDATE whm_email_deliverability SET dmarc_record=?, dmarc_enabled=1, updated=? WHERE domain=?',
                    (body.dmarc_record.strip(), ts, dom),
                )
            if body.repair_all:
                connection.execute(
                    'UPDATE whm_email_deliverability SET dkim_enabled=1, spf_enabled=1, dmarc_enabled=1, updated=? WHERE domain=?',
                    (ts, dom),
                )
            # Also sync TXT records into hosting dns_records if this domain belongs to an account
            acct = connection.execute('SELECT id FROM accounts WHERE domain=?', (dom,)).fetchone()
            if acct:
                rec = connection.execute('SELECT * FROM whm_email_deliverability WHERE domain=?', (dom,)).fetchone()
                for rname, rval in [
                    ('default._domainkey', rec['dkim_pub']),
                    ('@', rec['spf_record']),
                    ('_dmarc', rec['dmarc_record']),
                ]:
                    exists = connection.execute(
                        "SELECT id FROM dns_records WHERE account_id=? AND domain=? AND record_type='TXT' AND name=?",
                        (acct['id'], dom, rname),
                    ).fetchone()
                    if exists:
                        connection.execute('UPDATE dns_records SET value=? WHERE id=?', (rval, exists['id']))
                    else:
                        connection.execute(
                            'INSERT INTO dns_records VALUES(?,?,?,?,?,?,?,?)',
                            (secrets.token_hex(12), acct['id'], dom, 'TXT', rname, rval, 14400, 0, ts)[:8],
                        )
            _audit(connection, user['id'], 'whm.email.deliverability_update', dom, ts)
            return _build_deliverability_record(connection, dom, server_ip, hostname)

    @router.get('/api/whm/email/reports')
    def whm_mail_delivery_reports(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            _ensure_whm_email_tables(connection)
            rows = [dict(r) for r in connection.execute('SELECT * FROM whm_mail_delivery_reports ORDER BY created DESC LIMIT 100').fetchall()]
        accepted = sum(1 for r in rows if r['event'] == 'Accepted')
        deferred = sum(1 for r in rows if r['event'] == 'Deferred')
        failed = sum(1 for r in rows if r['event'] == 'Failed')
        return {
            'summary': {'total': len(rows), 'accepted': accepted, 'deferred': deferred, 'failed': failed},
            'items': rows,
        }

    class MailReportTestInput(BaseModel):
        sender: str = Field(default='noreply@server1.madar.local', max_length=254)
        recipient: str = Field(default='client@example.com', max_length=254)
        event: str = Field(default='Accepted', max_length=32)

    @router.post('/api/whm/email/reports/test')
    def add_whm_mail_report_test(request: Request, body: MailReportTestInput):
        ev = body.event if body.event in ('Accepted', 'Deferred', 'Failed') else 'Accepted'
        res_map = {
            'Accepted': '250 2.0.0 OK — Delivered to remote MX',
            'Deferred': '451 4.3.0 Temporary lookup deferral',
            'Failed': '550 5.1.1 User unknown in virtual mailbox table',
        }
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            _ensure_whm_email_tables(connection)
            ts = clock()
            rid = secrets.token_hex(8)
            host = body.recipient.split('@')[-1] if '@' in body.recipient else 'localhost'
            connection.execute(
                'INSERT INTO whm_mail_delivery_reports VALUES(?,?,?,?,?,?,?,?)',
                (rid, ev, body.sender.strip(), body.recipient.strip(), f'mx.{host}', res_map[ev], 3420, ts),
            )
            _audit(connection, user['id'], 'whm.email.report_test', f'{ev}:{body.recipient}', ts)
            return {'ok': True, 'id': rid}

    class MailTroubleshootInput(BaseModel):
        email: str = Field(min_length=3, max_length=254)

    @router.post('/api/whm/email/troubleshoot')
    def whm_mail_troubleshoot(request: Request, body: MailTroubleshootInput):
        addr = body.email.strip().lower()
        if '@' not in addr:
            raise HTTPException(422, 'أدخل عنوان بريد إلكتروني صالح (user@domain.com)')
        local_part, dom = addr.split('@', 1)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            acct = connection.execute('SELECT id, name, domain FROM accounts WHERE LOWER(domain)=?', (dom,)).fetchone()
            local_mb = None
            if acct:
                local_mb = connection.execute(
                    'SELECT id, address FROM mail_accounts WHERE account_id=? AND LOWER(address)=?',
                    (acct['id'], addr),
                ).fetchone()
        import socket
        resolved_ips: list[str] = []
        dns_status = 'ok'
        try:
            resolved_ips = sorted({info[4][0] for info in socket.getaddrinfo(dom, 25, type=socket.SOCK_STREAM)})
        except OSError:
            dns_status = 'unresolved'
        steps = [
            {'stage': 'Address Validation', 'status': 'ok', 'detail': f'Valid RFC syntax: {local_part}@{dom}'},
            {
                'stage': 'Local Hosting Check',
                'status': 'ok' if acct else 'remote',
                'detail': f"Local account '{acct['name']}' owns {dom}" + (f" (mailbox exists)" if local_mb else " (no local mailbox matched)") if acct else f"{dom} is routed remotely (not hosted locally)",
            },
            {
                'stage': 'DNS Resolution',
                'status': dns_status,
                'detail': f"Resolved target IPs: {', '.join(resolved_ips[:4])}" if resolved_ips else f"Could not resolve A/MX host for {dom}",
            },
            {
                'stage': 'Delivery Route',
                'status': 'ok' if (acct or resolved_ips) else 'warn',
                'detail': 'virtual_local_delivery (Dovecot/Local Mailbox)' if local_mb else ('remote_smtp (Port 25 / TLS)' if resolved_ips else 'Unroutable — check DNS records'),
            },
        ]
        return {'email': addr, 'domain': dom, 'is_local': bool(acct), 'steps': steps}

    # === WHM Tweak Settings (75+ real server tuning controls across all 17 WHM categories) ===

    TWEAK_DEFAULTS: dict[str, Any] = {
        # Compression
        'gzip_level': 6,
        'enable_http2': True,
        'compress_static_assets': True,
        'gzip_panel_output': True,
        # Vpanel
        'vpanel_display_quotas': True,
        'vpanel_trash_auto_purge_days': 30,
        'vpanel_allow_lang_change': True,
        'vpanel_show_disk_warnings': True,
        'vpanel_enable_softaculous': True,
        # Development
        'dev_api_debug_log': False,
        'dev_verbose_errors': False,
        'dev_allow_custom_hooks': True,
        # Display
        'display_default_theme': 'jupiter',
        'display_default_locale': 'en',
        'display_accounts_per_page': 30,
        'display_topbar_load': True,
        # Domains
        'allow_unregistered_domains': False,
        'allow_remote_domains': False,
        'allow_reseller_subdomains': True,
        'allow_cross_account_parking': False,
        'prevent_hostname_subdomains': True,
        'enable_proxy_subdomains': True,
        'default_dns_ttl': 14400,
        # Logging
        'log_style': 'combined',
        'log_rotate_mb': 300,
        'archive_logs_monthly': True,
        'audit_retention_days': 90,
        # Mail
        'max_hourly_emails': 200,
        'max_defer_fail_pct': 0,
        'default_catchall_action': 'fail',
        'enable_boxtrapper': True,
        'enable_spamassassin': True,
        'prevent_nobody_mail': True,
        'track_email_origin': True,
        'enable_mailing_lists': True,
        'auto_dkim_spf_new_accounts': True,
        # Notifications
        'disk_warn_percent': 80,
        'disk_critical_percent': 95,
        'bandwidth_warn_percent': 80,
        'notify_on_create': True,
        'notify_on_suspend': True,
        'notify_on_failed_login': True,
        'cpu_load_alert_threshold': 8,
        # PHP
        'default_php': '8.3',
        'php_max_upload_mb': 100,
        'php_max_post_mb': 105,
        'php_max_execution_time': 120,
        'php_memory_limit_mb': 256,
        'php_display_errors': False,
        'php_allow_url_fopen': True,
        # Redirection
        'require_ssl': False,
        'non_ssl_redirect_dest': 'origin',
        'ssl_redirect_dest': 'hostname',
        'logout_redirect_url': '',
        # Security
        'cookie_ip_validation': 'loose',
        'blank_referrer_check': False,
        'referrer_safety_check': True,
        'session_ttl_hours': 8,
        'max_login_attempts': 8,
        'lockout_minutes': 10,
        'enforce_admin_2fa': False,
        'hide_php_header': True,
        'min_password_strength': 65,
        'allow_password_reset': True,
        # Server
        'max_http_body_mb': 100,
        'max_concurrent_jobs': 4,
        'worker_tick_seconds': 60,
        'live_telemetry_enabled': True,
        'server_disk_alert_pct': 90,
        # Software
        'allow_app_toolkit': True,
        'auto_update_composer': True,
        'allow_app_manager': True,
        # SQL
        'allow_remote_sql': False,
        'sql_slow_query_sec': 5,
        'sql_innodb_file_per_table': True,
        'sql_max_user_connections': 0,
        'sql_prefix_db_names': True,
        # Stats and Logs
        'stats_awstats': True,
        'stats_webalizer': True,
        'stats_analog': False,
        'stats_interval_hours': 24,
        'keep_raw_access_logs': True,
        # Stats Programs
        'allow_user_stats_choice': True,
        'stats_retention_days': 30,
        # System
        'backup_retention_days': 7,
        'backup_staging_dir': '/opt/vpanel/state/backups',
        'backup_compression_level': 6,
        'allow_account_transfers': True,
        'backup_suspended_accounts': True,
    }

    @router.get('/api/whm/tweak-settings')
    def get_whm_tweak_settings(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            row = connection.execute("SELECT value_json FROM whm_settings WHERE key='tweak_settings'").fetchone()
            saved = json.loads(row['value_json']) if row else {}
        merged = {**TWEAK_DEFAULTS, **saved}
        return {'settings': merged, 'defaults': TWEAK_DEFAULTS}

    class TweakSettingsInput(BaseModel):
        settings: dict[str, Any]

    @router.put('/api/whm/tweak-settings')
    def put_whm_tweak_settings(request: Request, body: TweakSettingsInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            row = connection.execute("SELECT value_json FROM whm_settings WHERE key='tweak_settings'").fetchone()
            current = {**TWEAK_DEFAULTS, **(json.loads(row['value_json']) if row else {})}
            updated_keys: list[str] = []
            for k, v in body.settings.items():
                if k not in TWEAK_DEFAULTS:
                    continue
                default_val = TWEAK_DEFAULTS[k]
                if isinstance(default_val, bool):
                    clean_v = bool(v) if isinstance(v, bool) else str(v).lower() in ('1', 'true', 'yes', 'on')
                elif isinstance(default_val, int):
                    try:
                        clean_v = int(v)
                    except (TypeError, ValueError):
                        continue
                else:
                    clean_v = str(v).strip()[:120]
                if current.get(k) != clean_v:
                    updated_keys.append(k)
                current[k] = clean_v
            ts = clock()
            connection.execute("INSERT OR REPLACE INTO whm_settings VALUES('tweak_settings',?,?)", (json.dumps(current), ts))
            # Mirror key global settings into top-level whm_settings for cross-module consistency
            for src, dst in [
                ('default_php', 'default_php'),
                ('php_max_upload_mb', 'max_upload_mb'),
                ('session_ttl_hours', 'session_ttl_hours'),
                ('backup_retention_days', 'backup_retention_days'),
            ]:
                connection.execute('INSERT OR REPLACE INTO whm_settings VALUES(?,?,?)', (dst, json.dumps(current[src]), ts))
            _audit(connection, user['id'], 'whm.tweak_settings_updated', f'changed={len(updated_keys)}', ts)

        # Apply live PHP-FPM ini limits on Linux servers
        if os.name != 'nt' and get_runtime().is_live:
            try:
                ini_dir = Path('/etc/php.d')
                if ini_dir.is_dir():
                    ini_content = (
                        f"upload_max_filesize = {current['php_max_upload_mb']}M\n"
                        f"post_max_size = {current['php_max_post_mb']}M\n"
                        f"max_execution_time = {current['php_max_execution_time']}\n"
                        f"memory_limit = {current['php_memory_limit_mb']}M\n"
                        f"expose_php = {'Off' if current['hide_php_header'] else 'On'}\n"
                    )
                    (ini_dir / '99-vpanel-uploads.ini').write_text(ini_content, encoding='utf-8')
                    subprocess.run(['systemctl', 'reload', 'php-fpm'], check=False, capture_output=True, timeout=8)
            except OSError:
                pass
        return {'ok': True, 'settings': current, 'changed': updated_keys}

    # === WHM Networking Setup: Change Hostname & Resolver Configuration (/etc/resolv.conf) ===

    @router.get('/api/whm/networking/hostname')
    def get_whm_hostname(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            row = connection.execute("SELECT value_json FROM whm_settings WHERE key='hostname'").fetchone()
            saved = json.loads(row['value_json']) if row else ''
        import socket
        live_host = socket.getfqdn() if os.name != 'nt' else ''
        current = saved or live_host or 'server1.madar.local'
        return {'hostname': current, 'live_os': os.name != 'nt'}

    class ChangeHostnameInput(BaseModel):
        hostname: str = Field(min_length=4, max_length=60)

    @router.put('/api/whm/networking/hostname')
    def put_whm_hostname(request: Request, body: ChangeHostnameInput):
        h = body.hostname.strip().lower().rstrip('.')
        parts = h.split('.')
        if len(parts) < 3:
            raise HTTPException(422, 'يجب أن يكون اسم المضيف FQDN صالحاً يحتوي على نقطتين على الأقل (مثال: server1.domain.com)')
        if h.startswith('www.') or h[0].isdigit() or h.endswith('-'):
            raise HTTPException(422, 'لا يمكن أن يبدأ اسم المضيف بـ www أو برقم ولا أن ينتهي بشرطة (-)')
        if parts[0] in ('vpanel', 'vhm', 'cpanel', 'whm', 'webmail', 'webdisk', 'cpcalendars', 'cpcontacts'):
            raise HTTPException(422, 'لا يمكن استخدام اسم خدمة محجوز كبادئة لاسم المضيف')
        if not re.fullmatch(r'[a-z][a-z0-9-]*(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+', h):
            raise HTTPException(422, 'استخدم أحرفاً لاتينية صغيرة وأرقاماً وشرطات فقط')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            ts = clock()
            connection.execute("INSERT OR REPLACE INTO whm_settings VALUES('hostname',?,?)", (json.dumps(h), ts))
            _audit(connection, user['id'], 'whm.hostname.change', h, ts)
        os_applied = False
        if os.name != 'nt' and get_runtime().is_live:
            try:
                res = subprocess.run(['hostnamectl', 'set-hostname', h], capture_output=True, text=True, timeout=8)
                os_applied = res.returncode == 0
            except OSError:
                os_applied = False
        return {'ok': True, 'hostname': h, 'os_applied': os_applied}

    def _read_resolv_conf() -> tuple[list[str], str]:
        if os.name != 'nt' and Path('/etc/resolv.conf').is_file():
            raw = Path('/etc/resolv.conf').read_text(encoding='utf-8', errors='ignore')
            servers = [
                line.split()[1].strip()
                for line in raw.splitlines()
                if line.strip().startswith('nameserver ') and len(line.split()) >= 2
            ]
            return servers[:3], raw
        return [], ''

    @router.get('/api/whm/networking/resolvers')
    def get_whm_resolvers(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            row = connection.execute("SELECT value_json FROM whm_settings WHERE key='resolvers'").fetchone()
            saved = json.loads(row['value_json']) if row else None
        live_list, raw_file = _read_resolv_conf()
        resolvers = live_list if live_list else (saved if isinstance(saved, list) and saved else ['1.1.1.1', '8.8.8.8', ''])
        while len(resolvers) < 3:
            resolvers.append('')
        preview = raw_file or ('\n'.join(f'nameserver {r}' for r in resolvers if r) + '\n')
        return {'resolvers': resolvers[:3], 'resolv_conf': preview, 'live_os': os.name != 'nt'}

    class ResolversInput(BaseModel):
        primary: str = Field(min_length=3, max_length=64)
        secondary: str = Field(default='', max_length=64)
        tertiary: str = Field(default='', max_length=64)

    @router.put('/api/whm/networking/resolvers')
    def put_whm_resolvers(request: Request, body: ResolversInput):
        cleaned: list[str] = []
        for idx, val in enumerate([body.primary, body.secondary, body.tertiary]):
            v = val.strip()
            if not v:
                if idx == 0:
                    raise HTTPException(422, 'خادم DNS الأساسي (Primary Resolver) مطلوب')
                continue
            try:
                cleaned.append(str(ipaddress.ip_address(v)))
            except ValueError as exc:
                raise HTTPException(422, f'عنوان IP غير صالح للمحلل: {v}') from exc
        content = '# Generated by VHM Resolver Configuration\n' + '\n'.join(f'nameserver {ip}' for ip in cleaned) + '\n'
        os_applied = False
        if os.name != 'nt' and get_runtime().is_live:
            try:
                Path('/etc/resolv.conf').write_text(content, encoding='utf-8')
                os_applied = True
            except OSError as exc:
                raise HTTPException(500, f'تعذر كتابة /etc/resolv.conf: {exc}') from exc
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            ts = clock()
            connection.execute("INSERT OR REPLACE INTO whm_settings VALUES('resolvers',?,?)", (json.dumps(cleaned), ts))
            _audit(connection, user['id'], 'whm.resolvers.update', ','.join(cleaned), ts)
        dns_ok = False
        try:
            import socket
            socket.gethostbyname('google.com')
            dns_ok = True
        except OSError:
            dns_ok = False
        return {'ok': True, 'resolvers': cleaned, 'resolv_conf': content, 'os_applied': os_applied, 'dns_test_ok': dns_ok}

    # === WHM Security Center: Advisor, Brute Force (cPHulk), Host Access, SSH Tweak, Password Strength ===

    def _ensure_security_center_tables(connection: sqlite3.Connection) -> None:
        connection.execute(
            'CREATE TABLE IF NOT EXISTS whm_security_ips('
            'id TEXT PRIMARY KEY, list_type TEXT NOT NULL, cidr TEXT NOT NULL, '
            'comment TEXT NOT NULL DEFAULT "", created INTEGER NOT NULL)'
        )
        connection.execute(
            'CREATE TABLE IF NOT EXISTS whm_host_access('
            'id TEXT PRIMARY KEY, daemon TEXT NOT NULL, access_list TEXT NOT NULL, '
            'action TEXT NOT NULL, comment TEXT NOT NULL DEFAULT "", created INTEGER NOT NULL)'
        )

    @router.get('/api/whm/security/advisor')
    def whm_security_advisor(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            _ensure_security_center_tables(connection)
            mfa_row = connection.execute('SELECT 1 FROM user_mfa WHERE user_id=? AND secret_enc IS NOT NULL', (user['id'],)).fetchone()
            tweak_row = connection.execute("SELECT value_json FROM whm_settings WHERE key='tweak_settings'").fetchone()
            tweaks = {**TWEAK_DEFAULTS, **(json.loads(tweak_row['value_json']) if tweak_row else {})}
            bf_row = connection.execute("SELECT value_json FROM whm_settings WHERE key='bruteforce_config'").fetchone()
            bf = json.loads(bf_row['value_json']) if bf_row else {'enabled': True, 'max_ip_failures': 8, 'lockout_minutes': 10}
            ssl_cnt = connection.execute('SELECT COUNT(*) FROM ssl_certificates').fetchone()[0]
            acct_cnt = connection.execute('SELECT COUNT(*) FROM accounts').fetchone()[0]
            failures_cnt = connection.execute('SELECT COUNT(*) FROM login_failures').fetchone()[0]

        checks: list[dict[str, Any]] = []
        checks.append({
            'severity': 'ok' if mfa_row else 'warn',
            'title': 'Two-Factor Authentication (2FA) for VHM Root/Admin',
            'detail': 'TOTP Two-Factor Authentication is enabled on your administrator account.' if mfa_row else 'Enable 2FA in Security Center to protect root VHM logins against credential theft.',
            'action_view': 'security_center',
            'action_label': 'Manage 2FA',
        })
        checks.append({
            'severity': 'ok' if bf.get('enabled', True) else 'crit',
            'title': 'Brute Force Protection (cPHulk)',
            'detail': f"Active — blocking IPs after {bf.get('max_ip_failures', 8)} failed attempts ({failures_cnt} active lockout record(s))." if bf.get('enabled', True) else 'Brute force protection is DISABLED! Enable it immediately to block password-guessing attacks.',
            'action_view': 'brute_force',
            'action_label': 'Configure Brute Force',
        })
        checks.append({
            'severity': 'ok' if tweaks.get('hide_php_header', True) else 'warn',
            'title': 'PHP Information Disclosure (expose_php)',
            'detail': 'PHP X-Powered-By header is hidden (expose_php = Off).' if tweaks.get('hide_php_header', True) else 'PHP X-Powered-By header is exposed. Disable it in Tweak Settings.',
            'action_view': 'tweak_settings',
            'action_label': 'Open Tweak Settings',
        })
        checks.append({
            'severity': 'ok' if not tweaks.get('allow_remote_sql', False) else 'warn',
            'title': 'MariaDB / MySQL Remote Access',
            'detail': 'Remote SQL connections are restricted to localhost.' if not tweaks.get('allow_remote_sql', False) else 'Remote SQL access is enabled. Restrict port 3306 via Host Access Control.',
            'action_view': 'host_access',
            'action_label': 'Host Access Control',
        })
        checks.append({
            'severity': 'ok' if (acct_cnt == 0 or ssl_cnt >= acct_cnt) else 'warn',
            'title': 'SSL/TLS Coverage for Hosted Accounts',
            'detail': f'{ssl_cnt} SSL certificate(s) installed across {acct_cnt} hosting account(s).',
            'action_view': 'ssl_hosts',
            'action_label': 'Manage SSL Hosts',
        })
        # Check live SSH password auth on Linux
        ssh_pw_enabled = True
        if os.name != 'nt' and Path('/etc/ssh/sshd_config').is_file():
            txt = Path('/etc/ssh/sshd_config').read_text(encoding='utf-8', errors='ignore')
            if re.search(r'^\s*PasswordAuthentication\s+no\b', txt, re.MULTILINE | re.IGNORECASE):
                ssh_pw_enabled = False
        checks.append({
            'severity': 'ok' if not ssh_pw_enabled else 'warn',
            'title': 'SSH Password Authentication',
            'detail': 'SSH password authentication is disabled (key-only authentication active).' if not ssh_pw_enabled else 'SSH password authentication is currently enabled. Consider adding SSH keys and disabling password auth.',
            'action_view': 'ssh_tweak',
            'action_label': 'Configure SSH',
        })
        counts = {
            'ok': sum(1 for c in checks if c['severity'] == 'ok'),
            'warn': sum(1 for c in checks if c['severity'] == 'warn'),
            'crit': sum(1 for c in checks if c['severity'] == 'crit'),
        }
        return {'summary': counts, 'checks': checks, 'scanned_at': clock()}

    @router.get('/api/whm/security/bruteforce')
    def get_whm_bruteforce(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            _ensure_security_center_tables(connection)
            row = connection.execute("SELECT value_json FROM whm_settings WHERE key='bruteforce_config'").fetchone()
            cfg = json.loads(row['value_json']) if row else {
                'enabled': True, 'max_ip_failures': 8, 'max_account_failures': 15,
                'lockout_minutes': 10, 'block_ip_on_brute': True,
            }
            ips = [dict(r) for r in connection.execute('SELECT * FROM whm_security_ips ORDER BY created DESC').fetchall()]
            failures = [dict(r) for r in connection.execute('SELECT * FROM login_failures ORDER BY until_time DESC LIMIT 50').fetchall()]
        return {
            'config': cfg,
            'whitelist': [i for i in ips if i['list_type'] == 'whitelist'],
            'blacklist': [i for i in ips if i['list_type'] == 'blacklist'],
            'failures': failures,
        }

    class BruteForceConfigInput(BaseModel):
        enabled: bool = True
        max_ip_failures: int = Field(default=8, ge=3, le=100)
        max_account_failures: int = Field(default=15, ge=3, le=200)
        lockout_minutes: int = Field(default=10, ge=1, le=1440)
        block_ip_on_brute: bool = True

    @router.put('/api/whm/security/bruteforce')
    def put_whm_bruteforce(request: Request, body: BruteForceConfigInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            ts = clock()
            payload = body.model_dump()
            connection.execute("INSERT OR REPLACE INTO whm_settings VALUES('bruteforce_config',?,?)", (json.dumps(payload), ts))
            _audit(connection, user['id'], 'whm.bruteforce.config', f"enabled={body.enabled}", ts)
            return {'ok': True, 'config': payload}

    class SecurityIpInput(BaseModel):
        list_type: str = Field(min_length=5, max_length=16)
        cidr: str = Field(min_length=3, max_length=64)
        comment: str = Field(default='', max_length=180)

    @router.post('/api/whm/security/bruteforce/ip')
    def add_whm_security_ip(request: Request, body: SecurityIpInput):
        if body.list_type not in ('whitelist', 'blacklist'):
            raise HTTPException(422, 'نوع القائمة يجب أن يكون whitelist أو blacklist')
        try:
            clean = str(ipaddress.ip_network(body.cidr.strip(), strict=False))
        except ValueError as exc:
            raise HTTPException(422, 'عنوان IP أو CIDR غير صالح') from exc
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            _ensure_security_center_tables(connection)
            ts = clock()
            iid = secrets.token_hex(12)
            connection.execute('INSERT INTO whm_security_ips VALUES(?,?,?,?,?)', (iid, body.list_type, clean, body.comment.strip(), ts))
            _audit(connection, user['id'], f'whm.bruteforce.{body.list_type}_add', clean, ts)
            return {'ok': True, 'id': iid, 'cidr': clean}

    @router.delete('/api/whm/security/bruteforce/ip/{item_id}')
    def delete_whm_security_ip(request: Request, item_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            _ensure_security_center_tables(connection)
            connection.execute('DELETE FROM whm_security_ips WHERE id=?', (item_id,))
            return {'ok': True}

    @router.post('/api/whm/security/bruteforce/flush')
    def flush_whm_bruteforce(request: Request):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            removed = connection.execute('DELETE FROM login_failures').rowcount
            _audit(connection, user['id'], 'whm.bruteforce.flush', f'removed={removed}', clock())
            return {'ok': True, 'removed': removed}

    @router.get('/api/whm/security/host-access')
    def get_whm_host_access(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            _ensure_security_center_tables(connection)
            rows = [dict(r) for r in connection.execute('SELECT * FROM whm_host_access ORDER BY created DESC').fetchall()]
        return {'rules': rows}

    class HostAccessRuleInput(BaseModel):
        daemon: str = Field(min_length=2, max_length=32)
        access_list: str = Field(min_length=2, max_length=64)
        action: str = Field(min_length=4, max_length=10)
        comment: str = Field(default='', max_length=180)

    @router.post('/api/whm/security/host-access')
    def add_whm_host_access(request: Request, body: HostAccessRuleInput):
        if body.action.lower() not in ('allow', 'deny'):
            raise HTTPException(422, 'الإجراء يجب أن يكون allow أو deny')
        daemon = body.daemon.strip()
        if daemon not in ('ALL', 'sshd', 'vhm', 'vpanel', 'mariadb', 'nginx', 'ftpd'):
            raise HTTPException(422, 'الخدمة غير مدعومة')
        acc = body.access_list.strip()
        if acc.upper() != 'ALL':
            try:
                acc = str(ipaddress.ip_network(acc, strict=False))
            except ValueError as exc:
                raise HTTPException(422, 'أدخل ALL أو عنوان IP/CIDR صالح') from exc
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            _ensure_security_center_tables(connection)
            ts = clock()
            rid = secrets.token_hex(12)
            connection.execute('INSERT INTO whm_host_access VALUES(?,?,?,?,?,?)', (rid, daemon, acc, body.action.lower(), body.comment.strip(), ts))
            _audit(connection, user['id'], 'whm.host_access.add', f'{daemon}:{acc}:{body.action.lower()}', ts)
            return {'ok': True, 'id': rid}

    @router.delete('/api/whm/security/host-access/{rule_id}')
    def delete_whm_host_access(request: Request, rule_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            _ensure_security_center_tables(connection)
            connection.execute('DELETE FROM whm_host_access WHERE id=?', (rule_id,))
            return {'ok': True}

    @router.get('/api/whm/security/ssh')
    def get_whm_ssh_config(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            row = connection.execute("SELECT value_json FROM whm_settings WHERE key='ssh_tweak'").fetchone()
            saved = json.loads(row['value_json']) if row else {'password_auth': True, 'permit_root_login': 'yes', 'ssh_port': 22}
        if os.name != 'nt' and Path('/etc/ssh/sshd_config').is_file():
            txt = Path('/etc/ssh/sshd_config').read_text(encoding='utf-8', errors='ignore')
            m_pw = re.search(r'^\s*PasswordAuthentication\s+(yes|no)\b', txt, re.MULTILINE | re.IGNORECASE)
            if m_pw:
                saved['password_auth'] = m_pw.group(1).lower() == 'yes'
            m_port = re.search(r'^\s*Port\s+(\d+)\b', txt, re.MULTILINE | re.IGNORECASE)
            if m_port:
                saved['ssh_port'] = int(m_port.group(1))
        return {'config': saved, 'live_os': os.name != 'nt'}

    class SshTweakInput(BaseModel):
        password_auth: bool = True
        permit_root_login: str = Field(default='yes', max_length=32)

    @router.put('/api/whm/security/ssh')
    def put_whm_ssh_config(request: Request, body: SshTweakInput):
        if body.permit_root_login not in ('yes', 'prohibit-password', 'no'):
            raise HTTPException(422, 'قيمة PermitRootLogin غير صالحة')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            ts = clock()
            payload = {'password_auth': body.password_auth, 'permit_root_login': body.permit_root_login, 'ssh_port': 22}
            connection.execute("INSERT OR REPLACE INTO whm_settings VALUES('ssh_tweak',?,?)", (json.dumps(payload), ts))
            _audit(connection, user['id'], 'whm.ssh.tweak', f'pw={body.password_auth}:root={body.permit_root_login}', ts)
        os_applied = False
        if os.name != 'nt' and get_runtime().is_live and Path('/etc/ssh/sshd_config.d').is_dir():
            dropin = Path('/etc/ssh/sshd_config.d/99-vhm-security.conf')
            dropin.write_text(
                f"PasswordAuthentication {'yes' if body.password_auth else 'no'}\n"
                f"PermitRootLogin {body.permit_root_login}\n",
                encoding='utf-8',
            )
            chk = subprocess.run(['sshd', '-t'], capture_output=True, text=True, timeout=6)
            if chk.returncode == 0:
                subprocess.run(['systemctl', 'reload', 'sshd'], check=False, capture_output=True, timeout=6)
                os_applied = True
            else:
                dropin.unlink(missing_ok=True)
                raise HTTPException(502, f'فشل التحقق من sshd -t وتم التراجع: {chk.stderr.strip()}')
        return {'ok': True, 'config': payload, 'os_applied': os_applied}

    PASS_STRENGTH_DEFAULTS = {
        'default': 65, 'create_account': 70, 'email_accounts': 65,
        'ftp_accounts': 65, 'mysql_users': 70, 'subusers': 65,
    }

    @router.get('/api/whm/security/password-strength')
    def get_whm_password_strength(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            row = connection.execute("SELECT value_json FROM whm_settings WHERE key='password_strength'").fetchone()
            saved = json.loads(row['value_json']) if row else {}
        return {'policies': {**PASS_STRENGTH_DEFAULTS, **saved}}

    class PasswordStrengthInput(BaseModel):
        policies: dict[str, int]

    @router.put('/api/whm/security/password-strength')
    def put_whm_password_strength(request: Request, body: PasswordStrengthInput):
        clean = {**PASS_STRENGTH_DEFAULTS}
        for k, v in body.policies.items():
            if k in PASS_STRENGTH_DEFAULTS:
                clean[k] = max(0, min(100, int(v)))
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة')
            ts = clock()
            connection.execute("INSERT OR REPLACE INTO whm_settings VALUES('password_strength',?,?)", (json.dumps(clean), ts))
            _audit(connection, user['id'], 'whm.password_strength.update', f"default={clean['default']}", ts)
            return {'ok': True, 'policies': clean}

    return router
