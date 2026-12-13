CREATE TABLE file_revisions (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    path TEXT NOT NULL,
    before_hash TEXT NOT NULL,
    after_hash TEXT NOT NULL,
    before_bytes INTEGER NOT NULL,
    after_bytes INTEGER NOT NULL,
    actor TEXT NOT NULL REFERENCES users(id),
    action TEXT NOT NULL,
    created INTEGER NOT NULL
);
CREATE INDEX file_revisions_scope ON file_revisions(account_id, path, created DESC);
