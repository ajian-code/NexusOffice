"""Caller resource budgets, enforced atomically with document metadata."""

import time
from contextlib import closing

from fastapi import HTTPException

MAX_CONNECTIONS = 20
MAX_DOCUMENTS = 10
SESSION_IDLE_SECONDS = 120


def occupied(db):
    """Include short launch reservations so concurrent grants cannot oversubscribe."""
    now = time.time()
    return db.execute(
        "SELECT id, tenant, file_id FROM grants WHERE revoked=0 AND expires>? AND "
        "(ticket_expires>? OR EXISTS (SELECT 1 FROM sessions WHERE grant_id=grants.id "
        "AND expires>? AND last_seen>?))",
        (now, now, now, now - SESSION_IDLE_SECONDS),
    ).fetchall()


def document_capacity(db, file_id, maximum):
    return {
        "connections": sum(row["file_id"] == file_id for row in occupied(db)),
        "limit": maximum,
    }


def usage(db, client_id):
    files = db.execute(
        "SELECT COUNT(*) FROM files WHERE tenant=? AND deleted_at IS NULL "
        "AND kind!='storage-preview'",
        (client_id,),
    ).fetchone()[0]
    content = db.execute(
        "SELECT COALESCE(SUM(blobs.size),0) FROM blobs JOIN files ON files.id=blobs.file_id "
        "WHERE files.tenant=? AND files.kind='managed' AND (blobs.hash=files.original_hash "
        "OR blobs.hash=files.current_hash OR EXISTS (SELECT 1 FROM file_versions "
        "WHERE file_versions.file_id=files.id AND file_versions.hash=blobs.hash))",
        (client_id,),
    ).fetchone()[0]
    sessions = db.execute(
        "SELECT COUNT(DISTINCT grants.id) FROM sessions JOIN grants ON sessions.grant_id=grants.id "
        "WHERE grants.tenant=? AND sessions.expires>? AND grants.expires>? AND grants.revoked=0 "
        "AND sessions.last_seen>?",
        (client_id, time.time(), time.time(), time.time() - 120),
    ).fetchone()[0]
    return {"files": files, "storageBytes": content, "sessions": sessions}


def check_file_count(db, client_id):
    maximum = db.execute("SELECT max_files FROM clients WHERE id=?", (client_id,)).fetchone()[0]
    if maximum and usage(db, client_id)["files"] >= maximum:
        raise HTTPException(409, "FILE_QUOTA_EXCEEDED")


def check_storage(db, client_id):
    maximum = db.execute("SELECT max_storage_mb FROM clients WHERE id=?", (client_id,)).fetchone()[
        0
    ]
    if maximum and usage(db, client_id)["storageBytes"] > maximum * 1024 * 1024:
        raise HTTPException(409, "STORAGE_QUOTA_EXCEEDED")


def check_sessions(db, client_id, grant_id, file_id, document_limit=5):
    active = occupied(db)
    others = [row for row in active if row["id"] != grant_id]
    if len(others) >= MAX_CONNECTIONS or (
        file_id not in {row["file_id"] for row in others}
        and len({row["file_id"] for row in others}) >= MAX_DOCUMENTS
    ):
        raise HTTPException(503, "EDITOR_CAPACITY_EXCEEDED", headers={"Retry-After": "15"})
    if sum(row["file_id"] == file_id for row in others) >= document_limit:
        raise HTTPException(429, "DOCUMENT_CAPACITY_EXCEEDED", headers={"Retry-After": "15"})
    maximum = db.execute("SELECT max_sessions FROM clients WHERE id=?", (client_id,)).fetchone()[0]
    own = sum(row["tenant"] == client_id for row in others)
    if maximum and own >= maximum:
        raise HTTPException(429, "SESSION_QUOTA_EXCEEDED", headers={"Retry-After": "15"})


def charge_request(database, client_id):
    now = time.time()
    bucket = int(now // 60)
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        maximum = db.execute(
            "SELECT requests_per_minute FROM clients WHERE id=?", (client_id,)
        ).fetchone()[0]
        if maximum:
            row = db.execute(
                "SELECT count FROM request_buckets WHERE client_id=? AND bucket=?",
                (client_id, bucket),
            ).fetchone()
            if row and row[0] >= maximum:
                raise HTTPException(
                    429, "REQUEST_RATE_LIMITED", headers={"Retry-After": str(60 - int(now) % 60)}
                )
            db.execute(
                "INSERT INTO request_buckets VALUES (?, ?, 1) ON CONFLICT(client_id,bucket) "
                "DO UPDATE SET count=count+1",
                (client_id, bucket),
            )
        db.execute("UPDATE clients SET last_used_at=? WHERE id=?", (now, client_id))
