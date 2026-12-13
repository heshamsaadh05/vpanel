"""Execution-time authorization for the application's backup worker.

The database context must use BEGIN IMMEDIATE: authorization and backup work
share that transaction so an API ownership/suspension change cannot interleave.
Committed create results are checkpointed in the existing job row so a retry
can verify and reuse the archive. No schema or vendor module changes are needed.
Unregistered ZIPs from a pre-commit crash block new creation for manual review;
they are preserved, never adopted or deleted automatically.
"""
import time
import json

from fastapi import HTTPException

from . import backup_engine, backup_policy


def clock():
    return int(time.time())


def authorize(connection, job, worker_id):
    account_id = job.get('account_id')
    payload = job.get('payload') or {}
    if not account_id or payload.get('account_id', account_id) != account_id:
        raise HTTPException(403, 'المهمة لا تحمل حسابًا صريحًا ومتطابقًا')
    if job.get('resource_key') != 'account:' + account_id:
        raise HTTPException(403, 'قفل المهمة لا يطابق حساب الاستضافة')
    now = clock()
    lease = connection.execute(
        '''SELECT j.state,j.attempts,j.lease_owner,j.lease_expires_at,l.owner,l.expires_at
           FROM durable_jobs j JOIN resource_locks l ON l.job_id=j.id AND l.resource_key=j.resource_key
           WHERE j.id=?''', (job['id'],),
    ).fetchone()
    if (lease is None or lease['state'] != 'running' or lease['lease_owner'] != worker_id
            or lease['attempts'] != job['attempts']
            or lease['owner'] != worker_id or (lease['lease_expires_at'] or 0) <= now
            or lease['expires_at'] <= now):
        raise HTTPException(409, 'المهمة لا تملك قفل تنفيذ صالحًا')
    backup_policy.account_access(connection, job.get('actor'), account_id)
    backup_policy.unlocked(connection, account_id, job['id'])
    if '_schedule' in payload:
        if not isinstance(payload['_schedule'], dict):
            raise HTTPException(409, 'سياق المهمة المجدولة غير صالح')
        schedule, _, _ = backup_policy.check_schedule(connection, account_id, job['actor'], payload['_schedule'])
        if payload.get('scope', 'files') != schedule['scope']:
            raise HTTPException(409, 'نطاق المهمة لا يطابق الجدولة المعتمدة')
    return account_id, payload


def renew_after_work(connection, job, worker_id):
    """Caller continuously holds BEGIN IMMEDIATE since authorization.

    A competing worker cannot reclaim the lease during this transaction. Renew
    both rows before releasing the write lock, including after long file I/O.
    Do not use this as a general-purpose renewal after releasing that lock.
    """
    row = connection.execute(
        '''SELECT j.state,j.attempts,j.lease_owner,l.owner FROM durable_jobs j
           JOIN resource_locks l ON l.job_id=j.id AND l.resource_key=j.resource_key
           WHERE j.id=?''', (job['id'],),
    ).fetchone()
    if (row is None or row['state'] != 'running' or row['attempts'] != job['attempts']
            or row['lease_owner'] != worker_id or row['owner'] != worker_id):
        raise HTTPException(409, 'فُقدت ملكية محاولة التنفيذ')
    now = clock()
    connection.execute('UPDATE durable_jobs SET lease_expires_at=?,updated=? WHERE id=?', (now + 60, now, job['id']))
    connection.execute('UPDATE resource_locks SET expires_at=? WHERE job_id=?', (now + 60, job['id']))


def reject_orphan_archives(state, connection, account_id):
    folder = state / 'backup-vault' / account_id
    if folder.is_symlink():
        raise HTTPException(409, 'مسار أرشيفات الحساب يحتاج مراجعة')
    registered = {r['archive_path'] for r in connection.execute(
        'SELECT archive_path FROM backup_archives WHERE account_id=?', (account_id,))}
    for path in folder.glob('*.zip'):
        if path.is_symlink() or f'{account_id}/{path.name}' not in registered:
            raise HTTPException(409, 'يوجد أرشيف بلا سجل؛ حُفظ للفحص وأوقفت إعادة الإنشاء')


def register_handlers(runner, state, database):
    def create(job):
        with database() as connection:
            account_id, payload = authorize(connection, job, runner.worker_id)
            saved = connection.execute('SELECT result_json FROM durable_jobs WHERE id=?', (job['id'],)).fetchone()[0]
            if saved is not None:
                receipt = json.loads(saved)
                if not isinstance(receipt, dict) or receipt.get('_checkpoint') != 'backup.create.v1':
                    raise HTTPException(409, 'نتيجة سابقة غير معروفة؛ يلزم فحص المهمة')
                checked = backup_engine.verify_backup(state, connection, account_id, receipt.get('backup_id'), actor=job['actor'])
                archive = checked['archive']
                if archive['archive_digest'] != receipt.get('archive_digest') or archive['actor'] != job['actor']:
                    raise HTTPException(409, 'النسخة لا تطابق نتيجة المهمة المحفوظة')
            else:
                backup_policy.creation_allowed(state, connection, job['actor'], account_id, job['id'])
                archive = backup_engine.create_backup(
                    state, connection, account_id, actor=job['actor'],
                    scope=payload.get('scope', 'files'), note=payload.get('note', ''),
                )
            result = {'backup_id': archive['id'], 'archive_digest': archive['archive_digest']}
            if '_schedule' in payload:
                connection.execute('UPDATE backup_schedules SET last_backup_id=? WHERE account_id=?', (archive['id'], account_id))
            # Archive metadata and receipt commit together; retry must never
            # create a replacement if verification of a saved receipt fails.
            connection.execute('UPDATE durable_jobs SET result_json=? WHERE id=?',
                (json.dumps({**result, '_checkpoint': 'backup.create.v1'}), job['id']))
            renew_after_work(connection, job, runner.worker_id)
            return result

    def verify(job):
        with database() as connection:
            account_id, payload = authorize(connection, job, runner.worker_id)
            if not isinstance(payload.get('backup_id'), str):
                raise HTTPException(422, 'معرّف النسخة مطلوب')
            result = backup_engine.verify_backup(state, connection, account_id, payload['backup_id'], actor=job['actor'])
            renew_after_work(connection, job, runner.worker_id)
            return {'backup_id': result['archive']['id'], 'status': result['archive']['status']}

    runner.register('backup.create', create)
    runner.register('backup.verify', verify)
