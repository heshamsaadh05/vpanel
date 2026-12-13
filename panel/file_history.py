"""Bounded local text-file revisions. Not an OS tenant-isolation adapter.

SQL serializes application writers; private journals bridge replace/commit failures.
External filesystem writers and hostile OS users require a separate Linux adapter.
"""
import hashlib
import json
import os
import re
import secrets
import stat
import time
from pathlib import Path

from fastapi import HTTPException

MAX_BYTES = 1024 * 1024
MISSING = 'missing'


def digest(data):
    return MISSING if data is None else hashlib.sha256(data).hexdigest()


def safe_target(state, account_id, relative):
    if not re.fullmatch(r'[a-f0-9]{24}', account_id):
        raise HTTPException(404, 'الحساب غير موجود')
    if ('\x00' in relative or '\\' in relative or ':' in relative
            or relative.startswith('/') or any(p in ('.', '..') for p in relative.split('/'))):
        raise HTTPException(400, 'مسار غير صالح')
    if relative and '' in relative.split('/'):
        raise HTTPException(400, 'استخدم مسارًا موحدًا دون فواصل مكررة')
    parts = [p for p in relative.split('/') if p]
    if any(p.endswith((' ', '.')) or re.fullmatch(r'(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?', p)
           for p in parts):
        raise HTTPException(400, 'اسم ملف غير صالح')
    root = state / 'homes' / account_id
    if root.is_symlink():
        raise HTTPException(400, 'الروابط الرمزية غير مدعومة')
    target = root
    for part in parts:
        target = target / part
        if target.is_symlink():
            raise HTTPException(400, 'الروابط الرمزية غير مدعومة')
    resolved = target.resolve()
    if resolved != root.resolve() and root.resolve() not in resolved.parents:
        raise HTTPException(400, 'المسار خارج الحساب')
    return target


def read_bytes(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise HTTPException(400, 'اختر ملفًا عاديًا دون روابط')
    if info.st_size > MAX_BYTES:
        raise HTTPException(413, 'الملف أكبر من حد المحرر')
    with path.open('rb') as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, 'الملف أكبر من حد المحرر')
    return data


def atomic_write(path, data):
    temporary = path.with_name('.write-' + secrets.token_hex(12))
    live_web = (
        os.name != 'nt'
        and os.environ.get('MADAR_EXECUTION_MODE', '').strip().lower() == 'linux'
        and 'public_html' in Path(path).parts
    )
    mode = 0o644 if live_web else 0o600
    try:
        descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode)
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if live_web:
            os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def mark_operation(directory, manifest, state):
    atomic_write(directory / 'operation.json', json.dumps({**manifest, 'state': state}).encode())


def audit_failure(connection, actor, account_id, path):
    try:
        connection.execute('INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)',
                           (actor, 'file.change_failed', account_id + '/' + path, int(time.time())))
        connection.commit()
    except Exception:
        # SQL may itself be unavailable. The private recovery journal retains outcome.
        connection.rollback()


def migrate(state, database):
    history = state / 'history'
    history.mkdir(mode=0o700, exist_ok=True)
    with database() as connection:
        connection.execute('CREATE TABLE IF NOT EXISTS schema_migrations(version TEXT PRIMARY KEY, applied INTEGER NOT NULL)')
        version = '001_file_history'
        if not connection.execute('SELECT 1 FROM schema_migrations WHERE version=?', (version,)).fetchone():
            sql = (Path(__file__).parent / 'migrations' / (version + '.sql')).read_text()
            for statement in sql.split(';'):
                if statement.strip():
                    connection.execute(statement)
            connection.execute('INSERT INTO schema_migrations VALUES(?,?)', (version, int(time.time())))


def recover_pending(state, database):
    """Recover only hash-matching uncommitted writes; stop on unknown external drift."""
    recovered = 0
    for journal in sorted((state / 'history').glob('*/operation.json')):
        manifest = json.loads(journal.read_text())
        if manifest['state'] in ('committed', 'rolled_back'):
            continue
        if manifest['state'] == 'manual_intervention_required':
            raise RuntimeError('File recovery requires manual intervention: unresolved operation')
        with database() as connection:
            committed = connection.execute('SELECT 1 FROM file_revisions WHERE id=?', (manifest['id'],)).fetchone()
            if committed:
                mark_operation(journal.parent, manifest, 'committed')
                continue
            target = safe_target(state, manifest['account_id'], manifest['path'])
            current = digest(read_bytes(target))
            if current == manifest['after_hash']:
                original = None if manifest['before_hash'] == MISSING else (journal.parent / 'before.bin').read_bytes()
                if digest(original) != manifest['before_hash']:
                    raise RuntimeError('File recovery requires manual intervention: damaged snapshot')
                if original is None:
                    target.unlink()
                else:
                    atomic_write(target, original)
            elif current != manifest['before_hash']:
                raise RuntimeError('File recovery requires manual intervention: external drift')
            connection.execute('INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)',
                               ('recovery', 'file.rollback', manifest['account_id'] + '/' + manifest['path'], int(time.time())))
            mark_operation(journal.parent, manifest, 'rolled_back')
            recovered += 1
    return recovered


