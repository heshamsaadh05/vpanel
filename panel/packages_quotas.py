"""Hosting packages, account resource quotas, reseller pools, and scoped delegation tokens.

Isolated P0-A/P1 foundation module: enforces package limits, reseller pool capacity,
actual local home-directory disk measurement, and least-privilege scoped API tokens.
"""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import time
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

MIGRATION_VERSION = '005_packages_quotas'
SLUG_RE = re.compile(r'^[a-z0-9][a-z0-9-]{1,47}$')
ACCOUNT_ID_RE = re.compile(r'^[a-f0-9]{24}$|^[a-zA-Z0-9_-]{3,32}$')
ALLOWED_SCOPES = frozenset({
    'files:read',
    'files:write',
    'backups:read',
    'backups:write',
    'jobs:read',
    'jobs:write',
    'quotas:read',
    'packages:read',
})


def clock() -> int:
    return int(time.time())


def _token_hash(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode('utf-8')).hexdigest()


def _audit(connection: sqlite3.Connection, actor: str, action: str, target: str, now: int) -> None:
    connection.execute(
        'INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)',
        (str(actor), action, str(target), now),
    )


def migrate(database: Callable[[], Any]) -> None:
    """Apply migration 005_packages_quotas idempotently."""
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


def measure_home_bytes(state: Path, account_id: str) -> int:
    """Measure local regular-file disk usage for an account without following symlinks."""
    if not ACCOUNT_ID_RE.fullmatch(account_id):
        raise HTTPException(404, 'الحساب غير موجود')
    home = state / 'homes' / account_id
    if not home.exists():
        return 0
    if home.is_symlink():
        raise HTTPException(400, 'الروابط الرمزية غير مدعومة')
    total = 0
    for root, dirs, files in os.walk(home, followlinks=False):
        root_path = Path(root)
        safe_dirs = []
        for dirname in dirs:
            if (root_path / dirname).is_symlink():
                raise HTTPException(400, 'الروابط الرمزية غير مدعومة داخل مساحة الحساب')
            safe_dirs.append(dirname)
        dirs[:] = safe_dirs
        for filename in files:
            info = (root_path / filename).lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                raise HTTPException(400, 'يحتوي الحساب على ملف أو رابط غير مدعوم')
            total += info.st_size
    return total


def create_package(
    connection: sqlite3.Connection,
    name: str,
    slug: str,
    disk_mb: int,
    bandwidth_mb: int,
    max_domains: int,
    max_databases: int,
    max_emails: int,
    max_backups: int,
    actor: str,
    reseller_id: Optional[str] = None,
    now: Optional[int] = None,
) -> dict[str, Any]:
    if not SLUG_RE.fullmatch(slug):
        raise HTTPException(422, 'معرّف الباقة يجب أن يتكون من أحرف إنجليزية صغيرة وأرقام وشرطات')
    if reseller_id is not None:
        reseller = connection.execute('SELECT role FROM users WHERE id=?', (reseller_id,)).fetchone()
        if reseller is None or reseller['role'] not in ('reseller', 'admin'):
            raise HTTPException(404, 'الموزّع غير موجود')
    if connection.execute('SELECT 1 FROM hosting_packages WHERE slug=? OR name=?', (slug, name)).fetchone():
        raise HTTPException(409, 'اسم الباقة أو معرّفها مستخدم مسبقًا')
    ts = clock() if now is None else int(now)
    pkg_id = secrets.token_hex(12)
    connection.execute(
        '''
        INSERT INTO hosting_packages(
            id, name, slug, disk_mb, bandwidth_mb, max_domains, max_databases,
            max_emails, max_backups, reseller_id, active, created, updated
        ) VALUES(?,?,?,?,?,?,?,?,?,?,1,?,?)
        ''',
        (pkg_id, name.strip(), slug, disk_mb, bandwidth_mb, max_domains, max_databases, max_emails, max_backups, reseller_id, ts, ts),
    )
    _audit(connection, actor, 'package.create', f'{pkg_id}:{slug}', ts)
    return dict(connection.execute('SELECT * FROM hosting_packages WHERE id=?', (pkg_id,)).fetchone())


