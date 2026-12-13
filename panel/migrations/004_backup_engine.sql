CREATE TABLE backup_archives (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    scope TEXT NOT NULL,
    components_json TEXT NOT NULL,
    archive_path TEXT NOT NULL,
    manifest_digest TEXT NOT NULL,
    archive_digest TEXT NOT NULL,
    file_count INTEGER NOT NULL,
    total_bytes INTEGER NOT NULL,
    archive_bytes INTEGER NOT NULL,
    status TEXT NOT NULL,
    actor TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created INTEGER NOT NULL,
    verified_at INTEGER
);
CREATE INDEX backup_archives_account ON backup_archives(account_id, created DESC);

CREATE TABLE backup_schedules (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id),
    enabled INTEGER NOT NULL DEFAULT 0,
    cadence_hours INTEGER NOT NULL DEFAULT 24,
    retain_count INTEGER NOT NULL DEFAULT 7,
    scope TEXT NOT NULL DEFAULT 'files',
    next_run_at INTEGER NOT NULL,
    last_backup_id TEXT REFERENCES backup_archives(id),
    updated INTEGER NOT NULL
);

CREATE TABLE backup_restores (
    id TEXT PRIMARY KEY,
    backup_id TEXT NOT NULL REFERENCES backup_archives(id),
    account_id TEXT NOT NULL REFERENCES accounts(id),
    pre_restore_backup_id TEXT REFERENCES backup_archives(id),
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    restored_files INTEGER NOT NULL,
    actor TEXT NOT NULL,
    error_message TEXT,
    created INTEGER NOT NULL,
    finished_at INTEGER
);
CREATE INDEX backup_restores_account ON backup_restores(account_id, created DESC);
