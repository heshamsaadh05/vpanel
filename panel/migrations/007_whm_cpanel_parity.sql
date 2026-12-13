CREATE TABLE git_repos (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    name TEXT NOT NULL,
    repo_url TEXT NOT NULL,
    branch TEXT NOT NULL DEFAULT 'main',
    deploy_path TEXT NOT NULL,
    last_commit TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ready',
    created INTEGER NOT NULL
);

CREATE TABLE ddns_tokens (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    hostname TEXT UNIQUE NOT NULL,
    token_hash TEXT UNIQUE NOT NULL,
    last_ip TEXT NOT NULL DEFAULT '',
    last_updated INTEGER,
    created INTEGER NOT NULL
);

CREATE TABLE wordpress_sites (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    domain TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    site_title TEXT NOT NULL,
    admin_email TEXT NOT NULL,
    wp_debug INTEGER NOT NULL DEFAULT 0,
    maintenance_mode INTEGER NOT NULL DEFAULT 0,
    version TEXT NOT NULL DEFAULT '6.7',
    updated INTEGER NOT NULL,
    UNIQUE(account_id, rel_path)
);

CREATE TABLE mail_lists (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    list_name TEXT NOT NULL,
    domain TEXT NOT NULL,
    members_json TEXT NOT NULL DEFAULT '[]',
    created INTEGER NOT NULL,
    UNIQUE(account_id, list_name, domain)
);

CREATE TABLE mail_filters (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    scope TEXT NOT NULL,
    target_email TEXT NOT NULL DEFAULT '',
    rule_name TEXT NOT NULL,
    match_field TEXT NOT NULL,
    match_op TEXT NOT NULL,
    match_value TEXT NOT NULL,
    action TEXT NOT NULL,
    created INTEGER NOT NULL
);

CREATE TABLE mail_delivery_logs (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    sender TEXT NOT NULL,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT NOT NULL,
    created INTEGER NOT NULL
);

CREATE TABLE mail_pgp_keys (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    email TEXT NOT NULL,
    key_id TEXT NOT NULL,
    public_key_armored TEXT NOT NULL,
    created INTEGER NOT NULL
);

CREATE TABLE mail_boxtrapper (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id),
    enabled INTEGER NOT NULL DEFAULT 0,
    whitelist_json TEXT NOT NULL DEFAULT '[]',
    updated INTEGER NOT NULL
);

CREATE TABLE hotlink_rules (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id),
    enabled INTEGER NOT NULL DEFAULT 0,
    allowed_domains_json TEXT NOT NULL DEFAULT '[]',
    extensions TEXT NOT NULL DEFAULT 'jpg,jpeg,png,gif,webp,svg,mp4',
    allow_direct INTEGER NOT NULL DEFAULT 1,
    updated INTEGER NOT NULL
);

CREATE TABLE waf_settings (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id),
    mode TEXT NOT NULL DEFAULT 'on',
    paranoia_level INTEGER NOT NULL DEFAULT 1,
    disabled_rules_json TEXT NOT NULL DEFAULT '[]',
    updated INTEGER NOT NULL
);

CREATE TABLE app_deployments (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    name TEXT NOT NULL,
    runtime TEXT NOT NULL,
    app_root TEXT NOT NULL,
    startup_file TEXT NOT NULL,
    domain TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'configured',
    created INTEGER NOT NULL
);

CREATE TABLE runtime_packages (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    ecosystem TEXT NOT NULL,
    package_name TEXT NOT NULL,
    version TEXT NOT NULL DEFAULT 'latest',
    created INTEGER NOT NULL,
    UNIQUE(account_id, ecosystem, package_name)
);

CREATE TABLE apache_indexes (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    rel_path TEXT NOT NULL,
    index_type TEXT NOT NULL,
    updated INTEGER NOT NULL,
    UNIQUE(account_id, rel_path)
);

CREATE TABLE apache_handlers (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    extension TEXT NOT NULL,
    handler TEXT NOT NULL,
    created INTEGER NOT NULL,
    UNIQUE(account_id, extension)
);

CREATE TABLE mime_types (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    extension TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    created INTEGER NOT NULL,
    UNIQUE(account_id, extension)
);

CREATE TABLE account_subusers (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    username TEXT NOT NULL,
    email TEXT NOT NULL,
    role_label TEXT NOT NULL DEFAULT 'member',
    services_json TEXT NOT NULL DEFAULT '["files"]',
    password_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created INTEGER NOT NULL,
    UNIQUE(account_id, username)
);

CREATE TABLE metrics_config (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id),
    awstats_enabled INTEGER NOT NULL DEFAULT 1,
    webalizer_enabled INTEGER NOT NULL DEFAULT 1,
    analog_enabled INTEGER NOT NULL DEFAULT 0,
    retention_days INTEGER NOT NULL DEFAULT 30,
    updated INTEGER NOT NULL
);

CREATE TABLE whm_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated INTEGER NOT NULL
);

CREATE TABLE server_ips (
    id TEXT PRIMARY KEY,
    ip_address TEXT UNIQUE NOT NULL,
    netmask TEXT NOT NULL DEFAULT '255.255.255.0',
    interface_name TEXT NOT NULL DEFAULT 'eth0',
    kind TEXT NOT NULL DEFAULT 'shared',
    notes TEXT NOT NULL DEFAULT '',
    created INTEGER NOT NULL
);

CREATE TABLE dns_cluster_nodes (
    id TEXT PRIMARY KEY,
    hostname TEXT UNIQUE NOT NULL,
    ip_address TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'synchronize',
    status TEXT NOT NULL DEFAULT 'online',
    created INTEGER NOT NULL
);
