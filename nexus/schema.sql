CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS storage_profiles (
    id TEXT PRIMARY KEY, config TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS blobs (
    file_id TEXT NOT NULL, hash TEXT NOT NULL, object_key TEXT NOT NULL UNIQUE,
    profile_id TEXT, size INTEGER NOT NULL, PRIMARY KEY(file_id, hash));
CREATE TABLE IF NOT EXISTS storage_cleanup (
    object_key TEXT NOT NULL, profile_id TEXT NOT NULL, PRIMARY KEY(object_key, profile_id));
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS clients (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, key_hash TEXT NOT NULL,
    origins TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
    is_admin INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL,
    key_updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
    id TEXT PRIMARY KEY, tenant TEXT NOT NULL, name TEXT NOT NULL,
    original_hash TEXT NOT NULL, current_hash TEXT NOT NULL,
    saved_at REAL NOT NULL, save_count INTEGER NOT NULL DEFAULT 0,
    save_request_id TEXT,
    recent_save_ids TEXT NOT NULL DEFAULT '[]',
    storage_path TEXT NOT NULL DEFAULT '',
    editor_epoch INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS files_tenant ON files(tenant, saved_at);
CREATE TABLE IF NOT EXISTS file_versions (
    id TEXT PRIMARY KEY, file_id TEXT NOT NULL, hash TEXT NOT NULL,
    size INTEGER NOT NULL, saved_at REAL NOT NULL, user_id TEXT NOT NULL,
    user_name TEXT NOT NULL, source TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS versions_file ON file_versions(file_id, saved_at DESC);
CREATE INDEX IF NOT EXISTS versions_hash ON file_versions(hash);
CREATE TABLE IF NOT EXISTS request_buckets (
    client_id TEXT NOT NULL, bucket INTEGER NOT NULL, count INTEGER NOT NULL,
    PRIMARY KEY(client_id, bucket)
);
CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL,
    action TEXT NOT NULL, status INTEGER NOT NULL, request_id TEXT NOT NULL,
    client_id TEXT NOT NULL, actor TEXT NOT NULL, display_name TEXT NOT NULL,
    file_id TEXT NOT NULL, address TEXT NOT NULL, error TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_client ON audit_events(client_id, id DESC);
CREATE INDEX IF NOT EXISTS audit_time ON audit_events(created_at);
CREATE TABLE IF NOT EXISTS grants (
    id TEXT PRIMARY KEY, tenant TEXT NOT NULL, file_id TEXT NOT NULL,
    mode TEXT NOT NULL, user_id TEXT NOT NULL, user_name TEXT NOT NULL,
    expires REAL NOT NULL, ticket_hash TEXT UNIQUE, ticket_expires REAL NOT NULL,
    browser_hash TEXT UNIQUE, allow_download INTEGER NOT NULL,
    parent_origin TEXT NOT NULL, service_origin TEXT NOT NULL DEFAULT '',
    revoked INTEGER NOT NULL DEFAULT 0, nas_session TEXT
);
CREATE INDEX IF NOT EXISTS grants_file ON grants(file_id);
CREATE TABLE IF NOT EXISTS workspaces (
    token_hash TEXT PRIMARY KEY, tenant TEXT NOT NULL, expires REAL NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0, nas_credentials TEXT
);
CREATE TABLE IF NOT EXISTS admin_login_failures (
    address TEXT PRIMARY KEY, attempts INTEGER NOT NULL, expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY, grant_id TEXT NOT NULL, expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS editor_presence (
    grant_id TEXT PRIMARY KEY, last_activity REAL NOT NULL,
    last_seen REAL NOT NULL, dirty_at REAL NOT NULL,
    presenting INTEGER NOT NULL, paused INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS file_locks (
    file_id TEXT PRIMARY KEY, lock_id TEXT NOT NULL, expires REAL NOT NULL
);
