"""cPanel-grade File Manager backend (tree, search, upload/download, copy/move, zip compress/extract, chmod, trash).

All operations enforce file_history.safe_target tenant path containment, reject symlinks/hardlinks,
check account disk quotas when configured, and verify Zip-slip / Zip-bomb limits before extracting.
"""
import base64
import json
import mimetypes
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

from . import file_history, packages_quotas

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_EXTRACT_FILES = 2000
MAX_EXTRACT_BYTES = 50 * 1024 * 1024
TEXT_EXTS = frozenset({
    '.txt', '.html', '.htm', '.css', '.js', '.mjs', '.json', '.xml', '.svg',
    '.php', '.py', '.rb', '.sh', '.md', '.csv', '.sql', '.ini', '.conf',
    '.yml', '.yaml', '.env', '.htaccess', '.log',
})
IMAGE_EXTS = frozenset({'.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.ico'})
MODE_RE = re.compile(r'^0?[0-7]{3}$')


def clock() -> int:
    return int(time.time())


def _audit(connection: sqlite3.Connection, actor: str, action: str, target: str, now: int) -> None:
    connection.execute(
        'INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)',
        (str(actor), action, str(target), now),
    )


def _authorize(
    connection: sqlite3.Connection, user: sqlite3.Row, account_id: str, writable: bool = False
) -> sqlite3.Row:
    if not re.fullmatch(r'[a-f0-9]{24}', account_id):
        raise HTTPException(404, 'الحساب غير موجود')
    row = connection.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
    if row is None or (user['role'] != 'admin' and row['owner'] != user['id']):
        raise HTTPException(404, 'الحساب غير موجود')
    if writable and row['status'] != 'active':
        raise HTTPException(409, 'الحساب معلّق؛ لا يمكن تعديل الملفات')
    return row


def _perms_file(state: Path, account_id: str) -> Path:
    meta_dir = state / 'fm-meta'
    meta_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    return meta_dir / f'{account_id}-perms.json'


def _load_perms(state: Path, account_id: str) -> dict[str, str]:
    path = _perms_file(state, account_id)
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return {}


def _save_perms(state: Path, account_id: str, perms: dict[str, str]) -> None:
    path = _perms_file(state, account_id)
    file_history.atomic_write(path, json.dumps(perms, sort_keys=True).encode('utf-8'))


def _trash_root(state: Path, account_id: str) -> Path:
    root = state / 'fm-trash' / account_id
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def _entry_info(
    root: Path, item: Path, perms: dict[str, str]
) -> Optional[dict[str, Any]]:
    if item.is_symlink():
        return None
    try:
        st = item.lstat()
    except OSError:
        return None
    rel = item.relative_to(root).as_posix()
    is_dir = stat.S_ISDIR(st.st_mode)
    ext = '' if is_dir else item.suffix.lower()
    default_mode = '0755' if is_dir else '0644'
    stored_mode = perms.get(rel)
    if not stored_mode and os.name != 'nt':
        stored_mode = f'{stat.S_IMODE(st.st_mode):04o}'
    if is_dir:
        entry_type = 'publichtml' if rel == 'public_html' else 'httpd/unix-directory'
    else:
        mime, _ = mimetypes.guess_type(item.name)
        entry_type = mime or 'application/octet-stream'
    return {
        'name': item.name,
        'path': rel,
        'directory': is_dir,
        'bytes': 0 if is_dir else st.st_size,
        'mtime': int(st.st_mtime),
        'mode': stored_mode or default_mode,
        'type': entry_type,
        'ext': ext,
        'editable': (not is_dir) and (ext in TEXT_EXTS or item.name.startswith('.')),
        'previewable': (not is_dir) and ext in IMAGE_EXTS,
        'archive': (not is_dir) and ext == '.zip',
    }


def _build_tree(root: Path, current: Path, show_hidden: bool = False, depth: int = 0) -> list[dict[str, Any]]:
    if depth > 4 or not current.is_dir() or current.is_symlink():
        return []
    nodes: list[dict[str, Any]] = []
    for child in sorted(current.iterdir(), key=lambda p: p.name.lower()):
        if child.is_symlink() or not child.is_dir():
            continue
        if not show_hidden and child.name.startswith('.'):
            continue
        rel = child.relative_to(root).as_posix()
        nodes.append({
            'name': child.name,
            'path': rel,
            'children': _build_tree(root, child, show_hidden=show_hidden, depth=depth + 1),
        })
    return nodes


