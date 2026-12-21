"""Routes embed."""

import json
import secrets
import time
from contextlib import closing
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from nexus import limits, nas_accounts, presence
from nexus.application.runtime import RuntimeDependency
from nexus.office import media_type
from nexus.schemas import TicketRequest
from nexus.services.catalog import download_response, external_config, owned_file, summary
from nexus.services.locks import release_unused_lock
from nexus.services.onlyoffice import ensure_saved, save_departing_editor
from nexus.services.security import (
    bearer,
    client_config,
    digest,
    grant_context,
    grant_service_origin,
    valid_grant,
)

router = APIRouter()


def saved_to(db, file):
    if file["kind"] != "managed":
        return file["kind"]
    blob = db.execute(
        "SELECT profile_id FROM blobs WHERE file_id=? AND hash=?",
        (file["id"], file["current_hash"]),
    ).fetchone()
    return "object" if blob and blob[0] else "local"


def save_status(runtime, grant):
    if grant["mode"] != "edit":
        return {"recovery": None}
    # A normal external save stages a durable copy before its callback completes.
    # Inspect only between writes; waiting here could block the callback on SQLite.
    with runtime.storage.locks.hold(f"file:{grant['file_id']}", blocking=False) as available:
        return {
            "fileBusy": not available,
            "recoveryVersions": runtime.recovery.versions(nas_accounts.recovery_id(grant))
            if available and grant["allow_download"]
            else [],
            "recovery": runtime.recovery.info(nas_accounts.recovery_id(grant))
            if available
            else None,
        }


@router.post("/api/v1/embed/exchange", name="exchange")
def exchange(request: Request, body: TicketRequest, *, runtime: RuntimeDependency):
    token = secrets.token_urlsafe(32)
    with closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            (
                "SELECT * FROM grants WHERE id=? AND ticket_hash=? AND ticket_expires>? "
                "AND expires>? AND revoked=0"
            ),
            (body.grant_id, digest(body.ticket.encode()), time.time(), time.time()),
        ).fetchone()
        if row is None or client_config(runtime, row["tenant"], db) is None:
            raise HTTPException(401, "TICKET_EXPIRED")
        grant_service_origin(runtime, row, request)
        grant_context(request, db, row)
        name = row["user_name"]
        if (
            not row["backend_issued"]
            and not row["share_id"]
            and name == "访客"
            and body.display_name
        ):
            name = body.display_name
        db.execute(
            "UPDATE grants SET ticket_hash=NULL, browser_hash=?, user_name=? WHERE id=?",
            (digest(token.encode()), name, row["id"]),
        )
    return {"token": token}


