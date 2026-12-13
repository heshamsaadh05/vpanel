import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field
from . import file_history, auth_security, jobs_queue, backup_engine, packages_quotas, hosting_controls, cpanel_pro, file_manager, worker_guard, backup_review, backup_policy

ROOT = Path(__file__).resolve().parent.parent
STATE = Path(os.environ.get('MADAR_STATE', str(ROOT / 'state'))).resolve()
VERSION = '0.5.0'


def encode(value):
    return base64.urlsafe_b64encode(value).decode().rstrip('=')


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1)
    return salt + ':' + digest.hex()


def password_matches(password, stored):
    return hmac.compare_digest(password_hash(password, stored.split(':')[0]), stored)


@contextmanager
def database():
    connection = sqlite3.connect(STATE / 'panel.sqlite', timeout=20)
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


def audit(connection, actor, action, target):
    connection.execute('INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)',
                       (str(actor), action, str(target), int(time.time())))


def initialize():
    STATE.mkdir(parents=True, exist_ok=True)
    live_linux = os.name != 'nt' and os.environ.get('MADAR_EXECUTION_MODE', '').strip().lower() == 'linux'
    dir_mode = 0o711 if live_linux else 0o700
    os.chmod(STATE, dir_mode)
    for folder in ['homes', 'backups']:
        (STATE / folder).mkdir(exist_ok=True)
        os.chmod(STATE / folder, dir_mode if folder == 'homes' else 0o700)
    with database() as connection:
        connection.executescript('''
        CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT UNIQUE NOT NULL,password TEXT NOT NULL,role TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id TEXT REFERENCES users(id),csrf TEXT NOT NULL,expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY,name TEXT NOT NULL,domain TEXT UNIQUE NOT NULL,owner TEXT NOT NULL REFERENCES users(id),status TEXT NOT NULL,created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS licenses(id TEXT PRIMARY KEY,server_id TEXT NOT NULL,expires INTEGER NOT NULL,status TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS commands(id TEXT PRIMARY KEY,digest TEXT NOT NULL,action TEXT NOT NULL,result TEXT NOT NULL,created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,actor TEXT,action TEXT,target TEXT,created INTEGER);
        CREATE TABLE IF NOT EXISTS login_failures(address TEXT PRIMARY KEY,attempts INTEGER,until_time INTEGER);
        CREATE TABLE IF NOT EXISTS sso_tokens(token_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL,account_id TEXT NOT NULL,target TEXT NOT NULL,expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS account_meta(account_id TEXT PRIMARY KEY,contact_email TEXT NOT NULL DEFAULT '',ip_address TEXT NOT NULL DEFAULT '',partition TEXT NOT NULL DEFAULT '/home',quota_mb INTEGER NOT NULL DEFAULT 10240,suspend_reason TEXT NOT NULL DEFAULT '',updated INTEGER NOT NULL DEFAULT 0);
        ''')
        if not connection.execute('SELECT 1 FROM users').fetchone():
            password = secrets.token_urlsafe(20)
            user_id = secrets.token_hex(12)
            connection.execute('INSERT INTO users VALUES(?,?,?,?)',
                               (user_id, 'admin@madar.local', password_hash(password), 'admin'))
            private_write(STATE / 'bootstrap.json', json.dumps({'email': 'admin@madar.local', 'password': password}))
    for filename in ['integration.key', 'signing.key']:
        path = STATE / filename
        if not path.exists():
            value = secrets.token_bytes(32) if filename == 'signing.key' else secrets.token_urlsafe(32).encode()
            private_write(path, value)


def private_write(path, content):
    descriptor = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(content.encode() if isinstance(content, str) else content)


def secure_state_directory():
    if os.name == 'nt':
        domain = os.environ.get('USERDOMAIN')
        username = os.environ.get('USERNAME')
        if not domain or not username:
            raise RuntimeError('Unable to identify the Windows account for state-directory ACLs')
        entries = [
            domain + chr(92) + username + ':(OI)(CI)F',
            '*S-1-5-18:(OI)(CI)F',
            '*S-1-5-32-544:(OI)(CI)F',
        ]
        subprocess.run(
            ['icacls', str(STATE), '/inheritance:r', '/grant:r', *entries],
            check=True, capture_output=True, text=True,
        )
    else:
        live_linux = os.environ.get('MADAR_EXECUTION_MODE', '').strip().lower() == 'linux'
        homes_dir = STATE / 'homes'
        os.chmod(STATE, 0o711 if live_linux else 0o700)
        for path in STATE.rglob('*'):
            if path.is_symlink():
                continue
            if live_linux and (path == homes_dir or path.parent == homes_dir):
                os.chmod(path, 0o711 if path.is_dir() else 0o600)
            elif live_linux and 'public_html' in path.parts:
                if 'storage' in path.parts or ('bootstrap' in path.parts and 'cache' in path.parts):
                    os.chmod(path, 0o777 if path.is_dir() else 0o666)
                else:
                    os.chmod(path, 0o755 if path.is_dir() else 0o644)
            else:
                os.chmod(path, 0o700 if path.is_dir() else 0o600)


initialize()
file_history.migrate(STATE, database)
auth_security.migrate(STATE, database)
jobs_queue.migrate(database)
backup_engine.migrate(STATE, database)
packages_quotas.migrate(database)
hosting_controls.migrate(database)
cpanel_pro.migrate(database)
secure_state_directory()
file_history.recover_pending(STATE, database)
with database() as _startup_conn:
    jobs_queue.reclaim_stale_leases(_startup_conn)
app = FastAPI(title='Madar Hosting Panel', version=VERSION)
auth_service = auth_security.AuthSecurity(STATE, database, password_matches, audit)
job_worker = jobs_queue.WorkerRunner(database)
worker_guard.register_handlers(job_worker, STATE, database)


