"""Services security."""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import closing
from typing import TYPE_CHECKING

from fastapi import HTTPException, Request

from nexus import limits
from nexus.origins import request_origin, service_origin_allowed, workspace_request_origin

if TYPE_CHECKING:
    from nexus.application.runtime import Runtime


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def password_hash(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600000)


def bearer(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token or len(token) > 512:
        raise HTTPException(401, "AUTH_REQUIRED")
    return token


def client_config(
    runtime: Runtime, tenant: str, db: sqlite3.Connection | None = None
) -> dict | None:
    if db is None:
        with closing(runtime.database()) as connection:
            return client_config(runtime, tenant, connection)
    row = db.execute("SELECT * FROM clients WHERE id=? AND enabled=1", (tenant,)).fetchone()
    if row is None:
        return None
    config = dict(row)
    config["origins"] = json.loads(config["origins"])
    config["file_origins"] = json.loads(config["file_origins"])
    return config


def api_client(runtime: Runtime, request: Request) -> str:
    tenant = request.headers.get("x-client-id", "")
    config = client_config(runtime, tenant)
    if not config or not secrets.compare_digest(
        digest(bearer(request).encode()), config["key_hash"]
    ):
        raise HTTPException(401, "INVALID_CREDENTIALS")
    request.state.client_id = tenant
    request.state.actor = tenant
    request.state.display_name = config["name"]
    if not getattr(request.state, "rate_checked", False):
        limits.charge_request(runtime.database, tenant)
        request.state.rate_checked = True
    return tenant


def authenticated_workspace(
    runtime: Runtime, request: Request, db: sqlite3.Connection
) -> sqlite3.Row:
    if request.headers.get("x-client-id"):
        raise HTTPException(401, "AUTH_REQUIRED")
    row = db.execute(
        (
            "SELECT workspaces.tenant, workspaces.is_admin FROM workspaces JOIN "
            "clients ON clients.id=workspaces.tenant WHERE token_hash=? AND expires>?"
            " AND enabled=1 AND workspaces.nas_credentials IS NULL"
        ),
        (digest(bearer(request).encode()), time.time()),
    ).fetchone()
    if row is None:
        raise HTTPException(401, "AUTH_REQUIRED")
    request.state.client_id = row["tenant"]
    request.state.actor = "admin" if row["is_admin"] else row["tenant"]
    request.state.display_name = runtime.config.admin_username if row["is_admin"] else row["tenant"]
    return row


def tenant_access(runtime: Runtime, request: Request) -> str:
    if request.headers.get("x-client-id"):
        return api_client(runtime, request)
    with closing(runtime.database()) as db:
        return authenticated_workspace(runtime, request, db)["tenant"]


def is_admin_workspace(runtime: Runtime, request: Request, db: sqlite3.Connection) -> bool:
    if request.headers.get("x-client-id"):
        return False
    return bool(authenticated_workspace(runtime, request, db)["is_admin"])


def check_origin(runtime, request):
    if request.headers.get("x-client-id") or (
        request.method != "GET" and not workspace_request_origin(runtime.config, request)
    ):
        raise HTTPException(403, "INVALID_ORIGIN")


def admin_access(runtime: Runtime, request: Request, db: sqlite3.Connection) -> str:
    if request.headers.get("x-client-id"):
        raise HTTPException(403, "ADMIN_REQUIRED")
    if request.method != "GET" and not workspace_request_origin(runtime.config, request):
        raise HTTPException(403, "INVALID_ORIGIN")
    session = authenticated_workspace(runtime, request, db)
    if not session["is_admin"]:
        raise HTTPException(403, "ADMIN_REQUIRED")
    return session["tenant"]


def grant_context(request: Request, db: sqlite3.Connection, grant: sqlite3.Row) -> None:
    request.state.client_id = grant["tenant"]
    request.state.actor = grant["user_id"]
    request.state.display_name = grant["user_name"]
    request.state.file_id = grant["file_id"]
    request.state.grant_id = grant["id"]
    request.state.mode = grant["mode"]
    file = db.execute("SELECT name FROM files WHERE id=?", (grant["file_id"],)).fetchone()
    request.state.file_name = file["name"] if file else ""


def valid_grant(
    runtime: Runtime, db: sqlite3.Connection, token: str, *, request: Request | None = None
) -> sqlite3.Row:
    row = db.execute(
        "SELECT * FROM grants WHERE browser_hash=? AND revoked=0 AND expires>?",
        (digest(token.encode()), time.time()),
    ).fetchone()
    if row is None or client_config(runtime, row["tenant"], db) is None:
        raise HTTPException(401, "SESSION_EXPIRED")
    if request is not None:
        grant_service_origin(runtime, row, request)
        grant_context(request, db, row)
    return row


def service_origin(runtime: Runtime, request: Request, requested: str | None = None) -> str:
    """Keep backend link selection explicit and browser requests on their own origin."""
    incoming = request.headers.get("origin")
    entry = request_origin(request) if runtime.config.code_public_url == "self" else None
    if request.headers.get("x-client-id"):
        selected = requested or entry or runtime.config.app_origin
    else:
        if incoming and not workspace_request_origin(runtime.config, request):
            raise HTTPException(403, "INVALID_ORIGIN")
        selected = requested or incoming or entry or runtime.config.app_origin
        if incoming and selected != incoming:
            raise HTTPException(403, "ORIGIN_NOT_ALLOWED")
    if selected != entry and not service_origin_allowed(runtime.config, selected):
        raise HTTPException(403, "ORIGIN_NOT_ALLOWED")
    return selected


def grant_service_origin(runtime: Runtime, grant, request: Request | None = None) -> str:
    selected = grant["service_origin"] or runtime.config.app_origin
    if runtime.config.code_public_url == "self":
        if request is not None and selected != request_origin(request):
            raise HTTPException(403, "INVALID_ORIGIN")
    elif not service_origin_allowed(runtime.config, selected):
        raise HTTPException(403, "ORIGIN_NOT_ALLOWED")
    if (
        request is not None
        and request.method != "GET"
        and request.headers.get("origin") not in {None, selected}
    ):
        raise HTTPException(403, "INVALID_ORIGIN")
    return selected
