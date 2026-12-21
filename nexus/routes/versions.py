"""Routes versions."""

import time
from contextlib import closing
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from nexus import documents
from nexus.application.runtime import RuntimeDependency
from nexus.office import media_type
from nexus.services.catalog import owned_file, summary
from nexus.services.security import tenant_access

router = APIRouter()


class RestoreVersion(BaseModel):
    expectedRevision: int = Field(ge=0, strict=True)


class DeleteVersions(BaseModel):
    versionIds: list[str] = Field(min_length=1, max_length=200)


@router.post("/api/v1/files/{file_id}/versions/delete", name="delete_versions")
def delete_versions(
    request: Request, file_id: str, body: DeleteVersions, *, runtime: RuntimeDependency
):
    return remove_versions(runtime, request, file_id, body.versionIds)


@router.delete("/api/v1/files/{file_id}/versions/{version_id}", name="delete_version")
def delete_version(request: Request, file_id: str, version_id: str, *, runtime: RuntimeDependency):
    return remove_versions(runtime, request, file_id, [version_id])


def remove_versions(runtime, request, file_id, version_ids):
    tenant = tenant_access(runtime, request)
    ids = set(version_ids)
    placeholders = ",".join("?" for _ in ids)
    with runtime.storage.locks.hold(f"file:{file_id}"):
        with closing(runtime.database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = owned_file(runtime, db, tenant, file_id, request=request)
            if row["kind"] != "managed":
                raise HTTPException(400, "EXTERNAL_HISTORY_UNAVAILABLE")
            versions = db.execute(
                f"SELECT * FROM file_versions WHERE file_id=? AND id IN ({placeholders})",
                (file_id, *ids),
            ).fetchall()
            if len(versions) != len(ids):
                raise HTTPException(404, "VERSION_NOT_FOUND")
            if any(
                version["source"] == "original" or version["hash"] == row["current_hash"]
                for version in versions
            ):
                raise HTTPException(409, "VERSION_PROTECTED")
            db.executemany(
                "DELETE FROM file_versions WHERE id=? AND file_id=?",
                [(version_id, file_id) for version_id in ids],
            )
        for file_hash in {version["hash"] for version in versions}:
            runtime.storage.prune(file_id, file_hash)
    return Response(status_code=204)


@router.get("/api/v1/files/{file_id}/versions", name="list_versions")
def list_versions(request: Request, file_id: str, *, runtime: RuntimeDependency):
    tenant = tenant_access(runtime, request)
    with closing(runtime.database()) as db:
        return documents.history(db, owned_file(runtime, db, tenant, file_id, request=request))


@router.get("/api/v1/files/{file_id}/versions/{version_id}/download", name="download_version")
def download_version(
    request: Request, file_id: str, version_id: str, *, runtime: RuntimeDependency
):
    tenant = tenant_access(runtime, request)
    with runtime.storage.locks.hold(f"file:{file_id}"):
        with closing(runtime.database()) as db:
            row = owned_file(runtime, db, tenant, file_id, request=request)
            version = db.execute(
                "SELECT * FROM file_versions WHERE id=? AND file_id=?", (version_id, file_id)
            ).fetchone()
            if version is None:
                raise HTTPException(404, "VERSION_NOT_FOUND")
        return Response(
            runtime.storage.read(file_id, version["hash"]),
            media_type=media_type(row["name"]),
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(row['name'])}"},
        )


@router.post("/api/v1/files/{file_id}/versions/{version_id}/restore", name="restore_version")
def restore_version(
    request: Request,
    file_id: str,
    version_id: str,
    body: RestoreVersion,
    *,
    runtime: RuntimeDependency,
):
    tenant = tenant_access(runtime, request)
    with runtime.storage.locks.hold(f"file:{file_id}"):
        with closing(runtime.database()) as db:
            owned_file(runtime, db, tenant, file_id, request=request)
            version = db.execute(
                "SELECT * FROM file_versions WHERE id=? AND file_id=?", (version_id, file_id)
            ).fetchone()
            if version is None:
                raise HTTPException(404, "VERSION_NOT_FOUND")
            documents.ensure_idle(db, file_id)
        runtime.storage.read(file_id, version["hash"])
        with closing(runtime.database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = owned_file(runtime, db, tenant, file_id, request=request)
            documents.ensure_idle(db, file_id)
            if row["save_count"] != body.expectedRevision:
                raise HTTPException(409, "FILE_VERSION_CONFLICT")
            if row["current_hash"] == version["hash"]:
                return summary(runtime, row)
            documents.revoke_document(db, file_id)
            db.execute(
                (
                    "UPDATE files SET current_hash=?, size=?, saved_at=?, "
                    "save_count=save_count+1 WHERE id=?"
                ),
                (version["hash"], version["size"], time.time(), file_id),
            )
            row = owned_file(runtime, db, row["tenant"], file_id)
            removed = documents.remember(
                db,
                row,
                "restore",
                request.state.actor,
                request.state.display_name,
                runtime.preferences.general(db)["versionRetention"],
            )
            result = summary(runtime, row)
        for file_hash in removed:
            runtime.storage.prune(file_id, file_hash)
        return result