def set_reseller_allocation(
    connection: sqlite3.Connection,
    reseller_id: str,
    max_accounts: int,
    max_disk_mb: int,
    max_bandwidth_mb: int,
    status: str,
    actor: str,
    now: Optional[int] = None,
) -> dict[str, Any]:
    if status not in ('active', 'suspended'):
        raise HTTPException(422, 'حالة الموزّع غير صالحة')
    reseller = connection.execute('SELECT id, role FROM users WHERE id=?', (reseller_id,)).fetchone()
    if reseller is None or reseller['role'] != 'reseller':
        raise HTTPException(404, 'حساب الموزّع غير موجود')
    ts = clock() if now is None else int(now)
    existing = connection.execute('SELECT * FROM reseller_allocations WHERE reseller_id=?', (reseller_id,)).fetchone()
    if existing is None:
        connection.execute(
            '''
            INSERT INTO reseller_allocations(
                reseller_id, max_accounts, max_disk_mb, max_bandwidth_mb,
                accounts_used, disk_mb_allocated, bandwidth_mb_allocated, status, updated
            ) VALUES(?,?,?,?,0,0,0,?,?)
            ''',
            (reseller_id, max_accounts, max_disk_mb, max_bandwidth_mb, status, ts),
        )
    else:
        if (
            max_accounts < existing['accounts_used']
            or max_disk_mb < existing['disk_mb_allocated']
            or max_bandwidth_mb < existing['bandwidth_mb_allocated']
        ):
            raise HTTPException(409, 'الحد الجديد أقل من الموارد المخصصة بالفعل لحسابات الموزّع')
        connection.execute(
            '''
            UPDATE reseller_allocations
            SET max_accounts=?, max_disk_mb=?, max_bandwidth_mb=?, status=?, updated=?
            WHERE reseller_id=?
            ''',
            (max_accounts, max_disk_mb, max_bandwidth_mb, status, ts, reseller_id),
        )
    _audit(connection, actor, 'reseller.allocation_set', reseller_id, ts)
    return dict(connection.execute('SELECT * FROM reseller_allocations WHERE reseller_id=?', (reseller_id,)).fetchone())


def _recompute_reseller_usage(connection: sqlite3.Connection, reseller_id: str, now: int) -> None:
    agg = connection.execute(
        '''
        SELECT COUNT(*) AS cnt,
               COALESCE(SUM(disk_mb_limit), 0) AS disk_sum,
               COALESCE(SUM(bandwidth_mb_limit), 0) AS bw_sum
        FROM account_quotas WHERE reseller_id=?
        ''',
        (reseller_id,),
    ).fetchone()
    connection.execute(
        '''
        UPDATE reseller_allocations
        SET accounts_used=?, disk_mb_allocated=?, bandwidth_mb_allocated=?, updated=?
        WHERE reseller_id=?
        ''',
        (agg['cnt'], agg['disk_sum'], agg['bw_sum'], now, reseller_id),
    )