@app.exception_handler(RequestValidationError)
async def validation_error(request, error):
    # Never echo password, OTP, recovery code or another supplied value in errors.
    fields = [{'field': '.'.join(str(part) for part in item['loc']), 'type': item['type']} for item in error.errors()]
    return JSONResponse({'detail': 'راجع صيغة البيانات وحدود الحقول', 'fields': fields}, 422)


@app.middleware('http')
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'same-origin'
    response.headers['Content-Security-Policy'] = "default-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'"
    response.headers['Cache-Control'] = 'no-store'
    return response


def identity(request, connection, admin=False):
    token = hashlib.sha256(request.cookies.get(auth_security.session_cookie_name(), '').encode()).hexdigest()
    row = connection.execute('SELECT users.*,sessions.csrf,sessions.public_id AS session_id,sessions.last_seen AS session_seen FROM sessions JOIN users ON users.id=sessions.user_id WHERE token=? AND expires>?',
                             (token, int(time.time()))).fetchone()
    if row is None:
        raise HTTPException(401, 'سجّل الدخول للمتابعة')
    if request.method != 'GET' and not hmac.compare_digest(request.headers.get('X-CSRF-Token', ''), row['csrf']):
        raise HTTPException(403, 'رمز حماية الطلب غير صالح')
    if admin and row['role'] != 'admin':
        raise HTTPException(403, 'هذه العملية للمسؤول')
    if int(time.time()) - row['session_seen'] >= 60:
        connection.execute('UPDATE sessions SET last_seen=? WHERE token=?', (int(time.time()), token))
    return row


def account_for(connection, user, account_id, writable=False):
    row = connection.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
    if row is None or (user['role'] != 'admin' and row['owner'] != user['id']):
        raise HTTPException(404, 'الحساب غير موجود')
    if writable and row['status'] != 'active':
        raise HTTPException(409, 'الحساب معلّق')
    return row


def safe_file(account_id, relative):
    return file_history.safe_target(STATE, account_id, relative)


Login = auth_security.LoginInput


@app.post('/api/login')
def login(body: Login, request: Request):
    return auth_service.password_login(body, request)


@app.post('/api/logout')
def logout(request: Request):
    cookie_name = auth_security.session_cookie_name()
    with database() as connection:
        identity(request, connection)
        connection.execute('DELETE FROM auth_challenges WHERE prior_session=?',
                           (auth_security.token_hash(request.cookies.get(cookie_name, '')),))
        connection.execute('DELETE FROM sessions WHERE token=?',
                           (hashlib.sha256(request.cookies.get(cookie_name, '').encode()).hexdigest(),))
    response = JSONResponse({'ok': True})
    response.delete_cookie(cookie_name)
    response.delete_cookie(auth_security.challenge_cookie_name(), path='/api/login')
    return response


FEATURES = [
    ('identity-security', 'المصادقة الثنائية والجلسات', 'ready', 'TOTP ورموز استرداد وجلسات ذات إلغاء ورموز API مقيدة الصلاحيات'),
    ('accounts', 'الحسابات والباقات والحصص', 'partial', 'مساحات محلية وباقات وحصص موزّعين وقياس فعلي للقرص؛ ربط Linux عبر linux_adapters في مرحلة التشغيل'),
    ('files', 'إدارة الملفات وFTP', 'partial', 'نصوص UTF-8 وإصدارات واستعادة مع حماية التعارض وحسابات FTP وخصوصية المجلدات محليًا'),
    ('backups', 'النسخ الاحتياطي المحقق والاستعادة', 'ready', 'أرشيفات ZIP مع manifest وبصمات SHA-256 واستعادة آمنة بلقطة أمان مسبقة وجدولة'),
    ('licensing', 'التراخيص وتكامل المنصة', 'partial', 'دورة تراخيص madar-panel محليًا؛ الربط المنشور مع ResellerCenter جاهز عبر ResellerCenterMadarClient'),
    ('web', 'استضافة المواقع وPHP', 'partial', 'ضبط إصدارات وخيارات PHP ومعاينة Nginx/PHP-FPM وصفحات الخطأ؛ يحتاج تشغيل Linux فعلي'),
    ('mail', 'البريد ومكافحة الرسائل المزعجة', 'partial', 'إدارة صناديق البريد والتحويلات والردود التلقائية وفحص SPF/DKIM/DMARC محليًا؛ يحتاج Postfix/Dovecot على Linux'),
    ('dns', 'النطاقات وDNS', 'partial', 'النطاقات الإضافية والفرعية ومناطق BIND وإعادة التوجيه؛ يحتاج ربط rndc/named على Linux'),
    ('databases', 'قواعد بيانات العملاء', 'partial', 'إنشاء القواعد والمستخدمين والمنح وتقييد الوصول البعيد محليًا؛ يحتاج ربط MariaDB على Linux'),
    ('tls', 'الشهادات والحماية', 'partial', 'شهادات X.509 محلية/PEM ومفاتيح SSH وحظر IP وحماية المجلدات؛ ACME الحي على خادم Linux'),
    ('scheduler', 'المهام المجدولة والطابور', 'ready', 'طابور مهام دائم بأقفال حصرية وCron Jobs وحالة مرغوبة/مرصودة'),
    ('updates', 'تحديث النظام', 'planned', 'حزم موقعة وآلية ترقية وتراجع'),
    ('migration', 'النقل واستعادة الخدمات', 'planned', 'نقل الحسابات واستعادة البيانات عبر الخوادم'),
]


def _default_server_ip(connection) -> str:
    try:
        row = connection.execute("SELECT address FROM server_ips WHERE kind='shared' LIMIT 1").fetchone()
        if row and row['address']:
            return row['address']
    except sqlite3.OperationalError:
        pass
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(('8.8.8.8', 80))
        ip = sock.getsockname()[0]
        sock.close()
        if ip:
            return ip
    except OSError:
        pass
    return '127.0.0.1'


