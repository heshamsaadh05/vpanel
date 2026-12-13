"""Verified local backup and restore engine (P0-C) with manifest SHA-256 checksums.

Creates deterministic ZIP archives with an embedded manifest.json, verifies archive
and entry digests before download or restore, captures a pre-restore safety snapshot,
and rolls back on write failures. Scoped to local account workspaces under state/homes.
"""
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

MIGRATION_VERSION = '004_backup_engine'
VALID_SCOPES = ('files', 'full')
VALID_RESTORE_MODES = ('replace', 'merge')
MAX_ARCHIVE_FILES = 2000
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 50 * 1024 * 1024
ACCOUNT_ID_RE = re.compile(r'^[a-f0-9]{24}$|^[a-zA-Z0-9_-]{3,32}$')
RESERVED_WIN_RE = re.compile(r'^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?$', re.IGNORECASE)


def clock() -> int:
    return int(time.time())


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open('rb') as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _audit(connection: sqlite3.Connection, actor: str, action: str, target: str, now: int) -> None:
    connection.execute(
        'INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)',
        (str(actor), action, str(target), now),
    )


def migrate(state: Path, database: Callable[[], Any]) -> None:
    """Create private backup vault/staging directories and apply migration 004_backup_engine."""
    for folder in ('backup-vault', 'backup-staging'):
        target = state / folder
        target.mkdir(mode=0o700, exist_ok=True)
        os.chmod(target, 0o700)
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


def validate_relative_path(relative: str) -> str:
    if (
        not relative
        or '\x00' in relative
        or '\\' in relative
        or ':' in relative
        or relative.startswith('/')
        or relative.endswith('/')
        or '//' in relative
    ):
        raise HTTPException(400, 'مسار أرشيف غير صالح')
    parts = relative.split('/')
    if any(p in ('', '.', '..') or p.endswith((' ', '.')) or RESERVED_WIN_RE.fullmatch(p) for p in parts):
        raise HTTPException(400, 'اسم ملف غير صالح في الأرشيف')
    return relative


def _account_home(state: Path, account_id: str) -> Path:
    if not ACCOUNT_ID_RE.fullmatch(account_id):
        raise HTTPException(404, 'الحساب غير موجود')
    home = state / 'homes' / account_id
    if home.is_symlink():
        raise HTTPException(400, 'الروابط الرمزية غير مدعومة')
    return home


def _collect_home_files(home: Path) -> list[tuple[str, Path, int]]:
    if not home.exists():
        return []
    home_resolved = home.resolve()
    collected: list[tuple[str, Path, int]] = []
    total_size = 0

    for root, dirs, files in os.walk(home, followlinks=False):
        root_path = Path(root)
        # Never follow directory symlinks.
        safe_dirs = []
        for dirname in sorted(dirs):
            candidate_dir = root_path / dirname
            if candidate_dir.is_symlink():
                raise HTTPException(400, 'الروابط الرمزية غير مدعومة داخل مساحة الحساب')
            safe_dirs.append(dirname)
        dirs[:] = safe_dirs

        for filename in sorted(files):
            file_path = root_path / filename
            info = file_path.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise HTTPException(400, 'يحتوي الحساب على ملف أو رابط غير مدعوم')
            if info.st_size > MAX_FILE_BYTES:
                raise HTTPException(413, 'يوجد ملف يتجاوز الحد الأقصى للنسخ الاحتياطي')
            total_size += info.st_size
            if total_size > MAX_TOTAL_BYTES:
                raise HTTPException(413, 'الحجم الإجمالي للحساب يتجاوز حد النسخ الاحتياطي')
            if len(collected) >= MAX_ARCHIVE_FILES:
                raise HTTPException(413, 'عدد الملفات يتجاوز حد الأرشيف')
            resolved = file_path.resolve()
            if home_resolved not in resolved.parents:
                raise HTTPException(400, 'المسار خارج نطاق الحساب')
            rel = resolved.relative_to(home_resolved).as_posix()
            validate_relative_path(rel)
            collected.append((rel, file_path, info.st_size))
    return collected