def assign_package_to_account(
    connection: sqlite3.Connection,
    account_id: str,
    package_id: str,
    actor: str,
    reseller_id: Optional[str] = None,
    state: Optional[Path] = None,
    now: Optional[int] = None,
) -> dict[str, Any]:
    """Assign a package to an account while enforcing reseller pool capacity."""
    account = connection.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
    if account is None:
        raise HTTPException(404, 'الحساب غير موجود')
    pkg = connection.execute('SELECT * FROM hosting_packages WHERE id=? AND active=1', (package_id,)).fetchone()
    if pkg is None:
        raise HTTPException(404, 'الباقة غير موجودة أو معطّلة')

    ts = clock() if now is None else int(now)
    existing_quota = connection.execute('SELECT * FROM account_quotas WHERE account_id=?', (account_id,)).fetchone()
    effective_reseller = reseller_id if reseller_id is not None else (existing_quota['reseller_id'] if existing_quota else None)

    if effective_reseller is not None:
        alloc = connection.execute(
            'SELECT * FROM reseller_allocations WHERE reseller_id=?', (effective_reseller,)
        ).fetchone()
        if alloc is None or alloc['status'] != 'active':
            raise HTTPException(409, 'تخصيص الموزّع غير مفعّل أو معلّق')
        prev_disk = existing_quota['disk_mb_limit'] if (existing_quota and existing_quota['reseller_id'] == effective_reseller) else 0
        prev_bw = existing_quota['bandwidth_mb_limit'] if (existing_quota and existing_quota['reseller_id'] == effective_reseller) else 0
        new_account_inc = 0 if (existing_quota and existing_quota['reseller_id'] == effective_reseller) else 1
        if alloc['accounts_used'] + new_account_inc > alloc['max_accounts']:
            raise HTTPException(409, 'تجاوز الموزّع الحد الأقصى لعدد الحسابات المخصصة')
        if alloc['disk_mb_allocated'] - prev_disk + pkg['disk_mb'] > alloc['max_disk_mb']:
            raise HTTPException(409, 'تجاوز الموزّع حصة القرص المخصصة له')
        if alloc['bandwidth_mb_allocated'] - prev_bw + pkg['bandwidth_mb'] > alloc['max_bandwidth_mb']:
            raise HTTPException(409, 'تجاوز الموزّع حصة الترافيك المخصصة له')

    disk_used = measure_home_bytes(state, account_id) if state is not None else (existing_quota['disk_bytes_used'] if existing_quota else 0)
    if disk_used > pkg['disk_mb'] * 1024 * 1024:
        raise HTTPException(409, 'الاستخدام الفعلي للقرص يتجاوز حد الباقة المختارة')

    if existing_quota is None:
        connection.execute(
            '''
            INSERT INTO account_quotas(
                account_id, package_id, reseller_id, disk_mb_limit, bandwidth_mb_limit,
                max_domains, max_databases, max_emails, max_backups,
                disk_bytes_used, domains_used, databases_used, emails_used, backups_used, updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,1,0,0,0,?)
            ''',
            (
                account_id, package_id, effective_reseller, pkg['disk_mb'], pkg['bandwidth_mb'],
                pkg['max_domains'], pkg['max_databases'], pkg['max_emails'], pkg['max_backups'],
                disk_used, ts,
            ),
        )
    else:
        if (
            existing_quota['domains_used'] > pkg['max_domains']
            or existing_quota['databases_used'] > pkg['max_databases']
            or existing_quota['emails_used'] > pkg['max_emails']
            or existing_quota['backups_used'] > pkg['max_backups']
        ):
            raise HTTPException(409, 'الاستخدام الحالي للموارد يتجاوز حدود الباقة المختارة')
        old_reseller = existing_quota['reseller_id']
        connection.execute(
            '''
            UPDATE account_quotas
            SET package_id=?, reseller_id=?, disk_mb_limit=?, bandwidth_mb_limit=?,
                max_domains=?, max_databases=?, max_emails=?, max_backups=?, disk_bytes_used=?, updated=?
            WHERE account_id=?
            ''',
            (
                package_id, effective_reseller, pkg['disk_mb'], pkg['bandwidth_mb'],
                pkg['max_domains'], pkg['max_databases'], pkg['max_emails'], pkg['max_backups'],
                disk_used, ts, account_id,
            ),
        )
        if old_reseller and old_reseller != effective_reseller:
            _recompute_reseller_usage(connection, old_reseller, ts)

    if effective_reseller is not None:
        _recompute_reseller_usage(connection, effective_reseller, ts)
    _audit(connection, actor, 'account.package_assigned', f'{account_id}:{pkg["slug"]}', ts)
    return dict(connection.execute('SELECT * FROM account_quotas WHERE account_id=?', (account_id,)).fetchone())


def check_quota(
    connection: sqlite3.Connection,
    account_id: str,
    resource: str,
    delta: int = 1,
    state: Optional[Path] = None,
) -> dict[str, Any]:
    """Verify whether adding delta to resource stays within account quota."""
    quota = connection.execute('SELECT * FROM account_quotas WHERE account_id=?', (account_id,)).fetchone()
    if quota is None:
        return {'enforced': False}

    mapping = {
        'domains': ('domains_used', 'max_domains', 'النطاقات'),
        'databases': ('databases_used', 'max_databases', 'قواعد البيانات'),
        'emails': ('emails_used', 'max_emails', 'حسابات البريد'),
        'backups': ('backups_used', 'max_backups', 'النسخ الاحتياطية'),
    }
    if resource == 'disk_bytes':
        used = measure_home_bytes(state, account_id) if state is not None else quota['disk_bytes_used']
        limit = int(quota['disk_mb_limit']) * 1024 * 1024
        if used + delta > limit:
            raise HTTPException(413, 'تم بلوغ حد مساحة القرص المخصصة للحساب')
        return {'enforced': True, 'used': used, 'limit': limit}

    if resource not in mapping:
        raise HTTPException(422, 'نوع الحصة غير معروف')
    used_col, limit_col, label = mapping[resource]
    used = int(quota[used_col])
    limit = int(quota[limit_col])
    if used + delta > limit:
        raise HTTPException(409, f'تم بلوغ الحد الأقصى لحصة {label}')
    return {'enforced': True, 'used': used, 'limit': limit}