def _measure_disk_mb(account_id: str) -> float:
    root = STATE / 'homes' / account_id
    if not root.exists():
        return 0.0
    total = 0
    try:
        for item in root.rglob('*'):
            if item.is_file():
                try:
                    total += item.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return round(total / (1024 * 1024), 2)


def _enrich_accounts(connection, accounts: list[dict]) -> list[dict]:
    if not accounts:
        return accounts
    default_ip = _default_server_ip(connection)
    meta_map = {
        row['account_id']: dict(row)
        for row in connection.execute('SELECT * FROM account_meta').fetchall()
    }
    user_map = {
        row['id']: row['email']
        for row in connection.execute('SELECT id,email FROM users').fetchall()
    }
    pkg_map = {}
    try:
        for row in connection.execute(
            'SELECT ap.account_id, ap.package_id, p.name AS package_name, p.disk_mb '
            'FROM account_packages ap LEFT JOIN packages p ON p.id=ap.package_id'
        ).fetchall():
            pkg_map[row['account_id']] = dict(row)
    except sqlite3.OperationalError:
        pass
    for acct in accounts:
        aid = acct['id']
        meta = meta_map.get(aid, {})
        pkg = pkg_map.get(aid, {})
        owner_email = user_map.get(acct['owner'], '')
        acct['owner_email'] = owner_email
        acct['contact_email'] = meta.get('contact_email') or owner_email
        acct['ip_address'] = meta.get('ip_address') or default_ip
        acct['partition'] = meta.get('partition') or '/home'
        acct['quota_mb'] = meta.get('quota_mb') or pkg.get('disk_mb') or 10240
        acct['disk_used_mb'] = _measure_disk_mb(aid)
        acct['package_id'] = pkg.get('package_id') or ''
        acct['package_name'] = pkg.get('package_name') or 'Default'
        acct['suspend_reason'] = meta.get('suspend_reason') or ''
    return accounts


@app.get('/api/overview')
def overview(request: Request):
    with database() as connection:
        user = identity(request, connection)
        condition, values = ('', ()) if user['role'] == 'admin' else (' WHERE owner=?', (user['id'],))
        accounts = _enrich_accounts(
            connection,
            [dict(row) for row in connection.execute('SELECT * FROM accounts' + condition, values)],
        )
        users = [dict(row) for row in connection.execute('SELECT id,email,role FROM users')] if user['role'] == 'admin' else []
        licenses = [dict(row) for row in connection.execute('SELECT * FROM licenses')] if user['role'] == 'admin' else []
        events = [dict(row) for row in connection.execute('SELECT * FROM audit ORDER BY id DESC LIMIT 25')] if user['role'] == 'admin' else []
    user_view = {key: user[key] for key in ['id', 'email', 'role']}
    user_view['username'] = 'root' if (user['role'] == 'admin' and os.name != 'nt') else user['email'].split('@')[0]
    return {'user': user_view, 'csrf': user['csrf'],
            'version': VERSION, 'accounts': accounts, 'users': users, 'licenses': licenses,
            'audit': events, 'features': [dict(zip(['id', 'name', 'status', 'detail'], f)) for f in FEATURES],
            'security': {'supported': True}, 'mode': 'local-workspace',
            'backup_policy': {'supported': True, 'execution_mode': 'manual_tick_durable_queue', 'retention_applied': False}}


class UserInput(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=12, max_length=128)
    role: str


@app.post('/api/users')
def create_user(body: UserInput, request: Request):
    if body.role not in ['admin', 'reseller', 'customer'] or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', body.email):
        raise HTTPException(422, 'راجع البريد والصلاحية')
    with database() as connection:
        user = identity(request, connection, admin=True)
        user_id = secrets.token_hex(12)
        try:
            connection.execute('INSERT INTO users VALUES(?,?,?,?)', (user_id, body.email.lower(), password_hash(body.password), body.role))
        except sqlite3.IntegrityError:
            raise HTTPException(409, 'البريد مستخدم بالفعل')
        audit(connection, user['id'], 'user.create', user_id)
    return {'id': user_id}


