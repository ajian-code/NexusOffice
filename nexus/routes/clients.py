"""Routes clients."""

import json
import secrets
import sqlite3
import time
from contextlib import closing
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from nexus.application.runtime import RuntimeDependency
from nexus.office import OfficeFormat
from nexus.schemas import CreateClient, UpdateClient
from nexus.services.locks import release_unused_lock
from nexus.services.security import admin_access, bearer, digest

router = APIRouter()


def client_summary(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "origins": json.loads(row["origins"]),
        "fileOrigins": json.loads(row["file_origins"]),
        "enabled": bool(row["enabled"]),
        "isAdmin": bool(row["is_admin"]),
        "createdAt": row["created_at"],
        "keyUpdatedAt": row["key_updated_at"],
        "lastUsedAt": row["last_used_at"],
        "maxFiles": row["max_files"],
        "maxStorageMB": row["max_storage_mb"],
        "maxSessions": row["max_sessions"],
        "requestsPerMinute": row["requests_per_minute"],
    }


def revoke_client_access(db: sqlite3.Connection, tenant: str, keep_workspace: str = "") -> None:
    if db.execute(
        "SELECT 1 FROM files f WHERE f.tenant=? AND ("
        "EXISTS(SELECT 1 FROM file_locks l WHERE f.id=l.file_id AND l.expires>?) "
        "OR EXISTS(SELECT 1 FROM editor_presence p JOIN grants g ON g.id=p.grant_id "
        "WHERE g.file_id=f.id AND g.mode='edit' AND g.revoked=0 AND p.paused=0 "
        "AND p.dirty_at>=f.saved_at AND g.expires>?)) LIMIT 1",
        (tenant, time.time(), time.time()),
    ).fetchone():
        raise HTTPException(409, "CLIENT_IN_USE")
    file_ids = [row[0] for row in db.execute("SELECT id FROM files WHERE tenant=?", (tenant,))]
    db.execute("DELETE FROM workspaces WHERE tenant=? AND token_hash!=?", (tenant, keep_workspace))
    db.execute(
        "DELETE FROM sessions WHERE grant_id IN (SELECT id FROM grants WHERE tenant=?)", (tenant,)
    )
    db.execute(
        "UPDATE grants SET revoked=1, ticket_hash=NULL, browser_hash=NULL WHERE tenant=?", (tenant,)
    )
    for file_id in file_ids:
        db.execute("DELETE FROM share_links WHERE file_id=?", (file_id,))
        release_unused_lock(db, file_id)