def refresh_disk_usage(
    state: Path, connection: sqlite3.Connection, account_id: str, now: Optional[int] = None
) -> dict[str, Any]:
    quota = connection.execute('SELECT * FROM account_quotas WHERE account_id=?', (account_id,)).fetchone()
    if quota is None:
        raise HTTPException(404, 'لا توجد حصة مخصصة لهذا الحساب بعد')
    ts = clock() if now is None else int(now)
    used = measure_home_bytes(state, account_id)
    connection.execute(
        'UPDATE account_quotas SET disk_bytes_used=?, updated=? WHERE account_id=?',
        (used, ts, account_id),
    )
    return dict(connection.execute('SELECT * FROM account_quotas WHERE account_id=?', (account_id,)).fetchone())


def create_scoped_token(
    connection: sqlite3.Connection,
    user_id: str,
    name: str,
    scopes: list[str],
    actor: str,
    account_id: Optional[str] = None,
    ttl_seconds: int = 86400,
    now: Optional[int] = None,
) -> dict[str, Any]:
    clean_scopes = sorted(set(scopes))
    if not clean_scopes or not all(s in ALLOWED_SCOPES for s in clean_scopes):
        raise HTTPException(422, 'نطاق الصلاحيات المطلوب غير صالح')
    if ttl_seconds < 60 or ttl_seconds > 365 * 86400:
        raise HTTPException(422, 'مدة صلاحية الرمز غير صالحة')
    user = connection.execute('SELECT id, role FROM users WHERE id=?', (user_id,)).fetchone()
    if user is None:
        raise HTTPException(404, 'المستخدم غير موجود')
    if account_id is not None:
        acct = connection.execute('SELECT owner FROM accounts WHERE id=?', (account_id,)).fetchone()
        if acct is None or (user['role'] != 'admin' and acct['owner'] != user_id):
            raise HTTPException(404, 'الحساب غير موجود')

    ts = clock() if now is None else int(now)
    token_id = secrets.token_hex(12)
    raw_token = 'mdr_' + secrets.token_urlsafe(32)
    connection.execute(
        '''
        INSERT INTO scoped_tokens(id, token_hash, user_id, account_id, name, scopes_json, expires, revoked_at, last_used_at, created)
        VALUES(?,?,?,?,?,?,?,NULL,NULL,?)
        ''',
        (token_id, _token_hash(raw_token), user_id, account_id, name.strip()[:80], json.dumps(clean_scopes), ts + ttl_seconds, ts),
    )
    _audit(connection, actor, 'token.scoped_created', f'{token_id}:{",".join(clean_scopes)}', ts)
    row = dict(connection.execute(
        'SELECT id, user_id, account_id, name, scopes_json, expires, revoked_at, last_used_at, created FROM scoped_tokens WHERE id=?',
        (token_id,),
    ).fetchone())
    row['scopes'] = json.loads(row.pop('scopes_json'))
    row['token'] = raw_token
    return row


def verify_scoped_token(
    connection: sqlite3.Connection,
    raw_token: str,
    required_scope: str,
    account_id: Optional[str] = None,
    now: Optional[int] = None,
) -> dict[str, Any]:
    if not raw_token or not raw_token.startswith('mdr_'):
        raise HTTPException(401, 'رمز التفويض غير صالح')
    ts = clock() if now is None else int(now)
    row = connection.execute('SELECT * FROM scoped_tokens WHERE token_hash=?', (_token_hash(raw_token),)).fetchone()
    if row is None or row['revoked_at'] is not None or row['expires'] <= ts:
        raise HTTPException(401, 'رمز التفويض منتهي أو ملغى')
    scopes = json.loads(row['scopes_json'])
    if required_scope not in scopes:
        raise HTTPException(403, 'رمز التفويض لا يملك الصلاحية المطلوبة')
    if row['account_id'] is not None and account_id is not None and row['account_id'] != account_id:
        raise HTTPException(404, 'الحساب خارج نطاق رمز التفويض')
    connection.execute('UPDATE scoped_tokens SET last_used_at=? WHERE id=?', (ts, row['id']))
    return {
        'id': row['id'],
        'user_id': row['user_id'],
        'account_id': row['account_id'],
        'scopes': scopes,
    }


