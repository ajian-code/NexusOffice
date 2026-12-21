"""NAS sign-in and file operations scoped to the current account."""

import json
import secrets
import time
from contextlib import ExitStack, closing, contextmanager
from io import BytesIO
from typing import Literal
from urllib.parse import quote
from zipfile import ZipFile

from fastapi import APIRouter, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field

from nexus import documents, nas, nas_accounts, nas_files, storage_temp
from nexus.application.runtime import RuntimeDependency
from nexus.office import extension, media_type, valid_name
from nexus.origins import workspace_request_origin
from nexus.services.catalog import forget_file
from nexus.services.locks import current_lock
from nexus.services.nas_documents import document_id, register
from nexus.services.security import admin_access, bearer, digest

router = APIRouter()


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=128, pattern=r"^[^:\x00-\x1f]+$")
    password: str = Field(min_length=1, max_length=1024)


class Open(BaseModel):
    path: str = Field(min_length=1, max_length=2048)
    share: str = Field(min_length=64, max_length=64)
    mode: Literal["view", "edit"] = "edit"


def check_origin(runtime, request):
    if request.headers.get("x-client-id") or (
        request.method != "GET" and not workspace_request_origin(runtime.config, request)
    ):
        raise HTTPException(403, "INVALID_ORIGIN")


@router.post("/api/v1/auth/nas")
def login_nas(request: Request, body: Login, *, runtime: RuntimeDependency):
    check_origin(runtime, request)
    address = "nas:" + request.client.host
    with closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        now = time.time()
        root = nas.saved_connection(runtime, db)
        config = nas_accounts.credentials(root, body.username, body.password)
        db.execute("DELETE FROM admin_login_failures WHERE expires<=?", (now,))
        attempts = db.execute(
            "SELECT attempts FROM admin_login_failures WHERE address=?", (address,)
        ).fetchone()
        if attempts and attempts[0] >= 10:
            raise HTTPException(429, "LOGIN_RATE_LIMITED")
        db.execute(
            "INSERT INTO admin_login_failures VALUES (?,1,?) ON CONFLICT(address) "
            "DO UPDATE SET attempts=attempts+1",
            (address, now + 900),
        )
    try:
        nas_accounts.browse(nas_accounts.server_root(config), "")
    except HTTPException as error:
        if error.status_code == 403:
            raise HTTPException(403, "NAS_LOGIN") from None
        raise
    token = secrets.token_urlsafe(32)
    with closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if nas.saved_connection(runtime, db) != root:
            raise HTTPException(409, "NAS_CHANGED")
        db.execute("DELETE FROM admin_login_failures WHERE address=?", (address,))
        db.execute("DELETE FROM workspaces WHERE expires<=?", (time.time(),))
        db.execute(
            "INSERT INTO workspaces (token_hash,tenant,expires,nas_credentials) VALUES (?,?,?,?)",
            (
                digest(token.encode()),
                runtime.config.admin_client_id,
                time.time() + 8 * 3600,
                runtime.storage.profiles.encrypt(json.dumps(config)),
            ),
        )
    request.state.actor = "nas"
    request.state.display_name = config["username"]
    return {"token": token, "nasOnly": True}


def current(runtime, request):
    check_origin(runtime, request)
    key = digest(bearer(request).encode())
    config = nas_accounts.account(runtime, key)
    request.state.actor = "nas"
    request.state.display_name = config["username"]
    request.state.client_id = config["tenant"]
    return key, config


@router.get("/api/v1/nas/list")
def list_personal(request: Request, path: str = "", share: str = "", *, runtime: RuntimeDependency):
    _, config = current(runtime, request)
    identity = nas.identity(nas_accounts.server_root(config))
    if share and share != identity:
        raise HTTPException(409, "NAS_CHANGED")
    return {
        "share": identity,
        "root": "NAS",
        "manage": bool(path) or config["protocol"] != "smb",
        "items": nas_accounts.browse(*nas_accounts.location(config, path)),
    }


@router.post("/api/v1/nas/open")
def open_personal(request: Request, body: Open, *, runtime: RuntimeDependency):
    key, config = current(runtime, request)
    if body.share != nas.identity(nas_accounts.server_root(config)):
        raise HTTPException(409, "NAS_CHANGED")
    return register(runtime, request, config, body.path, session=key, mode=body.mode)


class FileEntry(BaseModel):
    path: str = Field(min_length=1, max_length=2048)
    share: str = Field(min_length=64, max_length=64)


class Rename(FileEntry):
    name: str = Field(min_length=1, max_length=200)


def check_name(name, *, any_format=False):
    if (
        not name
        or name.startswith((".", "~$"))
        or any(c in name for c in '/\\:*?"<>|')
        or any(ord(c) < 32 for c in name)
        or (not any_format and not valid_name(name))
    ):
        raise HTTPException(422, "NAS_PATH" if any_format else "UNSUPPORTED_FORMAT")


def resolve(runtime, request, share, path, *, folder=False, any_format=False):
    check_origin(runtime, request)
    if request.url.path.startswith("/api/v1/admin/"):
        with closing(runtime.database()) as db:
            admin_access(runtime, request, db)
            config = nas.saved_connection(runtime, db)
        if not config or config.get("personalOnly") or share != nas.identity(config):
            raise HTTPException(409, "NAS_CHANGED")
        config.setdefault("protocol", "webdav")
        nas_accounts.validate_path(config, path)
    else:
        _, config = current(runtime, request)
        if share != nas.identity(nas_accounts.server_root(config)):
            raise HTTPException(409, "NAS_CHANGED")
        config, path = nas_accounts.location(config, path)
    if storage_temp.reserved(config, path) or (
        config["protocol"] == "smb" and not config["folder"] and "/" not in path
    ):
        raise HTTPException(403, "NAS_PATH")
    name = path.split("/")[-1]
    if folder:
        if not name.strip() or name.endswith((" ", ".")) or any(c in name for c in ':*?"<>|'):
            raise HTTPException(422, "NAS_PATH")
    else:
        check_name(name, any_format=any_format)
    request.state.file_name = name
    return config, path


