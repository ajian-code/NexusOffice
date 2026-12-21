"""Routes external."""

import json
import time
import uuid
from contextlib import closing, nullcontext

from fastapi import APIRouter, HTTPException, Request

from nexus import documents, external_files, limits
from nexus.application.runtime import RuntimeDependency
from nexus.office import extension, validate_document
from nexus.services.catalog import external_config, owned_file, summary
from nexus.services.security import client_config, tenant_access

router = APIRouter()


@router.post("/api/v1/files/external", status_code=201, name="register_external_file")
def register_external_file(
    request: Request, body: external_files.ExternalFile, *, runtime: RuntimeDependency
):
    if not request.headers.get("x-client-id"):
        raise HTTPException(403, "BACKEND_ONLY")
    tenant = tenant_access(runtime, request)
    config = body.model_dump(by_alias=True)
    external_files.check_callback_origins(config, client_config(runtime, tenant)["file_origins"])
    external_files.check_business_origin(config, client_config(runtime, tenant)["origins"])
    if body.size > runtime.preferences.limit():
        raise HTTPException(413, "FILE_TOO_LARGE")
    with runtime.storage.locks.hold(f"external:{tenant}:{body.external_id}"):
        with closing(runtime.database()) as db:
            previous = db.execute(
                "SELECT id FROM files WHERE tenant=? AND external_id=? AND kind='external'",
                (tenant, body.external_id),
            ).fetchone()
        guard = (
            runtime.storage.locks.hold(f"file:{previous['id']}", blocking=False)
            if previous
            else nullcontext(True)
        )
        with guard as available:
            # The caller may hold its document row while registering. Waiting for
            # a save here would deadlock its write callback on that same row.
            if not available:
                raise HTTPException(409, "EXTERNAL_FILE_BUSY")
            content = external_files.read(
                config, body.version, body.size, runtime.preferences.limit()
            )
            validate_document(content, extension(body.name), runtime.preferences.limit())
            return persist_external(runtime, request, body, tenant, config)


def persist_external(runtime, request, body, tenant, config):
    with closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        tenant_access(runtime, request)
        external_files.check_callback_origins(
            config, client_config(runtime, tenant, db)["file_origins"]
        )
        external_files.check_business_origin(config, client_config(runtime, tenant, db)["origins"])
        previous = db.execute(
            "SELECT * FROM files WHERE tenant=? AND external_id=? AND kind='external'",
            (tenant, body.external_id),
        ).fetchone()
        file_id = previous["id"] if previous else uuid.uuid4().hex
        if previous and previous["deleted_at"] is not None:
            limits.check_file_count(db, tenant)
        if previous:
            if extension(previous["name"]) != extension(body.name):
                raise HTTPException(422, "FORMAT_CHANGE_FORBIDDEN")
            version_changed = previous["current_hash"] != body.version
            previous_config = external_config(runtime, previous, db)
            previous_config.setdefault("versionPolicy", "latest")
            access_changed = any(
                previous_config.get(key) != config.get(key)
                for key in ("readUrl", "writeUrl", "callbackToken", "versionPolicy")
            )
            if (version_changed or access_changed) and runtime.recovery.info(file_id):
                raise HTTPException(409, "EXTERNAL_RECOVERY_REQUIRED")
            editing = db.execute(
                (
                    "SELECT 1 FROM sessions JOIN grants ON sessions.grant_id=grants.id WHERE "
                    "grants.file_id=? AND grants.mode='edit' AND grants.revoked=0 AND "
                    "sessions.expires>? AND grants.expires>? LIMIT 1"
                ),
                (file_id, time.time(), time.time()),
            ).fetchone()
            if editing and (version_changed or access_changed):
                raise HTTPException(409, "EXTERNAL_FILE_BUSY")
            if version_changed or access_changed:
                documents.revoke_document(db, file_id)
            db.execute(
                (
                    "UPDATE files SET deleted_at=NULL, name=?, current_hash=?, size=?, "
                    "external_config=?, saved_at=? WHERE id=?"
                ),
                (
                    body.name,
                    body.version,
                    body.size,
                    runtime.storage.profiles.encrypt(json.dumps(config)),
                    time.time() if version_changed else previous["saved_at"],
                    file_id,
                ),
            )
        else:
            limits.check_file_count(db, tenant)
            db.execute(
                (
                    "INSERT INTO files (id, tenant, name, original_hash, current_hash, "
                    "saved_at, save_count, size, kind, external_id, external_config) VALUES "
                    "(?, ?, ?, ?, ?, ?, 0, ?, 'external', ?, ?)"
                ),
                (
                    file_id,
                    tenant,
                    body.name,
                    body.version,
                    body.version,
                    time.time(),
                    body.size,
                    body.external_id,
                    runtime.storage.profiles.encrypt(json.dumps(config)),
                ),
            )
        db.execute("UPDATE files SET created_at=saved_at WHERE id=? AND created_at=0", (file_id,))
        return summary(runtime, owned_file(runtime, db, tenant, file_id, request=request))
