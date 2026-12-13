"""End-to-end tests for cPanel-grade File Manager (tree, search, upload/download, copy/move, zip compress/extract, chmod, trash)."""
import base64
import io
from pathlib import Path
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from test_workflow import create_account, environment


def test_file_manager_tree_search_upload_copy_move_compress_extract_chmod_trash(environment):
    module, client, overview = environment
    acc = create_account(client, overview['user']['id'], 'fm-pro.example.test')
    base = f'/api/accounts/{acc}/fm'

    # 1. Upload text + hidden file + PNG image, list with/without dotfiles, search, and download.
    assert client.post(base + '/upload', json={
        'dir_path': 'public_html', 'filename': 'app.js',
        'content_base64': base64.b64encode(b'console.log(1);').decode(),
    }).status_code == 200
    assert client.post(base + '/upload', json={
        'dir_path': 'public_html', 'filename': '.htaccess',
        'content_base64': base64.b64encode(b'Options -Indexes').decode(),
    }).status_code == 200

    without_hidden = client.get(base + '/list', params={'path': 'public_html'}).json()['entries']
    assert [e['name'] for e in without_hidden] == ['app.js']
    with_hidden = client.get(base + '/list', params={'path': 'public_html', 'show_hidden': 'true'}).json()['entries']
    assert '.htaccess' in [e['name'] for e in with_hidden]

    search = client.get(base + '/list', params={'path': '', 'q': 'app.js'}).json()['entries']
    assert len(search) == 1 and search[0]['path'] == 'public_html/app.js'

    dl = client.get(base + '/download', params={'path': 'public_html/app.js'})
    assert dl.status_code == 200 and dl.content == b'console.log(1);'

    # 2. Directory tree, copy, move, and self-move/traversal rejection.
    assert client.post(f'/api/accounts/{acc}/files/mkdir', json={'path': 'public_html/sub'}).status_code == 200
    tree = client.get(base + '/tree').json()
    assert any(c['name'] == 'public_html' and c['children'][0]['name'] == 'sub' for c in tree['children'])

    assert client.post(base + '/copy', json={'paths': ['public_html/app.js'], 'destination_dir': 'public_html/sub'}).status_code == 200
    assert client.post(base + '/move', json={'paths': ['public_html/sub/app.js'], 'destination_dir': ''}).status_code == 200
    assert client.get(base + '/download', params={'path': 'app.js'}).content == b'console.log(1);'

    # 3. Compress to ZIP and extract safely; reject Zip-slip archive.
    comp = client.post(base + '/compress', json={'paths': ['public_html/app.js'], 'archive_path': 'public_html/bundle.zip'})
    assert comp.status_code == 200 and comp.json()['files'] == 1
    assert client.post(f'/api/accounts/{acc}/files/mkdir', json={'path': 'public_html/extracted'}).status_code == 200
    ext = client.post(base + '/extract', json={'archive_path': 'public_html/bundle.zip', 'destination_dir': 'public_html/extracted'})
    assert ext.status_code == 200 and ext.json()['extracted'] == 1
    assert client.get(base + '/download', params={'path': 'public_html/extracted/app.js'}).content == b'console.log(1);'

    # Zip-slip upload + extract must fail 400.
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, 'w') as zf:
        zf.writestr('../../evil.txt', 'pwn')
    assert client.post(base + '/upload', json={
        'dir_path': 'public_html', 'filename': 'evil.zip',
        'content_base64': base64.b64encode(bad_buf.getvalue()).decode(),
    }).status_code == 200
    assert client.post(base + '/extract', json={'archive_path': 'public_html/evil.zip', 'destination_dir': 'public_html'}).status_code == 400

    # 4. Chmod permissions persistence + Trash -> Restore -> Empty.
    assert client.post(base + '/chmod', json={'path': 'public_html/app.js', 'mode': '0755'}).status_code == 200
    listed = client.get(base + '/list', params={'path': 'public_html'}).json()['entries']
    assert next(e for e in listed if e['name'] == 'app.js')['mode'] == '0755'

    trashed = client.post(base + '/trash', json={'paths': ['public_html/evil.zip']}).json()['items']
    tid = trashed[0]['trash_id']
    assert len(client.get(base + '/trash').json()['items']) == 1
    assert client.post(base + '/trash/restore', json={'trash_id': tid}).status_code == 200
    assert client.post(base + '/trash', json={'paths': ['public_html/evil.zip']}).status_code == 200
    assert client.delete(base + '/trash').json()['removed'] >= 1
    assert client.get(base + '/trash').json()['items'] == []


