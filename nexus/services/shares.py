"""Reusable links issue a fresh, bounded editor grant on each visit."""

import secrets
import time
from contextlib import closing

from fastapi import HTTPException

from nexus import limits, nas, nas_accounts
from nexus.services.catalog import owned_file, summary
from nexus.services.nas_documents import nas_id
from nexus.services.security import (
    admin_access,
    bearer,
    check_origin,
    client_config,
    digest,
    grant_context,
    password_hash,
    service_origin,
)


def owner(runtime, request, db, file_id):
    check_origin(runtime, request)
    key = digest(bearer(request).encode())
    if db.execute(
        "SELECT 1 FROM workspaces WHERE token_hash=? AND nas_credentials IS NOT NULL", (key,)
    ).fetchone():
        account = nas_accounts.account(runtime, key, db)
        grant = db.execute(
            "SELECT mode FROM grants WHERE nas_session=? AND file_id=? AND share_id IS NULL "
            "AND revoked=0 AND expires>? ORDER BY CASE WHEN mode='edit' THEN 0 ELSE 1 END LIMIT 1",
            (key, file_id, time.time()),
        ).fetchone()
        if not grant:
            raise HTTPException(403, "NAS_LOGIN_REQUIRED")
        file = owned_file(runtime, db, account["tenant"], file_id)
        request.state.actor = nas_id(account)
        request.state.display_name = account["username"]
        request.state.file_id, request.state.file_name = file_id, file["name"]
        request.state.client_id = account["tenant"]
        return file, request.state.actor, key, grant["mode"] == "edit"
    tenant = admin_access(runtime, request, db)
    file = owned_file(runtime, db, tenant, file_id, request=request)
    if file["kind"] not in ("nas", "managed"):
        raise HTTPException(403, "SHARE_UNAVAILABLE")
    return file, "admin", None, summary(runtime, file)["canEdit"]


def nas_enabled(runtime, db):
    config = nas.saved_connection(runtime, db)
    return bool(config and config.get("protocol", "webdav") in ("smb", "webdav"))


def writable(runtime, db, file, session):
    if file["kind"] == "managed":
        return True
    config = nas_accounts.file_config(runtime, file, db, session=session)
    data, allowed = nas.fetch(config, config["path"], runtime.preferences.limit(db))
    if nas.version(data) != file["current_hash"]:
        raise HTTPException(409, "NAS_CONFLICT")
    if session and allowed and config["protocol"] == "webdav":
        return nas_accounts.dav_writable(config, config["path"])
    return allowed


def describe(runtime, request, link):
    token = runtime.storage.profiles.decrypt(link["encrypted_token"])
    return {
        "id": link["id"],
        "url": f"{service_origin(runtime, request)}/embed/share#{token}",
        "mode": link["mode"],
        "audience": link["audience"],
        "allowDownload": bool(link["allow_download"]),
        "allowCopy": bool(link["allow_copy"]),
        "requiresPassword": bool(link["password_hash"]),
        "expiresAt": link["expires"],
    }


def resolve(db, token):
    link = db.execute(
        "SELECT * FROM share_links WHERE token_hash=? AND (expires IS NULL OR expires>?)",
        (digest(token.encode()), time.time()),
    ).fetchone()
    if not link:
        raise HTTPException(404, "SHARE_EXPIRED")
    return link


def verify_password(runtime, request, link, password):
    if not link["password_hash"]:
        return
    address = "share:" + link["id"] + ":" + request.client.host
    with closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM admin_login_failures WHERE expires<=?", (time.time(),))
        row = db.execute(
            "SELECT attempts FROM admin_login_failures WHERE address=?", (address,)
        ).fetchone()
        if row and row[0] >= 10:
            raise HTTPException(429, "LOGIN_RATE_LIMITED")
        db.execute(
            "INSERT INTO admin_login_failures VALUES (?,1,?) ON CONFLICT(address) "
            "DO UPDATE SET attempts=attempts+1",
            (address, time.time() + 900),
        )
    if not secrets.compare_digest(
        password_hash(password, link["id"].encode()).hex(), link["password_hash"]
    ):
        raise HTTPException(403, "SHARE_PASSWORD")
    with closing(runtime.database()) as db, db:
        db.execute("DELETE FROM admin_login_failures WHERE address=?", (address,))


def issue(runtime, request, db, link, file, session, mode, name):
    settings = runtime.preferences.general(db)
    grant_id, ticket = secrets.token_hex(16), secrets.token_urlsafe(32)
    origin = service_origin(runtime, request)
    expires = time.time() + settings["grantMinutes"] * 60
    if link["expires"] is not None:
        expires = min(expires, link["expires"])
    user_id = secrets.token_hex(32)
    if session:
        account = nas_accounts.account(runtime, session, db)
        expires = min(expires, account["expires"])
        if link["audience"] == "nas":
            name, user_id = account["username"], nas_id(account)
    if not client_config(runtime, file["tenant"], db):
        raise HTTPException(404, "SHARE_EXPIRED")
    limits.check_sessions(db, file["tenant"], grant_id, file["id"], settings["maxDocumentSessions"])
    db.execute(
        "INSERT INTO grants (id,tenant,file_id,mode,user_id,user_name,expires,ticket_hash,"
        "ticket_expires,allow_download,allow_copy,parent_origin,service_origin,nas_session,share_id)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            grant_id,
            file["tenant"],
            file["id"],
            mode,
            user_id,
            name,
            expires,
            digest(ticket.encode()),
            min(expires, time.time() + 60),
            link["allow_download"],
            link["allow_copy"],
            origin,
            origin,
            session,
            link["id"],
        ),
    )
    grant_context(
        request, db, db.execute("SELECT * FROM grants WHERE id=?", (grant_id,)).fetchone()
    )
    return {"grantId": grant_id, "ticket": ticket}


def open_link(runtime, request, body):
    check_origin(runtime, request)
    with closing(runtime.database()) as db:
        link = resolve(db, body.token)
    verify_password(runtime, request, link, body.password)
    session = digest(bearer(request).encode()) if link["audience"] == "nas" else link["nas_session"]
    with runtime.storage.locks.hold(f"file:{link['file_id']}"), closing(runtime.database()) as db:
        file = db.execute(
            "SELECT * FROM files WHERE id=? AND deleted_at IS NULL", (link["file_id"],)
        ).fetchone()
        if not file:
            raise HTTPException(404, "SHARE_EXPIRED")
        allowed = writable(runtime, db, file, session)
        mode = link["mode"] if allowed else "view"
        with db:
            db.execute("BEGIN IMMEDIATE")
            if dict(resolve(db, body.token)) != dict(link):
                raise HTTPException(409, "SHARE_CHANGED")
            return issue(
                runtime, request, db, link, file, session, mode, body.displayName or "访客"
            )
