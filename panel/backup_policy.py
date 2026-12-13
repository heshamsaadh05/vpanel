"""Application composition for guarded backup creation and durable scheduling.

Approval context lives in the existing audit ledger, atomically with schedule
configuration. Missing/pruned approvals require explicit reapproval. No implicit
archive retention/deletion runs in this path.
"""
import hashlib
import json
import time

from fastapi import APIRouter, HTTPException, Request

from . import backup_engine, jobs_queue


def account_access(connection, actor_id, account_id, active=True):
    if not backup_engine.ACCOUNT_ID_RE.fullmatch(account_id):
        raise HTTPException(404, 'الحساب غير موجود')
    account = connection.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
    actor = connection.execute('SELECT role FROM users WHERE id=?', (actor_id,)).fetchone()
    if account is None or actor is None or (actor['role'] != 'admin' and account['owner'] != actor_id):
        raise HTTPException(404, 'الحساب غير موجود أو لم تعد تملك صلاحية الوصول')
    if active and account['status'] != 'active':
        raise HTTPException(409, 'الحساب معلّق؛ أوقف إنشاء النسخ')
    return account


def unlocked(connection, account_id, job_id=None):
    now = int(time.time())
    locks = connection.execute('''SELECT l.job_id FROM resource_locks l LEFT JOIN durable_jobs j ON j.id=l.job_id
            WHERE (l.resource_key=? OR j.account_id=?) AND l.expires_at>?''',
            ('account:' + account_id, account_id, now)).fetchall()
    if any(row['job_id'] != job_id for row in locks):
        raise HTTPException(409, 'توجد عملية نشطة على الحساب؛ أعد المحاولة بعد انتهائها')


def creation_allowed(state, connection, actor_id, account_id, job_id=None):
    account = account_access(connection, actor_id, account_id)
    unlocked(connection, account_id, job_id)
    from . import backup_review, worker_guard
    backup_review.safe_folder(state, account_id)
    worker_guard.reject_orphan_archives(state, connection, account_id)
    return account


def policy_hash(schedule):
    value = {key: schedule[key] for key in ('account_id', 'enabled', 'cadence_hours', 'retain_count', 'scope')}
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def approval_for(connection, account_id):
    prefix = account_id + '|'
    row = connection.execute('''SELECT id,actor,target FROM audit WHERE action='backup.schedule_authorized'
            AND substr(target,1,?)=? ORDER BY id DESC LIMIT 1''', (len(prefix), prefix)).fetchone()
    if row is None:
        raise HTTPException(409, 'تحتاج سياسة الجدولة إلى إعادة حفظ الموافقة')
    try:
        context = json.loads(row['target'][len(prefix):])
        if not isinstance(context, dict):
            raise ValueError('context')
    except (ValueError, TypeError):
        raise HTTPException(409, 'سياق الموافقة غير صالح؛ أعد حفظ الجدولة')
    return row, context


def check_schedule(connection, account_id, actor_id=None, scheduled=None):
    schedule = connection.execute('SELECT * FROM backup_schedules WHERE account_id=?', (account_id,)).fetchone()
    approval, context = approval_for(connection, account_id)
    account = account_access(connection, approval['actor'], account_id)
    if (schedule is None or not schedule['enabled'] or context.get('owner') != account['owner']
            or context.get('policy_hash') != policy_hash(schedule)):
        raise HTTPException(409, 'تغيّرت الملكية أو سياسة الجدولة؛ أعد حفظ الموافقة')
    if scheduled is not None:
        if (not isinstance(scheduled, dict) or actor_id != approval['actor'] or
                scheduled.get('approval_id') != approval['id'] or scheduled.get('owner') != context['owner']
                or scheduled.get('policy_hash') != context['policy_hash']):
            raise HTTPException(409, 'لم تعد المهمة المجدولة تطابق الموافقة الحالية')
    return schedule, approval, context


def enqueue_due(state, database, admin_id, limit=25):
    now = int(time.time())
    with database() as connection:
        due = connection.execute('''SELECT account_id FROM backup_schedules WHERE enabled=1 AND next_run_at<=?
                ORDER BY next_run_at,account_id LIMIT ?''', (now, limit + 1)).fetchall()
    queued, blocked = [], []
    for item in due[:limit]:
        account_id = item['account_id']
        try:
            with database() as connection:
                admin = connection.execute('SELECT role FROM users WHERE id=?', (admin_id,)).fetchone()
                if admin is None or admin['role'] != 'admin':
                    raise HTTPException(403, 'لم تعد صلاحية تشغيل الدورة متاحة')
                sched, approval, context = check_schedule(connection, account_id)
                # Another tick may have advanced the schedule since the initial scan.
                if sched['next_run_at'] > now:
                    continue
                creation_allowed(state, connection, approval['actor'], account_id)
                payload = {'scope': sched['scope'], 'note': 'scheduled', '_schedule': {
                    'approval_id': approval['id'], 'owner': context['owner'], 'policy_hash': context['policy_hash']}}
                job = jobs_queue.enqueue_job(connection, 'backup.create', 'account:' + account_id, payload,
                    actor=approval['actor'], account_id=account_id,
                    idempotency_key=f"schedule:{account_id}:{approval['id']}:{sched['next_run_at']}")
                if job['actor'] != approval['actor']:
                    raise HTTPException(409, 'هوية المهمة الموجودة لا تطابق الموافقة')
                connection.execute('UPDATE backup_schedules SET next_run_at=?,updated=? WHERE account_id=?',
                    (now + sched['cadence_hours'] * 3600, now, account_id))
                queued.append(job['id'])
        except HTTPException as error:
            # Deliberately omit raw file paths/payloads and isolate one blocked account.
            blocked.append({'account_id': account_id, 'status': error.status_code, 'reason': 'requires_review'})
    return {'queued': queued, 'blocked': blocked, 'created': [], 'pruned': [],
            'retention_applied': False, 'truncated': len(due) > limit}


