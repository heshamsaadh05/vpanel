"""SPEC §4, VP-09-012, VH-33-020: self-service MFA and session lifecycle."""
import json
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor

import pyotp
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from test_workflow import environment


@pytest.fixture
def secure(environment, monkeypatch):
    module, client, overview = environment
    now = {'value': int(time.time())}
    monkeypatch.setattr(module.auth_security, 'clock', lambda: now['value'])
    credentials = json.loads((module.STATE / 'bootstrap.json').read_text())
    return module, client, overview, credentials, now


def refresh_csrf(client):
    state = client.get('/api/overview')
    assert state.status_code == 200
    client.headers['X-CSRF-Token'] = state.json()['csrf']


def enable(secure):
    module, client, overview, credentials, now = secure
    setup = client.post('/api/security/mfa/setup', json={'password': credentials['password']})
    assert setup.status_code == 200
    secret = setup.json()['secret']
    proof = pyotp.TOTP(secret).at(now['value'] - 30)
    response = client.post('/api/security/mfa/enable', json={'code': proof})
    assert response.status_code == 200, response.text
    client.headers['X-CSRF-Token'] = response.json()['csrf']
    return secret, response.json()['recovery_codes']


def challenge(module, credentials, address=None):
    options = {'client': (address, 50000)} if address else {}
    client = TestClient(module.app, **options)
    response = client.post('/api/login', json=credentials)
    assert response.status_code == 200, response.text
    assert response.json()['mfa_required'] is True
    return client


def test_pending_enrollment_does_not_enable_mfa_or_leak_stored_secret(secure):
    module, client, overview, credentials, now = secure
    response = client.post('/api/security/mfa/setup', json={'password': credentials['password']})
    secret = response.json()['secret']
    assert secret in response.json()['provisioning_uri']
    assert client.get('/api/security').json()['mfa_enabled'] is False
    assert secret not in client.get('/api/security').text
    with module.database() as connection:
        row = connection.execute('SELECT * FROM user_mfa').fetchone()
        assert row['secret_enc'] is None and secret not in row['pending_enc']
        assert module.auth_service.cipher.decrypt(row['pending_enc'].encode()).decode() == secret
        assert secret not in str([tuple(row) for row in connection.execute('SELECT * FROM audit')])
    another = TestClient(module.app)
    assert another.post('/api/login', json=credentials).json()['ok'] is True


def test_reauthentication_is_rate_limited_without_losing_session(secure):
    module, client, overview, credentials, now = secure
    for _ in range(6):
        assert client.post('/api/security/mfa/setup', json={'password': 'wrong'}).status_code == 403
    assert client.post('/api/security/mfa/setup', json={'password': credentials['password']}).status_code == 429
    assert client.get('/api/overview').status_code == 200
    now['value'] += 601
    assert client.post('/api/security/mfa/setup', json={'password': credentials['password']}).status_code == 200


def test_enrollment_is_bound_to_session_and_expires(secure):
    module, client, overview, credentials, now = secure
    setup = client.post('/api/security/mfa/setup', json={'password': credentials['password']}).json()
    other = TestClient(module.app)
    assert other.post('/api/login', json=credentials).status_code == 200
    refresh_csrf(other)
    code = pyotp.TOTP(setup['secret']).at(now['value'])
    assert other.post('/api/security/mfa/enable', json={'code': code}).status_code == 409
    assert client.post('/api/security/mfa/enable', json={'code': 'abcdef'}).status_code == 403
    now['value'] += 601
    assert client.post('/api/security/mfa/enable', json={'code': pyotp.TOTP(setup['secret']).at(now['value'])}).status_code == 409


