"""Durable SQLite job queue, exclusive resource leases, and desired/observed state tracking.

Designed as an isolated P0-A module: no OS/service execution assumptions on Windows,
safe concurrent claiming via SQLite BEGIN IMMEDIATE, lease expiration recovery, and
tenant-scoped API router ready to mount into FastAPI.
"""
import hashlib
import json
import re
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

MIGRATION_VERSION = '003_jobs_queue'
TERMINAL_JOB_STATES = ('succeeded', 'failed', 'rolled_back', 'cancelled')
ACTIVE_JOB_STATES = ('queued', 'running')
KEY_PATTERN = re.compile(r'^[a-zA-Z0-9][a-zA-Z0-9._:/-]{1,127}$')
TYPE_PATTERN = re.compile(r'^[a-z][a-z0-9_.-]{1,63}$')
MAX_PAYLOAD_BYTES = 256 * 1024


def clock() -> int:
    return int(time.time())


def canonical_json(data: Any) -> str:
    encoded = json.dumps(data if data is not None else {}, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    if len(encoded.encode('utf-8')) > MAX_PAYLOAD_BYTES:
        raise HTTPException(413, 'حجم بيانات المهمة يتجاوز الحد المسموح')
    return encoded


def payload_digest(serialized: str) -> str:
    return hashlib.sha256(serialized.encode('utf-8')).hexdigest()


def validate_resource_key(value: str) -> str:
    if not isinstance(value, str) or not KEY_PATTERN.fullmatch(value) or '..' in value or '//' in value:
        raise HTTPException(422, 'مفتاح المورد غير صالح')
    return value


def validate_job_type(value: str) -> str:
    if not isinstance(value, str) or not TYPE_PATTERN.fullmatch(value):
        raise HTTPException(422, 'نوع المهمة غير صالح')
    return value


def _audit(connection: sqlite3.Connection, actor: str, action: str, target: str, now: int) -> None:
    connection.execute(
        'INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)',
        (str(actor), action, str(target), now),
    )


def migrate(database: Callable[[], Any]) -> None:
    """Apply migration 003_jobs_queue idempotently."""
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


def _row_to_job(row: sqlite3.Row, deduplicated: bool = False) -> dict[str, Any]:
    item = dict(row)
    item['payload'] = json.loads(item.pop('payload_json'))
    raw_result = item.pop('result_json')
    item['result'] = None if raw_result is None else json.loads(raw_result)
    if deduplicated:
        item['deduplicated'] = True
    return item


def _row_to_state(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item['desired'] = json.loads(item.pop('desired_json'))
    item['observed'] = json.loads(item.pop('observed_json'))
    item['in_sync'] = item['desired_digest'] == item['observed_digest'] and item['sync_status'] == 'converged'
    return item


def enqueue_job(
    connection: sqlite3.Connection,
    job_type: str,
    resource_key: str,
    payload: Any,
    actor: str,
    account_id: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    max_attempts: int = 3,
    delay_seconds: int = 0,
    now: Optional[int] = None,
) -> dict[str, Any]:
    """Persist a queued job atomically inside the caller's BEGIN IMMEDIATE transaction."""
    job_type = validate_job_type(job_type)
    resource_key = validate_resource_key(resource_key)
    if max_attempts < 1 or max_attempts > 20:
        raise HTTPException(422, 'عدد المحاولات المسموح بين 1 و20')
    if delay_seconds < 0 or delay_seconds > 86400:
        raise HTTPException(422, 'مهلة التأخير غير صالحة')
    if idempotency_key is not None:
        idempotency_key = idempotency_key.strip()
        if not idempotency_key or len(idempotency_key) > 128:
            raise HTTPException(422, 'مفتاح التكرار غير صالح')

    serialized = canonical_json(payload)
    digest = payload_digest(serialized)
    ts = clock() if now is None else int(now)

    if idempotency_key is not None:
        existing = connection.execute(
            'SELECT * FROM durable_jobs WHERE idempotency_key=?', (idempotency_key,)
        ).fetchone()
        if existing is not None:
            if (
                existing['job_type'] == job_type
                and existing['resource_key'] == resource_key
                and existing['account_id'] == account_id
                and existing['payload_hash'] == digest
            ):
                return _row_to_job(existing, deduplicated=True)
            raise HTTPException(409, 'مفتاح التكرار مستخدم لطلب مختلف')

    job_id = secrets.token_hex(12)
    next_run = ts + int(delay_seconds)
    connection.execute(
        '''
        INSERT INTO durable_jobs(
            id, job_type, resource_key, account_id, actor, idempotency_key,
            payload_json, payload_hash, state, attempts, max_attempts, next_run_at,
            lease_owner, lease_expires_at, result_json, error_message,
            created, updated, started_at, finished_at
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL,NULL,?,?,NULL,NULL)
        ''',
        (
            job_id, job_type, resource_key, account_id, str(actor), idempotency_key,
            serialized, digest, 'queued', 0, int(max_attempts), next_run, ts, ts,
        ),
    )
    _audit(connection, actor, 'job.enqueue', f'{job_id}:{job_type}:{resource_key}', ts)
    row = connection.execute('SELECT * FROM durable_jobs WHERE id=?', (job_id,)).fetchone()
    return _row_to_job(row)


def reclaim_stale_leases(connection: sqlite3.Connection, now: Optional[int] = None) -> dict[str, int]:
    """Release expired resource locks and re-queue or fail orphaned running jobs."""
    ts = clock() if now is None else int(now)
    expired_locks = connection.execute(
        'SELECT resource_key, job_id FROM resource_locks WHERE expires_at <= ?', (ts,)
    ).fetchall()
    connection.execute('DELETE FROM resource_locks WHERE expires_at <= ?', (ts,))

    orphans = connection.execute(
        "SELECT * FROM durable_jobs WHERE state='running' AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?",
        (ts,),
    ).fetchall()
    requeued = 0
    failed = 0
    for row in orphans:
        connection.execute('DELETE FROM resource_locks WHERE job_id=?', (row['id'],))
        if row['attempts'] < row['max_attempts']:
            connection.execute(
                '''
                UPDATE durable_jobs
                SET state='queued', lease_owner=NULL, lease_expires_at=NULL,
                    next_run_at=?, error_message=?, updated=?
                WHERE id=?
                ''',
                (ts, 'انتهت مهلة القفل قبل الإكمال؛ أعيدت الجدولة', ts, row['id']),
            )
            _audit(connection, 'recovery', 'job.lease_requeued', row['id'], ts)
            requeued += 1
        else:
            connection.execute(
                '''
                UPDATE durable_jobs
                SET state='failed', lease_owner=NULL, lease_expires_at=NULL,
                    error_message=?, updated=?, finished_at=?
                WHERE id=?
                ''',
                ('تجاوزت المهمة الحد الأقصى للمحاولات بعد انتهاء مهلة القفل', ts, ts, row['id']),
            )
            connection.execute(
                '''
                UPDATE resource_states
                SET sync_status='failed', last_job_id=?, last_error=?, updated=?
                WHERE resource_key=?
                ''',
                (row['id'], 'تجاوزت المهمة الحد الأقصى للمحاولات بعد انتهاء مهلة القفل', ts, row['resource_key']),
            )
            _audit(connection, 'recovery', 'job.lease_failed', row['id'], ts)
            failed += 1
    return {'locks_released': len(expired_locks), 'requeued': requeued, 'failed': failed}


def claim_next_job(
    connection: sqlite3.Connection,
    worker_id: str,
    lease_seconds: int = 60,
    job_types: Optional[list[str]] = None,
    now: Optional[int] = None,
) -> Optional[dict[str, Any]]:
    """Atomically claim the oldest due queued job whose resource_key is unlocked."""
    if not worker_id or len(worker_id) > 64:
        raise HTTPException(422, 'معرّف العامل غير صالح')
    if lease_seconds < 1 or lease_seconds > 3600:
        raise HTTPException(422, 'مدة القفل غير صالحة')
    ts = clock() if now is None else int(now)
    reclaim_stale_leases(connection, now=ts)

    query = '''
        SELECT j.* FROM durable_jobs j
        LEFT JOIN resource_locks l ON l.resource_key = j.resource_key
        WHERE j.state = 'queued'
          AND j.next_run_at <= ?
          AND l.resource_key IS NULL
    '''
    params: list[Any] = [ts]
    if job_types:
        placeholders = ','.join('?' for _ in job_types)
        query += f' AND j.job_type IN ({placeholders})'
        params.extend(job_types)
    query += ' ORDER BY j.next_run_at ASC, j.created ASC, j.rowid ASC LIMIT 1'

    candidate = connection.execute(query, params).fetchone()
    if candidate is None:
        return None

    lease_expires = ts + int(lease_seconds)
    connection.execute(
        '''
        UPDATE durable_jobs
        SET state='running', attempts=attempts+1, lease_owner=?, lease_expires_at=?,
            started_at=COALESCE(started_at, ?), updated=?
        WHERE id=? AND state='queued'
        ''',
        (worker_id, lease_expires, ts, ts, candidate['id']),
    )
    connection.execute(
        'INSERT INTO resource_locks(resource_key, job_id, owner, acquired_at, expires_at) VALUES(?,?,?,?,?)',
        (candidate['resource_key'], candidate['id'], worker_id, ts, lease_expires),
    )
    _audit(connection, worker_id, 'job.claimed', candidate['id'], ts)
    claimed = connection.execute('SELECT * FROM durable_jobs WHERE id=?', (candidate['id'],)).fetchone()
    return _row_to_job(claimed)


def _assert_active_lease(
    connection: sqlite3.Connection, job_id: str, worker_id: str, ts: int
) -> sqlite3.Row:
    row = connection.execute('SELECT * FROM durable_jobs WHERE id=?', (job_id,)).fetchone()
    if row is None:
        raise HTTPException(404, 'المهمة غير موجودة')
    if row['state'] != 'running' or row['lease_owner'] != worker_id:
        raise HTTPException(409, 'فقد العامل ملكية القفل أو أن المهمة ليست قيد التشغيل')
    if row['lease_expires_at'] is not None and row['lease_expires_at'] <= ts:
        raise HTTPException(409, 'انتهت مهلة القفل لهذه المهمة')
    lock = connection.execute('SELECT * FROM resource_locks WHERE resource_key=?', (row['resource_key'],)).fetchone()
    if lock is None or lock['job_id'] != job_id or lock['owner'] != worker_id or lock['expires_at'] <= ts:
        raise HTTPException(409, 'قفل المورد غير مطابق أو منتهي الصلاحية')
    return row


def renew_lease(
    connection: sqlite3.Connection,
    job_id: str,
    worker_id: str,
    lease_seconds: int = 60,
    now: Optional[int] = None,
) -> dict[str, Any]:
    if lease_seconds < 1 or lease_seconds > 3600:
        raise HTTPException(422, 'مدة القفل غير صالحة')
    ts = clock() if now is None else int(now)
    row = _assert_active_lease(connection, job_id, worker_id, ts)
    new_expiry = ts + int(lease_seconds)
    connection.execute(
        'UPDATE durable_jobs SET lease_expires_at=?, updated=? WHERE id=?',
        (new_expiry, ts, job_id),
    )
    connection.execute(
        'UPDATE resource_locks SET expires_at=? WHERE resource_key=? AND job_id=?',
        (new_expiry, row['resource_key'], job_id),
    )
    return _row_to_job(connection.execute('SELECT * FROM durable_jobs WHERE id=?', (job_id,)).fetchone())


def complete_job(
    connection: sqlite3.Connection,
    job_id: str,
    worker_id: str,
    result: Any = None,
    observed_state: Any = None,
    now: Optional[int] = None,
) -> dict[str, Any]:
    ts = clock() if now is None else int(now)
    row = _assert_active_lease(connection, job_id, worker_id, ts)
    result_serialized = None if result is None else canonical_json(result)
    connection.execute(
        '''
        UPDATE durable_jobs
        SET state='succeeded', result_json=?, error_message=NULL,
            lease_owner=NULL, lease_expires_at=NULL, updated=?, finished_at=?
        WHERE id=?
        ''',
        (result_serialized, ts, ts, job_id),
    )
    connection.execute('DELETE FROM resource_locks WHERE resource_key=? AND job_id=?', (row['resource_key'], job_id))
    if observed_state is not None:
        record_observed_state(
            connection,
            row['resource_key'],
            observed_state,
            actor=worker_id,
            job_id=job_id,
            now=ts,
        )
    _audit(connection, worker_id, 'job.succeeded', job_id, ts)
    return _row_to_job(connection.execute('SELECT * FROM durable_jobs WHERE id=?', (job_id,)).fetchone())


def fail_job(
    connection: sqlite3.Connection,
    job_id: str,
    worker_id: str,
    error_message: str,
    retry_backoff_seconds: Optional[int] = None,
    rolled_back: bool = False,
    rollback_reason: Optional[str] = None,
    now: Optional[int] = None,
) -> dict[str, Any]:
    ts = clock() if now is None else int(now)
    row = _assert_active_lease(connection, job_id, worker_id, ts)
    connection.execute('DELETE FROM resource_locks WHERE resource_key=? AND job_id=?', (row['resource_key'], job_id))
    clean_error = str(error_message or 'فشل تنفيذ المهمة')[:500]

    if rolled_back:
        reason = str(rollback_reason or clean_error)[:500]
        connection.execute(
            '''
            UPDATE durable_jobs
            SET state='rolled_back', error_message=?, lease_owner=NULL, lease_expires_at=NULL,
                updated=?, finished_at=?
            WHERE id=?
            ''',
            (reason, ts, ts, job_id),
        )
        connection.execute(
            '''
            UPDATE resource_states
            SET sync_status='rolled_back', last_job_id=?, last_error=?, updated=?
            WHERE resource_key=?
            ''',
            (job_id, reason, ts, row['resource_key']),
        )
        _audit(connection, worker_id, 'job.rolled_back', job_id, ts)
    elif row['attempts'] < row['max_attempts']:
        backoff = int(retry_backoff_seconds) if retry_backoff_seconds is not None else min(300, 2 ** int(row['attempts']))
        backoff = max(0, min(86400, backoff))
        connection.execute(
            '''
            UPDATE durable_jobs
            SET state='queued', next_run_at=?, error_message=?,
                lease_owner=NULL, lease_expires_at=NULL, updated=?
            WHERE id=?
            ''',
            (ts + backoff, clean_error, ts, job_id),
        )
        _audit(connection, worker_id, 'job.retry_scheduled', job_id, ts)
    else:
        connection.execute(
            '''
            UPDATE durable_jobs
            SET state='failed', error_message=?, lease_owner=NULL, lease_expires_at=NULL,
                updated=?, finished_at=?
            WHERE id=?
            ''',
            (clean_error, ts, ts, job_id),
        )
        connection.execute(
            '''
            UPDATE resource_states
            SET sync_status='failed', last_job_id=?, last_error=?, updated=?
            WHERE resource_key=?
            ''',
            (job_id, clean_error, ts, row['resource_key']),
        )
        _audit(connection, worker_id, 'job.failed', job_id, ts)
    return _row_to_job(connection.execute('SELECT * FROM durable_jobs WHERE id=?', (job_id,)).fetchone())


def cancel_job(
    connection: sqlite3.Connection, job_id: str, actor: str, now: Optional[int] = None
) -> dict[str, Any]:
    ts = clock() if now is None else int(now)
    row = connection.execute('SELECT * FROM durable_jobs WHERE id=?', (job_id,)).fetchone()
    if row is None:
        raise HTTPException(404, 'المهمة غير موجودة')
    if row['state'] != 'queued':
        raise HTTPException(409, 'لا يمكن إلغاء مهمة ليست في قائمة الانتظار')
    connection.execute(
        "UPDATE durable_jobs SET state='cancelled', updated=?, finished_at=? WHERE id=?",
        (ts, ts, job_id),
    )
    _audit(connection, actor, 'job.cancelled', job_id, ts)
    return _row_to_job(connection.execute('SELECT * FROM durable_jobs WHERE id=?', (job_id,)).fetchone())


def set_desired_state(
    connection: sqlite3.Connection,
    resource_type: str,
    resource_key: str,
    desired: Any,
    actor: str,
    account_id: Optional[str] = None,
    enqueue_reconcile: bool = False,
    idempotency_key: Optional[str] = None,
    now: Optional[int] = None,
) -> dict[str, Any]:
    resource_type = validate_job_type(resource_type)
    resource_key = validate_resource_key(resource_key)
    desired_serialized = canonical_json(desired)
    desired_hash = payload_digest(desired_serialized)
    ts = clock() if now is None else int(now)

    existing = connection.execute(
        'SELECT * FROM resource_states WHERE resource_key=?', (resource_key,)
    ).fetchone()
    if existing is None:
        empty_digest = payload_digest('{}')
        sync_status = 'converged' if desired_hash == empty_digest else 'pending'
        connection.execute(
            '''
            INSERT INTO resource_states(
                resource_key, resource_type, account_id, desired_json, desired_digest, desired_version,
                observed_json, observed_digest, observed_version, sync_status, last_job_id, last_error, updated
            ) VALUES(?,?,?,?,?,1,'{}',?,0,?,NULL,NULL,?)
            ''',
            (resource_key, resource_type, account_id, desired_serialized, desired_hash, empty_digest, sync_status, ts),
        )
    else:
        if existing['account_id'] != account_id:
            raise HTTPException(404, 'المورد غير موجود')
        desired_version = existing['desired_version'] + (0 if existing['desired_digest'] == desired_hash else 1)
        if desired_hash == existing['observed_digest']:
            sync_status = 'converged'
        elif existing['observed_version'] == 0:
            sync_status = 'pending'
        else:
            sync_status = 'drifted'
        connection.execute(
            '''
            UPDATE resource_states
            SET resource_type=?, desired_json=?, desired_digest=?, desired_version=?,
                sync_status=?, last_error=CASE WHEN ?='converged' THEN NULL ELSE last_error END, updated=?
            WHERE resource_key=?
            ''',
            (resource_type, desired_serialized, desired_hash, desired_version, sync_status, sync_status, ts, resource_key),
        )

    job = None
    if enqueue_reconcile:
        job = enqueue_job(
            connection,
            job_type='state.reconcile',
            resource_key=resource_key,
            payload={'resource_type': resource_type, 'desired': json.loads(desired_serialized)},
            actor=actor,
            account_id=account_id,
            idempotency_key=idempotency_key,
            now=ts,
        )
        connection.execute(
            'UPDATE resource_states SET last_job_id=?, updated=? WHERE resource_key=?',
            (job['id'], ts, resource_key),
        )

    _audit(connection, actor, 'state.desired_set', resource_key, ts)
    state_row = _row_to_state(
        connection.execute('SELECT * FROM resource_states WHERE resource_key=?', (resource_key,)).fetchone()
    )
    return {'state': state_row, 'job': job}


def record_observed_state(
    connection: sqlite3.Connection,
    resource_key: str,
    observed: Any,
    actor: str = 'worker',
    job_id: Optional[str] = None,
    error_message: Optional[str] = None,
    now: Optional[int] = None,
) -> dict[str, Any]:
    resource_key = validate_resource_key(resource_key)
    row = connection.execute('SELECT * FROM resource_states WHERE resource_key=?', (resource_key,)).fetchone()
    if row is None:
        raise HTTPException(404, 'حالة المورد غير مسجلة')
    ts = clock() if now is None else int(now)
    observed_serialized = canonical_json(observed)
    observed_hash = payload_digest(observed_serialized)

    if error_message:
        sync_status = 'failed'
        last_error = str(error_message)[:500]
    elif observed_hash == row['desired_digest']:
        sync_status = 'converged'
        last_error = None
    else:
        sync_status = 'drifted'
        last_error = 'تباين بين الحالة المرغوبة والحالة المرصودة'

    connection.execute(
        '''
        UPDATE resource_states
        SET observed_json=?, observed_digest=?, observed_version=observed_version+1,
            sync_status=?, last_job_id=COALESCE(?, last_job_id), last_error=?, updated=?
        WHERE resource_key=?
        ''',
        (observed_serialized, observed_hash, sync_status, job_id, last_error, ts, resource_key),
    )
    _audit(connection, actor, 'state.observed_recorded', f'{resource_key}:{sync_status}', ts)
    return _row_to_state(
        connection.execute('SELECT * FROM resource_states WHERE resource_key=?', (resource_key,)).fetchone()
    )


def detect_drift(connection: sqlite3.Connection, account_id: Optional[str] = None) -> list[dict[str, Any]]:
    query = "SELECT * FROM resource_states WHERE (sync_status != 'converged' OR desired_digest != observed_digest)"
    params: list[Any] = []
    if account_id is not None:
        query += ' AND account_id=?'
        params.append(account_id)
    query += ' ORDER BY updated DESC'
    return [_row_to_state(r) for r in connection.execute(query, params).fetchall()]


class WorkerRunner:
    """In-process worker loop executing registered handlers with lease/rollback safety."""

    def __init__(self, database: Callable[[], Any], worker_id: str = 'worker-local'):
        self.database = database
        self.worker_id = worker_id
        self._handlers: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self._rollbacks: dict[str, Callable[[dict[str, Any], Exception], Any]] = {}

    def register(
        self,
        job_type: str,
        handler: Callable[[dict[str, Any]], Any],
        rollback: Optional[Callable[[dict[str, Any], Exception], Any]] = None,
    ) -> None:
        self._handlers[validate_job_type(job_type)] = handler
        if rollback is not None:
            self._rollbacks[job_type] = rollback

    def run_one(self, lease_seconds: int = 60, now_fn: Callable[[], int] = clock) -> Optional[dict[str, Any]]:
        now = int(now_fn())
        with self.database() as connection:
            job = claim_next_job(
                connection,
                self.worker_id,
                lease_seconds=lease_seconds,
                job_types=list(self._handlers.keys()) or None,
                now=now,
            )
        if job is None:
            return None

        handler = self._handlers.get(job['job_type'])
        if handler is None:
            with self.database() as connection:
                return fail_job(connection, job['id'], self.worker_id, 'لا يوجد منفّذ مسجل لنوع المهمة', now=int(now_fn()))

        try:
            outcome = handler(job)
            result = outcome.get('result') if isinstance(outcome, dict) and 'observed_state' in outcome else outcome
            observed = outcome.get('observed_state') if isinstance(outcome, dict) else None
            with self.database() as connection:
                return complete_job(
                    connection,
                    job['id'],
                    self.worker_id,
                    result=result,
                    observed_state=observed,
                    now=int(now_fn()),
                )
        except Exception as error:
            rollback_fn = self._rollbacks.get(job['job_type'])
            if rollback_fn is not None:
                try:
                    rollback_fn(job, error)
                    with self.database() as connection:
                        return fail_job(
                            connection,
                            job['id'],
                            self.worker_id,
                            str(error),
                            rolled_back=True,
                            rollback_reason=f'تم التراجع بعد الفشل: {error}',
                            now=int(now_fn()),
                        )
                except Exception as rollback_error:
                    with self.database() as connection:
                        return fail_job(
                            connection,
                            job['id'],
                            self.worker_id,
                            f'فشل التنفيذ والتراجع: {error} | {rollback_error}',
                            rolled_back=False,
                            now=int(now_fn()),
                        )
            with self.database() as connection:
                return fail_job(connection, job['id'], self.worker_id, str(error), now=int(now_fn()))


class EnqueueJobInput(BaseModel):
    job_type: str = Field(min_length=2, max_length=64)
    resource_key: str = Field(min_length=2, max_length=128)
    account_id: Optional[str] = Field(default=None, max_length=32)
    idempotency_key: Optional[str] = Field(default=None, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)
    max_attempts: int = Field(default=3, ge=1, le=20)
    delay_seconds: int = Field(default=0, ge=0, le=86400)


class DesiredStateInput(BaseModel):
    resource_type: str = Field(min_length=2, max_length=64)
    account_id: Optional[str] = Field(default=None, max_length=32)
    desired: dict[str, Any] = Field(default_factory=dict)
    enqueue_reconcile: bool = False
    idempotency_key: Optional[str] = Field(default=None, max_length=128)


def _authorize_account(connection: sqlite3.Connection, user: sqlite3.Row, account_id: Optional[str]) -> None:
    if account_id is None:
        if user['role'] != 'admin':
            raise HTTPException(403, 'صلاحية المسؤول مطلوبة لموارد النظام')
        return
    account = connection.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
    if account is None:
        raise HTTPException(404, 'الحساب غير موجود')
    if user['role'] != 'admin' and account['owner'] != user['id']:
        raise HTTPException(404, 'الحساب غير موجود')
    if account['status'] != 'active':
        raise HTTPException(409, 'الحساب معلّق؛ لا يمكن جدولة تغييرات عليه')


def build_router(
    database: Callable[[], Any],
    identity_fn: Callable[[Request, sqlite3.Connection], tuple[sqlite3.Row, sqlite3.Row]],
    csrf_fn: Callable[[Request, sqlite3.Row], None],
) -> APIRouter:
    """Create a tenant-isolated FastAPI router ready to include in app.py."""
    router = APIRouter(prefix='/api', tags=['jobs-and-state'])

    @router.get('/jobs')
    def list_jobs(request: Request, account_id: Optional[str] = None, state: Optional[str] = None):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            query = '''
                SELECT j.* FROM durable_jobs j
                LEFT JOIN accounts a ON a.id = j.account_id
                WHERE 1=1
            '''
            params: list[Any] = []
            if user['role'] != 'admin':
                query += ' AND j.account_id IS NOT NULL AND a.owner = ?'
                params.append(user['id'])
            if account_id is not None:
                if user['role'] != 'admin':
                    acct = connection.execute('SELECT owner FROM accounts WHERE id=?', (account_id,)).fetchone()
                    if acct is None or acct['owner'] != user['id']:
                        raise HTTPException(404, 'الحساب غير موجود')
                query += ' AND j.account_id = ?'
                params.append(account_id)
            if state is not None:
                query += ' AND j.state = ?'
                params.append(state)
            query += ' ORDER BY j.created DESC, j.rowid DESC LIMIT 100'
            return {'items': [_row_to_job(row) for row in connection.execute(query, params).fetchall()]}

    @router.post('/jobs')
    def create_job(request: Request, body: EnqueueJobInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, body.account_id)
            return enqueue_job(
                connection,
                job_type=body.job_type,
                resource_key=body.resource_key,
                payload=body.payload,
                actor=user['id'],
                account_id=body.account_id,
                idempotency_key=body.idempotency_key,
                max_attempts=body.max_attempts,
                delay_seconds=body.delay_seconds,
            )

    @router.get('/jobs/{job_id}')
    def get_job(request: Request, job_id: str):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            row = connection.execute(
                '''
                SELECT j.*, a.owner AS account_owner FROM durable_jobs j
                LEFT JOIN accounts a ON a.id = j.account_id
                WHERE j.id=?
                ''',
                (job_id,),
            ).fetchone()
            if row is None:
                raise HTTPException(404, 'المهمة غير موجودة')
            if user['role'] != 'admin' and (row['account_id'] is None or row['account_owner'] != user['id']):
                raise HTTPException(404, 'المهمة غير موجودة')
            job_row = connection.execute('SELECT * FROM durable_jobs WHERE id=?', (job_id,)).fetchone()
            return _row_to_job(job_row)

    @router.post('/jobs/{job_id}/cancel')
    def cancel_job_endpoint(request: Request, job_id: str):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            row = connection.execute(
                '''
                SELECT j.*, a.owner AS account_owner FROM durable_jobs j
                LEFT JOIN accounts a ON a.id = j.account_id
                WHERE j.id=?
                ''',
                (job_id,),
            ).fetchone()
            if row is None:
                raise HTTPException(404, 'المهمة غير موجودة')
            if user['role'] != 'admin' and (row['account_id'] is None or row['account_owner'] != user['id']):
                raise HTTPException(404, 'المهمة غير موجودة')
            return cancel_job(connection, job_id, actor=user['id'])

    @router.get('/resource-states')
    def list_states(request: Request, account_id: Optional[str] = None):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            query = '''
                SELECT s.* FROM resource_states s
                LEFT JOIN accounts a ON a.id = s.account_id
                WHERE 1=1
            '''
            params: list[Any] = []
            if user['role'] != 'admin':
                query += ' AND s.account_id IS NOT NULL AND a.owner = ?'
                params.append(user['id'])
            if account_id is not None:
                if user['role'] != 'admin':
                    acct = connection.execute('SELECT owner FROM accounts WHERE id=?', (account_id,)).fetchone()
                    if acct is None or acct['owner'] != user['id']:
                        raise HTTPException(404, 'الحساب غير موجود')
                query += ' AND s.account_id = ?'
                params.append(account_id)
            query += ' ORDER BY s.updated DESC'
            return {'items': [_row_to_state(row) for row in connection.execute(query, params).fetchall()]}

    @router.get('/resource-states/drift')
    def list_drift(request: Request, account_id: Optional[str] = None):
        with database() as connection:
            user, _ = identity_fn(request, connection)
            if user['role'] != 'admin':
                if account_id is None:
                    rows = connection.execute(
                        '''
                        SELECT s.* FROM resource_states s
                        JOIN accounts a ON a.id = s.account_id
                        WHERE a.owner = ? AND (s.sync_status != 'converged' OR s.desired_digest != s.observed_digest)
                        ORDER BY s.updated DESC
                        ''',
                        (user['id'],),
                    ).fetchall()
                    return {'items': [_row_to_state(r) for r in rows]}
                acct = connection.execute('SELECT owner FROM accounts WHERE id=?', (account_id,)).fetchone()
                if acct is None or acct['owner'] != user['id']:
                    raise HTTPException(404, 'الحساب غير موجود')
            return {'items': detect_drift(connection, account_id=account_id)}

    @router.put('/resource-states/{resource_key:path}')
    def put_desired_state(request: Request, resource_key: str, body: DesiredStateInput):
        with database() as connection:
            user, session = identity_fn(request, connection)
            csrf_fn(request, session)
            _authorize_account(connection, user, body.account_id)
            return set_desired_state(
                connection,
                resource_type=body.resource_type,
                resource_key=resource_key,
                desired=body.desired,
                actor=user['id'],
                account_id=body.account_id,
                enqueue_reconcile=body.enqueue_reconcile,
                idempotency_key=body.idempotency_key,
            )

    return router