def revoke_scoped_token(
    connection: sqlite3.Connection, token_id: str, actor: str, now: Optional[int] = None
) -> dict[str, Any]:
    row = connection.execute('SELECT * FROM scoped_tokens WHERE id=?', (token_id,)).fetchone()
    if row is None:
        raise HTTPException(404, 'الرمز غير موجود')
    ts = clock() if now is None else int(now)
    if row['revoked_at'] is None:
        connection.execute('UPDATE scoped_tokens SET revoked_at=? WHERE id=?', (ts, token_id))
        _audit(connection, actor, 'token.scoped_revoked', token_id, ts)
    updated = dict(connection.execute(
        'SELECT id, user_id, account_id, name, scopes_json, expires, revoked_at, last_used_at, created FROM scoped_tokens WHERE id=?',
        (token_id,),
    ).fetchone())
    updated['scopes'] = json.loads(updated.pop('scopes_json'))
    return updated


class PackageInput(BaseModel):
    name: str = Field(min_length=2, max_length=64)
    slug: str = Field(min_length=2, max_length=48)
    disk_mb: int = Field(ge=10, le=1048576)
    bandwidth_mb: int = Field(ge=100, le=10485760)
    max_domains: int = Field(ge=1, le=1000)
    max_databases: int = Field(ge=0, le=1000)
    max_emails: int = Field(ge=0, le=5000)
    max_backups: int = Field(ge=0, le=500)


class ResellerAllocationInput(BaseModel):
    max_accounts: int = Field(ge=1, le=10000)
    max_disk_mb: int = Field(ge=10, le=10485760)
    max_bandwidth_mb: int = Field(ge=100, le=104857600)
    status: str = Field(default='active', max_length=16)


class AssignPackageInput(BaseModel):
    package_id: str = Field(min_length=4, max_length=64)
    reseller_id: Optional[str] = Field(default=None, max_length=64)