def test_enable_rotates_cookie_csrf_and_revokes_old_sessions(secure):
    module, client, overview, credentials, now = secure
    previous_cookie = client.cookies.get('madar_session')
    old = TestClient(module.app)
    old.cookies.update(client.cookies)
    other = TestClient(module.app)
    other.post('/api/login', json=credentials)
    secret, codes = enable(secure)
    assert len(codes) == 10 and len(set(codes)) == 10
    assert client.cookies.get('madar_session') != previous_cookie
    assert client.headers['X-CSRF-Token'] != overview['csrf']
    assert old.get('/api/overview').status_code == 401
    assert other.get('/api/overview').status_code == 401
    assert client.get('/api/security').json()['mfa_enabled'] is True
    with module.database() as connection:
        raw = str([tuple(row) for row in connection.execute('SELECT * FROM mfa_recovery_codes')])
        assert all(code not in raw and code.replace('-', '') not in raw for code in codes)
        assert connection.execute('SELECT COUNT(*) FROM sessions').fetchone()[0] == 1


def test_password_alone_never_issues_mfa_session(secure):
    module, client, overview, credentials, now = secure
    secret, codes = enable(secure)
    login = challenge(module, credentials)
    assert login.cookies.get('madar_session') is None
    assert login.get('/api/overview').status_code == 401
    assert login.post('/api/login/mfa', json={'code': 'abcdef'}).status_code == 401
    response = login.post('/api/login/mfa', json={'code': pyotp.TOTP(secret).at(now['value'])})
    assert response.status_code == 200
    assert login.get('/api/overview').status_code == 200
    assert 'HttpOnly' in response.headers['set-cookie'] and 'SameSite=strict' in response.headers['set-cookie']


def test_totp_step_cannot_be_replayed(secure):
    module, client, overview, credentials, now = secure
    secret, codes = enable(secure)
    first = challenge(module, credentials)
    code = pyotp.TOTP(secret).at(now['value'])
    assert first.post('/api/login/mfa', json={'code': code}).status_code == 200
    second = challenge(module, credentials)
    assert second.post('/api/login/mfa', json={'code': code}).status_code == 401
    now['value'] += 31
    assert second.post('/api/login/mfa', json={'code': pyotp.TOTP(secret).at(now['value'])}).status_code == 200


def test_recovery_code_is_single_use(secure):
    module, client, overview, credentials, now = secure
    secret, codes = enable(secure)
    first = challenge(module, credentials)
    assert first.post('/api/login/mfa', json={'code': codes[0]}).status_code == 200
    second = challenge(module, credentials)
    assert second.post('/api/login/mfa', json={'code': codes[0]}).status_code == 401
    assert first.get('/api/security').json()['recovery_codes_remaining'] == 9


def test_concurrent_totp_delivery_only_succeeds_once(secure):
    module, client, overview, credentials, now = secure
    secret, codes = enable(secure)
    clients = [challenge(module, credentials), challenge(module, credentials)]
    code = pyotp.TOTP(secret).at(now['value'])
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda c: c.post('/api/login/mfa', json={'code': code}).status_code, clients))
    assert sorted(statuses) == [200, 401]


def test_challenge_expiry_address_binding_and_cancellation(secure):
    module, client, overview, credentials, now = secure
    secret, codes = enable(secure)
    pending = challenge(module, credentials)
    wrong_address = TestClient(module.app, client=('198.51.100.2', 50000))
    wrong_address.cookies.update(pending.cookies)
    code = pyotp.TOTP(secret).at(now['value'])
    assert wrong_address.post('/api/login/mfa', json={'code': code}).status_code == 401
    assert pending.post('/api/login/cancel').status_code == 200
    assert pending.post('/api/login/mfa', json={'code': code}).status_code == 401
    expired = challenge(module, credentials)
    now['value'] += 301
    assert expired.post('/api/login/mfa', json={'code': pyotp.TOTP(secret).at(now['value'])}).status_code == 401


def test_factor_attempts_and_pending_challenges_are_bounded(secure):
    module, client, overview, credentials, now = secure
    enable(secure)
    pending = challenge(module, credentials)
    for _ in range(5):
        assert pending.post('/api/login/mfa', json={'code': 'abcdef'}).status_code == 401
    assert pending.post('/api/login/mfa', json={'code': 'abcdef'}).status_code == 429
    for _ in range(4): challenge(module, credentials)
    assert TestClient(module.app).post('/api/login', json=credentials).status_code == 429


