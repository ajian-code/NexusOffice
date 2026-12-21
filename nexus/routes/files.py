"""Routes files."""

from contextlib import closing
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response

from nexus import documents, limits, nas
from nexus.application.runtime import RuntimeDependency
from nexus.office import OfficeFormat, extension, valid_name
from nexus.schemas import RenameFile
from nexus.services.catalog import (
    create_managed_file,
    download_response,
    file_content,
    forget_file,
    owned_file,
    summary,
)
from nexus.services.security import admin_access, is_admin_workspace, tenant_access

router = APIRouter()


@router.get("/api/v1/files", name="list_files")
def list_files(
    request: Request,
    deleted: bool = False,
    page: int | None = Query(default=None, ge=1),
    pageSize: int = Query(default=30, ge=1, le=100),
    search: str = Query(default="", max_length=200),
    clientId: str = "",
    file_format: Annotated[OfficeFormat | None, Query(alias="format")] = None,
    sort: Literal["saved", "name", "created"] = "saved",
    *,
    runtime: RuntimeDependency,
):
    tenant = tenant_access(runtime, request)
    with closing(runtime.database()) as db:
        rows, total = documents.listing(
            db,
            tenant,
            is_admin_workspace(runtime, request, db),
            deleted=deleted,
            search=search,
            client_id=clientId,
            file_format=file_format,
            sort=sort,
            page=page,
            page_size=pageSize,
        )
        items = [summary(runtime, row) for row in rows]
        return (
            {
                "items": items,
                "total": total,
                "page": page,
                "pageSize": pageSize,
                "trashRetentionDays": runtime.storage.settings.general()["trashRetentionDays"],
            }
            if page
            else items
        )


@router.post("/api/v1/admin/recent")
def recent_files(request: Request, ids: list[str], *, runtime: RuntimeDependency):
    # The browser keeps only IDs. Never resolve a path against a different NAS.
    with closing(runtime.database()) as db:
        tenant = admin_access(runtime, request, db)
        if not ids or len(ids) > 20 or any(len(key) != 32 for key in ids):
            raise HTTPException(422, "INVALID_INPUT")
        keys = ",".join("?" for _ in ids)
        rows = db.execute(
            "SELECT files.*, clients.name AS client_name FROM files LEFT JOIN clients "
            "ON clients.id=files.tenant WHERE deleted_at IS NULL AND kind!='storage-preview' "
            f"AND files.id IN ({keys})",
            tuple(ids),
        ).fetchall()
        found = {}
        for row in rows:
            if row["kind"] == "nas":
                if row["tenant"] != tenant:
                    continue
                try:
                    config = nas.file_config(runtime, row, db)
                except HTTPException as error:
                    if error.detail == "NAS_CHANGED":
                        continue
                    raise
                found[row["id"]] = {
                    **summary(runtime, row),
                    "nas": {"path": config["path"], "share": nas.identity(config)},
                }
            else:
                found[row["id"]] = summary(runtime, row)
        return [found[key] for key in ids if key in found]


@router.post("/api/v1/files", status_code=201, name="upload")
def upload(request: Request, file: UploadFile, *, runtime: RuntimeDependency):
    tenant_access(runtime, request)
    name = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    if not valid_name(name):
        raise HTTPException(422, "UNSUPPORTED_FORMAT")
    content = file.file.read(runtime.preferences.limit() + 1)
    return create_managed_file(runtime, request, name, content)


@router.post("/api/v1/files/{file_id}/copy", status_code=201, name="copy_file")
def copy_file(request: Request, file_id: str, *, runtime: RuntimeDependency):
    tenant = tenant_access(runtime, request)
    with runtime.storage.locks.hold(f"file:{file_id}"):
        with closing(runtime.database()) as db:
            row = owned_file(runtime, db, tenant, file_id, request=request)
            if row["kind"] not in {"managed", "external"}:
                raise HTTPException(404, "FILE_NOT_FOUND")
        content = file_content(runtime, row)
        return create_managed_file(runtime, request, row["name"], content, source_id=file_id)


