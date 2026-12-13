CREATE TABLE hosting_domains (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    domain TEXT UNIQUE NOT NULL,
    kind TEXT NOT NULL,
    docroot TEXT NOT NULL,
    redirect_url TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created INTEGER NOT NULL
);
CREATE INDEX hosting_domains_account ON hosting_domains(account_id, created DESC);

CREATE TABLE dns_records (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    domain TEXT NOT NULL,
    record_type TEXT NOT NULL,
    name TEXT NOT NULL,
    value TEXT NOT NULL,
    ttl INTEGER NOT NULL DEFAULT 3600,
    priority INTEGER NOT NULL DEFAULT 10,
    created INTEGER NOT NULL
);
CREATE INDEX dns_records_scope ON dns_records(account_id, domain);

CREATE TABLE domain_redirects (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    source_domain TEXT NOT NULL,
    source_path TEXT NOT NULL,
    target_url TEXT NOT NULL,
    status_code INTEGER NOT NULL DEFAULT 301,
    created INTEGER NOT NULL
);

CREATE TABLE hosting_databases (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    db_name TEXT UNIQUE NOT NULL,
    charset TEXT NOT NULL DEFAULT 'utf8mb4',
    created INTEGER NOT NULL
);

CREATE TABLE hosting_db_users (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    db_user TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    host TEXT NOT NULL DEFAULT 'localhost',
    created INTEGER NOT NULL
);

CREATE TABLE hosting_db_grants (
    db_id TEXT NOT NULL REFERENCES hosting_databases(id),
    user_id TEXT NOT NULL REFERENCES hosting_db_users(id),
    privileges TEXT NOT NULL DEFAULT 'ALL PRIVILEGES',
    created INTEGER NOT NULL,
    PRIMARY KEY(db_id, user_id)
);

CREATE TABLE mail_accounts (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    email TEXT UNIQUE NOT NULL,
    local_part TEXT NOT NULL,
    domain TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    quota_mb INTEGER NOT NULL DEFAULT 500,
    status TEXT NOT NULL DEFAULT 'active',
    created INTEGER NOT NULL
);

CREATE TABLE mail_forwarders (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    source_email TEXT NOT NULL,
    destination_email TEXT NOT NULL,
    created INTEGER NOT NULL
);

CREATE TABLE mail_autoresponders (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    email TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    updated INTEGER NOT NULL,
    UNIQUE(account_id, email)
);

CREATE TABLE mail_settings (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id),
    spam_filter INTEGER NOT NULL DEFAULT 1,
    spam_threshold INTEGER NOT NULL DEFAULT 5,
    catch_all_mode TEXT NOT NULL DEFAULT 'reject',
    catch_all_target TEXT NOT NULL DEFAULT '',
    dkim_enabled INTEGER NOT NULL DEFAULT 1,
    spf_policy TEXT NOT NULL DEFAULT 'v=spf1 +a +mx ~all',
    updated INTEGER NOT NULL
);

CREATE TABLE ssl_certificates (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    domain TEXT NOT NULL,
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    not_before INTEGER NOT NULL,
    not_after INTEGER NOT NULL,
    cert_pem TEXT NOT NULL,
    status TEXT NOT NULL,
    created INTEGER NOT NULL
);

CREATE TABLE ssh_keys (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    label TEXT NOT NULL,
    algorithm TEXT NOT NULL,
    public_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    created INTEGER NOT NULL
);

CREATE TABLE ip_blocks (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    cidr_or_ip TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created INTEGER NOT NULL,
    UNIQUE(account_id, cidr_or_ip)
);

CREATE TABLE directory_privacy (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    rel_path TEXT NOT NULL,
    realm TEXT NOT NULL,
    username TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    updated INTEGER NOT NULL,
    UNIQUE(account_id, rel_path)
);

CREATE TABLE php_configs (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id),
    php_version TEXT NOT NULL DEFAULT '8.2',
    memory_limit TEXT NOT NULL DEFAULT '256M',
    upload_max_filesize TEXT NOT NULL DEFAULT '64M',
    max_execution_time INTEGER NOT NULL DEFAULT 60,
    display_errors INTEGER NOT NULL DEFAULT 0,
    compression_gzip INTEGER NOT NULL DEFAULT 1,
    updated INTEGER NOT NULL
);

CREATE TABLE cron_jobs (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    schedule TEXT NOT NULL,
    command TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created INTEGER NOT NULL
);

CREATE TABLE ftp_accounts (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    username TEXT UNIQUE NOT NULL,
    rel_path TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    quota_mb INTEGER NOT NULL DEFAULT 1024,
    status TEXT NOT NULL DEFAULT 'active',
    created INTEGER NOT NULL
);

CREATE TABLE error_pages (
    account_id TEXT NOT NULL REFERENCES accounts(id),
    status_code INTEGER NOT NULL,
    rel_path TEXT NOT NULL,
    updated INTEGER NOT NULL,
    PRIMARY KEY(account_id, status_code)
);

CREATE TABLE hosting_preferences (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id),
    contact_email TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT 'ar',
    notify_backup INTEGER NOT NULL DEFAULT 1,
    updated INTEGER NOT NULL
);
