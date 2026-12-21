import time
from contextlib import closing

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from nexus import limits, presence
from nexus.application.runtime import RuntimeDependency
from nexus.schemas import GrantRequest, RenewGrant
from nexus.services.catalog import owned_file
from nexus.services.grants import create_grant
from nexus.services.locks import release_unused_lock
from nexus.services.onlyoffice import ensure_saved, save_departing_editor
from nexus.services.security import client_config, grant_service_origin, tenant_access

router = APIRouter()


@router.post("/api/v1/files/{file_id}/grants/reconcile", name="reconcile_grants")
def reconcile_grants(request: Request, file_id: str, *, runtime: RuntimeDependency):
    """Release abandoned, saved views atomically before the host changes a file."""
    if not request.headers.get("x-client-id"):
        raise HTTPException(403, "BACKEND_ONLY")
    tenant = tenant_access(runtime, request)
    # Never wait on a save callback while the host holds its document row lock.
    with runtime.storage.locks.hold(f"file:{file_id}", blocking=False) as available:
        if not available:
            raise HTTPException(409, "SAVE_IN_PROGRESS")
        with closing(runtime.database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            file = owned_file(runtime, db, tenant, file_id, request=request)
            if runtime.recovery.info(file_id):
                raise HTTPException(409, "EXTERNAL_RECOVERY_REQUIRED")
            now = time.time()
            grants = db.execute(
                "SELECT g.id, g.ticket_expires, p.last_seen, p.dirty_at, p.paused, "
                "EXISTS (SELECT 1 FROM sessions s WHERE s.grant_id=g.id "
                "AND s.expires>? AND s.last_seen>?) AS connected "
                "FROM grants g LEFT JOIN editor_presence p ON p.grant_id=g.id "
                "WHERE g.file_id=? AND g.revoked=0 AND g.expires>?",
                (now, now - limits.SESSION_IDLE_SECONDS, file_id, now),
            ).fetchall()
            active = []
            for grant in grants:
                unsaved = grant["dirty_at"] and grant["dirty_at"] >= file["saved_at"]
                present = not grant["paused"] and (
                    grant["ticket_expires"] > now
                    or grant["connected"]
                    or (grant["last_seen"] or 0) > now - presence.DISCONNECTED_SECONDS
                )
                if unsaved or present:
                    active.append(grant["id"])
                    continue
                db.execute(
                    "UPDATE grants SET revoked=1, ticket_hash=NULL, browser_hash=NULL WHERE id=?",
                    (grant["id"],),
                )
                db.execute(
                    "UPDATE sessions SET expires=MIN(expires, ?) WHERE grant_id=?",
                    (now, grant["id"]),
                )
            release_unused_lock(db, file_id)
    return {"activeGrantIds": active}


@router.get("/api/v1/files/{file_id}/grants", name="list_grants")
def list_grants(request: Request, file_id: str, *, runtime: RuntimeDependency):
    tenant = tenant_access(runtime, request)
    with closing(runtime.database()) as db:
        owned_file(runtime, db, tenant, file_id, request=request)
        now = time.time()
        return [
            dict(row)
            for row in db.execute(
                "SELECT g.id, mode, user_id AS userId, user_name AS displayName, expires AS "
                "expiresAt, revoked, CASE WHEN ticket_hash IS NOT NULL THEN "
                "CASE WHEN ticket_expires>? THEN 'invited' ELSE 'expired' END "
                "WHEN p.last_seen>? AND p.paused=0 THEN 'online' ELSE 'left' END AS status "
                "FROM grants g LEFT JOIN editor_presence p ON g.id=p.grant_id "
                "WHERE file_id=? AND expires>? ORDER BY expires DESC",
                (now, now - presence.DISCONNECTED_SECONDS, file_id, now),
            )
        ]


@router.post("/api/v1/files/{file_id}/grants/{grant_id}/renew", name="renew_grant")
def renew_grant(
    request: Request,
    file_id: str,
    grant_id: str,
    body: RenewGrant,
    *,
    runtime: RuntimeDependency,
):
    tenant = tenant_access(runtime, request)
    with closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = owned_file(runtime, db, tenant, file_id, request=request)
        grant = db.execute(
            "SELECT * FROM grants WHERE id=? AND file_id=? AND revoked=0 AND expires>?",
            (grant_id, file_id, time.time()),
        ).fetchone()
        if grant is None:
            raise HTTPException(401, "SESSION_EXPIRED")
        if grant["share_id"]:
            raise HTTPException(403, "SHARE_REOPEN_REQUIRED")
        if grant["nas_session"]:
            raise HTTPException(403, "NAS_LOGIN_REQUIRED")
        if row["kind"] == "external" and grant["mode"] == "edit":
            if not request.headers.get("x-client-id") or not grant["backend_issued"]:
                raise HTTPException(403, "BUSINESS_AUTH_REQUIRED")
        request.state.grant_id = grant_id
        request.state.mode = grant["mode"]
        selected_origin = grant_service_origin(runtime, grant)
        if grant["parent_origin"] not in (
            *client_config(runtime, row["tenant"], db)["origins"],
            runtime.config.app_origin,
            selected_origin,
        ):
            raise HTTPException(403, "FRAME_ORIGIN_NOT_ALLOWED")
        if presence.snapshot(db, grant_id)["state"] == "paused":
            raise HTTPException(409, "SESSION_PAUSED")
        expires = max(
            grant["expires"],
            time.time() + (body.expires_in or runtime.preferences.general(db)["grantMinutes"] * 60),
        )
        db.execute(
            "UPDATE sessions SET expires=? WHERE grant_id=? AND expires>=?",
            (expires, grant_id, grant["expires"]),
        )
        db.execute("UPDATE grants SET expires=? WHERE id=?", (expires, grant_id))
    return {"id": grant_id, "expiresAt": expires}


@router.delete("/api/v1/files/{file_id}/grants/{grant_id}", status_code=204, name="revoke_grant")
def revoke_grant(
    request: Request,
    file_id: str,
    grant_id: str,
    *,
    runtime: RuntimeDependency,
    discardPending: bool = False,
):
    tenant = tenant_access(runtime, request)
    if discardPending:
        return revoke(runtime, request, tenant, file_id, grant_id, discard=True)
    with runtime.storage.locks.hold(f"forcesave:{file_id}", blocking=False) as acquired:
        if not acquired:
            raise HTTPException(409, "SAVE_IN_PROGRESS")
        with closing(runtime.database()) as db:
            file = owned_file(runtime, db, tenant, file_id, request=request)
        save_departing_editor(runtime, file, grant_id, revoking=True)
        return revoke(runtime, request, tenant, file_id, grant_id)


def revoke(runtime, request, tenant, file_id, grant_id, *, discard=False):
    with runtime.storage.locks.hold(f"file:{file_id}", blocking=False) as available:
        if not available:
            raise HTTPException(409, "SAVE_IN_PROGRESS")
        with closing(runtime.database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            owned_file(runtime, db, tenant, file_id, request=request)
            if not discard:
                ensure_saved(db, grant_id)
            if (
                db.execute(
                    (
                        "UPDATE grants SET revoked=1, ticket_hash=NULL, browser_hash=NULL WHERE "
                        "id=? AND file_id=?"
                    ),
                    (grant_id, file_id),
                ).rowcount
                != 1
            ):
                raise HTTPException(404, "GRANT_NOT_FOUND")
            request.state.grant_id = grant_id
            request.state.mode = db.execute(
                "SELECT mode FROM grants WHERE id=?", (grant_id,)
            ).fetchone()["mode"]
            db.execute(
                "UPDATE sessions SET expires=MIN(expires, ?) WHERE grant_id=?",
                (time.time(), grant_id),
            )
            release_unused_lock(db, file_id)
    return Response(status_code=204)


@router.post("/api/v1/files/{file_id}/grants", status_code=201, name="create_grant")
def issue_grant(request: Request, file_id: str, body: GrantRequest, runtime: RuntimeDependency):
    return create_grant(runtime, request, file_id, body)