class AccountInput(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    domain: str = Field(min_length=3, max_length=253)
    owner: str = ''
    password: str = Field(default='', max_length=128, repr=False)


def _provision_account_web(account_id: str, username: str, domain: str):
    root = STATE / 'homes' / account_id
    public_html = root / 'public_html'
    live_linux = os.name != 'nt' and os.environ.get('MADAR_EXECUTION_MODE', '').strip().lower() == 'linux'
    root.mkdir(parents=True, exist_ok=True)
    public_html.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o711 if live_linux else 0o700)
    os.chmod(public_html, 0o755 if live_linux else 0o700)
    index_file = public_html / 'index.html'
    if live_linux and not index_file.exists():
        safe_dom = html.escape(domain)
        index_file.write_text(
            f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{safe_dom} — Hosted on Vpanel</title>'
            f'<style>body{{font-family:system-ui,-apple-system,sans-serif;background:#f8fafc;color:#1e293b;'
            f'display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}}'
            f'.box{{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:36px 44px;text-align:center;'
            f'box-shadow:0 6px 24px rgba(15,23,42,.06);max-width:480px}}'
            f'h1{{margin:0 0 10px;color:#0f172a;font-size:24px}}p{{color:#475569;line-height:1.6;margin:0}}'
            f'.badge{{display:inline-block;background:#ff6c2c;color:#fff;font-weight:700;padding:4px 10px;'
            f'border-radius:5px;font-size:12px;margin-bottom:14px}}</style></head>'
            f'<body><div class="box"><span class="badge">Vpanel Hosting</span>'
            f'<h1>{safe_dom}</h1><p>Your website is active and ready. Upload your files to '
            f'<code>/home/{html.escape(username)}/public_html</code> using Vpanel File Manager.</p></div></body></html>',
            encoding='utf-8',
        )
        if live_linux:
            os.chmod(index_file, 0o644)
    if live_linux:
        try:
            home_link = Path('/home') / username
            if not home_link.exists() or home_link.is_symlink():
                if home_link.is_symlink():
                    home_link.unlink()
                home_link.symlink_to(root)
        except OSError:
            pass
        try:
            subprocess.run(['chcon', '-R', '-t', 'httpd_sys_content_t', str(public_html)],
                           check=False, capture_output=True, timeout=10)
        except OSError:
            pass
        try:
            old_vhost = Path('/etc/nginx/conf.d') / f'vpanel-{domain}.conf'
            if old_vhost.exists():
                old_vhost.unlink()
            vhost_path = Path('/etc/nginx/conf.d') / f'{domain}.conf'
            vhost_conf = (
                f'server {{\n'
                f'    listen 80;\n'
                f'    listen [::]:80;\n'
                f'    server_name {domain} www.{domain};\n'
                f'    root {public_html.as_posix()};\n'
                f'    index index.php index.html index.htm;\n'
                f'    location ^~ /.well-known/acme-challenge/ {{\n'
                f'        allow all;\n'
                f'    }}\n'
                f'    location / {{\n'
                f'        try_files $uri $uri/ /index.php?$query_string;\n'
                f'    }}\n'
                f'    location ~ \\.php$ {{\n'
                f'        include fastcgi_params;\n'
                f'        fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;\n'
                f'        fastcgi_pass unix:/run/php-fpm/www.sock;\n'
                f'    }}\n'
                f'    location ~ /\\.ht {{\n'
                f'        deny all;\n'
                f'    }}\n'
                f'}}\n'
            )
            vhost_path.write_text(vhost_conf, encoding='utf-8')
            chk = subprocess.run(['nginx', '-t'], check=False, capture_output=True, timeout=10)
            if chk.returncode == 0:
                subprocess.run(['systemctl', 'reload', 'nginx'], check=False, capture_output=True, timeout=10)
        except Exception:
            pass


@app.post('/api/accounts')
def create_account(body: AccountInput, request: Request):
    domain = body.domain.lower().strip().rstrip('.')
    if not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}', domain):
        raise HTTPException(422, 'الدومين غير صالح')
    clean_user = re.sub(r'[^a-z0-9_.-]', '', body.name.strip().lower()) or domain.split('.')[0]
    if body.password and len(body.password) < 8:
        raise HTTPException(422, 'كلمة مرور الحساب يجب أن تكون 8 أحرف على الأقل')
    with database() as connection:
        user = identity(request, connection, admin=True)
        owner_id = body.owner.strip() if body.owner else user['id']
        login_created = False
        if body.password:
            acct_email = f'{clean_user}@{domain}'
            existing_user = connection.execute('SELECT * FROM users WHERE LOWER(email)=?', (acct_email,)).fetchone()
            if existing_user is None:
                owner_id = secrets.token_hex(12)
                connection.execute(
                    'INSERT INTO users VALUES(?,?,?,?)',
                    (owner_id, acct_email, password_hash(body.password), 'customer'),
                )
                audit(connection, user['id'], 'user.create', owner_id)
                login_created = True
            elif existing_user['role'] == 'customer':
                owner_id = existing_user['id']
                connection.execute('UPDATE users SET password=? WHERE id=?', (password_hash(body.password), owner_id))
                login_created = True
        if not connection.execute('SELECT 1 FROM users WHERE id=?', (owner_id,)).fetchone():
            raise HTTPException(422, 'مالك الحساب غير موجود')
        account_id = secrets.token_hex(12)
        try:
            connection.execute('INSERT INTO accounts VALUES(?,?,?,?,?,?)',
                               (account_id, clean_user, domain, owner_id, 'active', int(time.time())))
        except sqlite3.IntegrityError:
            raise HTTPException(409, 'الدومين مسجل')
        _provision_account_web(account_id, clean_user, domain)
        audit(connection, user['id'], 'account.create', account_id)
    return {'id': account_id, 'domain': domain, 'username': clean_user, 'owner': owner_id, 'login_created': login_created}


class StatusInput(BaseModel):
    status: str
    reason: str = Field(default='', max_length=240)


def _upsert_account_meta(connection, account_id: str, **fields):
    row = connection.execute('SELECT * FROM account_meta WHERE account_id=?', (account_id,)).fetchone()
    if row is None:
        connection.execute(
            'INSERT INTO account_meta(account_id,contact_email,ip_address,partition,quota_mb,suspend_reason,updated) VALUES(?,?,?,?,?,?,?)',
            (
                account_id,
                fields.get('contact_email', ''),
                fields.get('ip_address', ''),
                fields.get('partition', '/home'),
                int(fields.get('quota_mb', 10240)),
                fields.get('suspend_reason', ''),
                int(time.time()),
            ),
        )
        return
    allowed = {'contact_email', 'ip_address', 'partition', 'quota_mb', 'suspend_reason'}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return
    updates['updated'] = int(time.time())
    cols = ','.join(f'{k}=?' for k in updates)
    connection.execute(f'UPDATE account_meta SET {cols} WHERE account_id=?', [*updates.values(), account_id])


@app.post('/api/accounts/{account_id}/status')
def change_status(account_id: str, body: StatusInput, request: Request):
    if body.status not in ['active', 'suspended']:
        raise HTTPException(422, 'حالة غير صالحة')
    with database() as connection:
        user = identity(request, connection, admin=True)
        account_for(connection, user, account_id)
        connection.execute('UPDATE accounts SET status=? WHERE id=?', (body.status, account_id))
        _upsert_account_meta(connection, account_id, suspend_reason=body.reason.strip() if body.status == 'suspended' else '')
        audit(connection, user['id'], 'account.' + body.status, account_id)
    return {'ok': True}


