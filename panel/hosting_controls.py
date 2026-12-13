"""Hosting control plane endpoints for Domains/DNS, Databases, Mail, Security/SSL, PHP/Cron/FTP, Metrics, and Preferences."""
import base64
import datetime
import hashlib
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable, Optional

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from linux_adapters import AdapterError, BindDnsAdapter, DryRunRunner, NginxPhpFpmAdapter, derive_unix_username, get_runtime
from . import file_history, jobs_queue, packages_quotas

MIGRATION_VERSION = '006_hosting_controls'
DOMAIN_RE = re.compile(r'^(?=.{3,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$')
DB_IDENT_RE = re.compile(r'^[a-z][a-z0-9_]{2,47}$')
MAIL_LOCAL_RE = re.compile(r'^[a-zA-Z0-9._+-]{1,64}$')
FTP_USER_RE = re.compile(r'^[a-z][a-z0-9._-]{2,31}$')
CRON_FIELD_RE = re.compile(r'^(\*|[0-9]{1,2}(-[0-9]{1,2})?(,[0-9]{1,2}(-[0-9]{1,2})?)*)(\/[1-9][0-9]*)?$')
SSH_ALGO_RE = {'ssh-ed25519', 'ssh-rsa', 'ecdsa-sha2-nistp256', 'ecdsa-sha2-nistp384'}
DNS_TYPES = frozenset({'A', 'AAAA', 'CNAME', 'MX', 'TXT', 'NS'})
PHP_VERSIONS = frozenset({'8.0', '8.1', '8.2', '8.3', '8.4'})
MEMORY_LIMITS = frozenset({'64M', '128M', '256M', '512M', '1024M'})
UPLOAD_LIMITS = frozenset({'8M', '16M', '32M', '64M', '128M', '256M'})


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
    """Apply migration 006_hosting_controls idempotently."""
    with database() as connection:
        connection.execute(
            'CREATE TABLE IF NOT EXISTS schema_migrations(version TEXT PRIMARY KEY, applied INTEGER NOT NULL)'
        )
        if not connection.execute('SELECT 1 FROM schema_migrations WHERE version=?', (MIGRATION_VERSION,)).fetchone():
            sql = (Path(__file__).parent / 'migrations' / f'{MIGRATION_VERSION}.sql').read_text(encoding='utf-8')
            for statement in sql.split(';'):
                if statement.strip():
                    connection.execute(statement)
            connection.execute('INSERT INTO schema_migrations VALUES(?,?)', (MIGRATION_VERSION, clock()))


def _authorize_account(
    connection: sqlite3.Connection, user: sqlite3.Row, account_id: str, writable: bool = False
) -> sqlite3.Row:
    account = connection.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
    if account is None or (user['role'] != 'admin' and account['owner'] != user['id']):
        raise HTTPException(404, 'الحساب غير موجود')
    if writable and account['status'] != 'active':
        raise HTTPException(409, 'الحساب معلّق؛ لا يمكن إجراء تغييرات')
    return account


def _account_owned_domains(connection: sqlite3.Connection, account: sqlite3.Row) -> set[str]:
    rows = connection.execute('SELECT domain FROM hosting_domains WHERE account_id=?', (account['id'],)).fetchall()
    return {account['domain']} | {r['domain'] for r in rows}


def _validate_domain(value: str) -> str:
    clean = value.strip().lower().rstrip('.')
    if not DOMAIN_RE.fullmatch(clean):
        raise HTTPException(422, 'صيغة الدومين غير صالحة')
    return clean


def _validate_cron(expr: str) -> str:
    parts = expr.strip().split()
    if len(parts) != 5 or not all(CRON_FIELD_RE.fullmatch(p) for p in parts):
        raise HTTPException(422, 'تعبير Cron غير صالح (استخدم 5 حقول مثل: 0 * * * *)')
    return ' '.join(parts)


def _sync_desired_dns(connection: sqlite3.Connection, account: sqlite3.Row, domain: str, actor: str, ts: int) -> None:
    records = [
        dict(r)
        for r in connection.execute(
            'SELECT record_type AS type, name, value, ttl, priority FROM dns_records WHERE account_id=? AND domain=? ORDER BY created ASC',
            (account['id'], domain),
        ).fetchall()
    ]
    jobs_queue.set_desired_state(
        connection,
        resource_type='dns',
        resource_key=f'dns:{domain}',
        desired={'domain': domain, 'serial': ts, 'records': records},
        actor=actor,
        account_id=account['id'],
        enqueue_reconcile=False,
        now=ts,
    )


def _sync_desired_vhost(connection: sqlite3.Connection, account: sqlite3.Row, php_row: sqlite3.Row, actor: str, ts: int) -> None:
    jobs_queue.set_desired_state(
        connection,
        resource_type='vhost',
        resource_key=f'vhost:{account["domain"]}',
        desired={
            'domain': account['domain'],
            'username': f'u{account["id"][:10]}',
            'php_version': php_row['php_version'],
            'memory_limit': php_row['memory_limit'],
            'upload_max_filesize': php_row['upload_max_filesize'],
            'max_execution_time': php_row['max_execution_time'],
            'display_errors': bool(php_row['display_errors']),
            'compression_gzip': bool(php_row['compression_gzip']),
        },
        actor=actor,
        account_id=account['id'],
        enqueue_reconcile=False,
        now=ts,
    )


def _issue_self_signed_cert(domain: str) -> tuple[str, str, int, int]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now_dt = datetime.datetime.now(datetime.timezone.utc)
    end_dt = now_dt + datetime.timedelta(days=365)
    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, domain),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'Madar Local Hosting'),
    ])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now_dt)
        .not_valid_after(end_dt)
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(domain), x509.DNSName(f'www.{domain}')]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode('utf-8')
    return cert_pem, f'CN={domain}', int(now_dt.timestamp()), int(end_dt.timestamp())


# --- Pydantic Request Schemas ---

class DomainCreateInput(BaseModel):
    domain: str = Field(min_length=3, max_length=253)
    kind: str = Field(default='addon', max_length=16)
    docroot: str = Field(default='public_html', min_length=1, max_length=128)


class DnsRecordInput(BaseModel):
    domain: str = Field(min_length=3, max_length=253)
    record_type: str = Field(min_length=1, max_length=8)
    name: str = Field(default='@', min_length=1, max_length=128)
    value: str = Field(min_length=1, max_length=512)
    ttl: int = Field(default=3600, ge=60, le=86400)
    priority: int = Field(default=10, ge=0, le=65535)


class RedirectInput(BaseModel):
    source_domain: str = Field(min_length=3, max_length=253)
    source_path: str = Field(default='/', min_length=1, max_length=128)
    target_url: str = Field(min_length=8, max_length=512)
    status_code: int = Field(default=301)


class DatabaseCreateInput(BaseModel):
    db_name: str = Field(min_length=3, max_length=48)


class DatabaseRenameInput(BaseModel):
    new_name: str = Field(min_length=3, max_length=48)


class DbUserCreateInput(BaseModel):
    db_user: str = Field(min_length=3, max_length=48)
    password: str = Field(min_length=8, max_length=128, repr=False)
    host: str = Field(default='localhost', max_length=64)


class DbUserPasswordInput(BaseModel):
    password: str = Field(min_length=8, max_length=128, repr=False)


class DbUserRenameInput(BaseModel):
    new_user: str = Field(min_length=3, max_length=48)


class DbGrantInput(BaseModel):
    db_id: str = Field(min_length=4, max_length=64)
    user_id: str = Field(min_length=4, max_length=64)
    privileges: str = Field(default='ALL PRIVILEGES', max_length=512)


class MailAccountInput(BaseModel):
    local_part: str = Field(min_length=1, max_length=64)
    domain: str = Field(min_length=3, max_length=253)
    password: str = Field(min_length=10, max_length=128, repr=False)
    quota_mb: int = Field(default=500, ge=10, le=102400)


class MailForwarderInput(BaseModel):
    source_email: str = Field(min_length=3, max_length=254)
    destination_email: str = Field(min_length=3, max_length=254)


class MailAutoresponderInput(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=4000)
    enabled: bool = True


class MailSettingsInput(BaseModel):
    spam_filter: bool = True
    spam_threshold: int = Field(default=5, ge=1, le=20)
    catch_all_mode: str = Field(default='reject', max_length=16)
    catch_all_target: str = Field(default='', max_length=254)
    dkim_enabled: bool = True
    spf_policy: str = Field(default='v=spf1 +a +mx ~all', max_length=255)


