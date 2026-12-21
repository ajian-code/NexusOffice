"""Signed server-to-server requests for the local ONLYOFFICE document server."""

import base64
import hashlib
import hmac
import json
import os
import time
from contextlib import closing
from uuid import uuid4

import httpx
from fastapi import HTTPException

from nexus import limits
from nexus.services.locks import current_lock


def encoded(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def sign(params, operation):
    header = encoded(b'{"alg":"HS256","typ":"JWT"}')
    claims = {**params, "exp": int(time.time()) + 90, "operation": operation}
    payload = encoded(json.dumps(claims, separators=(",", ":")).encode())
    message = f"{header}.{payload}"
    key = os.environ["ONLYOFFICE_JWT_SECRET"].encode()
    return message + "." + encoded(hmac.digest(key, message.encode(), "sha256"))


def draft_key(row):
    secret = os.environ.get("ONLYOFFICE_JWT_SECRET")
    if not secret or row["access_mode"] != "edit" or not row["allow_download"]:
        return None
    # A new grant for the same user can open this file's encrypted local draft.
    scope = json.dumps(["draft/v1", row["tenant"], row["id"], row["user_id"]]).encode()
    return base64.b64encode(hmac.digest(secret.encode(), scope, "sha256")).decode()


def editor_key(runtime, file):
    # ONLYOFFICE 10.0 derives its WOPI lock from the entire edit URL. Never
    # forward an arbitrary client-provided key to the privileged command API.
    src = f"{runtime.config.wopi_base_url}/wopi/{file['editor_epoch']}/files/{file['id']}"
    parts = json.dumps(["wopi/doc-id/v2", "edit", src], separators=(",", ":"))
    return "wopi_" + encoded(hashlib.sha256(parts.encode()).digest())


def save_departing_editor(runtime, file, grant_id, *, revoking=False):
    # A business host can hold its own document lock during revocation. External
    # callbacks must finish before the host starts closing the session.
    if file["kind"] not in {"managed", "nas"}:
        return
    now = time.time()
    with closing(runtime.database()) as db:
        writer = db.execute(
            "SELECT 1 FROM grants g JOIN sessions s ON s.grant_id=g.id "
            "WHERE g.file_id=? AND g.id=? AND g.mode='edit' AND g.revoked=0 AND g.expires>? "
            "AND s.expires>? AND s.last_seen>? LIMIT 1",
            (file["id"], grant_id, now, now, now - limits.SESSION_IDLE_SECONDS),
        ).fetchone()
        if not writer:
            return
        lock = current_lock(db, file["id"])
    if lock != editor_key(runtime, file):
        if (lock and lock.startswith("wopi_")) or file["save_error"]:
            raise HTTPException(409, "EDITOR_LOCK_MISMATCH")
        return
    # Docs may write the entire room using the most recent author's token.
    # A direct DELETE can race the outgoing cell lock or an earlier peer save.
    started = time.monotonic()
    request_save(runtime, file, lock)
    if revoking:
        time.sleep(max(0, 0.35 - (time.monotonic() - started)))
        with closing(runtime.database()) as db:
            fresh = db.execute("SELECT * FROM files WHERE id=?", (file["id"],)).fetchone()
            if not fresh or current_lock(db, file["id"]) != lock:
                raise HTTPException(409, "EDITOR_LOCK_MISMATCH")
        request_save(runtime, fresh, lock)


def ensure_saved(db, grant_id):
    if db.execute(
        "SELECT 1 FROM grants g JOIN files f ON f.id=g.file_id "
        "JOIN editor_presence p ON p.grant_id=g.id WHERE g.id=? AND g.mode='edit' "
        "AND f.kind IN ('managed','nas') AND g.revoked=0 AND p.paused=0 "
        "AND p.last_seen>? AND (p.dirty_at>=f.saved_at OR f.save_error IS NOT NULL)",
        (grant_id, time.time() - limits.SESSION_IDLE_SECONDS),
    ).fetchone():
        raise HTTPException(409, "SAVE_UNCONFIRMED")


def request_save(runtime, file, lock):
    expected = editor_key(runtime, file)
    if not lock or lock != expected:
        raise HTTPException(409, "EDITOR_LOCK_MISMATCH")
    # One command at a time per room. Only writes starting during this command
    # can use its receipt. An earlier upload finishing later is not confirmation.
    receipt = str(uuid4())
    runtime.force_receipts[file["id"]] = receipt
    try:
        return issue_command(runtime, file, expected, receipt)
    finally:
        runtime.force_receipts.pop(file["id"], None)


def issue_command(runtime, file, expected, receipt):
    body = {"c": "forcesave", "key": expected}
    try:
        res = runtime.commands.post(
            f"{runtime.config.code_internal_url}/command",
            json={"token": sign(body, "command")},
        )
        res.raise_for_status()
        error = res.json()["error"]
    except (httpx.HTTPError, ValueError, KeyError):
        raise HTTPException(502, "EDITOR_UNAVAILABLE") from None
    if error not in (0, 4):
        raise HTTPException(502, "SAVE_UNCONFIRMED")
    if error == 0:
        wait_for_write(runtime, file, receipt)
        return {"unchanged": False, "previousSave": file["saved_at"], "receipt": receipt}
    return {"unchanged": error == 4, "previousSave": file["saved_at"]}


def wait_for_write(runtime, file, receipt):
    deadline = time.monotonic() + 30
    with closing(runtime.database()) as db:
        while time.monotonic() < deadline:
            saved = db.execute(
                "SELECT recent_save_ids, save_error, save_error_at, editor_epoch "
                "FROM files WHERE id=?",
                (file["id"],),
            ).fetchone()
            if not saved or saved["editor_epoch"] != file["editor_epoch"]:
                raise HTTPException(409, "EDITOR_LOCK_MISMATCH")
            if saved["save_error_at"] > file["save_error_at"]:
                raise HTTPException(502, saved["save_error"])
            if receipt in json.loads(saved["recent_save_ids"]):
                return
            time.sleep(0.05)
    raise HTTPException(504, "SAVE_UNCONFIRMED")
