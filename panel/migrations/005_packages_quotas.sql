CREATE TABLE hosting_packages (
    id TEXT PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    slug TEXT UNIQUE NOT NULL,
    disk_mb INTEGER NOT NULL,
    bandwidth_mb INTEGER NOT NULL,
    max_domains INTEGER NOT NULL,
    max_databases INTEGER NOT NULL,
    max_emails INTEGER NOT NULL,
    max_backups INTEGER NOT NULL,
    reseller_id TEXT REFERENCES users(id),
    active INTEGER NOT NULL DEFAULT 1,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);

CREATE TABLE reseller_allocations (
    reseller_id TEXT PRIMARY KEY REFERENCES users(id),
    max_accounts INTEGER NOT NULL,
    max_disk_mb INTEGER NOT NULL,
    max_bandwidth_mb INTEGER NOT NULL,
    accounts_used INTEGER NOT NULL DEFAULT 0,
    disk_mb_allocated INTEGER NOT NULL DEFAULT 0,
    bandwidth_mb_allocated INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    updated INTEGER NOT NULL
);

CREATE TABLE account_quotas (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id),
    package_id TEXT REFERENCES hosting_packages(id),
    reseller_id TEXT REFERENCES users(id),
    disk_mb_limit INTEGER NOT NULL,
    bandwidth_mb_limit INTEGER NOT NULL,
    max_domains INTEGER NOT NULL,
    max_databases INTEGER NOT NULL,
    max_emails INTEGER NOT NULL,
    max_backups INTEGER NOT NULL,
    disk_bytes_used INTEGER NOT NULL DEFAULT 0,
    domains_used INTEGER NOT NULL DEFAULT 1,
    databases_used INTEGER NOT NULL DEFAULT 0,
    emails_used INTEGER NOT NULL DEFAULT 0,
    backups_used INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL
);
CREATE INDEX account_quotas_reseller ON account_quotas(reseller_id);

CREATE TABLE scoped_tokens (
    id TEXT PRIMARY KEY,
    token_hash TEXT UNIQUE NOT NULL,
    user_id TEXT NOT NULL REFERENCES users(id),
    account_id TEXT REFERENCES accounts(id),
    name TEXT NOT NULL,
    scopes_json TEXT NOT NULL,
    expires INTEGER NOT NULL,
    revoked_at INTEGER,
    last_used_at INTEGER,
    created INTEGER NOT NULL
);
CREATE INDEX scoped_tokens_user ON scoped_tokens(user_id, created DESC);
