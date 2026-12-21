"""Read-only service status and bounded background housekeeping."""

import shutil
import time
from contextlib import closing

from nexus import documents, limits, nas, nas_temp, remote_temp
from nexus.object_store import ObjectStore


def snapshot(database, storage):
    now = time.time()
    with closing(database()) as db:
        settings = storage.settings.general(db)
        active = db.execute(
            "SELECT COUNT(DISTINCT grants.id), COUNT(DISTINCT grants.file_id) FROM sessions "
            "JOIN grants ON sessions.grant_id=grants.id WHERE grants.revoked=0 AND "
            "grants.expires>? "
            "AND sessions.expires>? AND sessions.last_seen>?",
            (now, now, now - 120),
        ).fetchone()
        return {
            "files": db.execute(
                "SELECT COUNT(*) FROM files WHERE deleted_at IS NULL "
                "AND kind NOT IN ('storage-preview','nas')"
            ).fetchone()[0],
            "trashed": db.execute(
                "SELECT COUNT(*) FROM files WHERE deleted_at IS NOT NULL"
            ).fetchone()[0],
            "historyVersions": db.execute("SELECT COUNT(*) FROM file_versions").fetchone()[0],
            "storedObjects": db.execute("SELECT COUNT(*) FROM blobs").fetchone()[0],
            "storageBytes": db.execute("SELECT COALESCE(SUM(size),0) FROM blobs").fetchone()[0],
            "saveErrors": db.execute(
                "SELECT COUNT(*) FROM files WHERE deleted_at IS NULL AND save_error IS NOT NULL"
            ).fetchone()[0],
            "activeSessions": active[0],
            "activeDocuments": active[1],
            "reservedSessions": len(limits.occupied(db)),
            "capacity": {
                "sessions": settings["maxConnections"],
                "documents": settings["maxDocuments"],
                "perDocument": settings["maxDocumentSessions"],
            },
            "diskFreeBytes": shutil.disk_usage(storage.directory).free,
            "checkedAt": now,
        }


def storage_health(storage):
    with closing(storage.database()) as db:
        profile = storage.profiles.active_profile(db)
        config = storage.profiles.profile(profile, db) if profile else None
    if config:
        ObjectStore(config, probe=True).list_objects()
    else:
        (storage.directory / "documents").stat()
    return {"status": "ok", "provider": config["provider"] if config else "local"}


def nas_health(runtime):
    config = nas.saved_connection(runtime)
    if not config or config.get("personalOnly"):
        return None
    if config.get("protocol", "webdav") == "webdav":
        nas.listing(config, "")
        if config.get("tempFolder") and not remote_temp.dav_owned(config):
            return {"status": "unavailable"}
    else:
        with nas.shares().access(config, "") as share:
            next(iter(share.entries()), None)
            if config.get("tempFolder"):
                nas_temp.directories(share, config)
    return {"status": "ok"}


def touch(database, grant_id):
    now = time.time()
    lease = (grant_id, now - 30, now - limits.SESSION_IDLE_SECONDS)
    with closing(database()) as db, db:
        # Even an UPDATE matching no rows takes the SQLite writer lock.
        if db.execute(
            "SELECT 1 FROM sessions WHERE grant_id=? AND last_seen<? AND last_seen>?", lease
        ).fetchone():
            db.execute(
                "UPDATE sessions SET last_seen=? WHERE grant_id=? AND last_seen<? AND last_seen>?",
                (now, *lease),
            )


def housekeeping(database, storage, forget_file, audit):
    now = time.time()
    settings = storage.settings.general()
    with closing(database()) as db:
        expired = [
            row[0]
            for row in db.execute(
                "SELECT id FROM files WHERE deleted_at IS NOT NULL AND deleted_at<?",
                (now - settings["trashRetentionDays"] * 86400,),
            )
        ]
    for file_id in expired:
        with storage.locks.hold(f"file:{file_id}"), closing(database()) as db, db:
            row = db.execute(
                "SELECT tenant, name, deleted_at FROM files WHERE id=?", (file_id,)
            ).fetchone()
            if (
                row is None
                or row["deleted_at"] is None
                or row["deleted_at"] >= now - settings["trashRetentionDays"] * 86400
            ):
                continue
            forget_file(db, file_id)
        audit.record(
            action="purge_expired_file",
            status=204,
            request_id="",
            client_id=row["tenant"],
            actor="system",
            display_name="系统",
            file_id=file_id,
            file_name=row["name"],
        )
    with closing(database()) as db, db:
        db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
        db.execute("DELETE FROM share_links WHERE expires<=?", (now,))
        db.execute("DELETE FROM workspaces WHERE expires<=?", (now,))
        db.execute("DELETE FROM file_locks WHERE expires<=?", (now,))
        db.execute("DELETE FROM admin_login_failures WHERE expires<=?", (now,))
        db.execute(
            "DELETE FROM audit_events WHERE created_at<?",
            (now - settings["auditRetentionDays"] * 86400,),
        )
        db.execute("DELETE FROM request_buckets WHERE bucket<?", (int(now // 60) - 1,))
        previews = db.execute(
            "SELECT files.id FROM files WHERE kind='storage-preview' AND NOT EXISTS "
            "(SELECT 1 FROM grants WHERE grants.file_id=files.id AND grants.expires>? "
            "AND grants.revoked=0)",
            (now,),
        ).fetchall()
        for row in previews:
            forget_file(db, row[0])
    with closing(database()) as db:
        files = [
            row[0]
            for row in db.execute(
                "SELECT file_id FROM file_versions WHERE source!='original' "
                "GROUP BY file_id HAVING COUNT(*)>?",
                (settings["versionRetention"] - 1,),
            )
        ]
    for file_id in files:
        with storage.locks.hold(f"file:{file_id}"), closing(database()) as db, db:
            documents.trim_history(db, file_id, settings["versionRetention"])
    storage.collect()
