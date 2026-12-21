"""Routes previews."""

import json
import time
import uuid
from contextlib import closing

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from nexus.application.runtime import RuntimeDependency
from nexus.office import PARTS, extension, validate_document
from nexus.schemas import (
    GrantRequest,
    StorageObject,
)
from nexus.services.catalog import forget_file
from nexus.services.grants import create_grant
from nexus.services.objects import object_references, object_store
from nexus.services.security import admin_access, digest, service_origin

router = APIRouter()


@router.post(
    "/api/v1/admin/settings/storage/object/preview", status_code=201, name="preview_storage_object"
)
def preview_storage_object(request: Request, body: StorageObject, *, runtime: RuntimeDependency):
    if extension(body.name) not in PARTS:
        raise HTTPException(422, "UNSUPPORTED_FORMAT")
    with object_store(runtime, request, body) as store:
        content = store.get(body.name, runtime.preferences.limit())
        config = store.config
    validate_document(content, extension(body.name), runtime.preferences.limit())
    file_id = uuid.uuid4().hex
    file_hash = digest(content)
    with closing(runtime.database()) as db, db:
        administrator = admin_access(runtime, request, db)
        for row in db.execute(
            (
                "SELECT id FROM files WHERE kind='storage-preview' AND NOT EXISTS (SELECT"
                " 1 FROM grants WHERE grants.file_id=files.id AND expires>? AND "
                "revoked=0)"
            ),
            (time.time(),),
        ).fetchall():
            forget_file(runtime, db, row["id"])
        references = object_references(runtime, db, body.name, config)
        name = references[0]["name"] if references else body.name.rsplit("/", 1)[-1]
        db.execute(
            (
                "INSERT INTO files (id, tenant, name, original_hash, current_hash, "
                "saved_at, size, kind, external_config) VALUES (?, ?, ?, ?, ?, ?, ?, "
                "'storage-preview', ?)"
            ),
            (
                file_id,
                administrator,
                name,
                file_hash,
                file_hash,
                time.time(),
                len(content),
                runtime.storage.profiles.encrypt(json.dumps({**config, "name": body.name})),
            ),
        )
    try:
        grant = create_grant(
            runtime,
            request,
            file_id,
            GrantRequest(
                mode="view",
                userId="storage-preview",
                displayName=runtime.config.admin_username,
                parentOrigin=service_origin(runtime, request),
                allowDownload=False,
            ),
        )
    except Exception:
        with closing(runtime.database()) as db, db:
            forget_file(runtime, db, file_id)
        raise
    return {**grant, "fileId": file_id}


@router.delete(
    "/api/v1/admin/settings/storage/preview/{file_id}",
    status_code=204,
    name="close_storage_preview",
)
def close_storage_preview(request: Request, file_id: str, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db, db:
        admin_access(runtime, request, db)
        row = db.execute("SELECT kind, name FROM files WHERE id=?", (file_id,)).fetchone()
        if row and row["kind"] == "storage-preview":
            request.state.file_name = row["name"]
            forget_file(runtime, db, file_id)
    return Response(status_code=204)
