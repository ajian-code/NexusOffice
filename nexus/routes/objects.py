"""Routes objects."""

import json
from contextlib import closing
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response, StreamingResponse

from nexus import storage_temp
from nexus.application.runtime import RuntimeDependency
from nexus.object_store import stream_chunks
from nexus.schemas import StorageBrowse, StorageObject
from nexus.services.catalog import forget_file
from nexus.services.objects import (
    is_document_object,
    object_references,
    object_store,
    protect_document_object,
    same_storage_location,
)

router = APIRouter()


@router.post("/api/v1/admin/settings/storage/objects", name="browse_storage")
def browse_storage(request: Request, body: StorageBrowse, *, runtime: RuntimeDependency):
    with object_store(runtime, request, body) as store:
        result = store.list_objects(body.search, body.cursor, body.directory)
        config = store.config
        if config.get("tempFolder"):
            result["folders"] = [
                f for f in result["folders"] if not storage_temp.reserved(config, f)
            ]
            result["objects"] = [
                i for i in result["objects"] if not storage_temp.reserved(config, i["name"])
            ]
    with closing(runtime.database()) as db:
        for item in result["objects"]:
            references = object_references(runtime, db, item["name"], config)
            item["protected"] = is_document_object(item["name"], config)
            item["linkedDocuments"] = len(references)
            item["displayName"] = "、".join(dict.fromkeys(row["name"] for row in references))
            labels = []
            if any(row["original_hash"] == row["object_hash"] for row in references):
                labels.append("原件")
            if any(row["current_hash"] == row["object_hash"] for row in references):
                labels.append("当前版本")
            item["versionLabel"] = " / ".join(labels)
    return result


@router.post(
    "/api/v1/admin/settings/storage/object/upload", status_code=201, name="upload_storage_object"
)
def upload_storage_object(
    request: Request,
    file: UploadFile,
    config: str = Form(max_length=12000),
    *,
    runtime: RuntimeDependency,
):
    name = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    if not name or name in {".", ".."} or len(name) > 200 or any(ord(c) < 32 for c in name):
        raise HTTPException(422, "INVALID_INPUT")
    try:
        body = StorageObject.model_validate_json(config)
    except ValueError:
        raise HTTPException(422, "INVALID_INPUT") from None
    with object_store(runtime, request, body) as store:
        if body.name.rsplit("/", 1)[-1] != name:
            raise HTTPException(422, "INVALID_INPUT")
        protect_document_object(body.name, store.config)
        content = file.file.read(runtime.preferences.limit() + 1)
        if len(content) > runtime.preferences.limit():
            raise HTTPException(413, "FILE_TOO_LARGE")
        store.upload(body.name, content, file.content_type or "application/octet-stream")
    return {"name": body.name, "size": len(content)}


@router.post("/api/v1/admin/settings/storage/object/download", name="download_storage_object")
def download_storage_object(request: Request, body: StorageObject, *, runtime: RuntimeDependency):
    with object_store(runtime, request, body) as store:
        stream = store.open(body.name)

    def chunks():
        with closing(stream):
            yield from stream_chunks(stream)

    filename = quote(body.name.rsplit("/", 1)[-1])
    return StreamingResponse(
        chunks(),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.post(
    "/api/v1/admin/settings/storage/object/delete", status_code=204, name="delete_storage_object"
)
def delete_storage_object(request: Request, body: StorageObject, *, runtime: RuntimeDependency):
    with (
        object_store(runtime, request, body) as store,
        runtime.storage.locks.hold("storage-configuration"),
    ):
        protect_document_object(body.name, store.config)
        store.delete(body.name)
        with closing(runtime.database()) as db, db:
            for row in db.execute(
                "SELECT id, external_config FROM files WHERE kind='storage-preview'"
            ).fetchall():
                config = json.loads(runtime.storage.profiles.decrypt(row["external_config"]))
                if config["name"] == body.name and same_storage_location(config, store.config):
                    forget_file(runtime, db, row["id"])
    return Response(status_code=204)