class SslIssueInput(BaseModel):
    domain: str = Field(min_length=3, max_length=253)
    mode: str = Field(default='self-signed', max_length=16)
    cert_pem: Optional[str] = Field(default=None, max_length=16384)


class SshKeyInput(BaseModel):
    label: str = Field(min_length=2, max_length=64)
    public_key: str = Field(min_length=20, max_length=4096)


class IpBlockInput(BaseModel):
    cidr_or_ip: str = Field(min_length=3, max_length=64)
    reason: str = Field(default='', max_length=160)


class DirectoryPrivacyInput(BaseModel):
    rel_path: str = Field(min_length=1, max_length=200)
    realm: str = Field(default='Restricted Area', min_length=1, max_length=80)
    username: str = Field(min_length=2, max_length=32)
    password: str = Field(min_length=8, max_length=128, repr=False)
    enabled: bool = True


class PhpConfigInput(BaseModel):
    php_version: str = Field(default='8.2', max_length=8)
    memory_limit: str = Field(default='256M', max_length=16)
    upload_max_filesize: str = Field(default='64M', max_length=16)
    max_execution_time: int = Field(default=60, ge=5, le=600)
    display_errors: bool = False
    compression_gzip: bool = True


class CronJobInput(BaseModel):
    schedule: str = Field(min_length=9, max_length=64)
    command: str = Field(min_length=2, max_length=256)
    enabled: bool = True