def _normalize_mode(mode: str) -> str:
    clean = mode.strip()
    if not MODE_RE.fullmatch(clean):
        raise HTTPException(422, 'صيغة الصلاحيات غير صالحة (مثال: 0644 أو 0755)')
    return clean.zfill(4)


def _measure_path_bytes(target: Path) -> int:
    if target.is_symlink():
        raise HTTPException(400, 'الروابط الرمزية غير مدعومة')
    if target.is_file():
        return target.stat().st_size
    total = 0
    for child in target.rglob('*'):
        if child.is_symlink():
            raise HTTPException(400, 'الروابط الرمزية غير مدعومة')
        if child.is_file():
            total += child.stat().st_size
    return total


# --- Request Schemas ---

class UploadInput(BaseModel):
    dir_path: str = Field(default='public_html', max_length=400)
    filename: str = Field(min_length=1, max_length=180)
    content_base64: str = Field(max_length=15_000_000)
    overwrite: bool = True


class BatchTransferInput(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=200)
    destination_dir: str = Field(default='', max_length=400)


class CompressInput(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=200)
    archive_path: str = Field(min_length=5, max_length=400)


class ExtractInput(BaseModel):
    archive_path: str = Field(min_length=5, max_length=400)
    destination_dir: str = Field(default='public_html', max_length=400)


class ChmodInput(BaseModel):
    path: str = Field(min_length=1, max_length=400)
    mode: str = Field(min_length=3, max_length=4)


class TrashMoveInput(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=200)


class TrashRestoreInput(BaseModel):
    trash_id: str = Field(min_length=8, max_length=64)


