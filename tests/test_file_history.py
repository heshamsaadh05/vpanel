"""SPEC §8, VP-02-007/006: local editor, T01 isolation and failure recovery."""
import json
import os
import secrets
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from test_workflow import environment, create_account


@pytest.fixture
def workspace(environment):
    module, client, overview = environment
    account = create_account(client, overview['user']['id'])
    endpoint = '/api/accounts/' + account
    path = 'public_html/index.html'
    result = client.put(endpoint + '/files', json={'path': path, 'content': 'version one'})
    assert result.status_code == 200
    return module, client, overview, account, endpoint, path, result.json()['revision']


def test_optimistic_revision_and_before_snapshot(workspace):
    module, client, overview, account, endpoint, path, first = workspace
    assert client.get(endpoint + '/files', params={'path': path}).json()['revision'] == first
    saved = client.put(endpoint + '/files', json={'path': path, 'content': 'version two', 'expected_revision': first})
    assert saved.status_code == 200
    assert client.put(endpoint + '/files', json={'path': path, 'content': 'stale editor', 'expected_revision': first}).status_code == 409
    assert client.put(endpoint + '/files', json={'path': path, 'content': 'no precondition'}).status_code == 428
    assert client.put(endpoint + '/files', json={'path': path, 'content': 'new collision', 'expected_revision': 'missing'}).status_code == 409
    current = client.get(endpoint + '/files', params={'path': path}).json()
    assert current['content'] == 'version two'
    history = client.get(endpoint + '/file-revisions', params={'path': path}).json()['items']
    assert len(history) == 1 and history[0]['before_hash'] == first
    assert (module.STATE / 'history' / history[0]['id'] / 'before.bin').read_bytes() == b'version one'
    unchanged = client.put(endpoint + '/files', json={'path': path, 'content': 'version two', 'expected_revision': current['revision']}).json()
    assert unchanged['changed'] is False


def test_two_concurrent_editors_cannot_overwrite(workspace):
    module, client, overview, account, endpoint, path, first = workspace
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda text: client.put(endpoint + '/files', json={
            'path': path, 'content': text, 'expected_revision': first}), ['editor A', 'editor B']))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert client.get(endpoint + '/files', params={'path': path}).json()['content'] in ['editor A', 'editor B']


def test_restore_preview_confirmation_and_reversible_result(workspace):
    module, client, overview, account, endpoint, path, first = workspace
    saved = client.put(endpoint + '/files', json={'path': path, 'content': 'version two', 'expected_revision': first}).json()
    restore = endpoint + '/file-revisions/' + saved['revision_id']
    plan = client.get(restore + '/restore-plan').json()
    assert plan['current_revision'] == saved['revision'] and plan['target_revision'] == first
    assert plan['scope'] == 'single-local-file' and plan['overwrite'] is True
    assert client.post(restore + '/restore', json={'expected_revision': saved['revision'], 'confirm_path': 'wrong'}).status_code == 422
    result = client.post(restore + '/restore', json={'expected_revision': saved['revision'], 'confirm_path': path})
    assert result.status_code == 200 and result.json()['revision'] == first
    assert client.get(endpoint + '/files', params={'path': path}).json()['content'] == 'version one'
    undo = endpoint + '/file-revisions/' + result.json()['revision_id']
    assert client.post(undo + '/restore', json={'expected_revision': first, 'confirm_path': path}).status_code == 200
    assert client.get(endpoint + '/files', params={'path': path}).json()['content'] == 'version two'
    with module.database() as connection:
        events = [row['action'] for row in connection.execute('SELECT action FROM audit')]
        assert events.count('file.restore') == 2


def test_restore_rejects_stale_preview_and_suspension(workspace):
    module, client, overview, account, endpoint, path, first = workspace
    saved = client.put(endpoint + '/files', json={'path': path, 'content': 'version two', 'expected_revision': first}).json()
    url = endpoint + '/file-revisions/' + saved['revision_id']
    plan = client.get(url + '/restore-plan').json()
    client.put(endpoint + '/files', json={'path': path, 'content': 'newer value', 'expected_revision': plan['current_revision']})
    assert client.post(url + '/restore', json={'expected_revision': plan['current_revision'], 'confirm_path': path}).status_code == 409
    assert client.get(endpoint + '/files', params={'path': path}).json()['content'] == 'newer value'
    current = client.get(url + '/restore-plan').json()
    client.post(endpoint + '/status', json={'status': 'suspended'})
    assert client.post(url + '/restore', json={'expected_revision': current['current_revision'], 'confirm_path': path}).status_code == 409