@router.get("/api/v1/embed/context", name="embed_context")
def embed_context(request: Request, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db, db:
        row = valid_grant(runtime, db, bearer(request), request=request)
        file = owned_file(runtime, db, row["tenant"], row["file_id"])
        return {
            "file": {
                **summary(runtime, file),
                **(
                    {"canEdit": row["mode"] == "edit"}
                    if row["nas_session"] or row["share_id"]
                    else {}
                ),
            },
            "savedTo": saved_to(db, file),
            "saveRequestId": file["save_request_id"],
            "recentSaveIds": json.loads(file["recent_save_ids"]) if row["mode"] == "edit" else [],
            "versionPolicy": (
                external_config(runtime, file, db).get("versionPolicy", "latest")
                if file["kind"] == "external"
                else None
            ),
            **({"shared": True} if row["share_id"] else {}),
            "grantId": row["id"],
            "mode": row["mode"],
            "displayName": row["user_name"],
            "allowDownload": bool(row["allow_download"]),
            "expiresAt": row["expires"],
            "parentOrigin": row["parent_origin"],
            "capacity": limits.document_capacity(
                db, row["file_id"], runtime.preferences.general(db)["maxDocumentSessions"]
            ),
            **save_status(runtime, row),
            "saveError": (
                {"code": file["save_error"], "at": file["save_error_at"]}
                if row["mode"] == "edit" and file["save_error"]
                else None
            ),
            "presence": presence.snapshot(db, row["id"]),
            "members": presence.members(db, row["file_id"]),
            "views": [
                dict(view)
                for view in db.execute(
                    "SELECT g.user_id AS UserId, g.user_name AS UserName, "
                    "g.mode AS Mode, g.id=? AS IsCurrentView "
                    "FROM grants g JOIN editor_presence p ON p.grant_id=g.id "
                    "WHERE g.file_id=? AND g.revoked=0 AND g.expires>? AND p.paused=0 "
                    "AND p.last_seen>?",
                    (
                        row["id"],
                        row["file_id"],
                        time.time(),
                        time.time() - presence.DISCONNECTED_SECONDS,
                    ),
                )
            ],
            "idlePolicy": {
                "awaySeconds": presence.AWAY_SECONDS,
                "warningSeconds": presence.WARNING_SECONDS,
                "pauseSeconds": presence.PAUSE_SECONDS,
            },
            "editorActive": bool(
                db.execute(
                    "SELECT 1 FROM sessions WHERE grant_id=? AND expires>? AND last_seen>?",
                    (row["id"], time.time(), time.time() - limits.SESSION_IDLE_SECONDS),
                ).fetchone()
            ),
        }


@router.get("/api/v1/embed/load-status", name="editor_load_status")
def editor_load_status(
    request: Request,
    loadId: str = Query(pattern=r"^[a-f0-9]{64}$"),
    *,
    runtime: RuntimeDependency,
):
    with closing(runtime.database()) as db:
        grant = valid_grant(runtime, db, bearer(request), request=request)
        session = db.execute(
            "SELECT load_error FROM sessions WHERE token_hash=? AND grant_id=? AND expires>?",
            (loadId, grant["id"], time.time()),
        ).fetchone()
        if session is None:
            raise HTTPException(404, "EDITOR_NOT_OPEN")
        return {"error": session["load_error"]}


@router.post("/api/v1/embed/activity", name="editor_activity")
def editor_activity(request: Request, body: presence.Activity, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = valid_grant(runtime, db, bearer(request), request=request)
        return presence.heartbeat(db, row["id"], body)


@router.get("/api/v1/embed/recovery/download", name="download_recovery")
def download_recovery(request: Request, version: str | None = None, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db:
        grant = valid_grant(runtime, db, bearer(request), request=request)
    with runtime.storage.locks.hold(f"file:{grant['file_id']}"):
        with closing(runtime.database()) as db:
            grant = valid_grant(runtime, db, bearer(request), request=request)
            if grant["mode"] != "edit" or not grant["allow_download"]:
                raise HTTPException(403, "DOWNLOAD_DENIED")
            file = owned_file(runtime, db, grant["tenant"], grant["file_id"])
        return Response(
            runtime.recovery.read(nas_accounts.recovery_id(grant), version),
            media_type=media_type(file["name"]),
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": "attachment; filename*=UTF-8''"
                + quote("recovered-" + file["name"]),
            },
        )


@router.get("/api/v1/embed/download", name="embed_download")
def embed_download(request: Request, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db:
        grant = valid_grant(runtime, db, bearer(request), request=request)
    with runtime.storage.locks.hold(f"file:{grant['file_id']}"):
        with closing(runtime.database()) as db:
            row = valid_grant(runtime, db, bearer(request), request=request)
            if not row["allow_download"]:
                raise HTTPException(403, "DOWNLOAD_DENIED")
            file = owned_file(runtime, db, row["tenant"], row["file_id"])
            if row["nas_session"]:
                file = {**dict(file), "nas_session": row["nas_session"]}
        return download_response(runtime, file)


@router.delete("/api/v1/embed/session", status_code=204, name="close_session")
def close_session(
    request: Request,
    *,
    runtime: RuntimeDependency,
    loadId: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
    discardPending: bool = False,
):
    with closing(runtime.database()) as db:
        grant = valid_grant(runtime, db, bearer(request), request=request)
        if discardPending and (loadId or not grant["nas_session"] or grant["share_id"]):
            raise HTTPException(403, "NAS_LOGIN_REQUIRED")
    file_id = grant["file_id"]
    # Several tabs may leave together. Unlike an interactive close, pagehide cannot retry.
    with runtime.storage.locks.hold(f"forcesave:{file_id}", blocking=bool(loadId)) as acquired:
        if not acquired:
            raise HTTPException(409, "SAVE_IN_PROGRESS")
        with closing(runtime.database()) as db:
            if loadId and not active_load(db, grant["id"], loadId):
                return Response(status_code=204)
            file = owned_file(runtime, db, grant["tenant"], file_id)
        if not discardPending:
            save_departing_editor(runtime, file, grant["id"])
        return expire_session(runtime, request, file_id, loadId, discardPending)


def active_load(db, grant_id, load_id):
    return db.execute(
        "SELECT 1 FROM sessions WHERE grant_id=? AND token_hash=? AND expires>?",
        (grant_id, load_id, time.time()),
    ).fetchone()


def expire_session(runtime, request, file_id, load_id, discard):
    with runtime.storage.locks.hold(f"file:{file_id}", blocking=False) as available:
        if not available:
            raise HTTPException(409, "SAVE_IN_PROGRESS")
        with closing(runtime.database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = valid_grant(runtime, db, bearer(request), request=request)
            if load_id and not active_load(db, row["id"], load_id):
                return Response(status_code=204)
            if not discard:
                ensure_saved(db, row["id"])
            db.execute(
                "UPDATE sessions SET expires=MIN(expires, ?) WHERE grant_id=?",
                (time.time(), row["id"]),
            )
            if load_id:
                db.execute("DELETE FROM editor_presence WHERE grant_id=?", (row["id"],))
            else:
                presence.pause(db, row["id"])
            release_unused_lock(db, row["file_id"])
    return Response(status_code=204)


@router.post("/api/v1/embed/session/refresh", name="refresh_session_token")
def refresh_session_token(request: Request, *, runtime: RuntimeDependency):
    token = secrets.token_urlsafe(32)
    with closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        grant = valid_grant(runtime, db, bearer(request), request=request)
        owned_file(runtime, db, grant["tenant"], grant["file_id"])
        if not db.execute(
            "SELECT 1 FROM sessions WHERE grant_id=? AND expires>? AND last_seen>?",
            (grant["id"], time.time(), time.time() - limits.SESSION_IDLE_SECONDS),
        ).fetchone():
            raise HTTPException(409, "EDITOR_NOT_OPEN")
        # CODE's storage broker can keep using its original credential after the
        # browser receives a refreshed token. Renewal already extends active
        # sessions; revocation, expiry and close still invalidate every token.
        db.execute(
            ("INSERT INTO sessions (token_hash, grant_id, expires, last_seen) VALUES (?, ?, ?, ?)"),
            (digest(token.encode()), grant["id"], grant["expires"], time.time()),
        )
    return {"accessToken": token, "accessTokenTtl": int(grant["expires"] * 1000)}