class SsoRequest(BaseModel):
    target: str = Field(default='', max_length=240)


@app.post('/api/accounts/{account_id}/sso')
def create_account_sso(account_id: str, request: Request, body: SsoRequest | None = None):
    with database() as connection:
        user = identity(request, connection, admin=True)
        acct = account_for(connection, user, account_id)
        now = int(time.time())
        connection.execute('DELETE FROM sso_tokens WHERE expires<=?', (now,))
        target_user_id = acct['owner']
        if not connection.execute('SELECT 1 FROM users WHERE id=?', (target_user_id,)).fetchone():
            target_user_id = user['id']
        requested = (body.target if body else '').strip()
        if requested and requested.startswith('/') and not requested.startswith('//'):
            safe_target = requested
        else:
            safe_target = f'/?account={account_id}#tools'
        raw_token = secrets.token_urlsafe(32)
        connection.execute(
            'INSERT INTO sso_tokens(token_hash,user_id,account_id,target,expires) VALUES(?,?,?,?,?)',
            (hashlib.sha256(raw_token.encode()).hexdigest(), target_user_id, account_id, safe_target, now + 60),
        )
        audit(connection, user['id'], 'account.sso', account_id)
    return {'token': raw_token, 'account_id': account_id, 'target': safe_target}


@app.get('/api/sso/consume')
def consume_account_sso(token: str, request: Request):
    digest = hashlib.sha256(token.encode()).hexdigest()
    now = int(time.time())
    with database() as connection:
        connection.execute('DELETE FROM sso_tokens WHERE expires<=?', (now,))
        row = connection.execute('SELECT * FROM sso_tokens WHERE token_hash=?', (digest,)).fetchone()
        if row is None:
            return HTMLResponse(
                '<!doctype html><html><head><meta charset="utf-8"><title>SSO Expired</title></head>'
                '<body><h3>رابط الدخول التلقائي منتهي الصلاحية أو مستخدم بالفعل</h3>'
                '<p><a href="/">الذهاب لتسجيل الدخول</a></p></body></html>',
                status_code=401,
            )
        connection.execute('DELETE FROM sso_tokens WHERE token_hash=?', (digest,))
        session_token, _csrf = auth_service.issue_session(connection, row['user_id'], request, event='login.sso')
        safe_target = row['target'] if (row['target'].startswith('/') and not row['target'].startswith('//')) else '/'
    escaped = html.escape(safe_target, quote=True)
    response = HTMLResponse(
        f'<!doctype html><html><head><meta charset="utf-8">'
        f'<meta http-equiv="refresh" content="0;url={escaped}">'
        f'<title>Signing in to Vpanel...</title></head>'
        f'<body><p>Signing in to Vpanel... <a href="{escaped}">Continue</a></p></body></html>'
    )
    response.set_cookie(
        'madar_session', session_token, httponly=True, samesite='strict',
        secure=request.url.scheme == 'https', max_age=28800,
    )
    return response


class AccountPasswordInput(BaseModel):
    password: str = Field(min_length=8, max_length=128, repr=False)


@app.post('/api/accounts/{account_id}/password')
def change_account_password(account_id: str, body: AccountPasswordInput, request: Request):
    with database() as connection:
        user = identity(request, connection, admin=True)
        acct = account_for(connection, user, account_id)
        owner = connection.execute('SELECT * FROM users WHERE id=?', (acct['owner'],)).fetchone()
        if owner is not None and owner['role'] == 'customer':
            connection.execute('UPDATE users SET password=? WHERE id=?', (password_hash(body.password), owner['id']))
            target_uid = owner['id']
        else:
            clean_user = re.sub(r'[^a-z0-9_.-]', '', acct['name'].strip().lower()) or acct['domain'].split('.')[0]
            acct_email = f"{clean_user}@{acct['domain']}"
            existing = connection.execute('SELECT * FROM users WHERE LOWER(email)=?', (acct_email,)).fetchone()
            if existing is not None and existing['role'] == 'customer':
                target_uid = existing['id']
                connection.execute('UPDATE users SET password=? WHERE id=?', (password_hash(body.password), target_uid))
            else:
                target_uid = secrets.token_hex(12)
                connection.execute('INSERT INTO users VALUES(?,?,?,?)', (target_uid, acct_email, password_hash(body.password), 'customer'))
            connection.execute('UPDATE accounts SET owner=? WHERE id=?', (target_uid, account_id))
        audit(connection, user['id'], 'account.password_change', account_id)
    return {'ok': True, 'owner': target_uid}


class AccountContactInput(BaseModel):
    contact_email: str = Field(min_length=3, max_length=254)


@app.post('/api/accounts/{account_id}/contact')
def change_account_contact(account_id: str, body: AccountContactInput, request: Request):
    email_val = body.contact_email.strip().lower()
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email_val):
        raise HTTPException(422, 'صيغة البريد الإلكتروني غير صالحة')
    with database() as connection:
        user = identity(request, connection, admin=True)
        account_for(connection, user, account_id)
        _upsert_account_meta(connection, account_id, contact_email=email_val)
        audit(connection, user['id'], 'account.contact_update', account_id)
    return {'ok': True, 'contact_email': email_val}


class AccountQuotaInput(BaseModel):
    quota_mb: int = Field(ge=50, le=1048576)


@app.post('/api/accounts/{account_id}/quota')
def change_account_quota(account_id: str, body: AccountQuotaInput, request: Request):
    with database() as connection:
        user = identity(request, connection, admin=True)
        account_for(connection, user, account_id)
        _upsert_account_meta(connection, account_id, quota_mb=body.quota_mb)
        audit(connection, user['id'], 'account.quota_update', account_id)
    return {'ok': True, 'quota_mb': body.quota_mb}