@router.get("/api/v1/admin/clients", name="list_clients")
def list_clients(request: Request, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db:
        admin_access(runtime, request, db)
        return {
            "clients": [
                client_summary(row)
                for row in db.execute(
                    "SELECT * FROM clients ORDER BY is_admin DESC, created_at, id"
                )
            ]
        }


@router.get("/api/v1/admin/document-groups", name="document_groups")
def document_groups(
    request: Request,
    file_format: Annotated[OfficeFormat | None, Query(alias="format")] = None,
    *,
    runtime: RuntimeDependency,
):
    with closing(runtime.database()) as db:
        admin_access(runtime, request, db)
        rows = db.execute(
            "SELECT c.id, c.name, "
            "COUNT(CASE WHEN f.deleted_at IS NULL THEN f.id END) AS active, "
            "COUNT(CASE WHEN f.deleted_at IS NOT NULL THEN f.id END) AS deleted "
            "FROM clients c LEFT JOIN files f "
            "ON f.tenant=c.id AND f.kind NOT IN ('storage-preview','nas') "
            "AND (? IS NULL OR lower(substr(f.name, -5))='.' || ?) "
            "GROUP BY c.id ORDER BY c.name COLLATE NOCASE, c.id",
            (file_format, file_format),
        )
        return {
            "groups": [
                {
                    "id": row["id"],
                    "name": row["name"],
                    "local": row["id"] == runtime.config.admin_client_id,
                    "active": row["active"],
                    "deleted": row["deleted"],
                }
                for row in rows
            ]
        }


@router.post("/api/v1/admin/clients", status_code=201, name="create_client")
def create_client(request: Request, body: CreateClient, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        admin_access(runtime, request, db)
        if db.execute("SELECT 1 FROM clients WHERE id=?", (body.client_id,)).fetchone():
            raise HTTPException(409, "CLIENT_EXISTS")
        key = secrets.token_urlsafe(48)
        now = time.time()
        db.execute(
            (
                "INSERT INTO clients (id, name, key_hash, origins, enabled, is_admin, "
                "created_at, key_updated_at, file_origins) VALUES (?, ?, ?, ?, 1, 0, ?, "
                "?, ?)"
            ),
            (
                body.client_id,
                body.name,
                digest(key.encode()),
                json.dumps(body.origins),
                now,
                now,
                json.dumps(body.file_origins or []),
            ),
        )
        db.execute(
            (
                "UPDATE clients SET max_files=?, max_storage_mb=?, max_sessions=?, "
                "requests_per_minute=? WHERE id=?"
            ),
            (
                body.max_files or 0,
                body.max_storage_mb or 0,
                body.max_sessions or 0,
                body.requests_per_minute if body.requests_per_minute is not None else 600,
                body.client_id,
            ),
        )
        result = client_summary(
            db.execute("SELECT * FROM clients WHERE id=?", (body.client_id,)).fetchone()
        )
    return {"client": result, "apiKey": key}


@router.patch("/api/v1/admin/clients/{client_id}", name="update_client")
def update_client(
    request: Request, client_id: str, body: UpdateClient, *, runtime: RuntimeDependency
):
    with closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        administrator = admin_access(runtime, request, db)
        row = db.execute("SELECT * FROM clients WHERE id=?", (client_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "CLIENT_NOT_FOUND")
        if row["is_admin"] and (not body.enabled):
            raise HTTPException(403, "ADMIN_DISABLE_DENIED")
        file_origins = (
            body.file_origins if body.file_origins is not None else json.loads(row["file_origins"])
        )
        changed_origins = set(body.origins) != set(json.loads(row["origins"]))
        changed_files = set(file_origins) != set(json.loads(row["file_origins"]))
        if not body.enabled or changed_origins or changed_files:
            keep = digest(bearer(request).encode()) if client_id == administrator else ""
            revoke_client_access(db, client_id, keep)
        db.execute(
            "UPDATE clients SET name=?, origins=?, enabled=?, file_origins=? WHERE id=?",
            (
                body.name,
                json.dumps(body.origins),
                body.enabled,
                json.dumps(file_origins),
                client_id,
            ),
        )
        db.execute(
            (
                "UPDATE clients SET max_files=?, max_storage_mb=?, max_sessions=?, "
                "requests_per_minute=? WHERE id=?"
            ),
            (
                body.max_files if body.max_files is not None else row["max_files"],
                body.max_storage_mb if body.max_storage_mb is not None else row["max_storage_mb"],
                body.max_sessions if body.max_sessions is not None else row["max_sessions"],
                body.requests_per_minute
                if body.requests_per_minute is not None
                else row["requests_per_minute"],
                client_id,
            ),
        )
        result = client_summary(
            db.execute("SELECT * FROM clients WHERE id=?", (client_id,)).fetchone()
        )
    return result


@router.post("/api/v1/admin/clients/{client_id}/rotate-key", name="rotate_client_key")
def rotate_client_key(request: Request, client_id: str, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        administrator = admin_access(runtime, request, db)
        if not db.execute("SELECT 1 FROM clients WHERE id=?", (client_id,)).fetchone():
            raise HTTPException(404, "CLIENT_NOT_FOUND")
        key = secrets.token_urlsafe(48)
        db.execute(
            "UPDATE clients SET key_hash=?, key_updated_at=? WHERE id=?",
            (digest(key.encode()), time.time(), client_id),
        )
        keep = digest(bearer(request).encode()) if client_id == administrator else ""
        revoke_client_access(db, client_id, keep)
        result = client_summary(
            db.execute("SELECT * FROM clients WHERE id=?", (client_id,)).fetchone()
        )
    return {"client": result, "apiKey": key}
