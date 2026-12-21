"""Manage file shares from the workspace, redeem them outside it."""

import secrets
import time
from contextlib import closing
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from nexus import nas_accounts
from nexus.application.runtime import RuntimeDependency
from nexus.services import shares
from nexus.services.locks import release_unused_lock
from nexus.services.onlyoffice import ensure_saved, save_departing_editor
from nexus.services.security import check_origin, digest, password_hash

router = APIRouter()
PATH = "/api/v1/files/{file_id}/shares"


class Policy(BaseModel):
    audience: Literal["anyone", "nas"]
    mode: Literal["view", "edit"]
    duration: Literal[3600, 86400, 604800, 2592000, 0] | None = None
    allowCopy: bool = False
    allowDownload: bool = False
    password: str | None = Field(default=None, max_length=128)


class Link(BaseModel):
    token: str = Field(pattern=r"^[a-zA-Z0-9_-]{43}$")


class Visit(Link):
    displayName: str = Field(default="", max_length=40, pattern=r"^[^\x00-\x1f]*$")
    password: str = Field(default="", max_length=128)


@router.post("/api/v1/shares/info")
def share_info(request: Request, body: Link, *, runtime: RuntimeDependency):
    check_origin(runtime, request)
    with closing(runtime.database()) as db:
        link = shares.resolve(db, body.token)
        return {
            "audience": link["audience"],
            "mode": link["mode"],
            "requiresPassword": bool(link["password_hash"]),
        }


@router.post("/api/v1/shares/open")
def open_share(request: Request, body: Visit, *, runtime: RuntimeDependency):
    return shares.open_link(runtime, request, body)


@router.get(PATH)
def list_shares(request: Request, file_id: str, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db:
        _, owner, _, edit = shares.owner(runtime, request, db, file_id)
        links = db.execute(
            "SELECT * FROM share_links WHERE file_id=? AND owner_id=? "
            "AND (expires IS NULL OR expires>?) ORDER BY expires DESC",
            (file_id, owner, time.time()),
        )
        return {
            "links": [shares.describe(runtime, request, row) for row in links],
            "canEdit": edit,
            "nasEnabled": shares.nas_enabled(runtime, db),
        }


def find(db, file_id, owner, share_id):
    link = db.execute(
        "SELECT * FROM share_links WHERE id=? AND file_id=? AND owner_id=? "
        "AND (expires IS NULL OR expires>?)",
        (share_id, file_id, owner, time.time()),
    ).fetchone()
    if not link:
        raise HTTPException(404, "SHARE_EXPIRED")
    return link


def save_policy(runtime, request, db, file_id, body, share_id=None):
    file, owner, session, edit = shares.owner(runtime, request, db, file_id)
    old = find(db, file_id, owner, share_id) if share_id else None
    if old and old["audience"] != body.audience:
        raise HTTPException(422, "SHARE_CHANGED")
    if body.audience == "nas" and not shares.nas_enabled(runtime, db):
        raise HTTPException(409, "NAS_SETUP")
    allowed = shares.writable(runtime, db, file, session)
    if body.mode == "edit" and not (edit and allowed):
        raise HTTPException(403, "SHARE_READ_ONLY")
    share_id = share_id or secrets.token_hex(16)
    if old:
        encrypted, token_hash = old["encrypted_token"], old["token_hash"]
    else:
        token = secrets.token_urlsafe(32)
        encrypted, token_hash = runtime.storage.profiles.encrypt(token), digest(token.encode())
    secret = old["password_hash"] if old else None
    if body.password is not None:
        secret = password_hash(body.password, share_id.encode()).hex() if body.password else None
    expires = old["expires"] if old else time.time() + 604800
    if body.duration is not None:
        expires = time.time() + body.duration if body.duration else None
    if body.audience == "nas":
        session = None
    elif session:
        limit = nas_accounts.account(runtime, session, db)["expires"]
        expires = min(limit, expires or limit)
    with db:
        db.execute("BEGIN IMMEDIATE")
        shares.owner(runtime, request, db, file_id)
        if old:
            find(db, file_id, owner, share_id)
            revoke(db, file_id, share_id)
        db.execute(
            "INSERT INTO share_links (id,file_id,owner_id,token_hash,encrypted_token,audience,"
            "mode,allow_download,allow_copy,password_hash,expires,nas_session) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                share_id,
                file_id,
                owner,
                token_hash,
                encrypted,
                body.audience,
                body.mode,
                body.allowDownload,
                body.allowCopy,
                secret,
                expires,
                session,
            ),
        )
        request.state.mode = body.mode
        return shares.describe(runtime, request, find(db, file_id, owner, share_id))


@router.post(PATH, status_code=201)
def create_share(request: Request, file_id: str, body: Policy, *, runtime: RuntimeDependency):
    with runtime.storage.locks.hold(f"file:{file_id}"), closing(runtime.database()) as db:
        return save_policy(runtime, request, db, file_id, body)


def revoke(db, file_id, share_id):
    for row in db.execute("SELECT id FROM grants WHERE share_id=? AND revoked=0", (share_id,)):
        ensure_saved(db, row[0])
    db.execute(
        "UPDATE grants SET revoked=1, ticket_hash=NULL, browser_hash=NULL WHERE share_id=?",
        (share_id,),
    )
    db.execute(
        "UPDATE sessions SET expires=MIN(expires, ?) WHERE grant_id IN "
        "(SELECT id FROM grants WHERE share_id=?)",
        (time.time(), share_id),
    )
    db.execute("DELETE FROM share_links WHERE id=?", (share_id,))
    release_unused_lock(db, file_id)


def change(runtime, request, file_id, share_id, body=None):
    with runtime.storage.locks.hold(f"forcesave:{file_id}", blocking=False) as acquired:
        if not acquired:
            raise HTTPException(409, "SAVE_IN_PROGRESS")
        with closing(runtime.database()) as db:
            file, owner, _, _ = shares.owner(runtime, request, db, file_id)
            find(db, file_id, owner, share_id)
            writers = db.execute(
                "SELECT id FROM grants WHERE share_id=? AND mode='edit' "
                "AND revoked=0 AND expires>?",
                (share_id, time.time()),
            ).fetchall()
        for writer in writers:
            save_departing_editor(runtime, file, writer[0], revoking=True)
        with (
            runtime.storage.locks.hold(f"file:{file_id}", blocking=False) as ready,
            closing(runtime.database()) as db,
        ):
            if not ready:
                raise HTTPException(409, "SAVE_IN_PROGRESS")
            if body:
                return save_policy(runtime, request, db, file_id, body, share_id)
            with db:
                db.execute("BEGIN IMMEDIATE")
                shares.owner(runtime, request, db, file_id)
                find(db, file_id, owner, share_id)
                revoke(db, file_id, share_id)
    return Response(status_code=204)


@router.put(PATH + "/{share_id}")
def update_share(
    request: Request, file_id: str, share_id: str, body: Policy, *, runtime: RuntimeDependency
):
    return change(runtime, request, file_id, share_id, body)


@router.delete(PATH + "/{share_id}", status_code=204)
def revoke_share(request: Request, file_id: str, share_id: str, *, runtime: RuntimeDependency):
    return change(runtime, request, file_id, share_id)