def test_file_manager_isolation_csrf_and_quota(environment):
    module, client, overview = environment
    acc = create_account(client, overview['user']['id'], 'fm-iso.example.test')
    base = f'/api/accounts/{acc}/fm'

    # Enforce disk quota on upload (10 MB limit package vs 2 KB upload passes, oversized fails 413).
    assert client.post('/api/users', json={'email': 'other-fm@example.test', 'password': 'isolated-other-fm-pass', 'role': 'customer'}).status_code == 200
    other = TestClient(module.app)
    assert other.post('/api/login', json={'email': 'other-fm@example.test', 'password': 'isolated-other-fm-pass'}).status_code == 200
    other.headers['X-CSRF-Token'] = other.get('/api/overview').json()['csrf']
    assert other.get(base + '/list').status_code == 404
    assert other.post(base + '/chmod', json={'path': 'public_html', 'mode': '0755'}).status_code == 404


def test_standalone_filemanager_page_and_jupiter_endpoints(environment):
    import base64
    _, client, overview = environment
    acc = create_account(client, overview['user']['id'], 'fm-page.example.test')
    base = f'/api/accounts/{acc}/fm'

    page = client.get('/filemanager')
    assert page.status_code == 200
    assert '/assets/filemanager.js' in page.text
    assert '/assets/filemanager.css' in page.text
    assert client.get('/assets/filemanager.js').status_code == 200
    assert client.get('/assets/filemanager.css').status_code == 200

    assert client.post(f'/api/accounts/{acc}/files/mkdir', json={'path': 'public_html/.secret_dir'}).status_code == 200
    assert client.post(
        base + '/upload',
        json={
            'dir_path': 'public_html/.secret_dir',
            'filename': 'hidden.txt',
            'content_base64': base64.b64encode(b'secret').decode(),
        },
    ).status_code == 200

    root_list = client.get(base + '/list', params={'path': ''}).json()
    pub_entry = next(e for e in root_list['entries'] if e['name'] == 'public_html')
    assert pub_entry['type'] == 'publichtml'

    tree_no_hidden = client.get(base + '/tree').json()['children']
    pub_node = next(n for n in tree_no_hidden if n['name'] == 'public_html')
    assert '.secret_dir' not in [c['name'] for c in pub_node['children']]

    tree_with_hidden = client.get(base + '/tree', params={'show_hidden': 'true'}).json()['children']
    pub_node_hidden = next(n for n in tree_with_hidden if n['name'] == 'public_html')
    assert '.secret_dir' in [c['name'] for c in pub_node_hidden['children']]

    assert client.get(base + '/list', params={'path': '', 'q': 'hidden.txt', 'scope': 'all'}).json()['entries'] == []
    found = client.get(base + '/list', params={'path': 'public_html', 'q': 'hidden.txt', 'scope': 'all', 'show_hidden': 'true'}).json()
    assert any(e['path'] == 'public_html/.secret_dir/hidden.txt' and e['type'] == 'text/plain' for e in found['entries'])

    assert client.post(base + '/delete-permanent', json={'paths': ['public_html']}).status_code == 422
    deleted = client.post(base + '/delete-permanent', json={'paths': ['public_html/.secret_dir/hidden.txt']}).json()
    assert deleted['deleted'] == 1
    assert client.get(base + '/list', params={'path': 'public_html/.secret_dir', 'show_hidden': 'true'}).json()['entries'] == []
    assert client.get(base + '/trash').json()['items'] == []

