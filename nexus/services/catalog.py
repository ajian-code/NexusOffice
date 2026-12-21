"""Services catalog."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import closing
from typing import TYPE_CHECKING
from urllib.parse import quote

from fastapi import HTTPException, Request
from fastapi.responses import Response

from nexus import documents, external_files, limits, nas, nas_accounts
from nexus.office import extension, media_type, validate_document
from nexus.storage_paths import document_directory

if TYPE_CHECKING:
    from nexus.application.runtime import Runtime
from nexus.object_store import ObjectStore
from nexus.services.security import (
    admin_access,
    client_config,
    digest,
    is_admin_workspace,
    tenant_access,
)


def copy_name(db: sqlite3.Connection, tenant: str, name: str) -> str:
    number = 1
    while True:
        suffix = ("－副本" if number == 1 else f"－副本 ({number})") + name[-5:]
        candidate = name[:-5][: 200 - len(suffix)] + suffix
        if not db.execute(
            "SELECT 1 FROM files WHERE tenant=? AND name=?", (tenant, candidate)
        ).fetchone():
            return candidate
        number += 1


def create_managed_file(
    runtime: Runtime, request: Request, name: str, content: bytes, *, source_id: str | None = None
) -> dict:
    ext = extension(name)
    validate_document(content, ext, runtime.preferences.limit())
    tenant = tenant_access(runtime, request)
    file_id = uuid.uuid4().hex
    with runtime.storage.locks.hold(f"create:{tenant}"):
        with closing(runtime.database()) as db:
            if source_id:
                owned_file(runtime, db, tenant, source_id, request=request)
                name = copy_name(db, tenant, name)
        directory = document_directory(tenant, file_id, name)
        with (
            runtime.storage.staged(file_id, directory, content, ext, original=True) as file_hash,
            closing(runtime.database()) as db,
            db,
        ):
            db.execute("BEGIN IMMEDIATE")
            limits.check_file_count(db, tenant)
            now = time.time()
            db.execute(
                "INSERT INTO files (id, tenant, name, original_hash, current_hash, "
                "saved_at, created_at, save_count, size, storage_path) VALUES (?, ?, ?, "
                "?, ?, ?, ?, 0, ?, ?)",
                (file_id, tenant, name, file_hash, file_hash, now, now, len(content), directory),
            )
            row = owned_file(runtime, db, tenant, file_id)
            documents.remember(
                db,
                row,
                "original",
                request.state.actor,
                request.state.display_name,
                runtime.preferences.general(db)["versionRetention"],
            )
            limits.check_storage(db, tenant)
            request.state.client_id = tenant
            request.state.file_id = file_id
            request.state.file_name = name
            return summary(runtime, row)


def owned_file(
    runtime: Runtime,
    db: sqlite3.Connection,
    tenant: str,
    file_id: str,
    *,
    request: Request | None = None,
    include_deleted: bool = False,
) -> sqlite3.Row:
    row = db.execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone()
    if row is None or (row["deleted_at"] is not None and (not include_deleted)):
        raise HTTPException(404, "FILE_NOT_FOUND")
    if row["kind"] == "nas" and request is not None:
        admin_access(runtime, request, db)
    if row["tenant"] != tenant:
        if request is None or not is_admin_workspace(runtime, request, db):
            raise HTTPException(404, "FILE_NOT_FOUND")
        admin_access(runtime, request, db)
    if request is not None:
        request.state.client_id = row["tenant"]
        request.state.file_id = file_id
        request.state.file_name = row["name"]
    return row


def summary(runtime: Runtime, row: sqlite3.Row) -> dict:
    external = (
        json.loads(runtime.storage.profiles.decrypt(row["external_config"]))
        if row["kind"] in {"external", "nas"}
        else {}
    )
    return {
        "id": row["id"],
        "name": row["name"],
        "clientId": row["tenant"],
        "clientName": row["client_name"] if "client_name" in row.keys() else row["tenant"],
        "version": row["current_hash"],
        "savedAt": row["saved_at"],
        "createdAt": row["created_at"],
        "deletedAt": row["deleted_at"],
        "saveCount": row["save_count"],
        "size": row["size"],
        "source": row["kind"],
        "externalId": row["external_id"],
        "canEdit": row["kind"] == "managed"
        or bool(external.get("writeUrl") or external.get("writable")),
        "businessUrl": external.get("businessUrl"),
    }


def external_config(runtime: Runtime, row: sqlite3.Row, db=None) -> dict:
    config = json.loads(runtime.storage.profiles.decrypt(row["external_config"]))
    client = client_config(runtime, row["tenant"], db)
    if client is None:
        raise HTTPException(401, "AUTH_REQUIRED")
    external_files.check_callback_origins(config, client["file_origins"])
    return config


def file_content(runtime: Runtime, row: sqlite3.Row, *, original: bool = False, db=None) -> bytes:
    if row["kind"] == "nas":
        config = nas_accounts.file_config(runtime, row, db)
        return nas.read(config, row["current_hash"], runtime.preferences.limit(db))[0]
    if row["kind"] == "storage-preview":
        config = json.loads(runtime.storage.profiles.decrypt(row["external_config"]))
        try:
            content = ObjectStore(config).get(config["name"], runtime.preferences.limit(db))
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(502, "STORAGE_UNAVAILABLE") from None
        if digest(content) != row["current_hash"]:
            raise HTTPException(409, "STORAGE_OBJECT_CHANGED")
        return content
    if row["kind"] == "external":
        return external_files.read(
            external_config(runtime, row, db),
            row["current_hash"],
            row["size"],
            runtime.preferences.limit(db),
        )
    return runtime.storage.read(
        row["id"], row["original_hash"] if original else row["current_hash"]
    )


def forget_file(runtime: Runtime, db, file_id: str):
    runtime.recovery.discard(file_id)
    db.execute(
        "DELETE FROM sessions WHERE grant_id IN (SELECT id FROM grants WHERE file_id=?)", (file_id,)
    )
    db.execute("DELETE FROM share_links WHERE file_id=?", (file_id,))
    db.execute("DELETE FROM grants WHERE file_id=?", (file_id,))
    db.execute("DELETE FROM file_locks WHERE file_id=?", (file_id,))
    db.execute("DELETE FROM file_versions WHERE file_id=?", (file_id,))
    db.execute("DELETE FROM files WHERE id=?", (file_id,))


def download_response(runtime: Runtime, row: sqlite3.Row, original: bool = False) -> Response:
    if original and row["kind"] in {"external", "nas"}:
        raise HTTPException(400, "EXTERNAL_ORIGINAL_UNAVAILABLE")
    return Response(
        file_content(runtime, row, original=original),
        media_type=media_type(row["name"]),
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(row['name'])}"},
    )