def build_router(
    state: Path,
    database: Callable[[], Any],
    identity_fn: Callable[[Request, sqlite3.Connection], tuple[sqlite3.Row, sqlite3.Row]],
    csrf_fn: Callable[[Request, sqlite3.Row], None],
) -> APIRouter:
    router = APIRouter(prefix='/api/accounts/{account_id}/fm', tags=['file-manager'])

    @router.get('/tree')
    def get_tree(request: Request, account_id: str, show_hidden: bool = False):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize(connection, user, account_id)
            root = file_history.safe_target(state, account_id, '')
            if not root.exists():
                return {'root': '', 'children': []}
            return {
                'root': '',
                'children': _build_tree(root, root, show_hidden=show_hidden),
            }

    @router.get('/list')
    def list_dir(
        request: Request,
        account_id: str,
        path: str = '',
        show_hidden: bool = False,
        q: str = '',
        scope: str = 'current',
    ):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize(connection, user, account_id)
            root = file_history.safe_target(state, account_id, '')
            search_base = root if (q.strip() and scope == 'all') else file_history.safe_target(state, account_id, path)
            if not search_base.exists() or not search_base.is_dir():
                raise HTTPException(404, 'المجلد غير موجود')
            perms = _load_perms(state, account_id)
            entries: list[dict[str, Any]] = []
            query = q.strip().lower()
            if query:
                for item in sorted(search_base.rglob('*')):
                    if item.is_symlink():
                        continue
                    if not show_hidden and any(part.startswith('.') for part in item.relative_to(root).parts):
                        continue
                    if query in item.name.lower():
                        info = _entry_info(root, item, perms)
                        if info is not None:
                            entries.append(info)
                            if len(entries) >= 300:
                                break
            else:
                for item in sorted(search_base.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
                    if not show_hidden and item.name.startswith('.'):
                        continue
                    info = _entry_info(root, item, perms)
                    if info is not None:
                        entries.append(info)
            return {'path': path, 'entries': entries}

    @router.post('/upload')
    def upload_file(request: Request, account_id: str, body: UploadInput):
        if '/' in body.filename or '\\' in body.filename or body.filename in ('.', '..'):
            raise HTTPException(400, 'اسم الملف غير صالح')
        rel = f"{body.dir_path.strip('/')}/{body.filename}".lstrip('/')
        target = file_history.safe_target(state, account_id, rel)
        try:
            raw = base64.b64decode(body.content_base64, validate=True)
        except Exception as error:
            raise HTTPException(422, 'بيانات الملف المشفرة بـ Base64 غير صالحة') from error
        if len(raw) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, 'حجم الملف يتجاوز حد الرفع (10 ميجابايت)')

        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            if not target.parent.is_dir():
                raise HTTPException(422, 'المجلد الهدف غير موجود')
            if target.exists() and not body.overwrite:
                raise HTTPException(409, 'الملف موجود بالفعل')
            existing_size = target.stat().st_size if target.is_file() else 0
            delta = max(0, len(raw) - existing_size)
            if delta > 0:
                packages_quotas.check_quota(connection, account_id, 'disk_bytes', delta=delta, state=state)
            file_history.atomic_write(target, raw)
            _audit(connection, user['id'], 'file.upload', f'{account_id}/{rel}', clock())
            return {'ok': True, 'path': rel, 'bytes': len(raw)}

    @router.get('/download')
    def download_file(request: Request, account_id: str, path: str, inline: bool = False):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize(connection, user, account_id)
            target = file_history.safe_target(state, account_id, path)
            if not target.exists() or target.is_dir():
                raise HTTPException(404, 'الملف غير موجود')
            info = target.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise HTTPException(400, 'اختر ملفًا عاديًا دون روابط')
            mime, _ = mimetypes.guess_type(target.name)
            headers = {'Content-Disposition': f'inline; filename="{target.name}"'} if inline else None
            return FileResponse(
                target,
                media_type=mime or 'application/octet-stream',
                filename=None if inline else target.name,
                headers=headers,
            )

    @router.post('/copy')
    def copy_items(request: Request, account_id: str, body: BatchTransferInput):
        dst_dir = file_history.safe_target(state, account_id, body.destination_dir)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            if not dst_dir.is_dir():
                raise HTTPException(422, 'المجلد الهدف غير موجود')
            copied: list[str] = []
            for rel in body.paths:
                src = file_history.safe_target(state, account_id, rel)
                if not src.exists():
                    raise HTTPException(404, f'المسار غير موجود: {rel}')
                dest_rel = f"{body.destination_dir.strip('/')}/{src.name}".lstrip('/')
                dst = file_history.safe_target(state, account_id, dest_rel)
                if dst.exists():
                    raise HTTPException(409, f'يوجد عنصر بالاسم نفسه في الهدف: {dest_rel}')
                size = _measure_path_bytes(src)
                packages_quotas.check_quota(connection, account_id, 'disk_bytes', delta=size, state=state)
                if src.is_dir():
                    if dst.resolve() == src.resolve() or src.resolve() in dst.resolve().parents:
                        raise HTTPException(422, 'لا يمكن نسخ المجلد إلى داخل نفسه')
                    shutil.copytree(src, dst, symlinks=False)
                else:
                    shutil.copy2(src, dst)
                copied.append(dest_rel)
            _audit(connection, user['id'], 'file.copy', f'{account_id}:{len(copied)}', clock())
            return {'ok': True, 'copied': copied}

    @router.post('/move')
    def move_items(request: Request, account_id: str, body: BatchTransferInput):
        dst_dir = file_history.safe_target(state, account_id, body.destination_dir)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            if not dst_dir.is_dir():
                raise HTTPException(422, 'المجلد الهدف غير موجود')
            moved: list[str] = []
            for rel in body.paths:
                if not rel or rel == 'public_html':
                    raise HTTPException(422, 'لا يمكن نقل المجلد الجذري أو public_html')
                src = file_history.safe_target(state, account_id, rel)
                if not src.exists():
                    raise HTTPException(404, f'المسار غير موجود: {rel}')
                dest_rel = f"{body.destination_dir.strip('/')}/{src.name}".lstrip('/')
                dst = file_history.safe_target(state, account_id, dest_rel)
                if dst.exists():
                    raise HTTPException(409, f'يوجد عنصر بالاسم نفسه في الهدف: {dest_rel}')
                if src.is_dir() and (dst.resolve() == src.resolve() or src.resolve() in dst.resolve().parents):
                    raise HTTPException(422, 'لا يمكن نقل المجلد إلى داخل نفسه')
                src.replace(dst)
                moved.append(dest_rel)
            _audit(connection, user['id'], 'file.move', f'{account_id}:{len(moved)}', clock())
            return {'ok': True, 'moved': moved}

    @router.post('/compress')
    def compress_items(request: Request, account_id: str, body: CompressInput):
        if not body.archive_path.lower().endswith('.zip'):
            raise HTTPException(422, 'يجب أن ينتهي اسم الأرشيف بـ .zip')
        archive_target = file_history.safe_target(state, account_id, body.archive_path)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            if not archive_target.parent.is_dir():
                raise HTTPException(422, 'المجلد الأب للأرشيف غير موجود')
            if archive_target.exists():
                raise HTTPException(409, 'ملف الأرشيف موجود بالفعل')
            tmp_zip = archive_target.with_name('.zip-' + secrets.token_hex(8))
            file_count = 0
            try:
                with zipfile.ZipFile(tmp_zip, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
                    for rel in body.paths:
                        src = file_history.safe_target(state, account_id, rel)
                        if not src.exists():
                            raise HTTPException(404, f'المسار غير موجود: {rel}')
                        if src.is_dir():
                            for item in sorted(src.rglob('*')):
                                if item.is_symlink():
                                    raise HTTPException(400, 'الروابط الرمزية غير مدعومة')
                                if item.is_file():
                                    arcname = f'{src.name}/{item.relative_to(src).as_posix()}'
                                    zf.write(item, arcname=arcname)
                                    file_count += 1
                        else:
                            zf.write(src, arcname=src.name)
                            file_count += 1
                zip_bytes = tmp_zip.stat().st_size
                packages_quotas.check_quota(connection, account_id, 'disk_bytes', delta=zip_bytes, state=state)
                os.replace(tmp_zip, archive_target)
            finally:
                tmp_zip.unlink(missing_ok=True)
            _audit(connection, user['id'], 'file.compress', f'{account_id}/{body.archive_path}', clock())
            return {'ok': True, 'archive_path': body.archive_path, 'files': file_count, 'bytes': zip_bytes}

    @router.post('/extract')
    def extract_archive(request: Request, account_id: str, body: ExtractInput):
        archive_target = file_history.safe_target(state, account_id, body.archive_path)
        dst_dir = file_history.safe_target(state, account_id, body.destination_dir)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            if not archive_target.is_file():
                raise HTTPException(404, 'ملف الأرشيف غير موجود')
            if not dst_dir.is_dir():
                raise HTTPException(422, 'مجلد الاستخراج غير موجود')
            extracted = 0
            total_bytes = 0
            try:
                with zipfile.ZipFile(archive_target, 'r') as zf:
                    infos = zf.infolist()
                    if len(infos) > MAX_EXTRACT_FILES:
                        raise HTTPException(413, 'عدد الملفات داخل الأرشيف يتجاوز الحد المسموح')
                    planned: list[tuple[Path, bytes]] = []
                    for info in infos:
                        if info.is_dir():
                            continue
                        if (info.external_attr >> 16) & 0o170000 == 0o120000:
                            raise HTTPException(400, 'الأرشيف يحتوي على رابط رمزي غير مسموح')
                        entry_rel = info.filename.replace('\\', '/')
                        dest_rel = f"{body.destination_dir.strip('/')}/{entry_rel}".lstrip('/')
                        dest_path = file_history.safe_target(state, account_id, dest_rel)
                        with zf.open(info, 'r') as stream:
                            raw = stream.read(MAX_UPLOAD_BYTES + 1)
                        if len(raw) > MAX_UPLOAD_BYTES:
                            raise HTTPException(413, 'يوجد ملف داخل الأرشيف يتجاوز 10 ميجابايت')
                        total_bytes += len(raw)
                        if total_bytes > MAX_EXTRACT_BYTES:
                            raise HTTPException(413, 'الحجم المستخرج يتجاوز الحد المسموح (50 ميجابايت)')
                        planned.append((dest_path, raw))
                    packages_quotas.check_quota(connection, account_id, 'disk_bytes', delta=total_bytes, state=state)
                    for dest_path, raw in planned:
                        dest_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                        file_history.atomic_write(dest_path, raw)
                        extracted += 1
            except zipfile.BadZipFile as error:
                raise HTTPException(422, 'ملف الأرشيف تالف أو غير صالح') from error
            _audit(connection, user['id'], 'file.extract', f'{account_id}/{body.archive_path}', clock())
            return {'ok': True, 'extracted': extracted, 'bytes': total_bytes}

    @router.post('/chmod')
    def change_permissions(request: Request, account_id: str, body: ChmodInput):
        mode_str = _normalize_mode(body.mode)
        target = file_history.safe_target(state, account_id, body.path)
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            if not target.exists():
                raise HTTPException(404, 'المسار غير موجود')
            if os.name != 'nt':
                os.chmod(target, int(mode_str, 8))
            perms = _load_perms(state, account_id)
            perms[body.path] = mode_str
            _save_perms(state, account_id, perms)
            _audit(connection, user['id'], 'file.chmod', f'{account_id}/{body.path}:{mode_str}', clock())
            return {'ok': True, 'path': body.path, 'mode': mode_str}

    @router.get('/trash')
    def list_trash(request: Request, account_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            _authorize(connection, user, account_id)
            troot = _trash_root(state, account_id)
            items: list[dict[str, Any]] = []
            for meta_file in sorted(troot.glob('*.meta.json'), key=lambda p: p.stat().st_mtime, reverse=True):
                try:
                    items.append(json.loads(meta_file.read_text(encoding='utf-8')))
                except Exception:
                    continue
            return {'items': items}

    @router.post('/trash')
    def move_to_trash(request: Request, account_id: str, body: TrashMoveInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            troot = _trash_root(state, account_id)
            trashed: list[dict[str, Any]] = []
            ts = clock()
            for rel in body.paths:
                if not rel or rel == 'public_html':
                    raise HTTPException(422, 'لا يمكن حذف المجلد الجذري أو public_html')
                src = file_history.safe_target(state, account_id, rel)
                if not src.exists():
                    raise HTTPException(404, f'المسار غير موجود: {rel}')
                tid = secrets.token_hex(10)
                payload_path = troot / tid
                size = _measure_path_bytes(src)
                is_dir = src.is_dir()
                src.replace(payload_path)
                meta = {
                    'trash_id': tid,
                    'original_path': rel,
                    'name': src.name,
                    'directory': is_dir,
                    'bytes': size,
                    'deleted_at': ts,
                }
                file_history.atomic_write(troot / f'{tid}.meta.json', json.dumps(meta).encode('utf-8'))
                trashed.append(meta)
            _audit(connection, user['id'], 'file.trash', f'{account_id}:{len(trashed)}', ts)
            return {'ok': True, 'items': trashed}

    @router.post('/trash/restore')
    def restore_from_trash(request: Request, account_id: str, body: TrashRestoreInput):
        if not re.fullmatch(r'^[a-f0-9]{16,32}$', body.trash_id):
            raise HTTPException(404, 'عنصر السلة غير موجود')
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            troot = _trash_root(state, account_id)
            meta_file = troot / f'{body.trash_id}.meta.json'
            payload_path = troot / body.trash_id
            if not meta_file.is_file() or not payload_path.exists():
                raise HTTPException(404, 'عنصر السلة غير موجود')
            meta = json.loads(meta_file.read_text(encoding='utf-8'))
            dest = file_history.safe_target(state, account_id, meta['original_path'])
            if dest.exists():
                raise HTTPException(409, 'يوجد ملف في المسار الأصلي؛ احذفه أو انقله قبل الاستعادة')
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            payload_path.replace(dest)
            meta_file.unlink(missing_ok=True)
            _audit(connection, user['id'], 'file.trash_restore', f'{account_id}/{meta["original_path"]}', clock())
            return {'ok': True, 'path': meta['original_path']}

    @router.delete('/trash')
    def empty_trash(request: Request, account_id: str, trash_id: Optional[str] = None):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            troot = _trash_root(state, account_id)
            removed = 0
            if trash_id:
                if not re.fullmatch(r'^[a-f0-9]{16,32}$', trash_id):
                    raise HTTPException(404, 'عنصر السلة غير موجود')
                meta_file = troot / f'{trash_id}.meta.json'
                payload_path = troot / trash_id
                if not meta_file.exists() and not payload_path.exists():
                    raise HTTPException(404, 'عنصر السلة غير موجود')
                if payload_path.is_dir():
                    shutil.rmtree(payload_path)
                else:
                    payload_path.unlink(missing_ok=True)
                meta_file.unlink(missing_ok=True)
                removed = 1
            else:
                for entry in list(troot.iterdir()):
                    if entry.is_dir():
                        shutil.rmtree(entry)
                    else:
                        entry.unlink(missing_ok=True)
                    removed += 1
            _audit(connection, user['id'], 'file.trash_empty', f'{account_id}:{removed}', clock())
            return {'ok': True, 'removed': removed}

    @router.post('/delete-permanent')
    def delete_permanent(request: Request, account_id: str, body: TrashMoveInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize(connection, user, account_id, writable=True)
            deleted = 0
            for rel in body.paths:
                if not rel or rel == 'public_html':
                    raise HTTPException(422, 'لا يمكن حذف المجلد الجذري أو public_html')
                target = file_history.safe_target(state, account_id, rel)
                if not target.exists():
                    raise HTTPException(404, f'المسار غير موجود: {rel}')
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink()
                deleted += 1
            _audit(connection, user['id'], 'file.delete_permanent', f'{account_id}:{deleted}', clock())
            return {'ok': True, 'deleted': deleted}

    return router
