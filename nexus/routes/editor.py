"""Routes editor."""

import secrets
import time
from contextlib import closing
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from nexus import limits, presence
from nexus.application.runtime import RuntimeDependency
from nexus.office import extension
from nexus.services.catalog import owned_file
from nexus.services.engine import editor_action
from nexus.services.locks import current_lock, release_unused_lock
from nexus.services.onlyoffice import request_save
from nexus.services.security import bearer, digest, grant_service_origin, valid_grant

router = APIRouter()


@router.post("/api/v1/embed/session", name="launch")
async def launch(request: Request, *, runtime: RuntimeDependency):
    token = bearer(request)

    def lookup():
        with closing(runtime.database()) as db:
            grant = valid_grant(runtime, db, token, request=request)
            file = owned_file(runtime, db, grant["tenant"], grant["file_id"])
        if file["kind"] == "managed":
            runtime.storage.check_available(file["id"], file["current_hash"])
        return grant, extension(file["name"])

    row, ext = await run_in_threadpool(lookup)
    url = await editor_action(runtime, ext, row["mode"])
    discovered = urlsplit(url.split("<", 1)[0])
    editor_origin = runtime.config.code_public_url
    if editor_origin == "self":
        editor_origin = grant_service_origin(runtime, row, request)
    public = urlsplit(editor_origin)
    wopi_token = secrets.token_urlsafe(32)

    def register():
        with (
            runtime.storage.locks.hold(f"file:{row['file_id']}"),
            closing(runtime.database()) as db,
            db,
        ):
            db.execute("BEGIN IMMEDIATE")
            active = valid_grant(runtime, db, token, request=request)
            if db.execute(
                "SELECT 1 FROM sessions WHERE grant_id=? AND expires>? AND last_seen>?",
                (active["id"], time.time(), time.time() - limits.SESSION_IDLE_SECONDS),
            ).fetchone():
                raise HTTPException(409, "EDITOR_ALREADY_OPEN")
            limits.check_sessions(
                db,
                active["tenant"],
                active["id"],
                active["file_id"],
                runtime.preferences.general(db)["maxDocumentSessions"],
            )
            db.execute("UPDATE grants SET ticket_expires=0 WHERE id=?", (active["id"],))
            release_unused_lock(db, active["file_id"])
            db.execute(
                (
                    "INSERT INTO sessions (token_hash, grant_id, expires, last_seen) VALUES "
                    "(?, ?, ?, ?)"
                ),
                (digest(wopi_token.encode()), active["id"], active["expires"], time.time()),
            )
            db.execute("DELETE FROM editor_presence WHERE grant_id=?", (active["id"],))
            presence.register(db, active["id"])
            epoch = db.execute(
                "SELECT editor_epoch FROM files WHERE id=?", (active["file_id"],)
            ).fetchone()[0]
            return active["expires"], active["id"] if active["mode"] == "view" else epoch

    expires, epoch = await run_in_threadpool(register)
    parameters = dict(parse_qsl(discovered.query))
    parameters.update(
        {
            "WOPISrc": f"{runtime.config.wopi_base_url}/wopi/{epoch}/files/{row['file_id']}",
            "lang": "zh-CN",
            "permission": row["mode"],
        }
    )
    editor_url = urlunsplit(
        (public.scheme, public.netloc, discovered.path, urlencode(parameters), "")
    )
    return {
        "editorUrl": editor_url,
        "accessToken": wopi_token,
        "accessTokenTtl": int(expires * 1000),
        "editorOrigin": editor_origin,
        "loadId": digest(wopi_token.encode()),
    }


@router.post("/api/v1/embed/save", name="force_save")
def force_save(request: Request, *, runtime: RuntimeDependency):
    token = bearer(request)
    with closing(runtime.database()) as db:
        row = valid_grant(runtime, db, token, request=request)
        if row["mode"] != "edit":
            raise HTTPException(403, "READ_ONLY")
        file_id = row["file_id"]
    # ONLYOFFICE does not echo a command id in PutFile. Keep at most one
    # command outstanding per document. PutFile itself must be free to run.
    with runtime.storage.locks.hold(f"forcesave:{file_id}"):
        with closing(runtime.database()) as db:
            row = valid_grant(runtime, db, token, request=request)
            now = time.time()
            if not db.execute(
                "SELECT 1 FROM sessions WHERE grant_id=? AND expires>? AND last_seen>?",
                (row["id"], now, now - limits.SESSION_IDLE_SECONDS),
            ).fetchone():
                raise HTTPException(409, "EDITOR_NOT_OPEN")
            file = owned_file(runtime, db, row["tenant"], file_id)
            lock = current_lock(db, file_id)
        return request_save(runtime, file, lock)
