"""Services locks."""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from typing import TYPE_CHECKING

from fastapi import HTTPException, Request
from fastapi.responses import Response

from nexus import limits
from nexus.constants import LOCK_SECONDS

if TYPE_CHECKING:
    from nexus.application.runtime import Runtime
from nexus.services.security import client_config, digest, grant_service_origin


def wopi_session(
    runtime: Runtime,
    db: sqlite3.Connection,
    request: Request,
    file_id: str,
    *,
    write: bool = False,
    unlock: bool = False,
) -> sqlite3.Row:
    token = request.query_params.get("access_token", "")
    cutoff = time.time() - LOCK_SECONDS if unlock else time.time()
    row = db.execute(
        (
            "SELECT files.*, grants.mode AS access_mode, grants.user_id, "
            "grants.user_name, grants.allow_download, grants.service_origin, "
            "COALESCE(grants.allow_copy, grants.allow_download) AS allow_copy, "
            "grants.id AS grant_id, grants.nas_session FROM "
            "files JOIN grants ON files.id=grants.file_id JOIN sessions ON "
            "grants.id=sessions.grant_id WHERE sessions.token_hash=? AND files.id=? "
            "AND sessions.expires>? AND sessions.last_seen>? AND grants.expires>? AND"
            " (grants.revoked=0 OR ?) AND files.deleted_at IS NULL"
        ),
        (
            digest(token.encode()),
            file_id,
            cutoff,
            cutoff - limits.SESSION_IDLE_SECONDS,
            cutoff,
            unlock,
        ),
    ).fetchone()
    if row is None or client_config(runtime, row["tenant"], db) is None:
        raise HTTPException(401, "INVALID_TOKEN")
    grant_service_origin(runtime, row)
    epoch = row["grant_id"] if row["access_mode"] == "view" else str(row["editor_epoch"])
    if request.path_params.get("epoch") != epoch:
        raise HTTPException(401, "EDITOR_SESSION_REPLACED")
    request.state.client_id = row["tenant"]
    request.state.actor = row["user_id"]
    request.state.display_name = row["user_name"]
    request.state.file_id = file_id
    request.state.file_name = row["name"]
    request.state.grant_id = row["grant_id"]
    request.state.mode = row["access_mode"]
    if write and row["access_mode"] != "edit":
        raise HTTPException(403, "READ_ONLY")
    return row


def wopi_file(
    runtime: Runtime, request: Request, file_id: str, *, write: bool = False
) -> sqlite3.Row:
    with closing(runtime.database()) as db:
        return wopi_session(runtime, db, request, file_id, write=write)


def release_unused_lock(db: sqlite3.Connection, file_id: str) -> None:
    active = db.execute(
        (
            "SELECT 1 FROM sessions JOIN grants ON sessions.grant_id=grants.id WHERE "
            "grants.file_id=? AND grants.mode='edit' AND grants.revoked=0 AND "
            "grants.expires>? AND sessions.expires>? AND sessions.last_seen>? LIMIT 1"
        ),
        (file_id, time.time(), time.time(), time.time() - limits.SESSION_IDLE_SECONDS),
    ).fetchone()
    if not active:
        db.execute("DELETE FROM file_locks WHERE file_id=?", (file_id,))
        # ONLYOFFICE opens previews separately. A reader must not keep an old
        # writer's lock or delayed callbacks alive for the next edit session.
        db.execute("UPDATE files SET editor_epoch=editor_epoch+1 WHERE id=?", (file_id,))


def current_lock(db: sqlite3.Connection, file_id: str) -> str:
    db.execute("DELETE FROM file_locks WHERE file_id=? AND expires<=?", (file_id, time.time()))
    row = db.execute("SELECT lock_id FROM file_locks WHERE file_id=?", (file_id,)).fetchone()
    return row[0] if row else ""


def lock_conflict(lock_id: str) -> Response:
    return Response(status_code=409, headers={"X-WOPI-Lock": lock_id})