class FtpAccountInput(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    rel_path: str = Field(default='public_html', min_length=1, max_length=200)
    password: str = Field(min_length=10, max_length=128, repr=False)
    quota_mb: int = Field(default=1024, ge=10, le=102400)


class ErrorPageInput(BaseModel):
    status_code: int = Field(ge=400, le=599)
    rel_path: str = Field(min_length=1, max_length=200)


class PreferencesInput(BaseModel):
    contact_email: str = Field(default='', max_length=254)
    language: str = Field(default='ar', max_length=8)
    notify_backup: bool = True


def build_router(
    state: Path,
    database: Callable[[], Any],
    identity_fn: Callable[[Request, sqlite3.Connection], tuple[sqlite3.Row, sqlite3.Row]],
    csrf_fn: Callable[[Request, sqlite3.Row], None],
) -> APIRouter:
    router = APIRouter(prefix='/api/accounts/{account_id}', tags=['hosting-controls'])

    # --- 1. Domains, DNS, Redirects ---

    @router.get('/domains')
    def list_domains(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            account = _authorize_account(connection, user, account_id)
            domains = [dict(r) for r in connection.execute(
                'SELECT * FROM hosting_domains WHERE account_id=? ORDER BY created DESC', (account_id,)
            ).fetchall()]
            records = [dict(r) for r in connection.execute(
                'SELECT * FROM dns_records WHERE account_id=? ORDER BY domain ASC, created ASC', (account_id,)
            ).fetchall()]
            redirects = [dict(r) for r in connection.execute(
                'SELECT * FROM domain_redirects WHERE account_id=? ORDER BY created DESC', (account_id,)
            ).fetchall()]
            zone_preview = ''
            if records:
                zone_adapter = BindDnsAdapter(DryRunRunner())
                zone_records = [
                    {'type': r['record_type'], 'name': r['name'], 'value': r['value'], 'ttl': r['ttl'], 'priority': r['priority']}
                    for r in records if r['domain'] == account['domain']
                ]
                if zone_records:
                    zone_preview = zone_adapter.render_zone(account['domain'], clock(), zone_records)
            return {
                'primary_domain': account['domain'],
                'domains': domains,
                'dns_records': records,
                'redirects': redirects,
                'zone_preview': zone_preview,
            }

    @router.post('/domains')
    def add_domain(request: Request, account_id: str, body: DomainCreateInput):
        if body.kind not in ('addon', 'subdomain', 'alias'):
            raise HTTPException(422, 'نوع النطاق غير صالح')
        domain = _validate_domain(body.domain)
        file_history.safe_target(state, account_id, body.docroot)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize_account(connection, user, account_id, writable=True)
            if domain == account['domain'] or connection.execute('SELECT 1 FROM accounts WHERE domain=?', (domain,)).fetchone():
                raise HTTPException(409, 'النطاق مسجل بالفعل')
            packages_quotas.check_quota(connection, account_id, 'domains', delta=1)
            ts = clock()
            dom_id = secrets.token_hex(12)
            try:
                connection.execute(
                    'INSERT INTO hosting_domains(id, account_id, domain, kind, docroot, redirect_url, status, created) VALUES(?,?,?,?,?,NULL,?,?)',
                    (dom_id, account_id, domain, body.kind, body.docroot, 'active', ts),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, 'النطاق مسجل بالفعل')
            docroot_dir = file_history.safe_target(state, account_id, body.docroot)
            rt = get_runtime()
            docroot_dir.mkdir(mode=0o755 if rt.is_live else 0o700, parents=True, exist_ok=True)
            if rt.is_live:
                os.chmod(docroot_dir, 0o755)
                php_row = connection.execute('SELECT php_version, memory_limit, upload_max_filesize, compression_gzip FROM php_configs WHERE account_id=?', (account_id,)).fetchone()
                try:
                    rt.web.apply_vhost(
                        domain=domain,
                        username=derive_unix_username(account['domain'], account_id),
                        php_version=php_row['php_version'] if php_row else '8.2',
                        docroot=body.docroot,
                        gzip_enabled=bool(php_row['compression_gzip']) if php_row else True,
                        memory_limit=php_row['memory_limit'] if php_row else '256M',
                        upload_max_filesize=php_row['upload_max_filesize'] if php_row else '64M',
                        account_home=state / 'homes' / account_id,
                    )
                except AdapterError as error:
                    raise HTTPException(502, str(error)) from error
            connection.execute(
                'UPDATE account_quotas SET domains_used=domains_used+1, updated=? WHERE account_id=?',
                (ts, account_id),
            )
            _audit(connection, user['id'], 'domain.add', f'{account_id}:{domain}', ts)
            return dict(connection.execute('SELECT * FROM hosting_domains WHERE id=?', (dom_id,)).fetchone())

    @router.delete('/domains/{domain_id}')
    def delete_domain(request: Request, account_id: str, domain_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            row = connection.execute('SELECT * FROM hosting_domains WHERE id=? AND account_id=?', (domain_id, account_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'النطاق غير موجود')
            rt = get_runtime()
            if rt.is_live:
                try:
                    rt.web.remove_vhost(row['domain'])
                except AdapterError as error:
                    raise HTTPException(502, str(error)) from error
            ts = clock()
            connection.execute('DELETE FROM hosting_domains WHERE id=?', (domain_id,))
            connection.execute(
                'UPDATE account_quotas SET domains_used=MAX(1, domains_used-1), updated=? WHERE account_id=?',
                (ts, account_id),
            )
            _audit(connection, user['id'], 'domain.delete', f'{account_id}:{row["domain"]}', ts)
            return {'ok': True}

    @router.post('/dns')
    def add_dns_record(request: Request, account_id: str, body: DnsRecordInput):
        rtype = body.record_type.strip().upper()
        if rtype not in DNS_TYPES:
            raise HTTPException(422, 'نوع سجل DNS غير مدعوم')
        domain = _validate_domain(body.domain)
        if any(ch in body.value for ch in ('\n', '\r')) or (rtype != 'TXT' and ';' in body.value):
            raise HTTPException(422, 'قيمة السجل تحتوي على محارف غير مسموحة')
        if rtype == 'A':
            try:
                ipaddress.IPv4Address(body.value.strip())
            except ValueError:
                raise HTTPException(422, 'قيمة سجل A يجب أن تكون IPv4 صحيحًا')
        elif rtype == 'AAAA':
            try:
                ipaddress.IPv6Address(body.value.strip())
            except ValueError:
                raise HTTPException(422, 'قيمة سجل AAAA يجب أن تكون IPv6 صحيحًا')

        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize_account(connection, user, account_id, writable=True)
            if domain not in _account_owned_domains(connection, account):
                raise HTTPException(404, 'النطاق غير تابع لهذا الحساب')
            ts = clock()
            rec_id = secrets.token_hex(12)
            # Validate via BindDnsAdapter renderer before persisting.
            BindDnsAdapter(DryRunRunner()).render_zone(
                domain, ts, [{'type': rtype, 'name': body.name.strip(), 'value': body.value.strip(), 'ttl': body.ttl, 'priority': body.priority}]
            )
            connection.execute(
                'INSERT INTO dns_records VALUES(?,?,?,?,?,?,?,?,?)',
                (rec_id, account_id, domain, rtype, body.name.strip(), body.value.strip(), body.ttl, body.priority, ts),
            )
            _sync_desired_dns(connection, account, domain, user['id'], ts)
            _audit(connection, user['id'], 'dns.record_add', f'{domain}:{rtype}:{body.name}', ts)
            return dict(connection.execute('SELECT * FROM dns_records WHERE id=?', (rec_id,)).fetchone())

    @router.delete('/dns/{record_id}')
    def delete_dns_record(request: Request, account_id: str, record_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize_account(connection, user, account_id, writable=True)
            row = connection.execute('SELECT * FROM dns_records WHERE id=? AND account_id=?', (record_id, account_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'سجل DNS غير موجود')
            ts = clock()
            connection.execute('DELETE FROM dns_records WHERE id=?', (record_id,))
            _sync_desired_dns(connection, account, row['domain'], user['id'], ts)
            _audit(connection, user['id'], 'dns.record_delete', f'{row["domain"]}:{record_id}', ts)
            return {'ok': True}

    @router.post('/redirects')
    def add_redirect(request: Request, account_id: str, body: RedirectInput):
        if body.status_code not in (301, 302):
            raise HTTPException(422, 'رمز التوجيه يجب أن يكون 301 أو 302')
        domain = _validate_domain(body.source_domain)
        if not body.target_url.startswith(('http://', 'https://')):
            raise HTTPException(422, 'رابط الهدف يجب أن يبدأ بـ http:// أو https://')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize_account(connection, user, account_id, writable=True)
            if domain not in _account_owned_domains(connection, account):
                raise HTTPException(404, 'النطاق غير تابع لهذا الحساب')
            ts = clock()
            rid = secrets.token_hex(12)
            connection.execute(
                'INSERT INTO domain_redirects VALUES(?,?,?,?,?,?,?)',
                (rid, account_id, domain, body.source_path.strip(), body.target_url.strip(), body.status_code, ts),
            )
            _audit(connection, user['id'], 'domain.redirect_add', f'{domain}{body.source_path}', ts)
            return dict(connection.execute('SELECT * FROM domain_redirects WHERE id=?', (rid,)).fetchone())

    @router.delete('/redirects/{redirect_id}')
    def delete_redirect(request: Request, account_id: str, redirect_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            row = connection.execute('SELECT 1 FROM domain_redirects WHERE id=? AND account_id=?', (redirect_id, account_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'قاعدة التوجيه غير موجودة')
            connection.execute('DELETE FROM domain_redirects WHERE id=?', (redirect_id,))
            _audit(connection, user['id'], 'domain.redirect_delete', redirect_id, clock())
            return {'ok': True}

    # --- 2. Databases & Users ---

    ALLOWED_SQL_PRIVILEGES = frozenset({
        'ALL PRIVILEGES', 'READ ONLY', 'READ WRITE',
        'ALTER', 'ALTER ROUTINE', 'CREATE', 'CREATE ROUTINE',
        'CREATE TEMPORARY TABLES', 'CREATE VIEW', 'DELETE', 'DROP',
        'EVENT', 'EXECUTE', 'INDEX', 'INSERT', 'LOCK TABLES',
        'REFERENCES', 'SELECT', 'SHOW VIEW', 'TRIGGER', 'UPDATE',
    })

    def _account_db_prefix(account: sqlite3.Row) -> str:
        raw = re.sub(r'[^a-z0-9]', '', (account['name'] or '').lower())
        if not raw or not raw[0].isalpha():
            raw = 'acct' + raw
        return raw[:12] + '_'

    def _db_sandbox_path(account_id: str, db_name: str) -> Path:
        return state / 'account-dbs' / account_id / f'{db_name}.sqlite'

    def _format_db_size(size_bytes: int) -> str:
        if size_bytes < 1024 * 1024:
            return f'{round(size_bytes / 1024)} KB'
        return f'{size_bytes / (1024 * 1024):.1f} MB'

    def _normalize_privileges(raw: str) -> str:
        clean = ' '.join((raw or '').strip().upper().split())
        if clean in ('ALL PRIVILEGES', 'READ ONLY', 'READ WRITE'):
            return clean
        parts = [ ' '.join(p.strip().upper().split()) for p in (raw or '').split(',') if p.strip() ]
        if not parts or any(p not in ALLOWED_SQL_PRIVILEGES for p in parts):
            raise HTTPException(422, 'صلاحية قاعدة البيانات غير صالحة')
        if 'ALL PRIVILEGES' in parts:
            return 'ALL PRIVILEGES'
        seen: list[str] = []
        for p in parts:
            if p not in seen:
                seen.append(p)
        return ', '.join(seen)

    @router.get('/databases')
    def list_databases(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            account = _authorize_account(connection, user, account_id)
            dbs = []
            for r in connection.execute(
                'SELECT id, account_id, db_name, charset, created FROM hosting_databases WHERE account_id=? ORDER BY created DESC',
                (account_id,),
            ).fetchall():
                item = dict(r)
                db_file = _db_sandbox_path(account_id, item['db_name'])
                size_bytes = db_file.stat().st_size if db_file.is_file() else 0
                item['size_bytes'] = size_bytes
                item['size_label'] = _format_db_size(size_bytes)
                dbs.append(item)
            users = [dict(r) for r in connection.execute(
                'SELECT id, account_id, db_user, host, created FROM hosting_db_users WHERE account_id=? ORDER BY created DESC',
                (account_id,),
            ).fetchall()]
            grants = [dict(r) for r in connection.execute(
                '''
                SELECT g.db_id, g.user_id, d.db_name, u.db_user, u.host, g.privileges, g.created
                FROM hosting_db_grants g
                JOIN hosting_databases d ON d.id = g.db_id
                JOIN hosting_db_users u ON u.id = g.user_id
                WHERE d.account_id=?
                ''',
                (account_id,),
            ).fetchall()]
            return {
                'prefix': _account_db_prefix(account),
                'databases': dbs,
                'users': users,
                'grants': grants,
            }

    @router.post('/databases')
    def create_database(request: Request, account_id: str, body: DatabaseCreateInput):
        name = body.db_name.strip().lower()
        if not DB_IDENT_RE.fullmatch(name):
            raise HTTPException(422, 'اسم قاعدة البيانات يجب أن يبدأ بحرف إنجليزي صغير (3-48 حرفًا)')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            packages_quotas.check_quota(connection, account_id, 'databases', delta=1)
            ts = clock()
            db_id = secrets.token_hex(12)
            try:
                connection.execute(
                    "INSERT INTO hosting_databases VALUES(?,?,?,'utf8mb4',?)",
                    (db_id, account_id, name, ts),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, 'اسم قاعدة البيانات مستخدم بالفعل')
            rt = get_runtime()
            if rt.is_live:
                try:
                    rt.databases.create_database(name)
                except AdapterError as error:
                    raise HTTPException(502, str(error)) from error
            connection.execute(
                'UPDATE account_quotas SET databases_used=databases_used+1, updated=? WHERE account_id=?',
                (ts, account_id),
            )
            _audit(connection, user['id'], 'db.create', f'{account_id}:{name}', ts)
            row = dict(connection.execute('SELECT * FROM hosting_databases WHERE id=?', (db_id,)).fetchone())
            row['size_bytes'] = 0
            row['size_label'] = '0 KB'
            return row

    @router.post('/databases/{db_id}/rename')
    def rename_database(request: Request, account_id: str, db_id: str, body: DatabaseRenameInput):
        new_name = body.new_name.strip().lower()
        if not DB_IDENT_RE.fullmatch(new_name):
            raise HTTPException(422, 'اسم قاعدة البيانات يجب أن يبدأ بحرف إنجليزي صغير (3-48 حرفًا)')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            row = connection.execute('SELECT * FROM hosting_databases WHERE id=? AND account_id=?', (db_id, account_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'قاعدة البيانات غير موجودة')
            if row['db_name'] == new_name:
                return dict(row)
            old_file = _db_sandbox_path(account_id, row['db_name'])
            new_file = _db_sandbox_path(account_id, new_name)
            try:
                connection.execute('UPDATE hosting_databases SET db_name=? WHERE id=? AND account_id=?', (new_name, db_id, account_id))
            except sqlite3.IntegrityError:
                raise HTTPException(409, 'اسم قاعدة البيانات مستخدم بالفعل')
            if old_file.is_file() and not new_file.exists():
                old_file.rename(new_file)
            ts = clock()
            _audit(connection, user['id'], 'db.rename', f'{account_id}:{row["db_name"]}->{new_name}', ts)
            updated = dict(connection.execute('SELECT * FROM hosting_databases WHERE id=?', (db_id,)).fetchone())
            size_bytes = new_file.stat().st_size if new_file.is_file() else 0
            updated['size_bytes'] = size_bytes
            updated['size_label'] = _format_db_size(size_bytes)
            return updated

    @router.post('/databases/{db_id}/check')
    def check_database(request: Request, account_id: str, db_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id)
            row = connection.execute('SELECT * FROM hosting_databases WHERE id=? AND account_id=?', (db_id, account_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'قاعدة البيانات غير موجودة')
            db_file = _db_sandbox_path(account_id, row['db_name'])
            checks = []
            status = 'OK'
            if db_file.is_file():
                con = sqlite3.connect(db_file, timeout=10)
                try:
                    res = [r[0] for r in con.execute('PRAGMA integrity_check').fetchall()]
                    checks = res
                    if res != ['ok']:
                        status = 'ERROR'
                finally:
                    con.close()
            else:
                checks = [f'{row["db_name"]}: metadata & schema OK (0 tables initialized)']
            _audit(connection, user['id'], 'db.check', f'{account_id}:{row["db_name"]}:{status}', clock())
            return {'ok': status == 'OK', 'db_name': row['db_name'], 'status': status, 'details': checks}

    @router.post('/databases/{db_id}/repair')
    def repair_database(request: Request, account_id: str, db_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            row = connection.execute('SELECT * FROM hosting_databases WHERE id=? AND account_id=?', (db_id, account_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'قاعدة البيانات غير موجودة')
            db_file = _db_sandbox_path(account_id, row['db_name'])
            details = []
            if db_file.is_file():
                con = sqlite3.connect(db_file, timeout=10)
                try:
                    con.execute('REINDEX')
                    con.execute('VACUUM')
                    res = [r[0] for r in con.execute('PRAGMA integrity_check').fetchall()]
                    details = [f'REINDEX & VACUUM completed ({", ".join(res)})']
                finally:
                    con.close()
            else:
                details = [f'{row["db_name"]}: clean state verified']
            _audit(connection, user['id'], 'db.repair', f'{account_id}:{row["db_name"]}', clock())
            return {'ok': True, 'db_name': row['db_name'], 'status': 'Repaired', 'details': details}

    @router.delete('/databases/{db_id}')
    def delete_database(request: Request, account_id: str, db_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            row = connection.execute('SELECT * FROM hosting_databases WHERE id=? AND account_id=?', (db_id, account_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'قاعدة البيانات غير موجودة')
            rt = get_runtime()
            if rt.is_live:
                try:
                    rt.databases.drop_database(row['db_name'])
                except AdapterError as error:
                    raise HTTPException(502, str(error)) from error
            ts = clock()
            connection.execute('DELETE FROM hosting_db_grants WHERE db_id=?', (db_id,))
            connection.execute('DELETE FROM hosting_databases WHERE id=?', (db_id,))
            connection.execute(
                'UPDATE account_quotas SET databases_used=MAX(0, databases_used-1), updated=? WHERE account_id=?',
                (ts, account_id),
            )
            _db_sandbox_path(account_id, row['db_name']).unlink(missing_ok=True)
            _audit(connection, user['id'], 'db.delete', f'{account_id}:{row["db_name"]}', ts)
            return {'ok': True}

    @router.post('/db-users')
    def create_db_user(request: Request, account_id: str, body: DbUserCreateInput):
        uname = body.db_user.strip().lower()
        if not DB_IDENT_RE.fullmatch(uname):
            raise HTTPException(422, 'اسم مستخدم قاعدة البيانات غير صالح')
        host = body.host.strip()
        if host not in ('localhost', '127.0.0.1', '%'):
            try:
                ipaddress.IPv4Address(host)
            except ValueError:
                raise HTTPException(422, 'مضيف الاتصال غير صالح')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            ts = clock()
            uid = secrets.token_hex(12)
            try:
                connection.execute(
                    'INSERT INTO hosting_db_users VALUES(?,?,?,?,?,?)',
                    (uid, account_id, uname, _hash_secret(body.password), host, ts),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, 'اسم مستخدم قاعدة البيانات مستخدم بالفعل')
            rt = get_runtime()
            if rt.is_live:
                try:
                    rt.databases.create_user(uname, body.password, host=host)
                except AdapterError as error:
                    raise HTTPException(502, str(error)) from error
            _audit(connection, user['id'], 'db.user_create', f'{account_id}:{uname}', ts)
            return dict(connection.execute(
                'SELECT id, account_id, db_user, host, created FROM hosting_db_users WHERE id=?', (uid,)
            ).fetchone())

    @router.post('/db-users/{user_id}/password')
    def change_db_user_password(request: Request, account_id: str, user_id: str, body: DbUserPasswordInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            row = connection.execute('SELECT id, db_user FROM hosting_db_users WHERE id=? AND account_id=?', (user_id, account_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'مستخدم قاعدة البيانات غير موجود')
            connection.execute('UPDATE hosting_db_users SET password_hash=? WHERE id=?', (_hash_secret(body.password), user_id))
            _audit(connection, user['id'], 'db.user_password', f'{account_id}:{row["db_user"]}', clock())
            return {'ok': True}

    @router.post('/db-users/{user_id}/rename')
    def rename_db_user(request: Request, account_id: str, user_id: str, body: DbUserRenameInput):
        new_user = body.new_user.strip().lower()
        if not DB_IDENT_RE.fullmatch(new_user):
            raise HTTPException(422, 'اسم مستخدم قاعدة البيانات غير صالح')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            row = connection.execute('SELECT * FROM hosting_db_users WHERE id=? AND account_id=?', (user_id, account_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'مستخدم قاعدة البيانات غير موجود')
            try:
                connection.execute('UPDATE hosting_db_users SET db_user=? WHERE id=? AND account_id=?', (new_user, user_id, account_id))
            except sqlite3.IntegrityError:
                raise HTTPException(409, 'اسم مستخدم قاعدة البيانات مستخدم بالفعل')
            _audit(connection, user['id'], 'db.user_rename', f'{account_id}:{row["db_user"]}->{new_user}', clock())
            return dict(connection.execute(
                'SELECT id, account_id, db_user, host, created FROM hosting_db_users WHERE id=?', (user_id,)
            ).fetchone())

    @router.delete('/db-users/{user_id}')
    def delete_db_user(request: Request, account_id: str, user_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            row = connection.execute('SELECT id, db_user FROM hosting_db_users WHERE id=? AND account_id=?', (user_id, account_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'مستخدم قاعدة البيانات غير موجود')
            connection.execute('DELETE FROM hosting_db_grants WHERE user_id=?', (user_id,))
            connection.execute('DELETE FROM hosting_db_users WHERE id=?', (user_id,))
            _audit(connection, user['id'], 'db.user_delete', f'{account_id}:{row["db_user"]}', clock())
            return {'ok': True}

    @router.post('/db-grants')
    def grant_db_user(request: Request, account_id: str, body: DbGrantInput):
        normalized = _normalize_privileges(body.privileges)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            db = connection.execute('SELECT id, db_name FROM hosting_databases WHERE id=? AND account_id=?', (body.db_id, account_id)).fetchone()
            dbu = connection.execute('SELECT id, db_user, host FROM hosting_db_users WHERE id=? AND account_id=?', (body.user_id, account_id)).fetchone()
            if db is None or dbu is None:
                raise HTTPException(404, 'قاعدة البيانات أو المستخدم غير موجود')
            rt = get_runtime()
            if rt.is_live:
                try:
                    priv_list = [p.strip() for p in normalized.split(',') if p.strip()]
                    rt.databases.grant_privileges(db['db_name'], dbu['db_user'], priv_list, host=dbu['host'])
                except AdapterError as error:
                    raise HTTPException(502, str(error)) from error
            ts = clock()
            connection.execute(
                'INSERT OR REPLACE INTO hosting_db_grants VALUES(?,?,?,?)',
                (body.db_id, body.user_id, normalized, ts),
            )
            _audit(connection, user['id'], 'db.grant', f'{body.db_id}:{body.user_id}', ts)
            return {'ok': True, 'privileges': normalized}

    @router.delete('/db-grants/{db_id}/{user_id}')
    def revoke_db_user(request: Request, account_id: str, db_id: str, user_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            db = connection.execute('SELECT id, db_name FROM hosting_databases WHERE id=? AND account_id=?', (db_id, account_id)).fetchone()
            dbu = connection.execute('SELECT id, db_user, host FROM hosting_db_users WHERE id=? AND account_id=?', (user_id, account_id)).fetchone()
            if db is None:
                raise HTTPException(404, 'قاعدة البيانات غير موجودة')
            rt = get_runtime()
            if rt.is_live and dbu is not None:
                try:
                    rt.databases.revoke_privileges(db['db_name'], dbu['db_user'], host=dbu['host'])
                except AdapterError as error:
                    raise HTTPException(502, str(error)) from error
            connection.execute('DELETE FROM hosting_db_grants WHERE db_id=? AND user_id=?', (db_id, user_id))
            _audit(connection, user['id'], 'db.revoke', f'{db_id}:{user_id}', clock())
            return {'ok': True}

    # --- 3. Email Accounts, Forwarders, Autoresponders, Deliverability ---

    @router.get('/mail')
    def list_mail(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            account = _authorize_account(connection, user, account_id)
            accounts = [dict(r) for r in connection.execute(
                'SELECT id, account_id, email, local_part, domain, quota_mb, status, created FROM mail_accounts WHERE account_id=? ORDER BY created DESC',
                (account_id,),
            ).fetchall()]
            forwarders = [dict(r) for r in connection.execute(
                'SELECT * FROM mail_forwarders WHERE account_id=? ORDER BY created DESC', (account_id,)
            ).fetchall()]
            autoresponders = [dict(r) for r in connection.execute(
                'SELECT * FROM mail_autoresponders WHERE account_id=? ORDER BY updated DESC', (account_id,)
            ).fetchall()]
            settings = connection.execute('SELECT * FROM mail_settings WHERE account_id=?', (account_id,)).fetchone()
            settings_dict = dict(settings) if settings else {
                'account_id': account_id, 'spam_filter': 1, 'spam_threshold': 5,
                'catch_all_mode': 'reject', 'catch_all_target': '', 'dkim_enabled': 1,
                'spf_policy': 'v=spf1 +a +mx ~all',
            }
            txt_records = [
                r['value'] for r in connection.execute(
                    "SELECT value FROM dns_records WHERE account_id=? AND domain=? AND record_type='TXT'",
                    (account_id, account['domain']),
                ).fetchall()
            ]
            mx_records = connection.execute(
                "SELECT 1 FROM dns_records WHERE account_id=? AND domain=? AND record_type='MX'",
                (account_id, account['domain']),
            ).fetchall()
            deliverability = {
                'domain': account['domain'],
                'has_mx': bool(mx_records),
                'has_spf': any('v=spf1' in v for v in txt_records),
                'has_dmarc': any('v=DMARC1' in v for v in txt_records),
                'dkim_enabled': bool(settings_dict['dkim_enabled']),
            }
            return {
                'accounts': accounts,
                'forwarders': forwarders,
                'autoresponders': autoresponders,
                'settings': settings_dict,
                'deliverability': deliverability,
            }

    @router.post('/mail/accounts')
    def create_mail_account(request: Request, account_id: str, body: MailAccountInput):
        local = body.local_part.strip().lower()
        if not MAIL_LOCAL_RE.fullmatch(local):
            raise HTTPException(422, 'اسم صندوق البريد غير صالح')
        domain = _validate_domain(body.domain)
        email = f'{local}@{domain}'
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize_account(connection, user, account_id, writable=True)
            if domain not in _account_owned_domains(connection, account):
                raise HTTPException(404, 'النطاق غير تابع لهذا الحساب')
            packages_quotas.check_quota(connection, account_id, 'emails', delta=1)
            ts = clock()
            mid = secrets.token_hex(12)
            try:
                connection.execute(
                    'INSERT INTO mail_accounts VALUES(?,?,?,?,?,?,?,?,?)',
                    (mid, account_id, email, local, domain, _hash_secret(body.password), body.quota_mb, 'active', ts),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, 'عنوان البريد مسجل بالفعل')
            connection.execute(
                'UPDATE account_quotas SET emails_used=emails_used+1, updated=? WHERE account_id=?',
                (ts, account_id),
            )
            _audit(connection, user['id'], 'mail.account_create', email, ts)
            return dict(connection.execute(
                'SELECT id, account_id, email, local_part, domain, quota_mb, status, created FROM mail_accounts WHERE id=?',
                (mid,),
            ).fetchone())

    @router.delete('/mail/accounts/{mail_id}')
    def delete_mail_account(request: Request, account_id: str, mail_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            row = connection.execute('SELECT * FROM mail_accounts WHERE id=? AND account_id=?', (mail_id, account_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'حساب البريد غير موجود')
            ts = clock()
            connection.execute('DELETE FROM mail_accounts WHERE id=?', (mail_id,))
            connection.execute(
                'UPDATE account_quotas SET emails_used=MAX(0, emails_used-1), updated=? WHERE account_id=?',
                (ts, account_id),
            )
            _audit(connection, user['id'], 'mail.account_delete', row['email'], ts)
            return {'ok': True}

    @router.post('/mail/forwarders')
    def create_forwarder(request: Request, account_id: str, body: MailForwarderInput):
        src = body.source_email.strip().lower()
        dst = body.destination_email.strip().lower()
        if '@' not in src or '@' not in dst:
            raise HTTPException(422, 'صيغة البريد غير صالحة')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize_account(connection, user, account_id, writable=True)
            if src.split('@', 1)[1] not in _account_owned_domains(connection, account):
                raise HTTPException(404, 'نطاق البريد المصدر غير تابع للحساب')
            fid = secrets.token_hex(12)
            ts = clock()
            connection.execute('INSERT INTO mail_forwarders VALUES(?,?,?,?,?)', (fid, account_id, src, dst, ts))
            _audit(connection, user['id'], 'mail.forwarder_add', f'{src}->{dst}', ts)
            return dict(connection.execute('SELECT * FROM mail_forwarders WHERE id=?', (fid,)).fetchone())

    @router.delete('/mail/forwarders/{forwarder_id}')
    def delete_forwarder(request: Request, account_id: str, forwarder_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            if not connection.execute('SELECT 1 FROM mail_forwarders WHERE id=? AND account_id=?', (forwarder_id, account_id)).fetchone():
                raise HTTPException(404, 'التحويل غير موجود')
            connection.execute('DELETE FROM mail_forwarders WHERE id=?', (forwarder_id,))
            return {'ok': True}

    @router.put('/mail/autoresponders')
    def put_autoresponder(request: Request, account_id: str, body: MailAutoresponderInput):
        email = body.email.strip().lower()
        if '@' not in email:
            raise HTTPException(422, 'صيغة البريد غير صالحة')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize_account(connection, user, account_id, writable=True)
            if email.split('@', 1)[1] not in _account_owned_domains(connection, account):
                raise HTTPException(404, 'النطاق غير تابع للحساب')
            ts = clock()
            aid = secrets.token_hex(12)
            connection.execute(
                '''
                INSERT INTO mail_autoresponders(id, account_id, email, subject, body, enabled, updated)
                VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(account_id, email) DO UPDATE SET
                    subject=excluded.subject, body=excluded.body, enabled=excluded.enabled, updated=excluded.updated
                ''',
                (aid, account_id, email, body.subject.strip(), body.body.strip(), 1 if body.enabled else 0, ts),
            )
            _audit(connection, user['id'], 'mail.autoresponder_set', email, ts)
            return dict(connection.execute('SELECT * FROM mail_autoresponders WHERE account_id=? AND email=?', (account_id, email)).fetchone())

    @router.put('/mail/settings')
    def put_mail_settings(request: Request, account_id: str, body: MailSettingsInput):
        if body.catch_all_mode not in ('reject', 'forward', 'blackhole'):
            raise HTTPException(422, 'وضع العنوان الافتراضي غير صالح')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            ts = clock()
            connection.execute(
                '''
                INSERT OR REPLACE INTO mail_settings(account_id, spam_filter, spam_threshold, catch_all_mode, catch_all_target, dkim_enabled, spf_policy, updated)
                VALUES(?,?,?,?,?,?,?,?)
                ''',
                (account_id, 1 if body.spam_filter else 0, body.spam_threshold, body.catch_all_mode, body.catch_all_target.strip(), 1 if body.dkim_enabled else 0, body.spf_policy.strip(), ts),
            )
            _audit(connection, user['id'], 'mail.settings_updated', account_id, ts)
            return dict(connection.execute('SELECT * FROM mail_settings WHERE account_id=?', (account_id,)).fetchone())

    # --- 4. Hosting Security: SSL, SSH Keys, IP Blocks, Directory Privacy ---

    @router.get('/security-controls')
    def list_security_controls(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize_account(connection, user, account_id)
            certs = [dict(r) for r in connection.execute(
                'SELECT id, account_id, domain, issuer, subject, not_before, not_after, status, created FROM ssl_certificates WHERE account_id=? ORDER BY created DESC',
                (account_id,),
            ).fetchall()]
            keys = [dict(r) for r in connection.execute(
                'SELECT * FROM ssh_keys WHERE account_id=? ORDER BY created DESC', (account_id,)
            ).fetchall()]
            blocks = [dict(r) for r in connection.execute(
                'SELECT * FROM ip_blocks WHERE account_id=? ORDER BY created DESC', (account_id,)
            ).fetchall()]
            dir_privacy = [dict(r) for r in connection.execute(
                'SELECT id, account_id, rel_path, realm, username, enabled, updated FROM directory_privacy WHERE account_id=? ORDER BY updated DESC',
                (account_id,),
            ).fetchall()]
            return {'ssl': certs, 'ssh_keys': keys, 'ip_blocks': blocks, 'directory_privacy': dir_privacy}

    @router.post('/ssl')
    def issue_ssl(request: Request, account_id: str, body: SslIssueInput):
        domain = _validate_domain(body.domain)
        if body.mode not in ('self-signed', 'custom', 'letsencrypt'):
            raise HTTPException(422, 'وضع الشهادة غير صالح (self-signed / custom / letsencrypt)')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize_account(connection, user, account_id, writable=True)
            if domain not in _account_owned_domains(connection, account):
                raise HTTPException(404, 'النطاق غير تابع للحساب')
            ts = clock()
            rt = get_runtime()
            if body.mode == 'letsencrypt':
                if not rt.is_live:
                    raise HTTPException(422, 'إصدار Let\'s Encrypt ACME يتطلب تشغيل النظام على خادم Linux بوضع MADAR_EXECUTION_MODE=linux')
                pref = connection.execute('SELECT contact_email FROM account_preferences WHERE account_id=?', (account_id,)).fetchone()
                email_addr = (pref['contact_email'] if pref and pref['contact_email'] else None) or f'admin@{domain}'
                unix_user = derive_unix_username(account['domain'], account_id)
                webroot = rt.web.home_base / unix_user / 'public_html'
                try:
                    le = rt.ssl.issue_letsencrypt(domain, webroot=webroot, email=email_addr)
                    php_row = connection.execute('SELECT php_version, compression_gzip FROM php_configs WHERE account_id=?', (account_id,)).fetchone()
                    rt.web.apply_vhost(
                        domain=domain,
                        username=unix_user,
                        php_version=php_row['php_version'] if php_row else '8.2',
                        ssl_cert=le['cert_path'],
                        ssl_key=le['key_path'],
                        gzip_enabled=bool(php_row['compression_gzip']) if php_row else True,
                        account_home=state / 'homes' / account_id,
                    )
                except AdapterError as error:
                    raise HTTPException(502, str(error)) from error
                cert_pem = Path(le['cert_path']).read_text(encoding='utf-8') if Path(le['cert_path']).is_file() else f'MANAGED:{le["cert_path"]}'
                subject = f'CN={domain}'
                issuer = "Let's Encrypt (ACME)"
                not_before = ts
                not_after = ts + 90 * 86400
            elif body.mode == 'self-signed':
                cert_pem, subject, not_before, not_after = _issue_self_signed_cert(domain)
                issuer = 'Madar Local Self-Signed'
            else:
                if not body.cert_pem or 'BEGIN CERTIFICATE' not in body.cert_pem:
                    raise HTTPException(422, 'يرجى إدخال شهادة PEM صالحة')
                try:
                    parsed = x509.load_pem_x509_certificate(body.cert_pem.encode('utf-8'))
                except Exception as error:
                    raise HTTPException(422, 'تعذر قراءة الشهادة بصيغة PEM') from error
                cert_pem = body.cert_pem.strip()
                subject = parsed.subject.rfc4514_string()
                issuer = parsed.issuer.rfc4514_string()
                not_before = int(parsed.not_valid_before_utc.timestamp())
                not_after = int(parsed.not_valid_after_utc.timestamp())
            cid = secrets.token_hex(12)
            connection.execute(
                'INSERT INTO ssl_certificates VALUES(?,?,?,?,?,?,?,?,?,?)',
                (cid, account_id, domain, issuer, subject, not_before, not_after, cert_pem, 'active', ts),
            )
            _audit(connection, user['id'], 'ssl.install', f'{domain}:{body.mode}', ts)
            return dict(connection.execute(
                'SELECT id, account_id, domain, issuer, subject, not_before, not_after, status, created FROM ssl_certificates WHERE id=?',
                (cid,),
            ).fetchone())

    @router.post('/ssh-keys')
    def add_ssh_key(request: Request, account_id: str, body: SshKeyInput):
        parts = body.public_key.strip().split()
        if len(parts) < 2 or parts[0] not in SSH_ALGO_RE:
            raise HTTPException(422, 'صيغة مفتاح SSH العام غير صالحة')
        try:
            key_bytes = base64.b64decode(parts[1], validate=True)
        except Exception as error:
            raise HTTPException(422, 'بيانات مفتاح SSH غير صالحة') from error
        fingerprint = 'SHA256:' + base64.b64encode(hashlib.sha256(key_bytes).digest()).decode('ascii').rstrip('=')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            ts = clock()
            kid = secrets.token_hex(12)
            connection.execute(
                'INSERT INTO ssh_keys VALUES(?,?,?,?,?,?,?)',
                (kid, account_id, body.label.strip(), parts[0], ' '.join(parts[:2]), fingerprint, ts),
            )
            _audit(connection, user['id'], 'ssh.key_add', f'{account_id}:{fingerprint}', ts)
            return dict(connection.execute('SELECT * FROM ssh_keys WHERE id=?', (kid,)).fetchone())

    @router.delete('/ssh-keys/{key_id}')
    def delete_ssh_key(request: Request, account_id: str, key_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            if not connection.execute('SELECT 1 FROM ssh_keys WHERE id=? AND account_id=?', (key_id, account_id)).fetchone():
                raise HTTPException(404, 'المفتاح غير موجود')
            connection.execute('DELETE FROM ssh_keys WHERE id=?', (key_id,))
            return {'ok': True}

    @router.post('/ip-blocks')
    def add_ip_block(request: Request, account_id: str, body: IpBlockInput):
        try:
            normalized = str(ipaddress.ip_network(body.cidr_or_ip.strip(), strict=False))
        except ValueError as error:
            raise HTTPException(422, 'عنوان IP أو نطاق CIDR غير صالح') from error
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            ts = clock()
            bid = secrets.token_hex(12)
            try:
                connection.execute(
                    'INSERT INTO ip_blocks VALUES(?,?,?,?,?)',
                    (bid, account_id, normalized, body.reason.strip(), ts),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, 'العنوان محظور بالفعل')
            _audit(connection, user['id'], 'security.ip_block', f'{account_id}:{normalized}', ts)
            return dict(connection.execute('SELECT * FROM ip_blocks WHERE id=?', (bid,)).fetchone())

    @router.delete('/ip-blocks/{block_id}')
    def delete_ip_block(request: Request, account_id: str, block_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            if not connection.execute('SELECT 1 FROM ip_blocks WHERE id=? AND account_id=?', (block_id, account_id)).fetchone():
                raise HTTPException(404, 'سجل الحظر غير موجود')
            connection.execute('DELETE FROM ip_blocks WHERE id=?', (block_id,))
            return {'ok': True}

    @router.put('/directory-privacy')
    def set_directory_privacy(request: Request, account_id: str, body: DirectoryPrivacyInput):
        file_history.safe_target(state, account_id, body.rel_path)
        if not re.fullmatch(r'^[a-zA-Z0-9._-]{2,32}$', body.username):
            raise HTTPException(422, 'اسم المستخدم غير صالح')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            ts = clock()
            pid = secrets.token_hex(12)
            connection.execute(
                '''
                INSERT INTO directory_privacy(id, account_id, rel_path, realm, username, password_hash, enabled, updated)
                VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(account_id, rel_path) DO UPDATE SET
                    realm=excluded.realm, username=excluded.username, password_hash=excluded.password_hash,
                    enabled=excluded.enabled, updated=excluded.updated
                ''',
                (pid, account_id, body.rel_path, body.realm.strip(), body.username, _hash_secret(body.password), 1 if body.enabled else 0, ts),
            )
            _audit(connection, user['id'], 'security.dir_privacy', f'{account_id}:{body.rel_path}', ts)
            return dict(connection.execute(
                'SELECT id, account_id, rel_path, realm, username, enabled, updated FROM directory_privacy WHERE account_id=? AND rel_path=?',
                (account_id, body.rel_path),
            ).fetchone())

    # --- 5. Software: PHP, Cron Jobs, FTP, Error Pages ---

    @router.get('/software')
    def get_software(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            account = _authorize_account(connection, user, account_id)
            php = connection.execute('SELECT * FROM php_configs WHERE account_id=?', (account_id,)).fetchone()
            php_dict = dict(php) if php else {
                'account_id': account_id, 'php_version': '8.2', 'memory_limit': '256M',
                'upload_max_filesize': '64M', 'max_execution_time': 60,
                'display_errors': 0, 'compression_gzip': 1,
            }
            crons = [dict(r) for r in connection.execute(
                'SELECT * FROM cron_jobs WHERE account_id=? ORDER BY created DESC', (account_id,)
            ).fetchall()]
            ftps = [dict(r) for r in connection.execute(
                'SELECT id, account_id, username, rel_path, quota_mb, status, created FROM ftp_accounts WHERE account_id=? ORDER BY created DESC',
                (account_id,),
            ).fetchall()]
            err_pages = [dict(r) for r in connection.execute(
                'SELECT * FROM error_pages WHERE account_id=? ORDER BY status_code ASC', (account_id,)
            ).fetchall()]
            web_adapter = NginxPhpFpmAdapter(DryRunRunner())
            vhost_preview = web_adapter.render_nginx_vhost(account['domain'], f'u{account_id[:10]}', php_dict['php_version'])
            return {
                'php': php_dict,
                'cron_jobs': crons,
                'ftp_accounts': ftps,
                'error_pages': err_pages,
                'vhost_preview': vhost_preview,
            }

    @router.put('/php')
    def update_php(request: Request, account_id: str, body: PhpConfigInput):
        if body.php_version not in PHP_VERSIONS or body.memory_limit not in MEMORY_LIMITS or body.upload_max_filesize not in UPLOAD_LIMITS:
            raise HTTPException(422, 'قيم إعدادات PHP غير مدعومة')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize_account(connection, user, account_id, writable=True)
            ts = clock()
            connection.execute(
                '''
                INSERT OR REPLACE INTO php_configs(account_id, php_version, memory_limit, upload_max_filesize, max_execution_time, display_errors, compression_gzip, updated)
                VALUES(?,?,?,?,?,?,?,?)
                ''',
                (account_id, body.php_version, body.memory_limit, body.upload_max_filesize, body.max_execution_time, 1 if body.display_errors else 0, 1 if body.compression_gzip else 0, ts),
            )
            row = connection.execute('SELECT * FROM php_configs WHERE account_id=?', (account_id,)).fetchone()
            _sync_desired_vhost(connection, account, row, user['id'], ts)
            rt = get_runtime()
            if rt.is_live:
                unix_user = derive_unix_username(account['domain'], account_id)
                extra_doms = connection.execute('SELECT domain, docroot FROM hosting_domains WHERE account_id=?', (account_id,)).fetchall()
                targets = [(account['domain'], 'public_html')] + [(d['domain'], d['docroot']) for d in extra_doms]
                try:
                    for dom, droot in targets:
                        rt.web.apply_vhost(
                            domain=dom, username=unix_user, php_version=body.php_version,
                            docroot=droot, gzip_enabled=bool(body.compression_gzip),
                            memory_limit=body.memory_limit,
                            upload_max_filesize=body.upload_max_filesize,
                            account_home=state / 'homes' / account_id,
                        )
                except AdapterError as error:
                    raise HTTPException(502, str(error)) from error
            _audit(connection, user['id'], 'php.config_updated', f'{account_id}:{body.php_version}', ts)
            return dict(row)

    @router.post('/cron-jobs')
    def add_cron_job(request: Request, account_id: str, body: CronJobInput):
        schedule = _validate_cron(body.schedule)
        if any(ch in body.command for ch in ('\n', '\r', '\x00')):
            raise HTTPException(422, 'الأمر يحتوي على محارف غير صالحة')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            ts = clock()
            cid = secrets.token_hex(12)
            connection.execute(
                'INSERT INTO cron_jobs VALUES(?,?,?,?,?,?)',
                (cid, account_id, schedule, body.command.strip(), 1 if body.enabled else 0, ts),
            )
            _audit(connection, user['id'], 'cron.create', f'{account_id}:{schedule}', ts)
            return dict(connection.execute('SELECT * FROM cron_jobs WHERE id=?', (cid,)).fetchone())

    @router.delete('/cron-jobs/{cron_id}')
    def delete_cron_job(request: Request, account_id: str, cron_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            if not connection.execute('SELECT 1 FROM cron_jobs WHERE id=? AND account_id=?', (cron_id, account_id)).fetchone():
                raise HTTPException(404, 'المهمة غير موجودة')
            connection.execute('DELETE FROM cron_jobs WHERE id=?', (cron_id,))
            return {'ok': True}

    @router.post('/ftp-accounts')
    def create_ftp_account(request: Request, account_id: str, body: FtpAccountInput):
        uname = body.username.strip().lower()
        if not FTP_USER_RE.fullmatch(uname):
            raise HTTPException(422, 'اسم مستخدم FTP غير صالح')
        target = file_history.safe_target(state, account_id, body.rel_path)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            ts = clock()
            fid = secrets.token_hex(12)
            try:
                connection.execute(
                    'INSERT INTO ftp_accounts VALUES(?,?,?,?,?,?,?,?)',
                    (fid, account_id, uname, body.rel_path, _hash_secret(body.password), body.quota_mb, 'active', ts),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, 'اسم مستخدم FTP مستخدم بالفعل')
            target.mkdir(mode=0o700, parents=True, exist_ok=True)
            _audit(connection, user['id'], 'ftp.create', f'{account_id}:{uname}', ts)
            return dict(connection.execute(
                'SELECT id, account_id, username, rel_path, quota_mb, status, created FROM ftp_accounts WHERE id=?',
                (fid,),
            ).fetchone())

    @router.delete('/ftp-accounts/{ftp_id}')
    def delete_ftp_account(request: Request, account_id: str, ftp_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            if not connection.execute('SELECT 1 FROM ftp_accounts WHERE id=? AND account_id=?', (ftp_id, account_id)).fetchone():
                raise HTTPException(404, 'حساب FTP غير موجود')
            connection.execute('DELETE FROM ftp_accounts WHERE id=?', (ftp_id,))
            return {'ok': True}

    @router.put('/error-pages')
    def set_error_page(request: Request, account_id: str, body: ErrorPageInput):
        if body.status_code not in (400, 401, 403, 404, 500, 502, 503):
            raise HTTPException(422, 'رمز خطأ HTTP غير مدعوم')
        file_history.safe_target(state, account_id, body.rel_path)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            ts = clock()
            connection.execute(
                'INSERT OR REPLACE INTO error_pages VALUES(?,?,?,?)',
                (account_id, body.status_code, body.rel_path, ts),
            )
            _audit(connection, user['id'], 'error_page.set', f'{account_id}:{body.status_code}', ts)
            return dict(connection.execute('SELECT * FROM error_pages WHERE account_id=? AND status_code=?', (account_id, body.status_code)).fetchone())

    # --- 6. Disk Usage, Metrics & Preferences ---

    @router.get('/metrics')
    def get_metrics(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            account = _authorize_account(connection, user, account_id)
            home = state / 'homes' / account_id
            home_bytes = packages_quotas.measure_home_bytes(state, account_id)
            breakdown: list[dict[str, Any]] = []
            if home.exists() and not home.is_symlink():
                for child in sorted(home.iterdir()):
                    if child.is_symlink():
                        continue
                    if child.is_file():
                        breakdown.append({'name': child.name, 'kind': 'file', 'bytes': child.stat().st_size})
                    elif child.is_dir():
                        dir_bytes = sum(
                            f.stat().st_size for f in child.rglob('*') if f.is_file() and not f.is_symlink()
                        )
                        breakdown.append({'name': child.name, 'kind': 'directory', 'bytes': dir_bytes})
            backup_row = connection.execute(
                "SELECT COUNT(*) AS cnt, COALESCE(SUM(archive_bytes), 0) AS bytes FROM backup_archives WHERE account_id=? AND status != 'deleted'",
                (account_id,),
            ).fetchone()
            quota_row = connection.execute('SELECT * FROM account_quotas WHERE account_id=?', (account_id,)).fetchone()
            jobs = [dict(r) for r in connection.execute(
                'SELECT id, job_type, resource_key, state, attempts, error_message, created, updated FROM durable_jobs WHERE account_id=? ORDER BY created DESC LIMIT 20',
                (account_id,),
            ).fetchall()]
            states = [dict(r) for r in connection.execute(
                'SELECT resource_key, resource_type, sync_status, desired_version, observed_version, last_error, updated FROM resource_states WHERE account_id=? ORDER BY updated DESC',
                (account_id,),
            ).fetchall()]
            events = [dict(r) for r in connection.execute(
                'SELECT actor, action, target, created FROM audit WHERE target LIKE ? ORDER BY id DESC LIMIT 25',
                (f'%{account_id}%',),
            ).fetchall()]
            return {
                'account_id': account_id,
                'domain': account['domain'],
                'home_bytes': home_bytes,
                'backup_count': backup_row['cnt'],
                'backup_bytes': backup_row['bytes'],
                'breakdown': breakdown,
                'quota': dict(quota_row) if quota_row else None,
                'jobs': jobs,
                'resource_states': states,
                'audit': events,
            }

    @router.get('/preferences')
    def get_preferences(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize_account(connection, user, account_id)
            row = connection.execute('SELECT * FROM hosting_preferences WHERE account_id=?', (account_id,)).fetchone()
            if row is None:
                return {'account_id': account_id, 'contact_email': user['email'], 'language': 'ar', 'notify_backup': 1}
            return dict(row)

    @router.put('/preferences')
    def put_preferences(request: Request, account_id: str, body: PreferencesInput):
        if body.language not in ('ar', 'en'):
            raise HTTPException(422, 'اللغة غير مدعومة')
        if body.contact_email and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', body.contact_email.strip()):
            raise HTTPException(422, 'بريد الإشعارات غير صالح')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            ts = clock()
            connection.execute(
                'INSERT OR REPLACE INTO hosting_preferences VALUES(?,?,?,?,?)',
                (account_id, body.contact_email.strip().lower(), body.language, 1 if body.notify_backup else 0, ts),
            )
            _audit(connection, user['id'], 'preferences.updated', account_id, ts)
            return dict(connection.execute('SELECT * FROM hosting_preferences WHERE account_id=?', (account_id,)).fetchone())

    @router.get('/summary')
    def get_account_summary(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            account = _authorize_account(connection, user, account_id)
            home_bytes = packages_quotas.measure_home_bytes(state, account_id)
            quota = connection.execute('SELECT * FROM account_quotas WHERE account_id=?', (account_id,)).fetchone()
            php = connection.execute('SELECT php_version FROM php_configs WHERE account_id=?', (account_id,)).fetchone()
            meta_row = None
            try:
                meta_row = connection.execute('SELECT * FROM account_meta WHERE account_id=?', (account_id,)).fetchone()
            except Exception:
                meta_row = None
            ip_row = connection.execute("SELECT ip_address FROM server_ips WHERE kind='shared' ORDER BY created DESC LIMIT 1").fetchone()
            resolved_ip = (meta_row['ip_address'] if meta_row and meta_row['ip_address'] else None) or (
                ip_row['ip_address'] if ip_row and ip_row['ip_address'] and ip_row['ip_address'] != '127.0.0.1' else None
            )
            if not resolved_ip:
                try:
                    import socket
                    s_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    s_sock.connect(('8.8.8.8', 80))
                    resolved_ip = s_sock.getsockname()[0]
                    s_sock.close()
                except OSError:
                    resolved_ip = '127.0.0.1'
            ssl_count = connection.execute('SELECT COUNT(*) FROM ssl_certificates WHERE account_id=?', (account_id,)).fetchone()[0]
            clean_user = re.sub(r'[^a-z0-9_.-]', '', (account['name'] or '').strip().lower()) or account['domain'].split('.')[0]
            quota_dict = dict(quota) if quota else {}
            if meta_row and meta_row['quota_mb']:
                quota_dict['disk_quota_mb'] = meta_row['quota_mb']
            return {
                'account_id': account_id,
                'username': clean_user,
                'domain': account['domain'],
                'home_dir': f'/home/{clean_user}',
                'home_bytes': home_bytes,
                'server_ip': resolved_ip,
                'last_login_ip': request.client.host if request.client else '',
                'php_version': php['php_version'] if php else '8.2',
                'domains_count': 1 + connection.execute('SELECT COUNT(*) FROM hosting_domains WHERE account_id=?', (account_id,)).fetchone()[0],
                'databases_count': connection.execute('SELECT COUNT(*) FROM hosting_databases WHERE account_id=?', (account_id,)).fetchone()[0],
                'mail_count': connection.execute('SELECT COUNT(*) FROM mail_accounts WHERE account_id=?', (account_id,)).fetchone()[0],
                'ssl_count': ssl_count,
                'ssl_active': bool(ssl_count > 0),
                'backup_count': connection.execute("SELECT COUNT(*) FROM backup_archives WHERE account_id=? AND status!='deleted'", (account_id,)).fetchone()[0],
                'quota': quota_dict or None,
            }

    @router.post('/dns/mail-preset')
    def apply_mail_dns_preset(request: Request, account_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize_account(connection, user, account_id, writable=True)
            domain = account['domain']
            ts = clock()
            added = 0
            presets = [
                ('MX', '@', f'mail.{domain}.', 3600, 10),
                ('TXT', '@', 'v=spf1 +a +mx ~all', 3600, 10),
                ('TXT', '_dmarc', f'v=DMARC1; p=quarantine; rua=mailto:postmaster@{domain}', 3600, 10),
            ]
            for rtype, name, val, ttl, prio in presets:
                exists = connection.execute(
                    'SELECT 1 FROM dns_records WHERE account_id=? AND domain=? AND record_type=? AND name=?',
                    (account_id, domain, rtype, name),
                ).fetchone()
                if exists is None:
                    connection.execute(
                        'INSERT INTO dns_records VALUES(?,?,?,?,?,?,?,?,?)',
                        (secrets.token_hex(12), account_id, domain, rtype, name, val, ttl, prio, ts),
                    )
                    added += 1
            if added:
                _sync_desired_dns(connection, account, domain, user['id'], ts)
                _audit(connection, user['id'], 'dns.mail_preset', f'{domain}:{added}', ts)
            return {'added': added, 'domain': domain}

    @router.get('/ssl/{cert_id}/pem')
    def get_ssl_pem(request: Request, account_id: str, cert_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize_account(connection, user, account_id)
            row = connection.execute(
                'SELECT * FROM ssl_certificates WHERE id=? AND account_id=?', (cert_id, account_id)
            ).fetchone()
            if row is None:
                raise HTTPException(404, 'الشهادة غير موجودة')
            return dict(row)

    @router.patch('/cron-jobs/{cron_id}')
    def toggle_cron_job(request: Request, account_id: str, cron_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            row = connection.execute('SELECT * FROM cron_jobs WHERE id=? AND account_id=?', (cron_id, account_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'المهمة غير موجودة')
            new_val = 0 if row['enabled'] else 1
            connection.execute('UPDATE cron_jobs SET enabled=? WHERE id=?', (new_val, cron_id))
            return dict(connection.execute('SELECT * FROM cron_jobs WHERE id=?', (cron_id,)).fetchone())

    @router.patch('/mail/accounts/{mail_id}')
    def update_mail_account(request: Request, account_id: str, mail_id: str, body: dict[str, Any]):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id, writable=True)
            row = connection.execute('SELECT * FROM mail_accounts WHERE id=? AND account_id=?', (mail_id, account_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'صندوق البريد غير موجود')
            if 'quota_mb' in body:
                q = int(body['quota_mb'])
                if q < 10 or q > 102400:
                    raise HTTPException(422, 'السعة غير صالحة')
                connection.execute('UPDATE mail_accounts SET quota_mb=? WHERE id=?', (q, mail_id))
            if 'password' in body and body['password']:
                pwd = str(body['password'])
                if len(pwd) < 10:
                    raise HTTPException(422, 'كلمة المرور قصيرة جدًا')
                connection.execute('UPDATE mail_accounts SET password_hash=? WHERE id=?', (_hash_secret(pwd), mail_id))
            return dict(connection.execute(
                'SELECT id, account_id, email, local_part, domain, quota_mb, status, created FROM mail_accounts WHERE id=?',
                (mail_id,),
            ).fetchone())

    return router