@contextmanager
def idle_files(runtime, config, *paths):
    if config["protocol"] not in ("smb", "webdav"):
        raise HTTPException(403, "NAS_AUTH_UNSUPPORTED")
    tenant = runtime.config.admin_client_id
    ids = sorted({document_id(tenant, config, path) for path in paths})
    with ExitStack() as stack:
        for key in ids:
            stack.enter_context(runtime.storage.locks.hold("file:" + key))
        with closing(runtime.database()) as db, db:
            for key in ids:
                documents.ensure_idle(db, key)
                if (
                    current_lock(db, key)
                    or db.execute(
                        "SELECT 1 FROM files WHERE id=? "
                        "AND (save_error IS NOT NULL OR kind!='nas')",
                        (key,),
                    ).fetchone()
                ):
                    raise HTTPException(409, "FILE_IN_USE")
        yield
        with closing(runtime.database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for key in ids:
                if db.execute("SELECT 1 FROM files WHERE id=? AND kind='nas'", (key,)).fetchone():
                    forget_file(runtime, db, key)


@router.post("/api/v1/admin/nas/upload", status_code=201)
@router.post("/api/v1/nas/upload", status_code=201)
def upload_nas(
    request: Request, file: UploadFile, share: str, path: str = "", *, runtime: RuntimeDependency
):
    name = file.filename or ""
    check_name(name, any_format=True)
    with runtime.storage.locks.hold("nas-settings"):
        config, target = resolve(
            runtime, request, share, "/".join(filter(None, (path, name))), any_format=True
        )
        limit = runtime.preferences.limit()
        content = file.file.read(limit + 1)
        if len(content) > limit:
            raise HTTPException(413, "FILE_TOO_LARGE")
        with idle_files(runtime, config, target):
            nas_files.upload(config, target, content)
    return {"name": name}


@router.post("/api/v1/admin/nas/folder", status_code=201)
@router.post("/api/v1/nas/folder", status_code=201)
def new_folder(request: Request, body: FileEntry, *, runtime: RuntimeDependency):
    with runtime.storage.locks.hold("nas-settings"):
        config, path = resolve(runtime, request, body.share, body.path, folder=True)
        if config["protocol"] == "smb":
            parent, _, name = path.rpartition("/")
            with nas.shares().access(config, parent) as share:
                share.mkdir(share.path.rstrip(share.sep) + share.sep + name)
        elif config["protocol"] == "webdav":
            _, status = nas.request(config, "MKCOL", path, 65536)
            if status == "existing":
                raise HTTPException(409, "NAS_EXISTS")
        else:
            raise HTTPException(403, "NAS_AUTH_UNSUPPORTED")
    return {"name": path.split("/")[-1]}


@router.post("/api/v1/admin/nas/download")
@router.post("/api/v1/nas/download")
def download_nas(request: Request, body: FileEntry, *, runtime: RuntimeDependency):
    config, path = resolve(runtime, request, body.share, body.path, any_format=True)
    name = path.split("/")[-1]
    data, _ = nas.fetch(config, path, runtime.preferences.limit())
    return Response(
        data,
        media_type=media_type(name),
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"},
    )


class Selection(BaseModel):
    path: str = Field(max_length=2048)
    share: str = Field(min_length=64, max_length=64)
    names: list[str] = Field(min_length=1, max_length=100)


@router.post("/api/v1/admin/nas/archive")
@router.post("/api/v1/nas/archive")
def archive_nas(request: Request, body: Selection, *, runtime: RuntimeDependency):
    output = BytesIO()
    remaining = runtime.preferences.limit()
    with ZipFile(output, "w") as archive:
        for name in dict.fromkeys(body.names):
            check_name(name, any_format=True)
            joined = "/".join(filter(None, (body.path, name)))
            config, path = resolve(runtime, request, body.share, joined, any_format=True)
            data, _ = nas.fetch(config, path, remaining)
            remaining -= len(data)
            archive.writestr(name, data)
    return Response(
        output.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="NAS.zip"'},
    )


@router.post("/api/v1/admin/nas/rename")
@router.post("/api/v1/nas/rename")
def rename_nas(request: Request, body: Rename, *, runtime: RuntimeDependency):
    check_name(body.name)
    if extension(body.name) != extension(body.path):
        raise HTTPException(422, "UNSUPPORTED_FORMAT")
    with runtime.storage.locks.hold("nas-settings"):
        config, path = resolve(runtime, request, body.share, body.path)
        parent, sep, _ = path.rpartition("/")
        target = parent + sep + body.name
        if storage_temp.reserved(config, target):
            raise HTTPException(403, "NAS_PATH")
        with idle_files(runtime, config, path, target):
            nas_files.change(config, path, body.name)
    return {"name": body.name}


@router.post("/api/v1/admin/nas/delete", status_code=204)
@router.post("/api/v1/nas/delete", status_code=204)
def delete_nas(request: Request, body: FileEntry, *, runtime: RuntimeDependency):
    with runtime.storage.locks.hold("nas-settings"):
        config, path = resolve(runtime, request, body.share, body.path)
        with idle_files(runtime, config, path):
            nas_files.change(config, path, None)
    return Response(status_code=204)
