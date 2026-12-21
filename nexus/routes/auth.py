"""Routes auth."""

import secrets
import time
from contextlib import closing

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from nexus import nas_accounts
from nexus.application.runtime import RuntimeDependency
from nexus.origins import workspace_request_origin
from nexus.schemas import AdminLogin, LoginRequest
from nexus.services.security import (
    authenticated_workspace,
    bearer,
    client_config,
    digest,
    password_hash,
)

router = APIRouter()


@router.post("/api/v1/auth/login", name="login")
def login(body: LoginRequest, request: Request, *, runtime: RuntimeDependency):
    if not workspace_request_origin(runtime.config, request):
        raise HTTPException(403, "INVALID_ORIGIN")
    config = client_config(runtime, body.client_id)
    if not config or not secrets.compare_digest(digest(body.api_key.encode()), config["key_hash"]):
        raise HTTPException(401, "INVALID_CREDENTIALS")
    token = secrets.token_urlsafe(32)
    with closing(runtime.database()) as db, db:
        db.execute("DELETE FROM workspaces WHERE expires<=?", (time.time(),))
        db.execute(
            "INSERT INTO workspaces (token_hash, tenant, expires) VALUES (?, ?, ?)",
            (digest(token.encode()), body.client_id, time.time() + 8 * 3600),
        )
    request.state.client_id = body.client_id
    request.state.actor = body.client_id
    request.state.display_name = config["name"]
    return {"token": token, "clientId": body.client_id, "isAdmin": False}


@router.post("/api/v1/admin/login", name="admin_login")
def admin_login(body: AdminLogin, request: Request, *, runtime: RuntimeDependency):
    if not workspace_request_origin(runtime.config, request):
        raise HTTPException(403, "INVALID_ORIGIN")
    address = request.client.host
    valid_password = secrets.compare_digest(
        password_hash(body.password, runtime.credentials.salt), runtime.credentials.password_hash
    )
    request.state.client_id = runtime.config.admin_client_id
    request.state.actor = "login"
    request.state.display_name = body.username
    with closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        now = time.time()
        db.execute("DELETE FROM admin_login_failures WHERE expires<=?", (now,))
        failures = db.execute(
            "SELECT attempts FROM admin_login_failures WHERE address=?", (address,)
        ).fetchone()
        if failures and failures[0] >= 10:
            raise HTTPException(429, "LOGIN_RATE_LIMITED")
        if (
            not secrets.compare_digest(
                body.username.encode(), runtime.config.admin_username.encode()
            )
            or not valid_password
        ):
            db.execute(
                (
                    "INSERT INTO admin_login_failures VALUES (?, 1, ?) ON CONFLICT(address) "
                    "DO UPDATE SET attempts=attempts+1"
                ),
                (address, now + 15 * 60),
            )
            db.commit()
            raise HTTPException(401, "INVALID_CREDENTIALS")
        db.execute("DELETE FROM admin_login_failures WHERE address=?", (address,))
        db.execute("DELETE FROM workspaces WHERE expires<=?", (now,))
        token = secrets.token_urlsafe(32)
        db.execute(
            "INSERT INTO workspaces (token_hash, tenant, expires, is_admin) VALUES (?, ?, ?, 1)",
            (
                digest(token.encode()),
                runtime.config.admin_client_id,
                now + runtime.preferences.general(db)["adminSessionHours"] * 3600,
            ),
        )
    request.state.actor = "admin"
    return {
        "token": token,
        "clientId": runtime.config.admin_client_id,
        "username": runtime.config.admin_username,
        "isAdmin": True,
    }


@router.get("/api/v1/auth/session", name="workspace_session")
def workspace_session(request: Request, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db:
        key = digest(bearer(request).encode())
        if (
            not request.headers.get("x-client-id")
            and db.execute(
                "SELECT 1 FROM workspaces WHERE token_hash=? AND nas_credentials IS NOT NULL",
                (key,),
            ).fetchone()
        ):
            personal = nas_accounts.account(runtime, key, db)
            return {"username": personal["username"], "nasOnly": True, "isAdmin": False}
        session = authenticated_workspace(runtime, request, db)
    return {
        "clientId": session["tenant"],
        "isAdmin": bool(session["is_admin"]),
        "username": runtime.config.admin_username if session["is_admin"] else None,
    }


@router.delete("/api/v1/auth/logout", name="logout")
def logout(request: Request, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db, db:
        try:
            authenticated_workspace(runtime, request, db)
        except HTTPException:
            pass
        key = digest(bearer(request).encode())
        db.execute("BEGIN IMMEDIATE")
        if db.execute(
            "SELECT 1 FROM grants g JOIN sessions s ON s.grant_id=g.id WHERE g.nas_session=? "
            "AND g.revoked=0 AND g.expires>? AND s.expires>? LIMIT 1",
            (key, time.time(), time.time()),
        ).fetchone():
            raise HTTPException(409, "FILE_IN_USE")
        db.execute("UPDATE grants SET revoked=1,browser_hash=NULL WHERE nas_session=?", (key,))
        db.execute("DELETE FROM share_links WHERE nas_session=?", (key,))
        db.execute("DELETE FROM workspaces WHERE token_hash=?", (key,))
    return Response(status_code=204)
