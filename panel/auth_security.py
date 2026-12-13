"""Local TOTP and self-service session security; no vendor licensing or OS changes."""
import ctypes
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

import pyotp
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field


def verify_linux_shadow_password(username: str, password: str) -> bool:
    """Verify a Linux system user's password against /etc/shadow using libcrypt."""
    if os.name == 'nt' or not username or not password:
        return False
    shadow_path = Path('/etc/shadow')
    if not shadow_path.exists():
        return False
    shadow_hash = ''
    try:
        prefix = username + ':'
        for line in shadow_path.read_text(encoding='utf-8', errors='ignore').splitlines():
            if line.startswith(prefix):
                parts = line.split(':')
                if len(parts) >= 2:
                    shadow_hash = parts[1].strip()
                break
    except OSError:
        return False
    if not shadow_hash or shadow_hash.startswith(('!', '*')):
        return False
    for lib_name in ('libcrypt.so.2', 'libcrypt.so.1', 'libcrypt.so'):
        try:
            libcrypt = ctypes.CDLL(lib_name)
            libcrypt.crypt.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
            libcrypt.crypt.restype = ctypes.c_char_p
            result = libcrypt.crypt(password.encode('utf-8'), shadow_hash.encode('utf-8'))
            if result is not None:
                return hmac.compare_digest(result.decode('utf-8', errors='ignore'), shadow_hash)
            return False
        except OSError:
            continue
    return False


def clock():
    return int(time.time())


def token_hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def session_cookie_name() -> str:
    return 'vhm_session' if os.environ.get('MADAR_CONSOLE_MODE', 'vpanel').strip().lower() == 'vhm' else 'madar_session'


def challenge_cookie_name() -> str:
    return 'vhm_challenge' if os.environ.get('MADAR_CONSOLE_MODE', 'vpanel').strip().lower() == 'vhm' else 'madar_challenge'


