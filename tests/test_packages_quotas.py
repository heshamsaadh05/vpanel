"""Isolated tests for hosting packages, reseller pools, quotas, and scoped tokens."""
import sqlite3
import sys
import time
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from panel import packages_quotas


@pytest.fixture
def env(tmp_path):
    state = tmp_path / 'state'
    state.mkdir(mode=0o700)
    (state / 'homes').mkdir(mode=0o700)
    db_path = tmp_path / 'quotas_test.sqlite'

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
        CREATE TABLE sessions(token TEXT PRIMARY KEY,user_id TEXT REFERENCES users(id),csrf TEXT NOT NULL,expires INTEGER NOT NULL);
        CREATE TABLE accounts(id TEXT PRIMARY KEY,name TEXT NOT NULL,domain TEXT UNIQUE NOT NULL,owner TEXT NOT NULL REFERENCES users(id),status TEXT NOT NULL,created INTEGER NOT NULL);
        CREATE TABLE audit(id INTEGER PRIMARY KEY,actor TEXT,action TEXT,target TEXT,created INTEGER);
        ''')
        now = int(time.time())
        connection.execute("INSERT INTO users VALUES('u_admin','admin@test.local','x','admin')")
        connection.execute("INSERT INTO users VALUES('u_res1','res1@test.local','x','reseller')")
        connection.execute("INSERT INTO users VALUES('u_res2','res2@test.local','x','reseller')")
        connection.execute("INSERT INTO users VALUES('u_cust1','c1@test.local','x','customer')")
        connection.execute("INSERT INTO users VALUES('u_cust2','c2@test.local','x','customer')")
        for uid in ('admin', 'res1', 'res2', 'cust1', 'cust2'):
            connection.execute(
                "INSERT INTO sessions VALUES(?,?,?,?)",
                (f'tok_{uid}', f'u_{uid}', f'csrf_{uid}', now + 3600),
            )
        connection.execute("INSERT INTO accounts VALUES('acc_1','Acc 1','a1.test','u_res1','active',?)", (now,))
        connection.execute("INSERT INTO accounts VALUES('acc_2','Acc 2','a2.test','u_res1','active',?)", (now,))
        connection.execute("INSERT INTO accounts VALUES('acc_3','Acc 3','a3.test','u_cust2','active',?)", (now,))

    packages_quotas.migrate(database)

    def identity(request: Request, connection: sqlite3.Connection):
        token = request.cookies.get('session')
        if not token:
            raise HTTPException(401, 'غير مسجل')
        session = connection.execute('SELECT * FROM sessions WHERE token=?', (token,)).fetchone()
        if session is None:
            raise HTTPException(401, 'جلسة غير صالحة')
        user = connection.execute('SELECT * FROM users WHERE id=?', (session['user_id'],)).fetchone()
        return user, session

    def csrf_check(request: Request, session: sqlite3.Row):
        if request.headers.get('X-CSRF-Token') != session['csrf']:
            raise HTTPException(403, 'رمز الحماية مفقود')

    app = FastAPI()
    app.include_router(packages_quotas.build_router(state, database, identity, csrf_check))
    return state, database, app


def _client(app: FastAPI, name: str) -> TestClient:
    client = TestClient(app)
    client.cookies.set('session', f'tok_{name}')
    client.headers['X-CSRF-Token'] = f'csrf_{name}'
    return client


def test_reseller_pool_limits_and_package_assignment(env):
    state, database, app = env
    admin = _client(app, 'admin')
    res1 = _client(app, 'res1')
    res2 = _client(app, 'res2')
    cust1 = _client(app, 'cust1')

    # Customer cannot create packages or set reseller allocations.
    assert cust1.post('/api/packages', json={
        'name': 'Bad', 'slug': 'bad-pkg', 'disk_mb': 100, 'bandwidth_mb': 1000,
        'max_domains': 1, 'max_databases': 1, 'max_emails': 1, 'max_backups': 1,
    }).status_code == 403
    assert res1.put('/api/resellers/u_res1/allocation', json={'max_accounts': 10, 'max_disk_mb': 5000, 'max_bandwidth_mb': 50000}).status_code == 403

    # Admin sets allocation for res1: 1 account max, 500 MB disk max.
    assert admin.put('/api/resellers/u_res1/allocation', json={
        'max_accounts': 1, 'max_disk_mb': 500, 'max_bandwidth_mb': 10000, 'status': 'active',
    }).status_code == 200

    # res1 creates a 300 MB package and a 600 MB package.
    p_small = res1.post('/api/packages', json={
        'name': 'Starter 300', 'slug': 'starter-300', 'disk_mb': 300, 'bandwidth_mb': 2000,
        'max_domains': 2, 'max_databases': 2, 'max_emails': 5, 'max_backups': 3,
    }).json()
    p_huge = res1.post('/api/packages', json={
        'name': 'Huge 600', 'slug': 'huge-600', 'disk_mb': 600, 'bandwidth_mb': 2000,
        'max_domains': 2, 'max_databases': 2, 'max_emails': 5, 'max_backups': 3,
    }).json()

    # res2 cannot see res1's private package or res1's allocation.
    assert all(p['id'] != p_small['id'] for p in res2.get('/api/packages').json()['items'])
    assert res2.get('/api/resellers/u_res1/allocation').status_code == 404

    # Assigning p_huge exceeds res1's 500 MB disk pool -> 409.
    assert res1.put('/api/accounts/acc_1/package', json={'package_id': p_huge['id']}).status_code == 409

    # Assigning p_small to acc_1 succeeds and consumes 1/1 accounts and 300/500 MB.
    q1 = res1.put('/api/accounts/acc_1/package', json={'package_id': p_small['id']})
    assert q1.status_code == 200 and q1.json()['disk_mb_limit'] == 300
    alloc = res1.get('/api/resellers/u_res1/allocation').json()
    assert alloc['accounts_used'] == 1 and alloc['disk_mb_allocated'] == 300

    # Assigning acc_2 exceeds max_accounts (1) -> 409.
    assert res1.put('/api/accounts/acc_2/package', json={'package_id': p_small['id']}).status_code == 409

    # Shrinking reseller allocation below allocated resources -> 409.
    assert admin.put('/api/resellers/u_res1/allocation', json={
        'max_accounts': 1, 'max_disk_mb': 200, 'max_bandwidth_mb': 10000, 'status': 'active',
    }).status_code == 409


def test_real_disk_measurement_and_quota_enforcement(env):
    state, database, app = env
    admin = _client(app, 'admin')
    pkg = admin.post('/api/packages', json={
        'name': 'Micro 10', 'slug': 'micro-10', 'disk_mb': 10, 'bandwidth_mb': 1000,
        'max_domains': 1, 'max_databases': 1, 'max_emails': 1, 'max_backups': 1,
    }).json()
    assert admin.put('/api/accounts/acc_3/package', json={'package_id': pkg['id']}).status_code == 200

    home = state / 'homes' / 'acc_3' / 'public_html'
    home.mkdir(parents=True)
    (home / 'data.bin').write_bytes(b'x' * (2 * 1024 * 1024))

    refreshed = admin.post('/api/accounts/acc_3/quota/refresh').json()
    assert refreshed['disk_bytes_used'] == 2 * 1024 * 1024

    with database() as connection:
        # 2 MB + 9 MB > 10 MB -> 413
        with pytest.raises(HTTPException) as exc:
            packages_quotas.check_quota(connection, 'acc_3', 'disk_bytes', delta=9 * 1024 * 1024, state=state)
        assert exc.value.status_code == 413
        # Domains 1 + 1 > max_domains 1 -> 409
        with pytest.raises(HTTPException) as exc_dom:
            packages_quotas.check_quota(connection, 'acc_3', 'domains', delta=1)
        assert exc_dom.value.status_code == 409


def test_scoped_tokens_least_privilege_isolation_and_revocation(env):
    state, database, app = env
    cust2 = _client(app, 'cust2')
    cust1 = _client(app, 'cust1')

    # cust2 cannot create a scoped token pinned to acc_1 (owned by res1).
    assert cust2.post('/api/scoped-tokens', json={
        'name': 'Cross tenant', 'account_id': 'acc_1', 'scopes': ['files:read'],
    }).status_code == 404

    created = cust2.post('/api/scoped-tokens', json={
        'name': 'Deploy Bot', 'account_id': 'acc_3', 'scopes': ['files:read', 'backups:read'], 'ttl_seconds': 3600,
    })
    assert created.status_code == 200
    tok = created.json()
    raw = tok['token']
    assert raw.startswith('mdr_')

    with database() as connection:
        # Allowed scope on acc_3 passes; ungranted scope fails 403; wrong account fails 404.
        verified = packages_quotas.verify_scoped_token(connection, raw, 'files:read', account_id='acc_3')
        assert verified['user_id'] == 'u_cust2'
        with pytest.raises(HTTPException) as exc_scope:
            packages_quotas.verify_scoped_token(connection, raw, 'files:write', account_id='acc_3')
        assert exc_scope.value.status_code == 403
        with pytest.raises(HTTPException) as exc_acct:
            packages_quotas.verify_scoped_token(connection, raw, 'files:read', account_id='acc_1')
        assert exc_acct.value.status_code == 404

    # cust1 cannot revoke cust2's token.
    assert cust1.post(f"/api/scoped-tokens/{tok['id']}/revoke").status_code == 404
    # cust2 revokes token -> subsequent verification fails 401.
    assert cust2.post(f"/api/scoped-tokens/{tok['id']}/revoke").json()['revoked_at'] is not None
    with database() as connection:
        with pytest.raises(HTTPException) as exc_rev:
            packages_quotas.verify_scoped_token(connection, raw, 'files:read', account_id='acc_3')
        assert exc_rev.value.status_code == 401
