"""Admin-only inspection and explicit resolution; never delete/adopt orphan files.

Database contexts use BEGIN IMMEDIATE for plan revalidation and the state change.
Plan digests are optimistic concurrency checks, not authentication credentials.
"""
import hashlib
import hmac
import itertools
import json
import os
import re
import stat
import time
import zipfile

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import backup_engine, worker_guard

MAX_SCAN = 200
FILE_RE = re.compile(r'^[a-f0-9]{24}\.zip$')


class Resolution(BaseModel):
    plan_digest: str = Field(pattern=r'^[a-f0-9]{64}$')
    confirm_domain: str = Field(min_length=1, max_length=253)
    confirm_job_id: str = Field(min_length=1, max_length=64)


def account_row(connection, account_id):
    if not backup_engine.ACCOUNT_ID_RE.fullmatch(account_id):
        raise HTTPException(404, 'الحساب غير موجود')
    row = connection.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
    if row is None:
        raise HTTPException(404, 'الحساب غير موجود')
    return row


def safe_folder(state, account_id):
    vault = state / 'backup-vault'
    folder = vault / account_id
    for path in (vault, folder):
        if path.exists() or path.is_symlink():
            info = path.lstat()
            if (not stat.S_ISDIR(info.st_mode) or
                    getattr(info, 'st_file_attributes', 0) & 0x400):
                raise HTTPException(409, 'مسار الأرشيف يحتاج مراجعة محلية')
    return folder


def safe_archive(state, account_id, filename):
    if not FILE_RE.fullmatch(filename):
        raise HTTPException(404, 'اسم الأرشيف غير صالح للفحص')
    path = safe_folder(state, account_id) / filename
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise HTTPException(404, 'الأرشيف غير موجود')
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
            getattr(info, 'st_file_attributes', 0) & 0x400):
        raise HTTPException(409, 'لا يسمح بفحص الروابط أو الملفات غير العادية')
    if info.st_size > backup_engine.MAX_TOTAL_BYTES + backup_engine.MAX_FILE_BYTES:
        raise HTTPException(413, 'الأرشيف يتجاوز حد الفحص المحلي')
    return path


def inventory(state, connection, account_id):
    folder = safe_folder(state, account_id)
    found = []
    scanned = 0
    truncated = False
    if folder.exists():
        with os.scandir(folder) as entries:
            for entry in itertools.islice(entries, MAX_SCAN + 1):
                scanned += 1
                if scanned > MAX_SCAN:
                    truncated = True
                    break
                if not entry.name.lower().endswith('.zip'):
                    continue
                registered = connection.execute(
                    'SELECT 1 FROM backup_archives WHERE account_id=? AND archive_path=?',
                    (account_id, f'{account_id}/{entry.name}'),
                ).fetchone()
                if registered is None:
                    found.append({'filename': entry.name, 'inspectable': bool(FILE_RE.fullmatch(entry.name))})
    return {'orphans': sorted(found, key=lambda f: f['filename']), 'truncated': truncated, 'scan_limit': MAX_SCAN}


def inspect_orphan(state, connection, account_id, filename):
    if connection.execute('SELECT 1 FROM backup_archives WHERE account_id=? AND archive_path=?',
            (account_id, f'{account_id}/{filename}')).fetchone():
        raise HTTPException(409, 'الأرشيف مسجل بالفعل؛ استخدم صفحة النسخ')
    path = safe_archive(state, account_id, filename)
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        # A bounded stream also protects against a file growing during review.
        remaining = backup_engine.MAX_TOTAL_BYTES + backup_engine.MAX_FILE_BYTES
        while chunk := stream.read(min(1024 * 1024, remaining + 1)):
            remaining -= len(chunk)
            if remaining < 0:
                raise HTTPException(413, 'الأرشيف يتجاوز حد الفحص المحلي')
            digest.update(chunk)
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > backup_engine.MAX_ARCHIVE_FILES + 1:
                raise ValueError('entry limit')
            manifests = [i for i in infos if i.filename == 'manifest.json']
            if len(manifests) != 1 or manifests[0].file_size > 1024 * 1024:
                raise ValueError('manifest limit')
            with archive.open(manifests[0]) as stream:
                raw = stream.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError('manifest size')
            manifest = json.loads(raw)
            if not isinstance(manifest, dict) or manifest.get('account_id') != account_id or manifest.get('backup_id') != filename[:-4]:
                raise ValueError('identity')
            count, size = manifest.get('file_count'), manifest.get('total_bytes')
            if (type(count) is not int or not 0 <= count <= backup_engine.MAX_ARCHIVE_FILES or
                    type(size) is not int or not 0 <= size <= backup_engine.MAX_TOTAL_BYTES):
                raise ValueError('manifest fields')
    except (ValueError, KeyError, OSError, RuntimeError, zipfile.BadZipFile, NotImplementedError):
        raise HTTPException(409, 'تعذر قراءة بيان أرشيف صالح ومطابق للحساب')
    return {'filename': filename, 'sha256': digest.hexdigest(), 'declared_file_count': count,
            'declared_total_bytes': size, 'contents_verified': False,
            'notice': 'هذه قراءة للبيان وحساب للبصمة فقط؛ لا تثبت مصدر الملف أو سلامة جميع محتوياته. لم يُعتمد أو يُحذف.'}