def apply_change(state, connection, account_id, path, content, actor, expected_revision, action='save'):
    """Caller holds BEGIN IMMEDIATE and has authorized this account at execution time."""
    for journal in (state / 'history').glob('*/operation.json'):
        pending = json.loads(journal.read_text())
        if pending['account_id'] == account_id and pending['state'] not in ('committed', 'rolled_back'):
            if not connection.execute('SELECT 1 FROM file_revisions WHERE id=?', (pending['id'],)).fetchone():
                raise HTTPException(503, 'توجد عملية ملف غير محسومة؛ يلزم تعافٍ قبل الكتابة')
    target = safe_target(state, account_id, path)
    if not path or not target.parent.is_dir() or target.is_dir():
        raise HTTPException(422, 'اختر مسار ملف داخل مجلد موجود')
    before = read_bytes(target)
    current = digest(before)
    if expected_revision is None and before is not None:
        raise HTTPException(428, 'افتح أحدث نسخة من الملف قبل حفظه')
    if expected_revision is not None and expected_revision != current:
        raise HTTPException(409, 'تغيّر الملف منذ فتحه. افتح أحدث نسخة قبل المتابعة')
    if len(content) > MAX_BYTES:
        raise HTTPException(413, 'الملف أكبر من حد المحرر')
    after_hash = digest(content)
    if after_hash == current:
        return {'ok': True, 'revision': current, 'changed': False}
    revision_id = secrets.token_hex(12)
    directory = state / 'history' / revision_id
    manifest = {'id': revision_id, 'account_id': account_id, 'path': path,
                'before_hash': current, 'after_hash': after_hash, 'state': 'prepared'}
    try:
        directory.mkdir(mode=0o700)
        if before is not None:
            atomic_write(directory / 'before.bin', before)
        mark_operation(directory, manifest, 'prepared')
    except OSError as error:
        audit_failure(connection, actor, account_id, path)
        raise HTTPException(503, 'تعذر حفظ نسخة الحماية؛ لم يُغيّر الملف') from error
    committed = False
    try:
        connection.execute('INSERT INTO file_revisions VALUES(?,?,?,?,?,?,?,?,?,?)',
                           (revision_id, account_id, path, current, after_hash, len(before or b''),
                            len(content), actor, action, int(time.time())))
        atomic_write(target, content)
        if digest(read_bytes(safe_target(state, account_id, path))) != after_hash:
            raise OSError('File verification failed')
        connection.execute('INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)',
                           (actor, 'file.' + action, account_id + '/' + path, int(time.time())))
        connection.commit()
        committed = True
    except Exception as error:
        connection.rollback()
        try:
            target = safe_target(state, account_id, path)
            observed = digest(read_bytes(target))
            if observed == after_hash:
                if before is None:
                    target.unlink()
                else:
                    atomic_write(target, before)
            elif observed != current:
                raise OSError('Unexpected drift while compensating')
            if digest(read_bytes(target)) != current:
                raise OSError('Rollback verification failed')
            mark_operation(directory, manifest, 'rolled_back')
        except Exception:
            mark_operation(directory, manifest, 'manual_intervention_required')
            audit_failure(connection, actor, account_id, path)
            raise HTTPException(503, 'تحتاج عملية الملف إلى تعافٍ يدوي؛ أوقف الكتابة وراجع المشغل') from error
        audit_failure(connection, actor, account_id, path)
        raise HTTPException(503, 'فشل حفظ الملف وأعيدت النسخة السابقة بأمان') from error
    finally:
        if committed:
            try:
                mark_operation(directory, manifest, 'committed')
            except OSError:
                # The committed SQL row is authoritative during startup reconciliation.
                pass
    return {'ok': True, 'revision': after_hash, 'changed': True, 'revision_id': revision_id}


def revision_for(connection, account_id, revision_id):
    row = connection.execute('SELECT * FROM file_revisions WHERE id=? AND account_id=?',
                             (revision_id, account_id)).fetchone()
    if row is None or row['before_hash'] == MISSING:
        raise HTTPException(404, 'الإصدار غير موجود')
    return row


def snapshot_bytes(state, row):
    data = read_bytes(state / 'history' / row['id'] / 'before.bin')
    if data is None or digest(data) != row['before_hash']:
        raise HTTPException(409, 'فشل التحقق من سلامة الإصدار؛ لم تُكتب بيانات')
    return data
