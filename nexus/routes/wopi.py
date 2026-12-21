import time
from contextlib import closing
from datetime import UTC, datetime
from functools import partial
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from nexus.application.runtime import RuntimeDependency
from nexus.constants import LOCK_SECONDS
from nexus.office import extension, media_type
from nexus.origins import wopi_message_origin
from nexus.services.catalog import file_content, summary
from nexus.services.locks import current_lock, lock_conflict, wopi_file, wopi_session
from nexus.services.onlyoffice import draft_key
from nexus.services.persistence import save_document
from nexus.services.security import digest, grant_service_origin

router = APIRouter()


@router.get("/wopi/{epoch}/files/{file_id}", name="check_file_info")
def check_file_info(request: Request, file_id: str, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db, db:
        row = wopi_session(runtime, db, request, file_id)
        size = summary(runtime, row)["size"]
    return {
        "BaseFileName": row["name"],
        "BreadcrumbBrandName": "nexus office",
        "OwnerId": digest(row["tenant"].encode()),
        "UserId": row["user_id"],
        "UserFriendlyName": row["user_name"],
        "Size": size,
        "Version": row["current_hash"],
        "NexusDraftKey": draft_key(row),
        "UserCanWrite": row["access_mode"] == "edit",
        "ReadOnly": row["access_mode"] == "view",
        "SupportsUpdate": True,
        "SupportsLocks": True,
        "SupportsGetLock": True,
        "UserCanNotWriteRelative": True,
        "SupportsRename": False,
        "FileVersionPostMessage": row["kind"] == "managed",
        "DisableCopy": not bool(row["allow_download"]),
        "EnableShare": False,
        "EnableOwnerTermination": False,
        "IsAnonymousUser": False,
        "IsAdminUser": False,
        "PostMessageOrigin": wopi_message_origin(
            runtime.config, grant_service_origin(runtime, row)
        ),
        "HideSaveOption": False,
        "HideExportOption": not bool(row["allow_download"]),
        "HidePrintOption": True,
        "DisableExport": not bool(row["allow_download"]),
        "DisablePrint": True,
        "LastModifiedTime": datetime.fromtimestamp(row["saved_at"], UTC)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z"),
    }


@router.post("/wopi/{epoch}/files/{file_id}", name="lock_file")
def lock_file(request: Request, file_id: str, *, runtime: RuntimeDependency):
    operation = request.headers.get("x-wopi-override", "")
    if operation not in {"LOCK", "REFRESH_LOCK", "UNLOCK", "GET_LOCK"}:
        raise HTTPException(501, "UNSUPPORTED_WOPI_OPERATION")
    lock_id = request.headers.get("x-wopi-lock", "")
    old_lock = request.headers.get("x-wopi-oldlock")
    if operation != "GET_LOCK" and (not lock_id or len(lock_id) > 1024):
        raise HTTPException(400, "INVALID_LOCK")
    with runtime.storage.locks.hold(f"file:{file_id}"), closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        wopi_session(runtime, db, request, file_id, write=True, unlock=operation == "UNLOCK")
        existing = current_lock(db, file_id)
        if operation == "GET_LOCK":
            return Response(headers={"X-WOPI-Lock": existing})
        expected = old_lock if old_lock is not None else lock_id
        if (
            existing
            and existing != expected
            or (not existing and (operation != "LOCK" or old_lock is not None))
        ):
            return lock_conflict(existing)
        if operation == "UNLOCK":
            db.execute("DELETE FROM file_locks WHERE file_id=?", (file_id,))
        else:
            db.execute(
                "INSERT OR REPLACE INTO file_locks VALUES (?, ?, ?)",
                (file_id, lock_id, time.time() + LOCK_SECONDS),
            )
    return Response(status_code=200)


@router.get("/wopi/{epoch}/files/{file_id}/contents", name="get_file")
def get_file(request: Request, file_id: str, *, runtime: RuntimeDependency):
    with runtime.storage.locks.hold(f"file:{file_id}"):
        with closing(runtime.database()) as db:
            row = wopi_session(runtime, db, request, file_id)
        token_hash = digest(request.query_params.get("access_token", "").encode())
        try:
            content = file_content(runtime, row)
        except HTTPException as error:
            with closing(runtime.database()) as db, db:
                db.execute(
                    "UPDATE sessions SET load_error=? WHERE token_hash=?",
                    (error.detail, token_hash),
                )
            raise
        with closing(runtime.database()) as db, db:
            db.execute("UPDATE sessions SET load_error=NULL WHERE token_hash=?", (token_hash,))
        return Response(content, media_type=media_type(row["name"]))


@router.post("/wopi/{epoch}/files/{file_id}/contents", name="put_file")
async def put_file(request: Request, file_id: str, *, runtime: RuntimeDependency):
    receipt = runtime.force_receipts.get(file_id)
    file = await run_in_threadpool(partial(wopi_file, runtime), request, file_id, write=True)
    if request.headers.get("x-wopi-override") != "PUT":
        raise HTTPException(501, "UNSUPPORTED_WOPI_OPERATION")
    save_request_id = request.headers.get("x-cool-wopi-extendeddata")
    if save_request_id is not None:
        try:
            save_request_id = str(UUID(save_request_id))
        except ValueError:
            raise HTTPException(400, "INVALID_INPUT") from None
    elif request.headers.get("x-lool-wopi-isexitsave", "false").lower() not in ("true", "1"):
        save_request_id = receipt
    content = bytearray()
    upload_limit = await run_in_threadpool(runtime.preferences.limit)
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > upload_limit:
            raise HTTPException(413, "FILE_TOO_LARGE")

    result = await run_in_threadpool(
        save_document,
        runtime,
        request,
        file_id,
        bytes(content),
        extension(file["name"]),
        upload_limit,
        save_request_id,
    )
    if isinstance(result, Response):
        return result
    with closing(runtime.database()) as db:
        saved = db.execute("SELECT saved_at FROM files WHERE id=?", (file_id,)).fetchone()[0]
    modified = datetime.fromtimestamp(saved, UTC).isoformat(timespec="microseconds")
    return JSONResponse(
        {"LastModifiedTime": modified.replace("+00:00", "Z")},
        headers={"X-WOPI-ItemVersion": result},
    )