def build_router(state, database, identity, runner):
    router = APIRouter(tags=['guarded-backup-policy'])

    @router.post('/api/accounts/{account_id}/backup-archives')
    def create_archive(account_id: str, request: Request, body: backup_engine.CreateBackupInput):
        with database() as connection:
            user = identity(request, connection)
            creation_allowed(state, connection, user['id'], account_id)
            return backup_engine.create_backup(state, connection, account_id, user['id'], scope=body.scope, note=body.note)

    @router.get('/api/accounts/{account_id}/backup-schedule')
    def get_schedule(account_id: str, request: Request):
        with database() as connection:
            user = identity(request, connection)
            account_access(connection, user['id'], account_id, active=False)
            row = connection.execute('SELECT * FROM backup_schedules WHERE account_id=?', (account_id,)).fetchone()
            result = dict(row) if row else {'account_id': account_id, 'enabled': 0, 'cadence_hours': 24, 'retain_count': 7, 'scope': 'files'}
            try:
                check_schedule(connection, account_id)
                result['authorization_state'] = 'approved'
            except HTTPException:
                result['authorization_state'] = 'disabled' if not result['enabled'] else 'needs_reapproval'
            result['execution_mode'] = 'manual_tick_durable_queue'
            result['retention_applied'] = False
            return result

    @router.post('/api/accounts/{account_id}/backup-archives/{backup_id}/restore')
    def restore_archive(account_id: str, backup_id: str, request: Request, body: backup_engine.RestoreBackupInput):
        with database() as connection:
            user = identity(request, connection)
            # Restore creates a safety archive too; do not bypass creation guards.
            creation_allowed(state, connection, user['id'], account_id)
            return backup_engine.restore_backup(state, connection, account_id, backup_id,
                actor=user['id'], confirm_domain=body.confirm_domain, mode=body.mode)

    @router.put('/api/accounts/{account_id}/backup-schedule')
    def save_schedule(account_id: str, request: Request, body: backup_engine.ScheduleInput):
        with database() as connection:
            user = identity(request, connection)
            account = account_access(connection, user['id'], account_id, active=body.enabled)
            result = backup_engine.configure_schedule(connection, account_id, user['id'],
                body.enabled, body.cadence_hours, body.retain_count, body.scope)
            context = {'owner': account['owner'], 'policy_hash': policy_hash(result)}
            connection.execute('INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)',
                (user['id'], 'backup.schedule_authorized', account_id + '|' + json.dumps(context, sort_keys=True), int(time.time())))
            return {**result, 'authorization_state': 'approved' if body.enabled else 'disabled', 'retention_applied': False}

    @router.post('/api/whm/run-worker')
    def run_cycle(request: Request):
        with database() as connection:
            user = identity(request, connection, admin=True)
            admin_id = user['id']
        schedules = enqueue_due(state, database, admin_id)
        processed = []
        for _ in range(10):
            with database() as connection:
                actor = connection.execute('SELECT role FROM users WHERE id=?', (admin_id,)).fetchone()
                if actor is None or actor['role'] != 'admin':
                    break
            done = runner.run_one()
            if done is None:
                break
            processed.append({key: done[key] for key in ('id', 'job_type', 'state')})
            if done['state'] == 'succeeded' and isinstance(done['payload'], dict) and '_schedule' in done['payload']:
                schedules['created'].append(done['result']['backup_id'])
        return {'schedules': schedules, 'jobs_processed': processed}

    return router


def without_routes(router, replacements):
    """Remove only explicitly replaced application endpoints before mounting.

    Fail closed if upstream route contracts drift; never leave duplicate handlers
    or change the standalone Antigravity module definitions.
    """
    found = set()
    kept = []
    for route in router.routes:
        matches = {(route.path, method) for method in (getattr(route, 'methods', None) or ())} & replacements
        if matches:
            if len(route.methods) != 1 or matches & found:
                raise RuntimeError('Backup route composition is ambiguous')
            found |= matches
        else:
            kept.append(route)
    if found != replacements:
        raise RuntimeError('Backup route contract changed; review composition')
    router.routes[:] = kept
    return router
