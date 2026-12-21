"""Document history and lifecycle queries; storage IO stays outside transactions."""

import time
import uuid

from fastapi import HTTPException


def remember(db, row, source, user_id, user_name, retention):
    db.execute(
        "INSERT INTO file_versions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            uuid.uuid4().hex,
            row["id"],
            row["current_hash"],
            row["size"],
            row["saved_at"],
            user_id,
            user_name,
            source,
        ),
    )
    return trim_history(db, row["id"], retention)


def trim_history(db, file_id, retention):
    rows = db.execute(
        "SELECT id, hash FROM file_versions WHERE file_id=? AND source!='original' "
        "ORDER BY saved_at DESC, id DESC LIMIT -1 OFFSET ?",
        (file_id, retention - 1),
    ).fetchall()
    db.executemany("DELETE FROM file_versions WHERE id=?", [(row["id"],) for row in rows])
    return {row["hash"] for row in rows}


def history(db, row):
    if row["kind"] != "managed":
        raise HTTPException(400, "EXTERNAL_HISTORY_UNAVAILABLE")
    return [
        {
            "id": version["id"],
            "version": version["hash"],
            "size": version["size"],
            "savedAt": version["saved_at"],
            "displayName": version["user_name"],
            "source": version["source"],
            "current": index == 0 and version["hash"] == row["current_hash"],
            "canDelete": version["source"] != "original" and version["hash"] != row["current_hash"],
            "currentRevision": row["save_count"],
        }
        for index, version in enumerate(
            db.execute(
                "SELECT * FROM file_versions WHERE file_id=? ORDER BY saved_at DESC, id DESC",
                (row["id"],),
            )
        )
    ]


def hashes(db, file_id):
    return {
        row[0] for row in db.execute("SELECT hash FROM file_versions WHERE file_id=?", (file_id,))
    }


def revoke_document(db, file_id):
    db.execute("DELETE FROM share_links WHERE file_id=?", (file_id,))
    db.execute(
        "DELETE FROM sessions WHERE grant_id IN (SELECT id FROM grants WHERE file_id=?)", (file_id,)
    )
    db.execute(
        "UPDATE grants SET revoked=1, ticket_hash=NULL, browser_hash=NULL WHERE file_id=?",
        (file_id,),
    )
    db.execute("DELETE FROM file_locks WHERE file_id=?", (file_id,))


def trash(db, file_id):
    revoke_document(db, file_id)
    db.execute("UPDATE files SET deleted_at=? WHERE id=?", (time.time(), file_id))


def ensure_idle(db, file_id):
    if db.execute(
        "SELECT 1 FROM sessions JOIN grants ON sessions.grant_id=grants.id "
        "WHERE grants.file_id=? AND grants.mode='edit' AND grants.revoked=0 "
        "AND sessions.expires>? AND grants.expires>? LIMIT 1",
        (file_id, time.time(), time.time()),
    ).fetchone():
        raise HTTPException(409, "FILE_IN_USE")


def listing(
    db,
    tenant,
    administrator,
    *,
    deleted=False,
    search="",
    client_id="",
    file_format=None,
    sort="saved",
    page=None,
    page_size=30,
):
    clauses = [
        "files.kind NOT IN ('storage-preview', 'nas')",
        "deleted_at IS NOT NULL" if deleted else "deleted_at IS NULL",
    ]
    values = []
    if not administrator:
        clauses.append("files.tenant=?")
        values.append(tenant)
    if client_id:
        clauses.append("files.tenant=?")
        values.append(client_id)
    if file_format:
        clauses.append("lower(substr(files.name, -5))=?")
        values.append("." + file_format)
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        clauses.append("files.name LIKE ? ESCAPE '\\'")
        values.append(f"%{escaped}%")
    query = " FROM files LEFT JOIN clients ON clients.id=files.tenant WHERE " + " AND ".join(
        clauses
    )
    total = db.execute("SELECT COUNT(*)" + query, values).fetchone()[0]
    order = {
        "saved": "files.saved_at DESC, files.id",
        "name": "files.name COLLATE NOCASE, files.id",
        "created": "files.created_at DESC, files.id",
    }[sort]
    if deleted:
        order = "files.deleted_at DESC, files.id"
    limit = " LIMIT ? OFFSET ?" if page else ""
    rows = db.execute(
        "SELECT files.*, clients.name AS client_name" + query + " ORDER BY " + order + limit,
        (*values, page_size, (page - 1) * page_size) if page else values,
    ).fetchall()
    return rows, total
