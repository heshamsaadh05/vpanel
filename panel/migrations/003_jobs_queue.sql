CREATE TABLE durable_jobs (
    id TEXT PRIMARY KEY,
    job_type TEXT NOT NULL,
    resource_key TEXT NOT NULL,
    account_id TEXT REFERENCES accounts(id),
    actor TEXT NOT NULL,
    idempotency_key TEXT,
    payload_json TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    state TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    next_run_at INTEGER NOT NULL,
    lease_owner TEXT,
    lease_expires_at INTEGER,
    result_json TEXT,
    error_message TEXT,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    started_at INTEGER,
    finished_at INTEGER
);
CREATE UNIQUE INDEX durable_jobs_idempotency ON durable_jobs(idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX durable_jobs_poll ON durable_jobs(state, next_run_at, created);
CREATE INDEX durable_jobs_account ON durable_jobs(account_id, created DESC);

CREATE TABLE resource_locks (
    resource_key TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES durable_jobs(id),
    owner TEXT NOT NULL,
    acquired_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);

CREATE TABLE resource_states (
    resource_key TEXT PRIMARY KEY,
    resource_type TEXT NOT NULL,
    account_id TEXT REFERENCES accounts(id),
    desired_json TEXT NOT NULL,
    desired_digest TEXT NOT NULL,
    desired_version INTEGER NOT NULL DEFAULT 1,
    observed_json TEXT NOT NULL DEFAULT '{}',
    observed_digest TEXT NOT NULL,
    observed_version INTEGER NOT NULL DEFAULT 0,
    sync_status TEXT NOT NULL,
    last_job_id TEXT REFERENCES durable_jobs(id),
    last_error TEXT,
    updated INTEGER NOT NULL
);
CREATE INDEX resource_states_account ON resource_states(account_id, sync_status);
