"""Services grants."""

from __future__ import annotations

import secrets
import time
import uuid
from contextlib import closing
from typing import TYPE_CHECKING

from fastapi import HTTPException, Request

from nexus import limits
from nexus.constants import LOCK_SECONDS

if TYPE_CHECKING:
    from nexus.application.runtime import Runtime
from nexus.schemas import GrantRequest
from nexus.services.catalog import owned_file, summary
from nexus.services.security import client_config, digest, service_origin, tenant_access


def create_grant(runtime: Runtime, request: Request, file_id: str, body: GrantRequest):
    tenant = tenant_access(runtime, request)
    selected_origin = service_origin(runtime, request, body.service_origin)
    if body.parent_origin not in (
        *client_config(runtime, tenant)["origins"],
        runtime.config.app_origin,
        selected_origin,
    ):
        raise HTTPException(403, "ORIGIN_NOT_ALLOWED")
    ticket = secrets.token_urlsafe(32)
    grant_id = uuid.uuid4().hex
    expires = time.time() + (body.expires_in or runtime.preferences.general()["grantMinutes"] * 60)
    with closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        file = owned_file(runtime, db, tenant, file_id, request=request)
        tenant = file["tenant"]
        if (
            file["kind"] == "external"
            and body.mode == "edit"
            and not request.headers.get("x-client-id")
        ):
            raise HTTPException(403, "BUSINESS_AUTH_REQUIRED")
        if body.mode == "edit" and (not summary(runtime, file)["canEdit"]):
            raise HTTPException(403, "EXTERNAL_READ_ONLY")
        limits.check_sessions(
            db, tenant, grant_id, file_id, runtime.preferences.general(db)["maxDocumentSessions"]
        )
        db.execute("DELETE FROM sessions WHERE expires<=?", (time.time() - LOCK_SECONDS,))
        db.execute("DELETE FROM grants WHERE expires<=?", (time.time() - LOCK_SECONDS,))
        db.execute(
            "INSERT INTO grants (id, tenant, file_id, mode, user_id, user_name, expires, "
            "ticket_hash, ticket_expires, browser_hash, allow_download, parent_origin, "
            "revoked, backend_issued, service_origin) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, 0, ?, ?)",
            (
                grant_id,
                tenant,
                file_id,
                body.mode,
                digest(f"{tenant}:{body.user_id}".encode()),
                body.display_name,
                expires,
                digest(ticket.encode()),
                time.time() + 60,
                body.allow_download,
                body.parent_origin,
                bool(request.headers.get("x-client-id")),
                selected_origin,
            ),
        )
        request.state.grant_id = grant_id
        request.state.mode = body.mode
    return {
        "id": grant_id,
        "fileId": file_id,
        "mode": body.mode,
        "expiresAt": expires,
        "ticketExpiresIn": 60,
        "url": f"{selected_origin}/embed/{grant_id}#ticket={ticket}",
    }