def test_session_inventory_and_revocation_are_self_scoped(secure):
    module, client, overview, credentials, now = secure
    user_credentials = {'email': 'session-user@example.test', 'password': 'session-test-password'}
    client.post('/api/users', json={**user_credentials, 'role': 'customer'})
    other = TestClient(module.app)
    other.post('/api/login', json=user_credentials)
    refresh_csrf(other)
    own = client.get('/api/security').json()['sessions']
    foreign = other.get('/api/security').json()['sessions']
    assert not ({row['public_id'] for row in own} & {row['public_id'] for row in foreign})
    assert all(set(row) == {'public_id', 'created', 'last_seen', 'expires', 'device', 'current'} for row in own)
    assert client.post('/api/security/sessions/' + foreign[0]['public_id'] + '/revoke', json={'password': credentials['password']}).status_code == 404
    assert other.post('/api/security/sessions/' + own[0]['public_id'] + '/revoke', json={'password': user_credentials['password']}).status_code == 404


def test_revoke_other_sessions_keeps_current_session(secure):
    module, client, overview, credentials, now = secure
    other = TestClient(module.app)
    other.post('/api/login', json=credentials)
    result = client.post('/api/security/sessions/revoke-others', json={'password': credentials['password']})
    assert result.status_code == 200 and result.json()['revoked'] == 1
    assert other.get('/api/overview').status_code == 401
    assert client.get('/api/overview').status_code == 200


def test_current_session_can_be_revoked_and_cookie_cleared(secure):
    module, client, overview, credentials, now = secure
    public_id = client.get('/api/security').json()['sessions'][0]['public_id']
    result = client.post('/api/security/sessions/' + public_id + '/revoke', json={'password': credentials['password']})
    assert result.status_code == 200 and result.json()['logged_out'] is True
    assert client.get('/api/overview').status_code == 401


def test_disabling_mfa_requires_both_factors_and_rotates_session(secure):
    module, client, overview, credentials, now = secure
    secret, codes = enable(secure)
    cookie = client.cookies.get('madar_session')
    assert client.post('/api/security/mfa/disable', json={'password': credentials['password']}).status_code == 403
    assert client.get('/api/security').json()['mfa_enabled'] is True
    result = client.post('/api/security/mfa/disable', json={'password': credentials['password'], 'code': codes[0]})
    assert result.status_code == 200
    client.headers['X-CSRF-Token'] = result.json()['csrf']
    assert client.cookies.get('madar_session') != cookie
    assert client.get('/api/security').json()['mfa_enabled'] is False
    assert client.get('/api/security').json()['recovery_codes_remaining'] == 0
    assert TestClient(module.app).post('/api/login', json=credentials).json()['ok'] is True


def test_recovery_rotation_invalidates_old_codes(secure):
    module, client, overview, credentials, now = secure
    secret, codes = enable(secure)
    response = client.post('/api/security/mfa/recovery-codes', json={'password': credentials['password'], 'code': codes[0]})
    assert response.status_code == 200
    client.headers['X-CSRF-Token'] = response.json()['csrf']
    replacement = response.json()['recovery_codes']
    assert len(replacement) == 10 and not set(codes) & set(replacement)
    pending = challenge(module, credentials)
    assert pending.post('/api/login/mfa', json={'code': codes[1]}).status_code == 401
    assert pending.post('/api/login/mfa', json={'code': replacement[0]}).status_code == 200


@pytest.mark.parametrize('endpoint,body', [
    ('/api/security/mfa/setup', {'password': 'synthetic-secret'}),
    ('/api/security/mfa/enable', {'code': '123456'}),
    ('/api/security/mfa/disable', {'password': 'synthetic-secret'}),
    ('/api/security/sessions/revoke-others', {'password': 'synthetic-secret'}),
])
def test_security_changes_require_csrf(secure, endpoint, body):
    module, client, overview, credentials, now = secure
    no_csrf = TestClient(module.app)
    no_csrf.cookies.update(client.cookies)
    assert no_csrf.post(endpoint, json=body).status_code == 403