@router.get("/api/v1/files/{file_id}", name="details")
def details(
    request: Request, file_id: str, includeDeleted: bool = False, *, runtime: RuntimeDependency
):
    tenant = tenant_access(runtime, request)
    with closing(runtime.database()) as db, db:
        return summary(
            runtime,
            owned_file(
                runtime, db, tenant, file_id, request=request, include_deleted=includeDeleted
            ),
        )


@router.get("/api/v1/files/{file_id}/download", name="download")
def download(
    request: Request,
    file_id: str,
    original: bool = False,
    *,
    runtime: RuntimeDependency,
):
    tenant = tenant_access(runtime, request)
    with runtime.storage.locks.hold(f"file:{file_id}"):
        with closing(runtime.database()) as db:
            row = owned_file(runtime, db, tenant, file_id, request=request)
        return download_response(runtime, row, original)


@router.delete("/api/v1/files/{file_id}", status_code=204, name="delete_file")
def delete_file(request: Request, file_id: str, *, runtime: RuntimeDependency):
    tenant = tenant_access(runtime, request)
    with closing(runtime.database()) as db:
        owned_file(runtime, db, tenant, file_id, request=request, include_deleted=True)
    with runtime.storage.locks.hold(f"file:{file_id}", blocking=False) as available:
        if not available:
            raise HTTPException(409, "SAVE_IN_PROGRESS")
        with closing(runtime.database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = owned_file(runtime, db, tenant, file_id, request=request, include_deleted=True)
            if row["kind"] == "nas":
                raise HTTPException(409, "NAS_MANAGE_ON_SERVER")
            if row["deleted_at"] is None:
                documents.ensure_idle(db, file_id)
                documents.trash(db, file_id)
    return Response(status_code=204)


@router.patch("/api/v1/files/{file_id}", name="rename_file")
def rename_file(request: Request, file_id: str, body: RenameFile, *, runtime: RuntimeDependency):
    tenant = tenant_access(runtime, request)
    with runtime.storage.locks.hold(f"file:{file_id}"), closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = owned_file(runtime, db, tenant, file_id, request=request)
        if row["kind"] == "nas":
            raise HTTPException(409, "NAS_MANAGE_ON_SERVER")
        if extension(row["name"]) != extension(body.name):
            raise HTTPException(422, "FORMAT_CHANGE_FORBIDDEN")
        db.execute("UPDATE files SET name=? WHERE id=?", (body.name, file_id))
        request.state.file_name = body.name
        return summary(runtime, owned_file(runtime, db, row["tenant"], file_id))


@router.post("/api/v1/files/{file_id}/restore", name="restore_file")
def restore_file(request: Request, file_id: str, *, runtime: RuntimeDependency):
    tenant = tenant_access(runtime, request)
    with runtime.storage.locks.hold(f"file:{file_id}"), closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = owned_file(runtime, db, tenant, file_id, request=request, include_deleted=True)
        if row["deleted_at"] is not None:
            limits.check_file_count(db, row["tenant"])
        db.execute("UPDATE files SET deleted_at=NULL WHERE id=?", (file_id,))
        return summary(runtime, owned_file(runtime, db, row["tenant"], file_id))


@router.delete("/api/v1/files/{file_id}/purge", status_code=204, name="purge_file")
def purge_file(request: Request, file_id: str, *, runtime: RuntimeDependency):
    tenant = tenant_access(runtime, request)
    with runtime.storage.locks.hold(f"file:{file_id}"):
        with closing(runtime.database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = owned_file(runtime, db, tenant, file_id, request=request, include_deleted=True)
            if row["deleted_at"] is None:
                raise HTTPException(409, "FILE_NOT_TRASHED")
            hashes = documents.hashes(db, file_id) | {row["original_hash"], row["current_hash"]}
            forget_file(runtime, db, file_id)
        if row["kind"] == "managed":
            for file_hash in hashes:
                runtime.storage.prune(file_id, file_hash)
    return Response(status_code=204)