def test_t01_revision_endpoints_enforce_ownership_and_csrf(workspace):
    module, client, overview, account, endpoint, path, first = workspace
    saved = client.put(endpoint + '/files', json={'path': path, 'content': 'private two', 'expected_revision': first}).json()
    credentials = {'email': 'other-history@example.test', 'password': 'isolated-test-password'}
    uid = client.post('/api/users', json={**credentials, 'role': 'customer'}).json()['id']
    other_account = create_account(client, uid, 'other-history.example.test')
    other = TestClient(module.app)
    other.post('/api/login', json=credentials)
    other.headers['X-CSRF-Token'] = other.get('/api/overview').json()['csrf']
    for prefix in [endpoint, '/api/accounts/' + other_account]:
        assert other.get(prefix + '/file-revisions/' + saved['revision_id'] + '/restore-plan').status_code == 404
        assert other.post(prefix + '/file-revisions/' + saved['revision_id'] + '/restore', json={'expected_revision': saved['revision'], 'confirm_path': path}).status_code == 404
    assert other.get(endpoint + '/file-revisions', params={'path': path}).status_code == 404
    guest = TestClient(module.app)
    assert guest.get(endpoint + '/file-revisions', params={'path': path}).status_code == 401
    guest.cookies.update(client.cookies)
    assert guest.post(endpoint + '/file-revisions/' + saved['revision_id'] + '/restore', json={'expected_revision': saved['revision'], 'confirm_path': path}).status_code == 403


@pytest.mark.parametrize('invalid', ['../panel.sqlite', 'public_html/../../x', 'public_html\\x', 'public_html/a\x00b',
                                     '/etc/passwd', 'C:/Windows/x', 'public_html//x', 'public_html/NUL.txt'])
def test_invalid_paths_fail_before_writing(workspace, invalid):
    module, client, overview, account, endpoint, path, first = workspace
    assert client.put(endpoint + '/files', json={'path': invalid, 'content': 'unsafe', 'expected_revision': 'missing'}).status_code == 400


def test_snapshot_tampering_fails_without_changing_current_file(workspace):
    module, client, overview, account, endpoint, path, first = workspace
    saved = client.put(endpoint + '/files', json={'path': path, 'content': 'version two', 'expected_revision': first}).json()
    (module.STATE / 'history' / saved['revision_id'] / 'before.bin').write_bytes(b'tampered')
    url = endpoint + '/file-revisions/' + saved['revision_id']
    assert client.get(url + '/restore-plan').status_code == 409
    assert client.post(url + '/restore', json={'expected_revision': saved['revision'], 'confirm_path': path}).status_code == 409
    assert client.get(endpoint + '/files', params={'path': path}).json()['content'] == 'version two'


def test_replace_failure_compensates_and_does_not_audit_success(workspace, monkeypatch):
    module, client, overview, account, endpoint, path, first = workspace
    history = module.file_history
    real_write = history.atomic_write
    target = module.STATE / 'homes' / account / path
    failed = False
    def fail_once(destination, data):
        nonlocal failed
        real_write(destination, data)
        if destination == target and not failed:
            failed = True
            raise OSError('synthetic storage failure after replace')
    monkeypatch.setattr(history, 'atomic_write', fail_once)
    result = client.put(endpoint + '/files', json={'path': path, 'content': 'failed write', 'expected_revision': first})
    assert result.status_code == 503
    assert target.read_bytes() == b'version one'
    with module.database() as connection:
        assert connection.execute('SELECT COUNT(*) FROM file_revisions').fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM audit WHERE action='file.save'").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM audit WHERE action='file.change_failed'").fetchone()[0] == 1


def test_commit_failure_restores_previous_bytes(workspace):
    module, client, overview, account, endpoint, path, first = workspace
    class FailedCommit:
        def __init__(self, connection): self.connection = connection
        def __getattr__(self, name): return getattr(self.connection, name)
        def commit(self): raise OSError('synthetic database commit failure')
    with pytest.raises(HTTPException) as error:
        with module.database() as connection:
            module.file_history.apply_change(module.STATE, FailedCommit(connection), account, path,
                                             b'uncommitted', overview['user']['id'], first)
    assert error.value.status_code == 503
    assert (module.STATE / 'homes' / account / path).read_bytes() == b'version one'


class SimulatedProcessDeath(BaseException):
    pass


def crash_after_replace(module, account, path, first, actor, monkeypatch):
    history = module.file_history
    real_write = history.atomic_write
    target = module.STATE / 'homes' / account / path
    def die_after_replace(destination, data):
        real_write(destination, data)
        if destination == target:
            raise SimulatedProcessDeath()
    with monkeypatch.context() as patch:
        patch.setattr(history, 'atomic_write', die_after_replace)
        with pytest.raises(SimulatedProcessDeath):
            with module.database() as connection:
                history.apply_change(module.STATE, connection, account, path, b'interrupted', actor, first)
    assert target.read_bytes() == b'interrupted'
    return target


def test_interrupted_replace_is_recovered_at_startup(workspace, monkeypatch):
    module, client, overview, account, endpoint, path, first = workspace
    target = crash_after_replace(module, account, path, first, overview['user']['id'], monkeypatch)
    assert module.file_history.recover_pending(module.STATE, module.database) == 1
    assert target.read_bytes() == b'version one'
    assert module.file_history.recover_pending(module.STATE, module.database) == 0


def test_recovery_never_overwrites_external_drift(workspace, monkeypatch):
    module, client, overview, account, endpoint, path, first = workspace
    target = crash_after_replace(module, account, path, first, overview['user']['id'], monkeypatch)
    target.write_bytes(b'external newer bytes')
    with pytest.raises(RuntimeError, match='external drift'):
        module.file_history.recover_pending(module.STATE, module.database)
    assert target.read_bytes() == b'external newer bytes'
    result = client.put(endpoint + '/files', json={'path': path, 'content': 'unsafe next', 'expected_revision': module.file_history.digest(target.read_bytes())})
    assert result.status_code == 503