class ScopedTokenInput(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    account_id: Optional[str] = Field(default=None, max_length=64)
    scopes: list[str] = Field(min_length=1, max_length=16)
    ttl_seconds: int = Field(default=86400, ge=60, le=365 * 86400)


def _authorize_account_access(
    connection: sqlite3.Connection, user: sqlite3.Row, account_id: str
) -> sqlite3.Row:
    if not ACCOUNT_ID_RE.fullmatch(account_id):
        raise HTTPException(404, 'الحساب غير موجود')
    account = connection.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
    if account is None:
        raise HTTPException(404, 'الحساب غير موجود')
    if user['role'] == 'admin':
        return account
    if account['owner'] == user['id']:
        return account
    if user['role'] == 'reseller':
        quota = connection.execute('SELECT reseller_id FROM account_quotas WHERE account_id=?', (account_id,)).fetchone()
        if quota is not None and quota['reseller_id'] == user['id']:
            return account
    raise HTTPException(404, 'الحساب غير موجود')


def build_router(
    state: Path,
    database: Callable[[], Any],
    identity_fn: Callable[[Request, sqlite3.Connection], tuple[sqlite3.Row, sqlite3.Row]],
    csrf_fn: Callable[[Request, sqlite3.Row], None],
) -> APIRouter:
    router = APIRouter(prefix='/api', tags=['packages-quotas'])

    @router.get('/packages')
    def list_packages(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] == 'admin':
                rows = connection.execute('SELECT * FROM hosting_packages ORDER BY created DESC').fetchall()
            elif user['role'] == 'reseller':
                rows = connection.execute(
                    'SELECT * FROM hosting_packages WHERE active=1 AND (reseller_id IS NULL OR reseller_id=?) ORDER BY created DESC',
                    (user['id'],),
                ).fetchall()
            else:
                rows = connection.execute(
                    'SELECT * FROM hosting_packages WHERE active=1 AND reseller_id IS NULL ORDER BY created DESC'
                ).fetchall()
            return {'items': [dict(r) for r in rows]}

    @router.post('/packages')
    def create_package_endpoint(request: Request, body: PackageInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] not in ('admin', 'reseller'):
                raise HTTPException(403, 'صلاحية المسؤول أو الموزّع مطلوبة')
            reseller_id = user['id'] if user['role'] == 'reseller' else None
            return create_package(
                connection, body.name, body.slug, body.disk_mb, body.bandwidth_mb,
                body.max_domains, body.max_databases, body.max_emails, body.max_backups,
                actor=user['id'], reseller_id=reseller_id,
            )

    @router.put('/resellers/{reseller_id}/allocation')
    def put_reseller_allocation(request: Request, reseller_id: str, body: ResellerAllocationInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] != 'admin':
                raise HTTPException(403, 'صلاحية المسؤول مطلوبة لتخصيص الموزّعين')
            return set_reseller_allocation(
                connection, reseller_id, body.max_accounts, body.max_disk_mb,
                body.max_bandwidth_mb, body.status, actor=user['id'],
            )

    @router.get('/resellers/{reseller_id}/allocation')
    def get_reseller_allocation(request: Request, reseller_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin' and user['id'] != reseller_id:
                raise HTTPException(404, 'الموزّع غير موجود')
            row = connection.execute('SELECT * FROM reseller_allocations WHERE reseller_id=?', (reseller_id,)).fetchone()
            if row is None:
                raise HTTPException(404, 'لا يوجد تخصيص مسجل لهذا الموزّع')
            return dict(row)

    @router.put('/accounts/{account_id}/package')
    def assign_account_package(request: Request, account_id: str, body: AssignPackageInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            if user['role'] not in ('admin', 'reseller'):
                raise HTTPException(403, 'صلاحية المسؤول أو الموزّع مطلوبة')
            _authorize_account_access(connection, user, account_id)
            pkg = connection.execute('SELECT * FROM hosting_packages WHERE id=?', (body.package_id,)).fetchone()
            if pkg is None or (user['role'] == 'reseller' and pkg['reseller_id'] not in (None, user['id'])):
                raise HTTPException(404, 'الباقة غير موجودة')
            reseller_id = user['id'] if user['role'] == 'reseller' else body.reseller_id
            return assign_package_to_account(
                connection, account_id, body.package_id, actor=user['id'],
                reseller_id=reseller_id, state=state,
            )

    @router.get('/accounts/{account_id}/quota')
    def get_account_quota(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize_account_access(connection, user, account_id)
            row = connection.execute('SELECT * FROM account_quotas WHERE account_id=?', (account_id,)).fetchone()
            if row is None:
                raise HTTPException(404, 'لا توجد حصة مخصصة لهذا الحساب')
            return dict(row)

    @router.post('/accounts/{account_id}/quota/refresh')
    def refresh_account_quota(request: Request, account_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account_access(connection, user, account_id)
            return refresh_disk_usage(state, connection, account_id)

    @router.get('/scoped-tokens')
    def list_scoped_tokens(request: Request):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            rows = connection.execute(
                'SELECT id, user_id, account_id, name, scopes_json, expires, revoked_at, last_used_at, created FROM scoped_tokens WHERE user_id=? ORDER BY created DESC',
                (user['id'],),
            ).fetchall()
            items = []
            for r in rows:
                item = dict(r)
                item['scopes'] = json.loads(item.pop('scopes_json'))
                items.append(item)
            return {'items': items}

    @router.post('/scoped-tokens')
    def create_scoped_token_endpoint(request: Request, body: ScopedTokenInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            return create_scoped_token(
                connection, user['id'], body.name, body.scopes, actor=user['id'],
                account_id=body.account_id, ttl_seconds=body.ttl_seconds,
            )

    @router.post('/scoped-tokens/{token_id}/revoke')
    def revoke_scoped_token_endpoint(request: Request, token_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            row = connection.execute('SELECT user_id FROM scoped_tokens WHERE id=?', (token_id,)).fetchone()
            if row is None or (user['role'] != 'admin' and row['user_id'] != user['id']):
                raise HTTPException(404, 'الرمز غير موجود')
            return revoke_scoped_token(connection, token_id, actor=user['id'])

    return router