class AccountIpInput(BaseModel):
    ip_address: str = Field(min_length=7, max_length=64)


@app.post('/api/accounts/{account_id}/ip')
def change_account_ip(account_id: str, body: AccountIpInput, request: Request):
    ip_val = body.ip_address.strip()
    if not re.fullmatch(r'[0-9a-fA-F:.]{3,64}', ip_val):
        raise HTTPException(422, 'عنوان IP غير صالح')
    with database() as connection:
        user = identity(request, connection, admin=True)
        account_for(connection, user, account_id)
        _upsert_account_meta(connection, account_id, ip_address=ip_val)
        audit(connection, user['id'], 'account.ip_update', account_id)
    return {'ok': True, 'ip_address': ip_val}


class AccountModifyInput(BaseModel):
    name: str = Field(default='', max_length=60)
    domain: str = Field(default='', max_length=253)
    contact_email: str = Field(default='', max_length=254)
    quota_mb: int | None = Field(default=None, ge=50, le=1048576)
    ip_address: str = Field(default='', max_length=64)
    partition: str = Field(default='', max_length=64)


@app.put('/api/accounts/{account_id}/modify')
def modify_account(account_id: str, body: AccountModifyInput, request: Request):
    with database() as connection:
        user = identity(request, connection, admin=True)
        acct = account_for(connection, user, account_id)
        new_name = re.sub(r'[^a-z0-9_.-]', '', body.name.strip().lower()) if body.name.strip() else acct['name']
        new_domain = body.domain.lower().strip().rstrip('.') if body.domain.strip() else acct['domain']
        if not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}', new_domain):
            raise HTTPException(422, 'الدومين غير صالح')
        try:
            connection.execute('UPDATE accounts SET name=?, domain=? WHERE id=?', (new_name, new_domain, account_id))
        except sqlite3.IntegrityError:
            raise HTTPException(409, 'الدومين مسجل لحساب آخر')
        meta_updates = {}
        if body.contact_email.strip():
            meta_updates['contact_email'] = body.contact_email.strip().lower()
        if body.quota_mb is not None:
            meta_updates['quota_mb'] = body.quota_mb
        if body.ip_address.strip():
            meta_updates['ip_address'] = body.ip_address.strip()
        if body.partition.strip():
            meta_updates['partition'] = body.partition.strip()
        if meta_updates:
            _upsert_account_meta(connection, account_id, **meta_updates)
        audit(connection, user['id'], 'account.modify', account_id)
    old_domain = acct['domain']
    if old_domain and old_domain != new_domain and os.name != 'nt':
        for stale in (Path('/etc/nginx/conf.d') / f'{old_domain}.conf', Path('/etc/nginx/conf.d') / f'vpanel-{old_domain}.conf'):
            try:
                if stale.exists():
                    stale.unlink()
            except OSError:
                pass
    _provision_account_web(account_id, new_name, new_domain)
    return {'ok': True, 'id': account_id, 'name': new_name, 'domain': new_domain}


@app.delete('/api/accounts/{account_id}')
def terminate_account(account_id: str, request: Request):
    with database() as connection:
        user = identity(request, connection, admin=True)
        acct = account_for(connection, user, account_id)
        owner_id = acct['owner']
        connection.execute('DELETE FROM sso_tokens WHERE account_id=?', (account_id,))
        connection.execute('DELETE FROM account_meta WHERE account_id=?', (account_id,))
        for tbl in ('account_packages', 'domains', 'databases', 'db_users', 'mailboxes', 'ssl_certs', 'cron_jobs'):
            try:
                connection.execute(f'DELETE FROM {tbl} WHERE account_id=?', (account_id,))
            except sqlite3.OperationalError:
                pass
        connection.execute('DELETE FROM accounts WHERE id=?', (account_id,))
        remaining = connection.execute('SELECT COUNT(*) FROM accounts WHERE owner=?', (owner_id,)).fetchone()[0]
        owner = connection.execute('SELECT role FROM users WHERE id=?', (owner_id,)).fetchone()
        if owner is not None and owner['role'] == 'customer' and remaining == 0:
            connection.execute('DELETE FROM sessions WHERE user_id=?', (owner_id,))
            connection.execute('DELETE FROM users WHERE id=?', (owner_id,))
        audit(connection, user['id'], 'account.terminate', f"{account_id}:{acct['domain']}")
    home_dir = STATE / 'homes' / account_id
    if home_dir.exists():
        shutil.rmtree(home_dir, ignore_errors=True)
    return {'ok': True, 'terminated': account_id}


@app.get('/api/accounts/{account_id}/files')
def files(account_id: str, request: Request, path: str = ''):
    with database() as connection:
        user = identity(request, connection)
        account_for(connection, user, account_id)
        target = safe_file(account_id, path)
        if not target.exists():
            raise HTTPException(404, 'الملف غير موجود')
        if target.is_dir():
            return {'path': path, 'entries': [{'name': p.name, 'directory': p.is_dir(), 'bytes': p.stat().st_size}
                                             for p in sorted(target.iterdir()) if not p.is_symlink()]}
        if target.stat().st_size > 1024 * 1024:
            raise HTTPException(413, 'الملف أكبر من حد المحرر')
        try:
            data = file_history.read_bytes(target)
            if data is None:
                raise HTTPException(404, 'الملف غير موجود')
            return {'path': path, 'content': data.decode('utf-8'), 'revision': file_history.digest(data)}
        except UnicodeDecodeError:
            raise HTTPException(415, 'المحرر يدعم الملفات النصية UTF-8')


