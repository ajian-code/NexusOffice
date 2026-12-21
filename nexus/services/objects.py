"""Services objects."""

from __future__ import annotations

from contextlib import closing, contextmanager
from typing import TYPE_CHECKING

from fastapi import HTTPException, Request

if TYPE_CHECKING:
    from nexus.application.runtime import Runtime
from nexus import storage_temp
from nexus.configuration import StorageSettings
from nexus.object_store import ObjectStore
from nexus.services.security import admin_access


@contextmanager
def object_store(runtime: Runtime, request: Request, body: StorageSettings):
    with closing(runtime.database()) as db:
        admin_access(runtime, request, db)
        config = runtime.storage.profiles.connection_config(body, db)
    if config["provider"] == "local":
        raise HTTPException(400, "OBJECT_STORAGE_REQUIRED")
    if storage_temp.reserved(config, getattr(body, "directory", "") or getattr(body, "name", "")):
        raise HTTPException(409, "STORAGE_MANAGED_OBJECT")
    try:
        yield ObjectStore(config)
    except HTTPException:
        raise
    except Exception as error:
        if callable(getattr(error, "unwrap", None)):
            error = error.unwrap() or error
        status = getattr(error, "status_code", None)
        if not status:
            status = (
                getattr(error, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode")
            )
        codes = {
            403: "STORAGE_ACCESS_DENIED",
            404: "STORAGE_OBJECT_NOT_FOUND",
            409: "STORAGE_OBJECT_EXISTS",
            412: "STORAGE_OBJECT_EXISTS",
        }
        raise HTTPException(
            status if status in codes else 502, codes.get(status, "STORAGE_UNAVAILABLE")
        ) from None


def same_storage_location(left: dict, right: dict) -> bool:
    return all(
        left.get(key) == right.get(key) for key in ("provider", "endpoint", "bucket", "prefix")
    )


def object_references(runtime: Runtime, db, name: str, config: dict):
    blob = db.execute("SELECT * FROM blobs WHERE object_key=?", (name,)).fetchone()
    if not blob or not blob["profile_id"]:
        return []
    if not same_storage_location(runtime.storage.profiles.profile(blob["profile_id"], db), config):
        return []
    return db.execute(
        "SELECT id, name, original_hash, current_hash, ? AS object_hash FROM files WHERE "
        "id=? AND kind='managed' AND (original_hash=? OR current_hash=? OR EXISTS "
        "(SELECT 1 FROM file_versions WHERE file_id=files.id AND hash=?))",
        (blob["hash"], blob["file_id"], blob["hash"], blob["hash"], blob["hash"]),
    ).fetchall()


def is_document_object(name, config):
    return "documents" in f"{config['prefix']}/{name}".split("/")


def protect_document_object(name, config):
    if is_document_object(name, config):
        raise HTTPException(409, "STORAGE_MANAGED_OBJECT")