def make_plan(state, connection, account_id, job_id):
    account = account_row(connection, account_id)
    job = connection.execute('SELECT * FROM durable_jobs WHERE id=? AND account_id=?', (job_id, account_id)).fetchone()
    now = int(time.time())
    if job is None:
        raise HTTPException(404, 'المهمة غير موجودة لهذا الحساب')
    if job['job_type'] != 'backup.create' or job['resource_key'] != 'account:' + account_id:
        raise HTTPException(409, 'نوع المهمة أو قفلها غير مدعوم للمراجعة')
    if job['state'] not in ('failed', 'running') or (job['state'] == 'running' and (job['lease_expires_at'] or 0) > now):
        raise HTTPException(409, 'تراجع المهام الفاشلة أو ذات المهلة المنتهية فقط')
    if connection.execute('''SELECT 1 FROM resource_locks l LEFT JOIN durable_jobs j ON j.id=l.job_id
            WHERE (l.resource_key=? OR j.account_id=?) AND l.expires_at>?''',
            ('account:' + account_id, account_id, now)).fetchone():
        raise HTTPException(409, 'يوجد قفل تنفيذ نشط للحساب؛ انتظر انتهاء العملية')
    actor = connection.execute('SELECT role FROM users WHERE id=?', (job['actor'],)).fetchone()
    if account['status'] != 'active' or actor is None or (actor['role'] != 'admin' and account['owner'] != job['actor']):
        raise HTTPException(409, 'حالة الحساب أو صلاحية صاحب المهمة تمنع الاستئناف')
    try:
        payload = json.loads(job['payload_json'])
        if not isinstance(payload, dict) or payload.get('account_id', account_id) != account_id:
            raise ValueError('payload')
        checkpoint = None if job['result_json'] is None else json.loads(job['result_json'])
    except (ValueError, TypeError):
        raise HTTPException(409, 'بيانات المهمة غير صالحة؛ يلزم فحص محلي')
    backup_id = None
    if checkpoint is not None:
        if not isinstance(checkpoint, dict) or checkpoint.get('_checkpoint') != 'backup.create.v1' or not isinstance(checkpoint.get('backup_id'), str):
            raise HTTPException(409, 'النتيجة المحفوظة غير معروفة؛ لن تُمسح تلقائيًا')
        backup_id = checkpoint['backup_id']
        archive = connection.execute('SELECT * FROM backup_archives WHERE id=? AND account_id=?', (backup_id, account_id)).fetchone()
        if (archive is None or archive['actor'] != job['actor'] or archive['archive_digest'] != checkpoint.get('archive_digest')
                or archive['archive_path'] != f'{account_id}/{backup_id}.zip'):
            raise HTTPException(409, 'النتيجة لا تطابق نسخة مسجلة لهذا الحساب')
        safe_archive(state, account_id, backup_id + '.zip')
        manifest, _ = backup_engine._verify_archive_contents(state, archive)
        if manifest.get('scope') != payload.get('scope', 'files'):
            raise HTTPException(409, 'نطاق النسخة لا يطابق المهمة')
        mode = 'complete_checkpoint'
    else:
        if job['attempts'] >= 20:
            raise HTTPException(409, 'وصلت المهمة إلى سقف المحاولات؛ يلزم فحص محلي')
        scan = inventory(state, connection, account_id)
        if scan['orphans'] or scan['truncated']:
            raise HTTPException(409, 'وجود ملفات بلا سجل أو فحص غير مكتمل يمنع إعادة الإنشاء')
        worker_guard.reject_orphan_archives(state, connection, account_id)
        mode = 'retry_once'
    plan = {'job_id': job_id, 'account_id': account_id, 'domain': account['domain'], 'mode': mode,
            'backup_id': backup_id, 'attempts': job['attempts'], 'max_attempts': job['max_attempts']}
    binding = {**plan, 'job': dict(job), 'owner': account['owner'], 'status': account['status'], 'actor_role': actor['role']}
    plan['plan_digest'] = hashlib.sha256(json.dumps(binding, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return plan


def build_router(state, database, identity):
    router = APIRouter(prefix='/api/admin/backup-recovery', tags=['backup-recovery-review'])

    @router.get('/{account_id}')
    def list_review(account_id: str, request: Request):
        with database() as connection:
            identity(request, connection, admin=True)
            account_row(connection, account_id)
            data = inventory(state, connection, account_id)
            rows = connection.execute('''SELECT id,job_type,state,attempts,max_attempts,created,lease_expires_at,
                    CASE WHEN result_json IS NULL THEN 0 ELSE 1 END AS has_result
                    FROM durable_jobs WHERE account_id=? AND job_type='backup.create' AND state IN ('failed','running')
                    ORDER BY created DESC,rowid DESC LIMIT 100''', (account_id,)).fetchall()
            return {**data, 'jobs': [dict(row) for row in rows], 'job_limit': 100}

    @router.get('/{account_id}/artifacts/{filename}')
    def inspect(account_id: str, filename: str, request: Request):
        with database() as connection:
            identity(request, connection, admin=True)
            account_row(connection, account_id)
            return inspect_orphan(state, connection, account_id, filename)

    @router.get('/{account_id}/jobs/{job_id}/plan')
    def preview(account_id: str, job_id: str, request: Request):
        with database() as connection:
            identity(request, connection, admin=True)
            return make_plan(state, connection, account_id, job_id)

    @router.post('/{account_id}/jobs/{job_id}/resolve')
    def resolve(account_id: str, job_id: str, body: Resolution, request: Request):
        with database() as connection:
            admin = identity(request, connection, admin=True)
            plan = make_plan(state, connection, account_id, job_id)
            if (not hmac.compare_digest(plan['plan_digest'], body.plan_digest) or body.confirm_domain != plan['domain']
                    or body.confirm_job_id != job_id):
                raise HTTPException(409, 'المعاينة أو التأكيد غير مطابق؛ أعد الفحص قبل التنفيذ')
            now = int(time.time())
            if plan['mode'] == 'complete_checkpoint':
                row = connection.execute('SELECT result_json FROM durable_jobs WHERE id=?', (job_id,)).fetchone()
                receipt = json.loads(row[0]); receipt.pop('_checkpoint')
                connection.execute('''UPDATE durable_jobs SET state='succeeded',result_json=?,error_message=NULL,
                        lease_owner=NULL,lease_expires_at=NULL,finished_at=?,updated=? WHERE id=?''',
                        (json.dumps(receipt), now, now, job_id))
                action = 'backup.recovery_checkpoint_completed'
            else:
                connection.execute('''UPDATE durable_jobs SET state='queued',max_attempts=?,next_run_at=?,
                        lease_owner=NULL,lease_expires_at=NULL,error_message=NULL,finished_at=NULL,updated=? WHERE id=?''',
                        (plan['attempts'] + 1, now, now, job_id))
                action = 'backup.recovery_retry_approved'
            connection.execute('DELETE FROM resource_locks WHERE job_id=? AND expires_at<=?', (job_id, now))
            connection.execute('INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)', (admin['id'], action, job_id, now))
            row = connection.execute('SELECT id,state,attempts,max_attempts FROM durable_jobs WHERE id=?', (job_id,)).fetchone()
            return {'job': dict(row), 'mode': plan['mode'], 'backup_id': plan['backup_id']}

    return router