def test_failed_compensation_requires_manual_recovery(workspace, monkeypatch):
    module, client, overview, account, endpoint, path, first = workspace
    history = module.file_history
    target = module.STATE / 'homes' / account / path
    real_write = history.atomic_write
    calls = 0
    def fail_twice(destination, data):
        nonlocal calls
        if destination != target:
            return real_write(destination, data)
        calls += 1
        if calls == 1:
            real_write(destination, data)
        raise OSError('synthetic replace/compensation failure')
    with monkeypatch.context() as patch:
        patch.setattr(history, 'atomic_write', fail_twice)
        result = client.put(endpoint + '/files', json={'path': path, 'content': 'needs recovery', 'expected_revision': first})
        assert result.status_code == 503
    with pytest.raises(RuntimeError, match='unresolved operation'):
        history.recover_pending(module.STATE, module.database)
    assert client.put(endpoint + '/files', json={'path': path, 'content': 'next', 'expected_revision': history.digest(target.read_bytes())}).status_code == 503


def test_migration_is_repeatable_and_preserves_data(workspace):
    module, client, overview, account, endpoint, path, first = workspace
    module.file_history.migrate(module.STATE, module.database)
    module.file_history.migrate(module.STATE, module.database)
    with module.database() as connection:
        assert connection.execute("SELECT COUNT(*) FROM schema_migrations WHERE version='001_file_history'").fetchone()[0] == 1
        assert connection.execute('SELECT id FROM accounts WHERE id=?', (account,)).fetchone()
    assert client.get(endpoint + '/files', params={'path': path}).json()['revision'] == first


def test_history_list_is_bounded_and_cursor_scoped(workspace):
    module, client, overview, account, endpoint, path, first = workspace
    with module.database() as connection:
        for i in range(53):
            connection.execute('INSERT INTO file_revisions VALUES(?,?,?,?,?,?,?,?,?,?)',
                               (f'{i:024x}', account, path, first, 'a' * 64, 10, 10, overview['user']['id'], 'save', 100))
    page = client.get(endpoint + '/file-revisions', params={'path': path}).json()
    assert len(page['items']) == 50 and page['next_cursor']
    remainder = client.get(endpoint + '/file-revisions', params={'path': path, 'cursor': page['next_cursor']}).json()
    assert len(remainder['items']) == 3 and remainder['next_cursor'] is None
    assert not ({r['id'] for r in page['items']} & {r['id'] for r in remainder['items']})


def test_hardlink_cannot_be_edited(workspace):
    module, client, overview, account, endpoint, path, first = workspace
    target = module.STATE / 'homes' / account / path
    external = module.STATE / 'shared-test.txt'
    os.link(target, external)
    assert client.get(endpoint + '/files', params={'path': path}).status_code == 400
    assert client.put(endpoint + '/files', json={'path': path, 'content': 'no', 'expected_revision': first}).status_code == 400
    assert external.read_bytes() == b'version one'


def test_full_snapshot_destination_never_replaces_live_file(workspace, monkeypatch):
    module, client, overview, account, endpoint, path, first = workspace
    real_write = module.file_history.atomic_write
    def no_space(destination, data):
        if destination.name == 'before.bin':
            raise OSError('synthetic no space left')
        return real_write(destination, data)
    monkeypatch.setattr(module.file_history, 'atomic_write', no_space)
    response = client.put(endpoint + '/files', json={'path': path, 'content': 'not saved', 'expected_revision': first})
    assert response.status_code == 503
    assert (module.STATE / 'homes' / account / path).read_bytes() == b'version one'


def test_committed_sql_row_wins_over_unfinished_journal_marker(workspace, monkeypatch):
    module, client, overview, account, endpoint, path, first = workspace
    real_mark = module.file_history.mark_operation
    def fail_marker(directory, manifest, status):
        if status == 'committed':
            raise OSError('synthetic interrupted marker write')
        return real_mark(directory, manifest, status)
    with monkeypatch.context() as patch:
        patch.setattr(module.file_history, 'mark_operation', fail_marker)
        saved = client.put(endpoint + '/files', json={'path': path, 'content': 'committed text', 'expected_revision': first})
        assert saved.status_code == 200
    assert module.file_history.recover_pending(module.STATE, module.database) == 0
    assert (module.STATE / 'homes' / account / path).read_bytes() == b'committed text'


def test_interrupted_new_file_is_removed_only_if_its_hash_matches(workspace, monkeypatch):
    module, client, overview, account, endpoint, path, first = workspace
    new_path = 'public_html/new-isolated.txt'
    target = crash_after_replace(module, account, new_path, 'missing', overview['user']['id'], monkeypatch)
    assert module.file_history.recover_pending(module.STATE, module.database) == 1
    assert not target.exists()
    assert (module.STATE / 'homes' / account / path).read_bytes() == b'version one'