class FileInput(BaseModel):
    path: str = Field(min_length=1, max_length=400)
    content: str = Field(max_length=262144)
    expected_revision: str | None = Field(default=None, pattern=r'^(?:missing|[a-f0-9]{64})$')


@app.put('/api/accounts/{account_id}/files')
def save_file(account_id: str, body: FileInput, request: Request):
    with database() as connection:
        user = identity(request, connection)
        account_for(connection, user, account_id, writable=True)
        return file_history.apply_change(STATE, connection, account_id, body.path,
                                         body.content.encode('utf-8'), user['id'], body.expected_revision)


@app.get('/api/accounts/{account_id}/file-revisions')
def list_file_revisions(account_id: str, request: Request, path: str, cursor: str = ''):
    with database() as connection:
        user = identity(request, connection)
        account_for(connection, user, account_id)
        safe_file(account_id, path)
        params = [account_id, path]
        where = ''
        if cursor:
            if not re.fullmatch(r'\d{1,12}:[a-f0-9]{24}', cursor):
                raise HTTPException(422, 'مؤشر قائمة غير صالح')
            created, revision_id = cursor.split(':')
            where = ' AND (created,id)<(?,?)'
            params.extend([int(created), revision_id])
        rows = connection.execute('SELECT id,path,before_hash,after_hash,before_bytes,after_bytes,action,created '
                                  'FROM file_revisions WHERE account_id=? AND path=? AND before_hash<>\'missing\''
                                  + where + ' ORDER BY created DESC,id DESC LIMIT 51', params).fetchall()
        items = [dict(row) for row in rows[:50]]
        next_cursor = str(rows[49]['created']) + ':' + rows[49]['id'] if len(rows) > 50 else None
        return {'items': items, 'next_cursor': next_cursor}


@app.get('/api/accounts/{account_id}/file-revisions/{revision_id}/restore-plan')
def file_restore_plan(account_id: str, revision_id: str, request: Request):
    with database() as connection:
        user = identity(request, connection)
        account_for(connection, user, account_id)
        row = file_history.revision_for(connection, account_id, revision_id)
        snapshot = file_history.snapshot_bytes(STATE, row)
        target = safe_file(account_id, row['path'])
        current = file_history.read_bytes(target)
        return {'revision_id': row['id'], 'path': row['path'], 'current_revision': file_history.digest(current),
                'target_revision': row['before_hash'], 'bytes': len(snapshot), 'overwrite': current is not None,
                'scope': 'single-local-file', 'required_confirmation': row['path']}


class RestoreFileInput(BaseModel):
    expected_revision: str = Field(pattern=r'^(?:missing|[a-f0-9]{64})$')
    confirm_path: str = Field(min_length=1, max_length=400)


@app.post('/api/accounts/{account_id}/file-revisions/{revision_id}/restore')
def restore_file_revision(account_id: str, revision_id: str, body: RestoreFileInput, request: Request):
    with database() as connection:
        user = identity(request, connection)
        account_for(connection, user, account_id, writable=True)
        row = file_history.revision_for(connection, account_id, revision_id)
        if body.confirm_path != row['path']:
            raise HTTPException(422, 'اكتب مسار الملف نفسه لتأكيد الاستعادة')
        snapshot = file_history.snapshot_bytes(STATE, row)
        return file_history.apply_change(STATE, connection, account_id, row['path'], snapshot,
                                         user['id'], body.expected_revision, action='restore')


@app.post('/api/accounts/{account_id}/backups')
def backup(account_id: str, request: Request):
    with database() as connection:
        user = identity(request, connection)
        backup_policy.creation_allowed(STATE, connection, user['id'], account_id)
        backup_id = secrets.token_hex(12)
        path = STATE / 'backups' / (account_id + '-' + backup_id + '.zip')
        root = STATE / 'homes' / account_id
        try:
            with zipfile.ZipFile(path, 'x', zipfile.ZIP_DEFLATED) as archive:
                for item in root.rglob('*'):
                    safe_file(account_id, item.relative_to(root).as_posix())
                    if item.is_file():
                        archive.write(item, item.relative_to(root).as_posix())
            audit(connection, user['id'], 'backup.create', account_id)
        except Exception:
            path.unlink(missing_ok=True)
            raise
    return {'id': backup_id, 'bytes': path.stat().st_size}


@app.get('/api/accounts/{account_id}/backups')
def list_backups(account_id: str, request: Request):
    with database() as connection:
        user = identity(request, connection)
        account_for(connection, user, account_id)
        return [{'id': p.stem.split('-')[1], 'bytes': p.stat().st_size} for p in (STATE / 'backups').glob(account_id + '-*.zip')]


@app.get('/api/accounts/{account_id}/backups/{backup_id}')
def download_backup(account_id: str, backup_id: str, request: Request):
    if not re.fullmatch('[a-f0-9]{24}', backup_id):
        raise HTTPException(404)
    with database() as connection:
        user = identity(request, connection)
        account_for(connection, user, account_id)
        path = STATE / 'backups' / (account_id + '-' + backup_id + '.zip')
        if not path.is_file():
            raise HTTPException(404)
    return FileResponse(path, filename='madar-backup-' + backup_id + '.zip')


class Command(BaseModel):
    command_id: str = Field(pattern=r'^[A-Za-z0-9_-]{8,100}$')
    action: str
    license_id: str = Field(pattern=r'^[A-Za-z0-9_-]{3,100}$')
    server_id: str = Field(default='', max_length=128)
    days: int = Field(default=30, ge=1, le=3660)


def license_payload(row):
    payload = {'product_key': 'madar-panel', 'license_id': row['id'], 'server_id': row['server_id'],
               'expires_at': row['expires'], 'status': row['status']}
    raw = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()
    private = Ed25519PrivateKey.from_private_bytes((STATE / 'signing.key').read_bytes())
    return {'claims': payload, 'payload': encode(raw), 'signature': encode(private.sign(raw)),
            'valid': row['status'] == 'active' and row['expires'] > time.time()}