def _atomic_write_file(destination: Path, writer: Callable[[Path], None]) -> None:
    destination.parent.mkdir(mode=0o700, exist_ok=True)
    tmp = destination.with_name('.tmp-' + secrets.token_hex(12))
    try:
        writer(tmp)
        os.chmod(tmp, 0o600)
        os.replace(tmp, destination)
    finally:
        tmp.unlink(missing_ok=True)


def _archive_disk_path(state: Path, row: sqlite3.Row) -> Path:
    return (state / 'backup-vault' / row['archive_path']).resolve()


def _row_to_archive(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item['components'] = json.loads(item.pop('components_json'))
    return item


def create_backup(
    state: Path,
    connection: sqlite3.Connection,
    account_id: str,
    actor: str,
    scope: str = 'files',
    note: str = '',
    now: Optional[int] = None,
) -> dict[str, Any]:
    """Build a verified ZIP archive with embedded manifest.json and persist metadata."""
    if scope not in VALID_SCOPES:
        raise HTTPException(422, 'نطاق النسخ الاحتياطي غير صالح')
    account = connection.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
    if account is None:
        raise HTTPException(404, 'الحساب غير موجود')

    ts = clock() if now is None else int(now)
    home = _account_home(state, account_id)
    entries_meta = _collect_home_files(home)

    backup_id = secrets.token_hex(12)
    rel_archive_path = f'{account_id}/{backup_id}.zip'
    archive_file = state / 'backup-vault' / rel_archive_path

    manifest_entries: list[dict[str, Any]] = []
    total_bytes = 0
    for rel, path, _size in entries_meta:
        raw = path.read_bytes()
        if len(raw) > MAX_FILE_BYTES:
            raise HTTPException(413, 'يوجد ملف يتجاوز الحد الأقصى للنسخ الاحتياطي')
        total_bytes += len(raw)
        manifest_entries.append({'path': rel, 'size': len(raw), 'sha256': _sha256_bytes(raw)})

    manifest = {
        'schema': 'madar.backup.v1',
        'backup_id': backup_id,
        'account_id': account_id,
        'domain': account['domain'],
        'scope': scope,
        'components': ['files'],
        'created': ts,
        'file_count': len(manifest_entries),
        'total_bytes': total_bytes,
        'entries': manifest_entries,
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    manifest_digest = _sha256_bytes(manifest_bytes)

    def _build_zip(tmp_path: Path) -> None:
        with zipfile.ZipFile(tmp_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr('manifest.json', manifest_bytes)
            for rel, path, _size in entries_meta:
                zf.write(path, arcname='files/' + rel)

    _atomic_write_file(archive_file, _build_zip)
    archive_digest = _sha256_file(archive_file)
    archive_size = archive_file.stat().st_size

    connection.execute(
        '''
        INSERT INTO backup_archives(
            id, account_id, scope, components_json, archive_path, manifest_digest, archive_digest,
            file_count, total_bytes, archive_bytes, status, actor, note, created, verified_at
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ''',
        (
            backup_id, account_id, scope, json.dumps(['files']), rel_archive_path,
            manifest_digest, archive_digest, len(manifest_entries), total_bytes,
            archive_size, 'verified', str(actor), str(note or '')[:200], ts, ts,
        ),
    )
    _audit(connection, actor, 'backup.create', f'{account_id}:{backup_id}', ts)
    row = connection.execute('SELECT * FROM backup_archives WHERE id=?', (backup_id,)).fetchone()
    result = _row_to_archive(row)
    result['manifest'] = manifest
    return result


def _read_stream_capped(zf: zipfile.ZipFile, info: zipfile.ZipInfo, max_bytes: int) -> bytes:
    with zf.open(info, 'r') as stream:
        data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(413, 'حجم الملف داخل الأرشيف يتجاوز الحد المسموح')
    return data


def _verify_archive_contents(state: Path, row: sqlite3.Row) -> tuple[dict[str, Any], dict[str, bytes]]:
    if row['status'] == 'deleted':
        raise HTTPException(404, 'النسخة الاحتياطية محذوفة')
    vault_root = (state / 'backup-vault').resolve()
    archive_file = _archive_disk_path(state, row)
    if vault_root not in archive_file.parents or not archive_file.is_file():
        raise HTTPException(409, 'ملف النسخة الاحتياطية مفقود')
    if _sha256_file(archive_file) != row['archive_digest']:
        raise HTTPException(409, 'فشل التحقق من بصمة الأرشيف؛ قد يكون تالفًا أو معدّلًا')

    try:
        with zipfile.ZipFile(archive_file, 'r') as zf:
            names = zf.namelist()
            if 'manifest.json' not in names:
                raise HTTPException(409, 'الأرشيف يفتقد ملف البيان manifest.json')
            manifest_info = zf.getinfo('manifest.json')
            manifest_bytes = _read_stream_capped(zf, manifest_info, MAX_FILE_BYTES)
            if _sha256_bytes(manifest_bytes) != row['manifest_digest']:
                raise HTTPException(409, 'فشل التحقق من بصمة manifest.json')
            manifest = json.loads(manifest_bytes.decode('utf-8'))
            if manifest.get('backup_id') != row['id'] or manifest.get('account_id') != row['account_id']:
                raise HTTPException(409, 'بيانات الأرشيف لا تطابق هذا الحساب')

            expected_entries = {e['path']: e for e in manifest.get('entries', [])}
            if len(expected_entries) > MAX_ARCHIVE_FILES:
                raise HTTPException(413, 'عدد ملفات الأرشيف يتجاوز الحد المسموح')

            seen_files: dict[str, bytes] = {}
            total_read = 0
            for info in zf.infolist():
                if info.filename == 'manifest.json':
                    continue
                if info.is_dir():
                    continue
                # Reject symlinks stored in ZIP external attributes (POSIX S_IFLNK = 0o120000).
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise HTTPException(409, 'الأرشيف يحتوي على رابط رمزي غير مسموح')
                if not info.filename.startswith('files/'):
                    raise HTTPException(409, 'مسار غير متوقع داخل الأرشيف')
                rel = validate_relative_path(info.filename[len('files/'):])
                if rel in seen_files:
                    raise HTTPException(409, 'مسار مكرر داخل الأرشيف')
                raw = _read_stream_capped(zf, info, MAX_FILE_BYTES)
                total_read += len(raw)
                if total_read > MAX_TOTAL_BYTES:
                    raise HTTPException(413, 'إجمالي محتوى الأرشيف يتجاوز الحد المسموح')
                meta = expected_entries.get(rel)
                if meta is None or meta['size'] != len(raw) or meta['sha256'] != _sha256_bytes(raw):
                    raise HTTPException(409, f'تلف أو تعديل في محتوى الملف داخل الأرشيف: {rel}')
                seen_files[rel] = raw

            if set(seen_files.keys()) != set(expected_entries.keys()):
                raise HTTPException(409, 'الأرشيف غير مكتمل مقارنةً بملف البيان')
            return manifest, seen_files
    except zipfile.BadZipFile as error:
        raise HTTPException(409, 'ملف الأرشيف تالف ولا يمكن قراءته') from error


def verify_backup(
    state: Path,
    connection: sqlite3.Connection,
    account_id: str,
    backup_id: str,
    actor: str,
    now: Optional[int] = None,
) -> dict[str, Any]:
    row = connection.execute(
        'SELECT * FROM backup_archives WHERE id=? AND account_id=?', (backup_id, account_id)
    ).fetchone()
    if row is None or row['status'] == 'deleted':
        raise HTTPException(404, 'النسخة الاحتياطية غير موجودة')
    ts = clock() if now is None else int(now)
    try:
        manifest, _ = _verify_archive_contents(state, row)
    except HTTPException:
        connection.execute("UPDATE backup_archives SET status='corrupted' WHERE id=?", (backup_id,))
        _audit(connection, actor, 'backup.verify_failed', f'{account_id}:{backup_id}', ts)
        connection.commit()
        raise
    connection.execute(
        "UPDATE backup_archives SET status='verified', verified_at=? WHERE id=?", (ts, backup_id)
    )
    _audit(connection, actor, 'backup.verified', f'{account_id}:{backup_id}', ts)
    updated = connection.execute('SELECT * FROM backup_archives WHERE id=?', (backup_id,)).fetchone()
    return {'archive': _row_to_archive(updated), 'manifest': manifest}


def build_restore_plan(
    state: Path, connection: sqlite3.Connection, account_id: str, backup_id: str
) -> dict[str, Any]:
    account = connection.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
    if account is None:
        raise HTTPException(404, 'الحساب غير موجود')
    row = connection.execute(
        'SELECT * FROM backup_archives WHERE id=? AND account_id=?', (backup_id, account_id)
    ).fetchone()
    if row is None or row['status'] == 'deleted':
        raise HTTPException(404, 'النسخة الاحتياطية غير موجودة')
    manifest, _ = _verify_archive_contents(state, row)
    current_files = _collect_home_files(_account_home(state, account_id))
    return {
        'backup_id': backup_id,
        'account_id': account_id,
        'domain': account['domain'],
        'archive_file_count': manifest['file_count'],
        'archive_total_bytes': manifest['total_bytes'],
        'current_file_count': len(current_files),
        'pre_restore_snapshot': True,
        'modes': list(VALID_RESTORE_MODES),
        'manifest_digest': row['manifest_digest'],
    }


def _write_staged_tree(staging_dir: Path, files: dict[str, bytes]) -> None:
    staging_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    for rel, raw in files.items():
        validate_relative_path(rel)
        dest = staging_dir / rel
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())


def _apply_files_to_home(home: Path, files: dict[str, bytes], mode: str) -> None:
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    if mode == 'replace':
        for entry in list(home.iterdir()):
            if entry.is_symlink():
                raise HTTPException(400, 'الروابط الرمزية غير مدعومة')
            if entry.is_dir():
                shutil.rmtree(entry)
            else:
                entry.unlink()
    for rel, raw in files.items():
        validate_relative_path(rel)
        dest = home / rel
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _atomic_write_file(dest, lambda p, b=raw: p.write_bytes(b))


def restore_backup(
    state: Path,
    connection: sqlite3.Connection,
    account_id: str,
    backup_id: str,
    actor: str,
    confirm_domain: str,
    mode: str = 'replace',
    now: Optional[int] = None,
) -> dict[str, Any]:
    """Verify archive, capture pre-restore snapshot, stage, apply, and rollback on failure."""
    if mode not in VALID_RESTORE_MODES:
        raise HTTPException(422, 'وضع الاستعادة غير صالح')
    account = connection.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
    if account is None:
        raise HTTPException(404, 'الحساب غير موجود')
    if account['status'] != 'active':
        raise HTTPException(409, 'الحساب معلّق؛ لا يمكن تنفيذ الاستعادة')
    if confirm_domain != account['domain']:
        raise HTTPException(422, 'يرجى تأكيد اسم الدومين المطابق للحساب قبل الاستعادة')

    row = connection.execute(
        'SELECT * FROM backup_archives WHERE id=? AND account_id=?', (backup_id, account_id)
    ).fetchone()
    if row is None or row['status'] == 'deleted':
        raise HTTPException(404, 'النسخة الاحتياطية غير موجودة')

    ts = clock() if now is None else int(now)
    manifest, target_files = _verify_archive_contents(state, row)

    # Always create a pre-restore safety snapshot before overwriting live workspace files.
    pre_snapshot = create_backup(
        state, connection, account_id, actor=actor, scope='files',
        note=f'pre-restore:{backup_id}', now=ts,
    )
    pre_id = pre_snapshot['id']
    pre_row = connection.execute('SELECT * FROM backup_archives WHERE id=?', (pre_id,)).fetchone()
    _, pre_files = _verify_archive_contents(state, pre_row)

    restore_id = secrets.token_hex(12)
    staging_dir = state / 'backup-staging' / restore_id
    home = _account_home(state, account_id)

    try:
        _write_staged_tree(staging_dir, target_files)
        _apply_files_to_home(home, target_files, mode=mode)
        # Verify restored files match manifest hashes on disk.
        for rel, expected_raw in target_files.items():
            disk_file = home / rel
            if not disk_file.is_file() or _sha256_file(disk_file) != _sha256_bytes(expected_raw):
                raise OSError(f'Restored file hash mismatch for {rel}')
    except Exception as error:
        # Roll back to pre-restore snapshot.
        try:
            _apply_files_to_home(home, pre_files, mode='replace')
            status = 'rolled_back'
        except Exception as rollback_error:
            status = 'failed'
            err_msg = f'فشلت الاستعادة والتراجع التلقائي: {error} | {rollback_error}'[:500]
            connection.execute(
                '''
                INSERT INTO backup_restores(
                    id, backup_id, account_id, pre_restore_backup_id, mode, status,
                    restored_files, actor, error_message, created, finished_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                ''',
                (restore_id, backup_id, account_id, pre_id, mode, status, 0, str(actor), err_msg, ts, ts),
            )
            _audit(connection, actor, 'backup.restore_failed', f'{account_id}:{restore_id}', ts)
            connection.commit()
            raise HTTPException(503, err_msg) from rollback_error
        err_msg = f'فشلت الاستعادة وأعيدت الحالة السابقة بأمان: {error}'[:500]
        connection.execute(
            '''
            INSERT INTO backup_restores(
                id, backup_id, account_id, pre_restore_backup_id, mode, status,
                restored_files, actor, error_message, created, finished_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            ''',
            (restore_id, backup_id, account_id, pre_id, mode, status, 0, str(actor), err_msg, ts, ts),
        )
        _audit(connection, actor, 'backup.restore_rolled_back', f'{account_id}:{restore_id}', ts)
        connection.commit()
        raise HTTPException(503, err_msg) from error
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)

    connection.execute(
        '''
        INSERT INTO backup_restores(
            id, backup_id, account_id, pre_restore_backup_id, mode, status,
            restored_files, actor, error_message, created, finished_at
        ) VALUES(?,?,?,?,?,?,?,?,NULL,?,?)
        ''',
        (restore_id, backup_id, account_id, pre_id, mode, 'succeeded', len(target_files), str(actor), ts, ts),
    )
    _audit(connection, actor, 'backup.restore_succeeded', f'{account_id}:{backup_id}', ts)
    restore_row = connection.execute('SELECT * FROM backup_restores WHERE id=?', (restore_id,)).fetchone()
    result = dict(restore_row)
    result['manifest_digest'] = manifest['manifest_digest'] if 'manifest_digest' in manifest else row['manifest_digest']
    return result


def configure_schedule(
    connection: sqlite3.Connection,
    account_id: str,
    actor: str,
    enabled: bool,
    cadence_hours: int = 24,
    retain_count: int = 7,
    scope: str = 'files',
    now: Optional[int] = None,
) -> dict[str, Any]:
    if scope not in VALID_SCOPES:
        raise HTTPException(422, 'نطاق الجدولة غير صالح')
    if cadence_hours < 1 or cadence_hours > 720:
        raise HTTPException(422, 'فترة الجدولة بين 1 و720 ساعة')
    if retain_count < 1 or retain_count > 30:
        raise HTTPException(422, 'عدد النسخ المحتفظ بها بين 1 و30')
    if connection.execute('SELECT 1 FROM accounts WHERE id=?', (account_id,)).fetchone() is None:
        raise HTTPException(404, 'الحساب غير موجود')
    ts = clock() if now is None else int(now)
    next_run = ts if enabled else ts + cadence_hours * 3600
    existing = connection.execute('SELECT * FROM backup_schedules WHERE account_id=?', (account_id,)).fetchone()
    if existing is None:
        connection.execute(
            '''
            INSERT INTO backup_schedules(account_id, enabled, cadence_hours, retain_count, scope, next_run_at, last_backup_id, updated)
            VALUES(?,?,?,?,?,?,NULL,?)
            ''',
            (account_id, 1 if enabled else 0, cadence_hours, retain_count, scope, next_run, ts),
        )
    else:
        connection.execute(
            '''
            UPDATE backup_schedules
            SET enabled=?, cadence_hours=?, retain_count=?, scope=?,
                next_run_at=CASE WHEN ?=1 AND enabled=0 THEN ? ELSE next_run_at END,
                updated=?
            WHERE account_id=?
            ''',
            (1 if enabled else 0, cadence_hours, retain_count, scope, 1 if enabled else 0, ts, ts, account_id),
        )
    _audit(connection, actor, 'backup.schedule_updated', account_id, ts)
    return dict(connection.execute('SELECT * FROM backup_schedules WHERE account_id=?', (account_id,)).fetchone())


def run_due_schedules(
    state: Path, connection: sqlite3.Connection, actor: str = 'scheduler', now: Optional[int] = None
) -> dict[str, Any]:
    """Create backups for enabled due schedules and prune oldest archives beyond retain_count."""
    ts = clock() if now is None else int(now)
    due = connection.execute(
        '''
        SELECT s.* FROM backup_schedules s
        JOIN accounts a ON a.id = s.account_id
        WHERE s.enabled=1 AND s.next_run_at <= ? AND a.status='active'
        ORDER BY s.next_run_at ASC
        ''',
        (ts,),
    ).fetchall()
    created_ids: list[str] = []
    pruned_ids: list[str] = []

    for sched in due:
        backup = create_backup(
            state, connection, sched['account_id'], actor=actor, scope=sched['scope'],
            note='scheduled', now=ts,
        )
        created_ids.append(backup['id'])
        connection.execute(
            'UPDATE backup_schedules SET last_backup_id=?, next_run_at=?, updated=? WHERE account_id=?',
            (backup['id'], ts + int(sched['cadence_hours']) * 3600, ts, sched['account_id']),
        )
        # Prune oldest non-deleted scheduled/regular archives beyond retain_count while keeping pre-restore snapshots referenced?
        active_rows = connection.execute(
            '''
            SELECT id, archive_path FROM backup_archives
            WHERE account_id=? AND status != 'deleted' AND note NOT LIKE 'pre-restore:%'
            ORDER BY created DESC, rowid DESC
            ''',
            (sched['account_id'],),
        ).fetchall()
        for stale in active_rows[int(sched['retain_count']):]:
            if stale['id'] == backup['id']:
                continue
            stale_file = (state / 'backup-vault' / stale['archive_path']).resolve()
            vault_root = (state / 'backup-vault').resolve()
            if vault_root in stale_file.parents:
                stale_file.unlink(missing_ok=True)
            connection.execute("UPDATE backup_archives SET status='deleted' WHERE id=?", (stale['id'],))
            _audit(connection, actor, 'backup.pruned', f"{sched['account_id']}:{stale['id']}", ts)
            pruned_ids.append(stale['id'])
    return {'created': created_ids, 'pruned': pruned_ids}


def register_job_handlers(runner: Any, state: Path, database: Callable[[], Any]) -> None:
    """Register backup.create and backup.verify handlers on a jobs_queue.WorkerRunner."""

    def handle_create(job: dict[str, Any]) -> dict[str, Any]:
        payload = job['payload']
        account_id = job['account_id'] or payload.get('account_id')
        with database() as connection:
            archive = create_backup(
                state, connection, account_id=account_id, actor=job['actor'],
                scope=payload.get('scope', 'files'), note=payload.get('note', ''),
            )
        return {'backup_id': archive['id'], 'archive_digest': archive['archive_digest']}

    def handle_verify(job: dict[str, Any]) -> dict[str, Any]:
        payload = job['payload']
        account_id = job['account_id'] or payload.get('account_id')
        with database() as connection:
            res = verify_backup(state, connection, account_id, payload['backup_id'], actor=job['actor'])
        return {'backup_id': res['archive']['id'], 'status': res['archive']['status']}

    runner.register('backup.create', handle_create)
    runner.register('backup.verify', handle_verify)


class CreateBackupInput(BaseModel):
    scope: str = Field(default='files', max_length=16)
    note: str = Field(default='', max_length=200)


class RestoreBackupInput(BaseModel):
    confirm_domain: str = Field(min_length=1, max_length=128)
    mode: str = Field(default='replace', max_length=16)


class ScheduleInput(BaseModel):
    enabled: bool = True
    cadence_hours: int = Field(default=24, ge=1, le=720)
    retain_count: int = Field(default=7, ge=1, le=30)
    scope: str = Field(default='files', max_length=16)


def _authorize_account(connection: sqlite3.Connection, user: sqlite3.Row, account_id: str) -> sqlite3.Row:
    if not ACCOUNT_ID_RE.fullmatch(account_id):
        raise HTTPException(404, 'الحساب غير موجود')
    account = connection.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
    if account is None:
        raise HTTPException(404, 'الحساب غير موجود')
    if user['role'] != 'admin' and account['owner'] != user['id']:
        raise HTTPException(404, 'الحساب غير موجود')
    return account


def build_router(
    state: Path,
    database: Callable[[], Any],
    identity_fn: Callable[[Request, sqlite3.Connection], tuple[sqlite3.Row, sqlite3.Row]],
    csrf_fn: Callable[[Request, sqlite3.Row], None],
) -> APIRouter:
    router = APIRouter(prefix='/api/accounts/{account_id}', tags=['backup-engine'])

    @router.get('/backup-archives')
    def list_archives(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize_account(connection, user, account_id)
            rows = connection.execute(
                "SELECT * FROM backup_archives WHERE account_id=? AND status != 'deleted' ORDER BY created DESC, rowid DESC",
                (account_id,),
            ).fetchall()
            return {'items': [_row_to_archive(r) for r in rows]}

    @router.post('/backup-archives')
    def create_archive(request: Request, account_id: str, body: CreateBackupInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            account = _authorize_account(connection, user, account_id)
            if account['status'] != 'active':
                raise HTTPException(409, 'الحساب معلّق؛ لا يمكن إنشاء نسخة احتياطية')
            return create_backup(state, connection, account_id, actor=user['id'], scope=body.scope, note=body.note)

    @router.post('/backup-archives/{backup_id}/verify')
    def verify_archive_endpoint(request: Request, account_id: str, backup_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id)
            return verify_backup(state, connection, account_id, backup_id, actor=user['id'])

    @router.get('/backup-archives/{backup_id}/manifest')
    def get_archive_manifest(request: Request, account_id: str, backup_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize_account(connection, user, account_id)
            row = connection.execute(
                'SELECT * FROM backup_archives WHERE id=? AND account_id=?', (backup_id, account_id)
            ).fetchone()
            if row is None or row['status'] == 'deleted':
                raise HTTPException(404, 'النسخة الاحتياطية غير موجودة')
            manifest, _ = _verify_archive_contents(state, row)
            return {'archive': _row_to_archive(row), 'manifest': manifest}

    @router.get('/backup-archives/{backup_id}/download')
    def download_archive(request: Request, account_id: str, backup_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize_account(connection, user, account_id)
            row = connection.execute(
                'SELECT * FROM backup_archives WHERE id=? AND account_id=?', (backup_id, account_id)
            ).fetchone()
            if row is None or row['status'] == 'deleted':
                raise HTTPException(404, 'النسخة الاحتياطية غير موجودة')
            _verify_archive_contents(state, row)
            archive_file = _archive_disk_path(state, row)
            return FileResponse(archive_file, media_type='application/zip', filename=f'{account_id}-{backup_id}.zip')

    @router.get('/backup-archives/{backup_id}/restore-plan')
    def restore_plan(request: Request, account_id: str, backup_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize_account(connection, user, account_id)
            return build_restore_plan(state, connection, account_id, backup_id)

    @router.post('/backup-archives/{backup_id}/restore')
    def restore_archive(request: Request, account_id: str, backup_id: str, body: RestoreBackupInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id)
            return restore_backup(
                state, connection, account_id, backup_id,
                actor=user['id'], confirm_domain=body.confirm_domain, mode=body.mode,
            )

    @router.get('/backup-schedule')
    def get_schedule(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize_account(connection, user, account_id)
            row = connection.execute('SELECT * FROM backup_schedules WHERE account_id=?', (account_id,)).fetchone()
            if row is None:
                return {'account_id': account_id, 'enabled': 0, 'cadence_hours': 24, 'retain_count': 7, 'scope': 'files'}
            return dict(row)

    @router.put('/backup-schedule')
    def put_schedule(request: Request, account_id: str, body: ScheduleInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, account_id)
            return configure_schedule(
                connection, account_id, actor=user['id'],
                enabled=body.enabled, cadence_hours=body.cadence_hours,
                retain_count=body.retain_count, scope=body.scope,
            )

    @router.get('/backup-restores')
    def list_restores(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize_account(connection, user, account_id)
            rows = connection.execute(
                'SELECT * FROM backup_restores WHERE account_id=? ORDER BY created DESC, rowid DESC',
                (account_id,),
            ).fetchall()
            return {'items': [dict(r) for r in rows]}

    return router