def test_validation_errors_never_echo_credentials(secure):
    module, client, overview, credentials, now = secure
    password = 'private-test-' * 30
    result = client.post('/api/security/mfa/setup', json={'password': password})
    assert result.status_code == 422
    assert password not in result.text and 'input' not in result.text


def test_missing_encryption_key_is_not_regenerated_for_enrolled_user(secure):
    module, client, overview, credentials, now = secure
    enable(secure)
    (module.STATE / 'mfa.key').unlink()
    with pytest.raises(RuntimeError, match='Missing MFA encryption key'):
        module.auth_security.migrate(module.STATE, module.database)
    assert not (module.STATE / 'mfa.key').exists()


def test_session_rotation_invalidates_previous_cookie_on_login(secure):
    module, client, overview, credentials, now = secure
    old = TestClient(module.app)
    old.cookies.update(client.cookies)
    old_token = client.cookies.get('madar_session')
    assert client.post('/api/login', json=credentials).status_code == 200
    assert client.cookies.get('madar_session') != old_token
    assert old.get('/api/overview').status_code == 401


def test_wrong_encryption_key_fails_startup_instead_of_resetting_factors(secure):
    module, client, overview, credentials, now = secure
    enable(secure)
    wrong_key = Fernet.generate_key()
    (module.STATE / 'mfa.key').write_bytes(wrong_key)
    with pytest.raises(RuntimeError, match='cannot decrypt stored factors'):
        module.auth_security.migrate(module.STATE, module.database)
    assert (module.STATE / 'mfa.key').read_bytes() == wrong_key


def test_legacy_session_migration_is_additive_and_repeatable(secure, tmp_path):
    module, client, overview, credentials, now = secure
    directory = tmp_path / 'legacy-state'
    directory.mkdir()
    @contextmanager
    def db():
        connection = sqlite3.connect(directory / 'panel.sqlite')
        connection.row_factory = sqlite3.Row
        try:
            connection.execute('BEGIN IMMEDIATE')
            yield connection
            connection.commit()
        finally:
            connection.close()
    with db() as connection:
        connection.execute('CREATE TABLE users(id TEXT PRIMARY KEY)')
        connection.execute('CREATE TABLE sessions(token TEXT PRIMARY KEY,user_id TEXT,csrf TEXT,expires INTEGER)')
        connection.execute('CREATE TABLE schema_migrations(version TEXT PRIMARY KEY,applied INTEGER)')
        connection.execute("INSERT INTO users VALUES('legacy-user')")
        connection.execute("INSERT INTO sessions VALUES('opaque-hash','legacy-user','csrf-kept',?)", (now['value'] + 1000,))
    module.auth_security.migrate(directory, db)
    module.auth_security.migrate(directory, db)
    with db() as connection:
        row = connection.execute('SELECT * FROM sessions').fetchone()
        assert row['token'] == 'opaque-hash' and row['csrf'] == 'csrf-kept'
        assert re.fullmatch(r'[a-f0-9]{24}', row['public_id'])
        assert connection.execute('SELECT COUNT(*) FROM schema_migrations').fetchone()[0] == 1


def test_session_list_is_bounded_and_cursor_paginates(secure):
    module, client, overview, credentials, now = secure
    with module.database() as connection:
        for i in range(53):
            connection.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?)',
                               (secrets.token_hex(32), overview['user']['id'], 'test-csrf', now['value'] + 1000,
                                f'{i:024x}', 100, 100, 'test device'))
    first = client.get('/api/security').json()
    assert len(first['sessions']) == 50 and first['next_cursor']
    rest = client.get('/api/security', params={'cursor': first['next_cursor']}).json()
    assert len(rest['sessions']) == 4 and rest['next_cursor'] is None