@app.get('/api/license-public-key')
def public_key():
    private = Ed25519PrivateKey.from_private_bytes((STATE / 'signing.key').read_bytes())
    key = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return {'algorithm': 'Ed25519', 'product_key': 'madar-panel', 'key': encode(key)}


def execute_command(connection, body, actor):
    raw = json.dumps(body.model_dump(), sort_keys=True, separators=(',', ':'))
    digest = hashlib.sha256(raw.encode()).hexdigest()
    previous = connection.execute('SELECT * FROM commands WHERE id=?', (body.command_id,)).fetchone()
    if previous:
        if not hmac.compare_digest(previous['digest'], digest):
            raise HTTPException(409, 'رقم الأمر مستخدم بمحتوى مختلف')
        return json.loads(previous['result'])
    if body.action not in ['issue', 'renew', 'suspend', 'unsuspend', 'status']:
        raise HTTPException(422, 'الأمر غير مدعوم. تحديث النظام يحتاج حزمة موقعة في مرحلة لاحقة')
    row = connection.execute('SELECT * FROM licenses WHERE id=?', (body.license_id,)).fetchone()
    if body.action == 'issue':
        if row:
            raise HTTPException(409, 'رقم الترخيص موجود')
        if not body.server_id.strip():
            raise HTTPException(422, 'معرّف الخادم مطلوب')
        connection.execute('INSERT INTO licenses VALUES(?,?,?,?)',
                           (body.license_id, body.server_id, int(time.time()) + body.days * 86400, 'active'))
    else:
        if row is None:
            raise HTTPException(404, 'الترخيص غير موجود')
        if body.action == 'renew':
            connection.execute('UPDATE licenses SET expires=? WHERE id=?', (max(row['expires'], int(time.time())) + body.days * 86400, body.license_id))
        elif body.action in ['suspend', 'unsuspend']:
            connection.execute('UPDATE licenses SET status=? WHERE id=?', ('suspended' if body.action == 'suspend' else 'active', body.license_id))
    row = connection.execute('SELECT * FROM licenses WHERE id=?', (body.license_id,)).fetchone()
    result = license_payload(row)
    connection.execute('INSERT INTO commands VALUES(?,?,?,?,?)', (body.command_id, digest, body.action, json.dumps(result), int(time.time())))
    audit(connection, actor, 'license.' + body.action, body.license_id)
    return result


@app.post('/api/licenses/commands')
def admin_command(body: Command, request: Request):
    with database() as connection:
        user = identity(request, connection, admin=True)
        return execute_command(connection, body, user['id'])


@app.post('/api/integration/commands')
def integration_command(body: Command, request: Request):
    supplied = request.headers.get('Authorization', '').encode()
    expected = b'Bearer ' + (STATE / 'integration.key').read_bytes()
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(403, 'مفتاح التكامل غير صالح')
    with database() as connection:
        return execute_command(connection, body, 'resellercenter')


class Validation(BaseModel):
    license_id: str
    server_id: str


@app.post('/api/licenses/validate')
def validate_license(body: Validation):
    with database() as connection:
        row = connection.execute('SELECT * FROM licenses WHERE id=? AND server_id=?', (body.license_id, body.server_id)).fetchone()
        if row is None:
            raise HTTPException(404, 'الترخيص غير موجود')
        result = license_payload(row)
        return JSONResponse(result, 200 if result['valid'] else 403)


def _router_identity(request, connection):
    user = identity(request, connection)
    return user, user


def _router_csrf(request, session):
    pass


auth_service.install(app, identity)
app.include_router(backup_policy.build_router(STATE, database, identity, job_worker))
app.include_router(backup_review.build_router(STATE, database, identity))
app.include_router(jobs_queue.build_router(database, _router_identity, _router_csrf))
app.include_router(backup_policy.without_routes(
    backup_engine.build_router(STATE, database, _router_identity, _router_csrf), {
        ('/api/accounts/{account_id}/backup-archives', 'POST'),
        ('/api/accounts/{account_id}/backup-archives/{backup_id}/restore', 'POST'),
        ('/api/accounts/{account_id}/backup-schedule', 'GET'),
        ('/api/accounts/{account_id}/backup-schedule', 'PUT'),
    }))
app.include_router(packages_quotas.build_router(STATE, database, _router_identity, _router_csrf))
app.include_router(hosting_controls.build_router(STATE, database, _router_identity, _router_csrf))
app.include_router(backup_policy.without_routes(
    cpanel_pro.build_router(STATE, database, _router_identity, _router_csrf, job_worker=job_worker), {
        ('/api/whm/run-worker', 'POST'),
    }))
app.include_router(file_manager.build_router(STATE, database, _router_identity, _router_csrf))


CONSOLE_MODE = os.environ.get('MADAR_CONSOLE_MODE', 'vpanel').strip().lower()


@app.get('/health')
def health():
    return {'status': 'ok', 'version': VERSION, 'console': CONSOLE_MODE}


@app.get('/')
def index():
    if CONSOLE_MODE == 'vhm':
        return FileResponse(ROOT / 'web' / 'vhm.html')
    return FileResponse(ROOT / 'web' / 'index.html')


@app.get('/vhm')
def vhm_page():
    return FileResponse(ROOT / 'web' / 'vhm.html')


@app.get('/filemanager')
def filemanager_page():
    return FileResponse(ROOT / 'web' / 'filemanager.html')


@app.get('/phpmyadmin')
def phpmyadmin_page():
    return FileResponse(ROOT / 'web' / 'phpmyadmin.html')


app.mount('/assets', StaticFiles(directory=ROOT / 'web'), name='assets')
