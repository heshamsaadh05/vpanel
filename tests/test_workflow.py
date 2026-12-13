import base64
import importlib
import io
import json
import os
import sys
import tempfile
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi.testclient import TestClient


@pytest.fixture
def environment(monkeypatch, tmp_path):
    monkeypatch.setenv('MADAR_STATE', str(tmp_path / 'state'))
    sys.modules.pop('panel.app', None)
    module = importlib.import_module('panel.app')
    client = TestClient(module.app)
    bootstrap = json.loads((module.STATE / 'bootstrap.json').read_text())
    assert client.post('/api/login', json=bootstrap).status_code == 200
    overview = client.get('/api/overview').json()
    client.headers['X-CSRF-Token'] = overview['csrf']
    return module, client, overview


def create_account(client, user_id, domain='example.test'):
    response = client.post('/api/accounts', json={'name': 'Test account', 'domain': domain, 'owner': user_id})
    assert response.status_code == 200, response.text
    return response.json()['id']


def test_files_backups_and_suspension(environment):
    module, client, overview = environment
    account = create_account(client, overview['user']['id'])
    path = '/api/accounts/' + account
    content = '<h1>Real hosted content</h1>'
    assert client.put(path + '/files', json={'path': 'public_html/index.html', 'content': content}).status_code == 200
    assert client.get(path + '/files', params={'path': 'public_html/index.html'}).json()['content'] == content
    assert client.put(path + '/files', json={'path': '../panel.sqlite', 'content': 'invalid'}).status_code == 400
    assert client.put(path + '/files', json={'path': 'C:\\Windows\\bad.txt', 'content': 'invalid'}).status_code == 400
    archive_id = client.post(path + '/backups', json={}).json()['id']
    response = client.get(path + '/backups/' + archive_id)
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.read('public_html/index.html').decode() == content
    assert client.post(path + '/status', json={'status': 'suspended'}).status_code == 200
    assert client.put(path + '/files', json={'path': 'public_html/index.html', 'content': 'blocked'}).status_code == 409
    assert client.post(path + '/status', json={'status': 'active'}).status_code == 200
    assert client.get(path + '/files', params={'path': 'public_html/index.html'}).json()['content'] == content


def test_rbac_and_csrf(environment):
    module, client, overview = environment
    account = create_account(client, overview['user']['id'])
    stranger = TestClient(module.app)
    assert stranger.get('/api/overview').status_code == 401
    stranger.cookies.update(client.cookies)
    assert stranger.post('/api/users', json={'email': 'other@example.test', 'password': 'long-test-password', 'role': 'admin'}).status_code == 403
    credentials = {'email': 'client@example.test', 'password': 'long-test-password'}
    assert client.post('/api/users', json={**credentials, 'role': 'customer'}).status_code == 200
    customer = TestClient(module.app)
    assert customer.post('/api/login', json=credentials).status_code == 200
    state = customer.get('/api/overview').json()
    customer.headers['X-CSRF-Token'] = state['csrf']
    assert state['accounts'] == []
    assert customer.get('/api/accounts/' + account + '/files').status_code == 404
    assert customer.post('/api/accounts', json={'name': 'Bad account', 'domain': 'other.test', 'owner': state['user']['id']}).status_code == 403


def test_signed_license_lifecycle_and_concurrent_retries(environment):
    module, client, overview = environment
    headers = {'Authorization': 'Bearer ' + (module.STATE / 'integration.key').read_text()}
    endpoint = '/api/integration/commands'
    command = {'command_id': 'issue-test-01', 'action': 'issue', 'license_id': 'test-license', 'server_id': 'node-test-01', 'days': 30}
    assert client.post(endpoint, json=command).status_code == 403
    response = client.post(endpoint, json=command, headers=headers)
    assert response.status_code == 200
    original = response.json()
    public = client.get('/api/license-public-key').json()['key']
    decode = lambda s: base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))
    Ed25519PublicKey.from_public_bytes(decode(public)).verify(decode(original['signature']), decode(original['payload']))
    assert json.loads(decode(original['payload'])) == original['claims']
    assert client.post(endpoint, json=command, headers=headers).json() == original
    assert client.post(endpoint, json={**command, 'days': 40}, headers=headers).status_code == 409
    renewal = {**command, 'command_id': 'renew-test-01', 'action': 'renew'}
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: client.post(endpoint, json=renewal, headers=headers), range(4)))
    assert all(r.status_code == 200 for r in responses)
    assert len({r.json()['claims']['expires_at'] for r in responses}) == 1
    assert responses[0].json()['claims']['expires_at'] == original['claims']['expires_at'] + 30 * 86400
    for action, expected in [('suspend', 403), ('unsuspend', 200)]:
        assert client.post(endpoint, json={**command, 'command_id': action + '-test-01', 'action': action}, headers=headers).status_code == 200
        assert client.post('/api/licenses/validate', json={'license_id': command['license_id'], 'server_id': command['server_id']}).status_code == expected
    assert client.post('/api/licenses/validate', json={'license_id': command['license_id'], 'server_id': 'wrong-node'}).status_code == 404
    with module.database() as connection:
        connection.execute('UPDATE licenses SET expires=0 WHERE id=?', (command['license_id'],))
    assert client.post('/api/licenses/validate', json={'license_id': command['license_id'], 'server_id': command['server_id']}).status_code == 403
    assert client.post(endpoint, json={**command, 'command_id': 'update-test-01', 'action': 'update'}, headers=headers).status_code == 422


def test_login_throttling(environment):
    module, client, overview = environment
    for _ in range(8):
        assert client.post('/api/login', json={'email': 'invalid@example.test', 'password': 'wrong'}).status_code == 401
    assert client.post('/api/login', json={'email': 'invalid@example.test', 'password': 'wrong'}).status_code == 429
