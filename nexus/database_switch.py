"""Move the workbench metadata to a fresh database, then publish the connection."""

import fcntl
import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from cryptography.fernet import Fernet
from fastapi import HTTPException

from nexus.database import connect_database, migrate_columns
from nexus.remote_database import current, ddl, remote


@contextmanager
def database_access(directory):
    with (directory / "database.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        yield lock


def reserve_migration(lock):
    # Only an authenticated administrator can acquire the exclusive lock.
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fcntl.flock(lock, fcntl.LOCK_SH)
        raise HTTPException(409, "DATABASE_BUSY") from None


def persist(directory, config):
    path = directory / "database.enc"
    if config.engine == "sqlite":
        path.unlink(missing_ok=True)
        return
    cipher = Fernet((directory / "settings.key").read_bytes())
    data = config.model_dump()
    data["password"] = config.password.get_secret_value()
    with NamedTemporaryFile(dir=directory, delete=False) as temp:
        temp.write(cipher.encrypt(json.dumps(data).encode()))
        temp.flush()
        os.fsync(temp.fileno())
    os.replace(temp.name, path)


def check_idle(db, *, migration=False):
    now = time.time()
    return not db.execute(
        "SELECT EXISTS(SELECT 1 FROM sessions WHERE expires>?) "
        "OR EXISTS(SELECT 1 FROM editor_presence p JOIN grants g ON g.id=p.grant_id "
        "WHERE p.last_seen>? AND g.revoked=0 AND p.paused=0) "
        "OR EXISTS(SELECT 1 FROM file_locks WHERE expires>?) "
        + (
            "OR EXISTS(SELECT 1 FROM files WHERE save_error IS NOT NULL AND save_error_at>?)"
            if migration
            else "OR EXISTS(SELECT 1 FROM files WHERE save_error IS NOT NULL)"
        ),
        (now, now - 150, now, now - 3600) if migration else (now, now - 150, now),
    ).fetchone()[0]


def check_empty(db):
    schema = "DATABASE()" if db.engine == "mysql" else "'public'"
    if db.execute(
        f"SELECT 1 FROM information_schema.tables WHERE table_schema={schema} LIMIT 1"
    ).fetchone():
        raise HTTPException(409, "DATABASE_NOT_EMPTY")


def blueprint():
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(Path(__file__).with_name("schema.sql").read_text())
        migrate_columns(db)
        return db.execute(
            "SELECT name,sql FROM sqlite_master WHERE sql IS NOT NULL "
            "AND name NOT LIKE 'sqlite_%' ORDER BY type DESC, name"
        ).fetchall()


def copy_tables(source, target, schema):
    for name, sql in schema:
        if not sql.startswith("CREATE TABLE"):
            continue
        order = "1,2" if name in {"blobs", "storage_cleanup", "request_buckets"} else "1"
        query = f"SELECT * FROM {name} ORDER BY {order} LIMIT 500 OFFSET ?"
        total = 0
        while batch := source.execute(query, (total,)).fetchmany(500):
            columns = list(batch[0].keys())
            fields = ",".join(columns)
            values = ",".join("?" for _ in columns)
            target.executemany(
                f"INSERT INTO {name} ({fields}) VALUES ({values})",
                [tuple(row[k] for k in columns) for row in batch],
            )
            total += len(batch)
        if target.execute("SELECT COUNT(*) FROM " + name).fetchone()[0] != total:
            raise RuntimeError("Incomplete database migration")


def snapshot(source, target):
    target.executescript(Path(__file__).with_name("schema.sql").read_text())
    migrate_columns(target)
    with target:
        copy_tables(source, target, blueprint())


def switch(directory, config):
    with closing(connect_database(directory)) as source:
        if not check_idle(source, migration=True):
            raise HTTPException(409, "DATABASE_IN_USE")
        if config.engine == "sqlite":
            if current(directory).engine == "sqlite":
                return
            with (
                TemporaryDirectory(dir=directory) as tmp,
                closing(sqlite3.connect(Path(tmp) / "snapshot")) as staged,
                closing(sqlite3.connect(directory / "service.sqlite3")) as local,
            ):
                snapshot(source, staged)
                staged.backup(local)
        else:
            with closing(remote(config)) as target, target:
                check_empty(target)
                schema = blueprint()
                for _, statement in schema:
                    target.execute(ddl(statement, config.engine))
                copy_tables(source, target, schema)
                if config.engine == "postgresql":
                    target.execute(
                        "SELECT setval('audit_events_id_seq', COALESCE(MAX(id),0)+1, false) "
                        "FROM audit_events"
                    )
        persist(directory, config)
