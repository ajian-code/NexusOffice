"""Workbench connections and SQLite schema initialization."""

import sqlite3
from contextlib import closing
from pathlib import Path

from nexus.locking import ResourceLocks
from nexus.remote_database import Database, current, ddl, remote


def connect_database(data_dir: Path) -> sqlite3.Connection | Database:
    if (data_dir / "database.enc").exists():
        return remote(current(data_dir))
    connection = sqlite3.connect(data_dir / "service.sqlite3", timeout=15)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    if (data_dir / "database.enc").exists():
        with (
            ResourceLocks(data_dir / "locks").hold("schema"),
            closing(connect_database(data_dir)) as db,
            db,
        ):
            migrate_columns(db)
        return
    with (
        ResourceLocks(data_dir / "locks").hold("schema"),
        closing(connect_database(data_dir)) as db,
    ):
        columns = column_names(db, "blobs")
        if columns and not {"file_id", "object_key"} <= columns:
            raise RuntimeError(
                "Unsupported storage layout: use a new DATA_DIR / Docker data volume. "
                "Legacy data is not migrated or deleted."
            )
        db.executescript(Path(__file__).with_name("schema.sql").read_text())
        migrate_columns(db)
        db.commit()
    (data_dir / "documents").mkdir(exist_ok=True)


def column_names(db, table):
    if isinstance(db, Database):
        return set(db.execute(f"SELECT * FROM {table} LIMIT 0").names)
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def migrate_columns(db):
    shares = (
        "CREATE TABLE IF NOT EXISTS share_links ("
        "id TEXT PRIMARY KEY, file_id TEXT NOT NULL, owner_id TEXT NOT NULL, "
        "token_hash TEXT UNIQUE NOT NULL, encrypted_token TEXT NOT NULL, "
        "audience TEXT NOT NULL, mode TEXT NOT NULL, allow_download INTEGER NOT NULL, "
        "allow_copy INTEGER NOT NULL, password_hash TEXT, expires REAL, nas_session TEXT)"
    )
    db.execute(ddl(shares, db.engine) if isinstance(db, Database) else shares)
    if "share_id" not in column_names(db, "grants"):
        db.execute("ALTER TABLE grants ADD COLUMN share_id TEXT")
    if "allow_copy" not in column_names(db, "grants"):
        db.execute("ALTER TABLE grants ADD COLUMN allow_copy INTEGER")
    if "nas_credentials" not in column_names(db, "workspaces"):
        db.execute("ALTER TABLE workspaces ADD COLUMN nas_credentials TEXT")
    if "nas_session" not in column_names(db, "grants"):
        db.execute("ALTER TABLE grants ADD COLUMN nas_session TEXT")
    if "is_admin" not in column_names(db, "workspaces"):
        db.execute("ALTER TABLE workspaces ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
    if "file_origins" not in column_names(db, "clients"):
        db.execute("ALTER TABLE clients ADD COLUMN file_origins TEXT NOT NULL DEFAULT '[]'")
    client_columns = column_names(db, "clients")
    for column, definition in (
        ("max_files", "INTEGER NOT NULL DEFAULT 0"),
        ("max_storage_mb", "INTEGER NOT NULL DEFAULT 0"),
        ("max_sessions", "INTEGER NOT NULL DEFAULT 0"),
        ("requests_per_minute", "INTEGER NOT NULL DEFAULT 600"),
        ("last_used_at", "REAL"),
    ):
        if column not in client_columns:
            db.execute(f"ALTER TABLE clients ADD COLUMN {column} {definition}")
    if "last_seen" not in column_names(db, "sessions"):
        db.execute("ALTER TABLE sessions ADD COLUMN last_seen REAL NOT NULL DEFAULT 0")
    if "load_error" not in column_names(db, "sessions"):
        db.execute("ALTER TABLE sessions ADD COLUMN load_error TEXT")
    columns = column_names(db, "files")
    for column, definition in (
        ("size", "INTEGER NOT NULL DEFAULT 0"),
        ("created_at", "REAL NOT NULL DEFAULT 0"),
        ("deleted_at", "REAL"),
        ("kind", "TEXT NOT NULL DEFAULT 'managed'"),
        ("external_id", "TEXT"),
        ("external_config", "TEXT"),
        ("save_error", "TEXT"),
        ("save_error_at", "REAL NOT NULL DEFAULT 0"),
        ("save_request_id", "TEXT"),
        ("recent_save_ids", "TEXT NOT NULL DEFAULT '[]'"),
        ("editor_epoch", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if column not in columns:
            db.execute(f"ALTER TABLE files ADD COLUMN {column} {definition}")
    # Keep existing WebDAV credentials, file IDs and outstanding grants intact.
    if db.execute("SELECT 1 FROM settings WHERE name='synology'").fetchone():
        db.execute("UPDATE settings SET name='nas' WHERE name='synology'")
        db.execute("UPDATE files SET kind='nas' WHERE kind='synology'")
    if "backend_issued" not in column_names(db, "grants"):
        db.execute("ALTER TABLE grants ADD COLUMN backend_issued INTEGER NOT NULL DEFAULT 0")
        # Old grants have no verifiable issuer. External editors must reauthorize once.
        db.execute(
            "UPDATE grants SET revoked=1, ticket_hash=NULL, browser_hash=NULL "
            "WHERE mode='edit' AND file_id IN (SELECT id FROM files WHERE kind='external')"
        )
    if "service_origin" not in column_names(db, "grants"):
        db.execute("ALTER TABLE grants ADD COLUMN service_origin TEXT NOT NULL DEFAULT ''")
    audit_columns = column_names(db, "audit_events")
    for column in ("file_name", "mode", "grant_id"):
        if column not in audit_columns:
            db.execute(f"ALTER TABLE audit_events ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    if isinstance(db, Database):
        return  # External databases get all indexes when the schema is created.
    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS files_external ON files(tenant, external_id) "
        "WHERE kind='external'"
    )
    db.execute("CREATE INDEX IF NOT EXISTS files_original ON files(kind, original_hash)")
    db.execute("CREATE INDEX IF NOT EXISTS files_current ON files(kind, current_hash)")
