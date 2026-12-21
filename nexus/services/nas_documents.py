"""Index one NAS original for all participants, without sharing access rights."""

import hashlib
import json
import secrets
import time
from contextlib import closing

from fastapi import HTTPException

from nexus import documents, limits, nas, nas_accounts
from nexus.office import extension, valid_name, validate_document
from nexus.services.catalog import summary
from nexus.services.security import admin_access, digest, service_origin


def document_id(tenant, config, path):
    key = path.casefold() if config.get("protocol") == "smb" else path
    scope = nas_accounts.scope(config, path)
    return hashlib.sha256(json.dumps([tenant, scope, key]).encode()).hexdigest()[:32]


def register(runtime, request, config, path, *, session=None, mode="edit"):
    tenant = runtime.config.admin_client_id
    login = config
    if session:
        config, path = nas_accounts.location(login, path)
    else:
        nas_accounts.validate_path(config, path)
    name = path.split("/")[-1]
    if not valid_name(name) or (
        config.get("protocol") == "smb" and not config["folder"] and "/" not in path
    ):
        raise HTTPException(422, "UNSUPPORTED_FORMAT")
    file_id = document_id(tenant, config, path)
    scope = nas_accounts.scope(config, path)
    with runtime.storage.locks.hold(f"file:{file_id}"):
        limit = runtime.preferences.limit()
        data, writable = nas.fetch(config, path, limit)
        if session and writable and config["protocol"] == "webdav":
            writable = nas_accounts.dav_writable(config, path)
        validate_document(data, extension(name), limit)
        version = nas.version(data)
        link = {"share": scope, "path": path, "writable": writable if not session else False}
        if session:
            link["personal"] = True
        with closing(runtime.database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if session:
                if nas_accounts.account(runtime, session, db) != login:
                    raise HTTPException(409, "NAS_CHANGED")
            else:
                admin_access(runtime, request, db)
                if nas.saved_connection(runtime, db) != config:
                    raise HTTPException(409, "NAS_CHANGED")
            row = index_file(runtime, db, tenant, file_id, link, name, version, len(data))
            request.state.file_id = file_id
            request.state.file_name = name
            result = summary(runtime, row)
            if session:
                result["canEdit"] = writable
                selected = "edit" if writable and mode == "edit" else "view"
                result["access"] = issue(runtime, request, db, row, login, session, selected)
            return result


def index_file(runtime, db, tenant, file_id, link, name, version, size):
    row = db.execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone()
    if not row:
        limits.check_file_count(db, tenant)
        now = time.time()
        db.execute(
            "INSERT INTO files (id,tenant,name,original_hash,current_hash,saved_at,"
            "created_at,size,kind,external_config,editor_epoch) "
            "VALUES (?,?,?,?,?,?,?,?,'nas',?,?)",
            (
                file_id,
                tenant,
                name,
                version,
                version,
                now,
                now,
                size,
                runtime.storage.profiles.encrypt(json.dumps(link)),
                secrets.randbits(30),
            ),
        )
    else:
        if row["kind"] != "nas" or row["tenant"] != tenant:
            raise HTTPException(409, "NAS_CONFLICT")
        old = json.loads(runtime.storage.profiles.decrypt(row["external_config"]))
        if old["path"] != link["path"] or old["share"] != link["share"]:
            raise HTTPException(409, "NAS_CONFLICT")
        if version != row["current_hash"] or (
            not link.get("personal")
            and not old.get("personal")
            and old["writable"] != link["writable"]
        ):
            documents.ensure_idle(db, file_id)
            documents.revoke_document(db, file_id)
            db.execute(
                "UPDATE files SET current_hash=?,size=?,saved_at=?,"
                "editor_epoch=editor_epoch+1 WHERE id=?",
                (version, size, time.time(), file_id),
            )
        if not link.get("personal") and old != link:
            db.execute(
                "UPDATE files SET external_config=? WHERE id=?",
                (runtime.storage.profiles.encrypt(json.dumps(link)), file_id),
            )
    return db.execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone()


def nas_id(config):
    return digest(json.dumps(["nas", config["scope"], config["username"]]).encode())


def issue(runtime, request, db, row, config, session, mode):
    token = secrets.token_urlsafe(32)
    grant_id = secrets.token_hex(16)
    origin = service_origin(runtime, request)
    user_id = nas_id(config)
    limits.check_sessions(
        db,
        row["tenant"],
        grant_id,
        row["id"],
        runtime.preferences.general(db)["maxDocumentSessions"],
    )
    db.execute(
        "INSERT INTO grants (id,tenant,file_id,mode,user_id,user_name,expires,ticket_expires,"
        "browser_hash,allow_download,parent_origin,service_origin,nas_session) "
        "VALUES (?,?,?,?,?,?,?,0,?,1,?,?,?)",
        (
            grant_id,
            row["tenant"],
            row["id"],
            mode,
            user_id,
            config["username"],
            config["expires"],
            digest(token.encode()),
            origin,
            origin,
            session,
        ),
    )
    request.state.grant_id = grant_id
    request.state.mode = mode
    return {"token": token, "mode": mode}
