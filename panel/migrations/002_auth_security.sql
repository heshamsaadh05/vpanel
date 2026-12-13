ALTER TABLE sessions ADD COLUMN public_id TEXT;
ALTER TABLE sessions ADD COLUMN created INTEGER NOT NULL DEFAULT 0;
ALTER TABLE sessions ADD COLUMN last_seen INTEGER NOT NULL DEFAULT 0;
ALTER TABLE sessions ADD COLUMN device TEXT NOT NULL DEFAULT '';
CREATE UNIQUE INDEX session_public_ids ON sessions(public_id);
CREATE TABLE user_mfa (
    user_id TEXT PRIMARY KEY REFERENCES users(id),
    secret_enc TEXT,
    pending_enc TEXT,
    pending_until INTEGER NOT NULL DEFAULT 0,
    pending_session TEXT,
    last_step INTEGER NOT NULL DEFAULT -1,
    enabled_at INTEGER
);
CREATE TABLE mfa_recovery_codes (
    user_id TEXT NOT NULL REFERENCES users(id),
    digest TEXT NOT NULL,
    used_at INTEGER,
    PRIMARY KEY(user_id,digest)
);
CREATE TABLE auth_challenges (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    expires INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    address TEXT NOT NULL,
    prior_session TEXT NOT NULL
);
CREATE INDEX auth_challenge_expiry ON auth_challenges(expires);