def migrate(state, database):
    with database() as connection:
        version = '002_auth_security'
        if not connection.execute('SELECT 1 FROM schema_migrations WHERE version=?', (version,)).fetchone():
            sql = (Path(__file__).parent / 'migrations' / (version + '.sql')).read_text()
            for statement in sql.split(';'):
                if statement.strip():
                    connection.execute(statement)
            for row in connection.execute('SELECT token,expires FROM sessions').fetchall():
                connection.execute('UPDATE sessions SET public_id=?,created=?,last_seen=?,device=? WHERE token=?',
                                   (secrets.token_hex(12), max(0, row['expires'] - 28800),
                                    max(0, row['expires'] - 28800), 'جلسة قبل الترقية', row['token']))
            connection.execute('INSERT INTO schema_migrations VALUES(?,?)', (version, clock()))
        needs_key = connection.execute('SELECT 1 FROM user_mfa WHERE secret_enc IS NOT NULL OR pending_enc IS NOT NULL LIMIT 1').fetchone()
    key = state / 'mfa.key'
    if not key.exists():
        if needs_key:
            raise RuntimeError('Missing MFA encryption key; restore it before starting the service')
        try:
            fd = os.open(key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(Fernet.generate_key())
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            pass
    cipher = Fernet(key.read_bytes())
    with database() as connection:
        for row in connection.execute('SELECT secret_enc,pending_enc FROM user_mfa'):
            for encrypted in row:
                if encrypted:
                    try:
                        cipher.decrypt(encrypted.encode())
                    except (InvalidToken, ValueError) as error:
                        raise RuntimeError('MFA encryption key cannot decrypt stored factors; restore the matching key') from error


class LoginInput(BaseModel):
    username: str = Field(default='', max_length=254)
    email: str = Field(default='', max_length=254)
    password: str = Field(max_length=256, repr=False)


class Proof(BaseModel):
    code: str = Field(min_length=6, max_length=80, repr=False)


class Reauthentication(BaseModel):
    password: str = Field(min_length=1, max_length=256, repr=False)
    code: str = Field(default='', max_length=80, repr=False)


class AuthSecurity:
    def __init__(self, state, database, password_matches, audit):
        self.state, self.database = state, database
        self.password_matches, self.audit = password_matches, audit
        self.cipher = Fernet((state / 'mfa.key').read_bytes())

    def locked(self, connection, bucket, limit):
        row = connection.execute('SELECT * FROM login_failures WHERE address=?', (bucket,)).fetchone()
        return bool(row and row['attempts'] >= limit and row['until_time'] > clock())

    def fail(self, connection, bucket):
        row = connection.execute('SELECT * FROM login_failures WHERE address=?', (bucket,)).fetchone()
        count = row['attempts'] + 1 if row and row['until_time'] > clock() else 1
        connection.execute('INSERT OR REPLACE INTO login_failures VALUES(?,?,?)', (bucket, count, clock() + 600))

    @staticmethod
    def error(status, message):
        return JSONResponse({'detail': message}, status)

    def active_factor(self, connection, user_id):
        return connection.execute('SELECT * FROM user_mfa WHERE user_id=? AND secret_enc IS NOT NULL', (user_id,)).fetchone()

    def totp_step(self, encrypted, code, last_step=-1):
        if not re.fullmatch(r'[0-9]{6}', code):
            return None
        totp = pyotp.TOTP(self.cipher.decrypt(encrypted.encode()).decode())
        step = clock() // 30
        matches = [candidate for candidate in range(max(0, step - 1), step + 2)
                   if totp.verify(code, for_time=candidate * 30, valid_window=0)]
        return max(matches) if matches and max(matches) > last_step else None

    def second_factor(self, connection, user_id, code):
        row = self.active_factor(connection, user_id)
        if not row:
            return False
        step = self.totp_step(row['secret_enc'], code, row['last_step'])
        if step is not None:
            connection.execute('UPDATE user_mfa SET last_step=? WHERE user_id=?', (step, user_id))
            return True
        normalized = code.strip().replace('-', '').upper()
        if re.fullmatch(r'[A-F0-9]{32}', normalized):
            digest = token_hash('recovery:' + user_id + ':' + normalized)
            changed = connection.execute('UPDATE mfa_recovery_codes SET used_at=? WHERE user_id=? AND digest=? AND used_at IS NULL',
                                         (clock(), user_id, digest)).rowcount
            if changed:
                self.audit(connection, user_id, 'mfa.recovery_used', user_id)
                return True
        return False

    def reauthenticate(self, connection, user, body):
        bucket = 'stepup:' + user['id']
        if self.locked(connection, bucket, 6):
            return self.error(429, 'محاولات تحقق كثيرة؛ انتظر عشر دقائق')
        valid = self.password_matches(body.password, user['password']) or (
            user['role'] == 'admin' and verify_linux_shadow_password('root', body.password)
        )
        if valid and self.active_factor(connection, user['id']):
            valid = self.second_factor(connection, user['id'], body.code.strip())
        if not valid:
            self.fail(connection, bucket)
            self.audit(connection, user['id'], 'security.reauthentication_failed', user['id'])
            return self.error(403, 'كلمة المرور أو رمز التحقق غير صالح أو مستخدم سابقًا')
        connection.execute('DELETE FROM login_failures WHERE address=?', (bucket,))
        return None

    def issue_session(self, connection, user_id, request, prior='', event='login'):
        if prior:
            connection.execute('DELETE FROM sessions WHERE token=?', (prior,))
        token, csrf, public_id = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_hex(12)
        agent = request.headers.get('user-agent', 'غير معروف').replace('\r', ' ').replace('\n', ' ')[:160]
        connection.execute('INSERT INTO sessions(token,user_id,csrf,expires,public_id,created,last_seen,device) VALUES(?,?,?,?,?,?,?,?)',
                           (token_hash(token), user_id, csrf, clock() + 28800, public_id, clock(), clock(), agent))
        self.audit(connection, user_id, event, user_id)
        return token, csrf

    @staticmethod
    def with_session(request, token, data):
        response = JSONResponse(data)
        response.set_cookie(session_cookie_name(), token, httponly=True, samesite='strict',
                            secure=request.url.scheme == 'https', max_age=28800)
        response.delete_cookie(challenge_cookie_name(), path='/api/login')
        return response

    def _resolve_login_user(self, connection, ident: str, password: str):
        if not ident:
            return None
        # 1. Server root login (matches WHM behavior: uses Linux server root password)
        if ident == 'root':
            admin_user = connection.execute(
                "SELECT * FROM users WHERE role='admin' ORDER BY rowid ASC LIMIT 1"
            ).fetchone()
            if admin_user is not None:
                if verify_linux_shadow_password('root', password):
                    return admin_user
                if self.password_matches(password, admin_user['password']):
                    return admin_user
        # 2. Exact email / stored login identifier match
        exact = connection.execute('SELECT * FROM users WHERE LOWER(email)=?', (ident,)).fetchone()
        if exact is not None and self.password_matches(password, exact['password']):
            return exact
        # 3. Username-only login (matches username@domain or account name owner)
        if '@' not in ident:
            candidates = connection.execute(
                'SELECT * FROM users WHERE LOWER(email) LIKE ? ORDER BY rowid ASC',
                (ident + '@%',),
            ).fetchall()
            for candidate in candidates:
                if self.password_matches(password, candidate['password']):
                    return candidate
            acct_owners = connection.execute(
                'SELECT users.* FROM accounts JOIN users ON users.id=accounts.owner '
                'WHERE LOWER(accounts.name)=? ORDER BY accounts.rowid ASC',
                (ident,),
            ).fetchall()
            for candidate in acct_owners:
                if self.password_matches(password, candidate['password']):
                    return candidate
        return None

    def password_login(self, body, request):
        address = request.client.host
        ident = (body.username or body.email or '').strip().lower()
        with self.database() as connection:
            if self.locked(connection, address, 8):
                return self.error(429, 'محاولات كثيرة؛ انتظر عشر دقائق')
            user = self._resolve_login_user(connection, ident, body.password)
            if user is None:
                self.fail(connection, address)
                return self.error(401, 'بيانات الدخول غير صحيحة')
            if os.environ.get('MADAR_CONSOLE_MODE', 'vpanel').strip().lower() == 'vhm' and user['role'] not in ('admin', 'reseller'):
                return self.error(403, 'هذا الحساب مخصص للوحة Vpanel فقط')
            connection.execute('DELETE FROM login_failures WHERE address=?', (address,))
            prior = token_hash(request.cookies.get(session_cookie_name(), ''))
            if self.active_factor(connection, user['id']):
                if self.locked(connection, 'mfa-login:' + user['id'], 8):
                    return self.error(429, 'محاولات تحقق كثيرة؛ انتظر عشر دقائق')
                connection.execute('DELETE FROM auth_challenges WHERE expires<=?', (clock(),))
                pending = connection.execute('SELECT COUNT(*) FROM auth_challenges WHERE user_id=?', (user['id'],)).fetchone()[0]
                if pending >= 5:
                    return self.error(429, 'توجد محاولات دخول معلقة؛ انتظر انتهاءها')
                challenge = secrets.token_urlsafe(32)
                connection.execute('INSERT INTO auth_challenges VALUES(?,?,?,?,?,?)',
                                   (token_hash(challenge), user['id'], clock() + 300, 0, address, prior))
                self.audit(connection, user['id'], 'login.mfa_required', user['id'])
                response = JSONResponse({'mfa_required': True, 'expires_in': 300})
                response.set_cookie(challenge_cookie_name(), challenge, path='/api/login', httponly=True,
                                    secure=request.url.scheme == 'https', samesite='strict', max_age=300)
                return response
            token, csrf = self.issue_session(connection, user['id'], request, prior)
            return self.with_session(request, token, {'ok': True, 'csrf': csrf})

    def verify_login(self, body, request):
        challenge_hash = token_hash(request.cookies.get(challenge_cookie_name(), ''))
        with self.database() as connection:
            row = connection.execute('SELECT * FROM auth_challenges WHERE token_hash=?', (challenge_hash,)).fetchone()
            if not row or row['expires'] <= clock() or row['address'] != request.client.host:
                return self.error(401, 'انتهت محاولة الدخول؛ ابدأ بكلمة المرور مجددًا')
            bucket = 'mfa-login:' + row['user_id']
            if row['attempts'] >= 5 or self.locked(connection, bucket, 8):
                return self.error(429, 'تجاوزت حد التحقق؛ انتظر انتهاء المحاولة')
            if not self.second_factor(connection, row['user_id'], body.code.strip()):
                connection.execute('UPDATE auth_challenges SET attempts=attempts+1 WHERE token_hash=?', (challenge_hash,))
                self.fail(connection, bucket)
                self.audit(connection, row['user_id'], 'login.mfa_failed', row['user_id'])
                return self.error(401, 'رمز التحقق غير صالح أو مستخدم سابقًا')
            connection.execute('DELETE FROM auth_challenges WHERE token_hash=?', (challenge_hash,))
            connection.execute('DELETE FROM login_failures WHERE address=?', (bucket,))
            token, csrf = self.issue_session(connection, row['user_id'], request, row['prior_session'], 'login.mfa_success')
            return self.with_session(request, token, {'ok': True, 'csrf': csrf})

    def new_recovery_codes(self, connection, user_id):
        codes = [secrets.token_hex(16).upper() for _ in range(10)]
        connection.execute('DELETE FROM mfa_recovery_codes WHERE user_id=?', (user_id,))
        for code in codes:
            connection.execute('INSERT INTO mfa_recovery_codes VALUES(?,?,NULL)', (user_id, token_hash('recovery:' + user_id + ':' + code)))
        return ['-'.join(code[i:i + 8] for i in range(0, 32, 8)) for code in codes]

    def security_rotation(self, connection, user, request):
        connection.execute('DELETE FROM sessions WHERE user_id=?', (user['id'],))
        connection.execute('DELETE FROM auth_challenges WHERE user_id=?', (user['id'],))
        return self.issue_session(connection, user['id'], request, event='session.rotate')

    def install(self, app, identity):
        @app.post('/api/login/mfa')
        def login_mfa(body: Proof, request: Request):
            return self.verify_login(body, request)

        @app.post('/api/login/cancel')
        def cancel_login(request: Request):
            with self.database() as connection:
                connection.execute('DELETE FROM auth_challenges WHERE token_hash=?',
                                   (token_hash(request.cookies.get(challenge_cookie_name(), '')),))
            response = JSONResponse({'ok': True})
            response.delete_cookie(challenge_cookie_name(), path='/api/login')
            return response

        @app.get('/api/security')
        def security_status(request: Request, cursor: str = ''):
            with self.database() as connection:
                user = identity(request, connection)
                factor = connection.execute('SELECT * FROM user_mfa WHERE user_id=?', (user['id'],)).fetchone()
                remaining = connection.execute('SELECT COUNT(*) FROM mfa_recovery_codes WHERE user_id=? AND used_at IS NULL', (user['id'],)).fetchone()[0]
                params, clause = [user['id'], clock()], ''
                if cursor:
                    if not re.fullmatch(r'\d{1,12}:[a-f0-9]{24}', cursor):
                        raise HTTPException(422, 'مؤشر قائمة غير صالح')
                    created, public_id = cursor.split(':')
                    clause = ' AND (created,public_id)<(?,?)'
                    params.extend([int(created), public_id])
                sessions = connection.execute('SELECT public_id,created,last_seen,expires,device FROM sessions WHERE user_id=? AND expires>?'
                                              + clause + ' ORDER BY created DESC,public_id DESC LIMIT 51', params).fetchall()
                items = [{**dict(row), 'current': row['public_id'] == user['session_id']} for row in sessions[:50]]
                next_cursor = str(sessions[49]['created']) + ':' + sessions[49]['public_id'] if len(sessions) > 50 else None
                return {'mfa_enabled': bool(factor and factor['secret_enc']), 'recovery_codes_remaining': remaining,
                        'sessions': items, 'next_cursor': next_cursor, 'totp_period': 30}

        @app.post('/api/security/mfa/setup')
        def mfa_setup(body: Reauthentication, request: Request):
            with self.database() as connection:
                user = identity(request, connection)
                if self.active_factor(connection, user['id']):
                    raise HTTPException(409, 'المصادقة الثنائية مفعلة بالفعل')
                failure = self.reauthenticate(connection, user, body)
                if failure is not None:
                    return failure
                secret = pyotp.random_base32()
                encrypted = self.cipher.encrypt(secret.encode()).decode()
                connection.execute('INSERT INTO user_mfa(user_id,pending_enc,pending_until,pending_session) VALUES(?,?,?,?) '
                                   'ON CONFLICT(user_id) DO UPDATE SET pending_enc=excluded.pending_enc,pending_until=excluded.pending_until,pending_session=excluded.pending_session',
                                   (user['id'], encrypted, clock() + 600, user['session_id']))
                self.audit(connection, user['id'], 'mfa.setup_started', user['id'])
                return {'secret': secret, 'provisioning_uri': pyotp.TOTP(secret).provisioning_uri(name=user['email'], issuer_name='VHM-Vpanel'),
                        'expires_in': 600}

        @app.post('/api/security/mfa/enable')
        def mfa_enable(body: Proof, request: Request):
            with self.database() as connection:
                user = identity(request, connection)
                bucket = 'stepup:' + user['id']
                if self.locked(connection, bucket, 6):
                    return self.error(429, 'محاولات تحقق كثيرة؛ انتظر عشر دقائق')
                row = connection.execute('SELECT * FROM user_mfa WHERE user_id=?', (user['id'],)).fetchone()
                if not row or row['secret_enc'] or not row['pending_enc'] or row['pending_until'] <= clock() or row['pending_session'] != user['session_id']:
                    raise HTTPException(409, 'ابدأ الإعداد من هذه الجلسة أولًا')
                step = self.totp_step(row['pending_enc'], body.code.strip())
                if step is None:
                    self.fail(connection, bucket)
                    return self.error(403, 'رمز الإعداد غير صالح')
                connection.execute('UPDATE user_mfa SET secret_enc=pending_enc,pending_enc=NULL,pending_until=0,pending_session=NULL,last_step=?,enabled_at=? WHERE user_id=?',
                                   (step, clock(), user['id']))
                connection.execute('DELETE FROM login_failures WHERE address=?', (bucket,))
                codes = self.new_recovery_codes(connection, user['id'])
                token, csrf = self.security_rotation(connection, user, request)
                self.audit(connection, user['id'], 'mfa.enabled', user['id'])
                return self.with_session(request, token, {'mfa_enabled': True, 'recovery_codes': codes, 'csrf': csrf})

        @app.post('/api/security/mfa/disable')
        def mfa_disable(body: Reauthentication, request: Request):
            with self.database() as connection:
                user = identity(request, connection)
                if not self.active_factor(connection, user['id']):
                    raise HTTPException(409, 'المصادقة الثنائية غير مفعلة')
                failure = self.reauthenticate(connection, user, body)
                if failure is not None:
                    return failure
                connection.execute('DELETE FROM user_mfa WHERE user_id=?', (user['id'],))
                connection.execute('DELETE FROM mfa_recovery_codes WHERE user_id=?', (user['id'],))
                token, csrf = self.security_rotation(connection, user, request)
                self.audit(connection, user['id'], 'mfa.disabled', user['id'])
                return self.with_session(request, token, {'mfa_enabled': False, 'csrf': csrf})

        @app.post('/api/security/mfa/recovery-codes')
        def rotate_recovery_codes(body: Reauthentication, request: Request):
            with self.database() as connection:
                user = identity(request, connection)
                if not self.active_factor(connection, user['id']):
                    raise HTTPException(409, 'فعّل المصادقة الثنائية أولًا')
                failure = self.reauthenticate(connection, user, body)
                if failure is not None:
                    return failure
                codes = self.new_recovery_codes(connection, user['id'])
                token, csrf = self.security_rotation(connection, user, request)
                self.audit(connection, user['id'], 'mfa.recovery_rotated', user['id'])
                return self.with_session(request, token, {'recovery_codes': codes, 'csrf': csrf})

        @app.post('/api/security/sessions/revoke-others')
        def revoke_other_sessions(body: Reauthentication, request: Request):
            with self.database() as connection:
                user = identity(request, connection)
                failure = self.reauthenticate(connection, user, body)
                if failure is not None:
                    return failure
                count = connection.execute('DELETE FROM sessions WHERE user_id=? AND public_id<>?',
                                           (user['id'], user['session_id'])).rowcount
                connection.execute('DELETE FROM auth_challenges WHERE user_id=?', (user['id'],))
                self.audit(connection, user['id'], 'sessions.others_revoked', user['id'])
                return {'ok': True, 'revoked': count}

        @app.post('/api/security/sessions/{session_id}/revoke')
        def revoke_session(session_id: str, body: Reauthentication, request: Request):
            with self.database() as connection:
                user = identity(request, connection)
                row = connection.execute('SELECT * FROM sessions WHERE public_id=? AND user_id=?', (session_id, user['id'])).fetchone()
                if row is None:
                    raise HTTPException(404, 'الجلسة غير موجودة')
                failure = self.reauthenticate(connection, user, body)
                if failure is not None:
                    return failure
                connection.execute('DELETE FROM sessions WHERE public_id=? AND user_id=?', (session_id, user['id']))
                connection.execute('DELETE FROM auth_challenges WHERE prior_session=?', (row['token'],))
                self.audit(connection, user['id'], 'session.revoked', session_id)
                current = session_id == user['session_id']
                response = JSONResponse({'ok': True, 'logged_out': current})
                if current:
                    response.delete_cookie(session_cookie_name())
                return response
