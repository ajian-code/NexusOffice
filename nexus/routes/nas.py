"""Admin-only NAS folder browser and remote document registration."""

import json
import time
from contextlib import closing

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from nexus import nas, nas_accounts, remote_temp, storage_temp
from nexus.application.runtime import RuntimeDependency
from nexus.services.nas_documents import register
from nexus.services.security import admin_access

router = APIRouter(prefix="/api/v1/admin/nas")


class Settings(nas.Connection):
    personalOnly: bool = False


class Entry(BaseModel):
    path: str = Field(max_length=2048)
    share: str = Field(max_length=64)


def public(config):
    if not config:
        return {"protocol": "smb"}
    protocol = config.get("protocol", "webdav")
    return {
        "protocol": protocol,
        **({"personalOnly": True} if config.get("personalOnly") else {}),
        "server": config["server"],
        "tempFolder": config.get("tempFolder"),
        "username": config["username"],
        "folder": "/" + config["folder"] if protocol == "nfs" else config["folder"] or "/",
        "share": nas.identity(config),
    }


def settings(runtime, request):
    with closing(runtime.database()) as db:
        tenant = admin_access(runtime, request, db)
        return tenant, nas.saved_connection(runtime, db)


@router.get("")
def nas_settings(request: Request, *, runtime: RuntimeDependency):
    return public(settings(runtime, request)[1])


class TestConnection(nas.Connection):
    checkTemp: bool = False


@router.post("/test")
def nas_test(request: Request, body: TestConnection, *, runtime: RuntimeDependency):
    previous = settings(runtime, request)[1]
    config = body.resolve(previous, discover=True)
    if body.checkTemp and config.get("tempFolder") and body.folder.strip():
        config["tempOwner"] = runtime.instance_id
        remote_temp.setup(config, probe=True)
    if config["protocol"] == "smb":
        config["tempFolder"] = (
            previous.get("tempFolder")
            if previous and nas.identity(previous) == nas.identity(config)
            else ""
        )
        return nas.shares().folders(config)
    return [item["name"] for item in nas.listing(config, "") if item["folder"]]


@router.put("")
def nas_save(request: Request, body: Settings, *, runtime: RuntimeDependency):
    with runtime.storage.locks.hold("nas-settings"):
        _, previous = settings(runtime, request)
        config = nas_accounts.address_only(body) if body.personalOnly else body.resolve(previous)
        if not body.personalOnly and not body.folder.strip():
            raise HTTPException(422, "NAS_PATH")
        if previous and not body.personalOnly:
            # Keep folder names only. Reconnect with the operator's current credentials.
            history = dict(previous.get("tempHistory", {}))
            folders = [item["tempFolder"] for item in storage_temp.folders(previous)]
            if folders:
                history[nas.identity(previous)] = folders
            storage_temp.remember(config, {"previousTemp": history.pop(nas.identity(config), [])})
            if history:
                config["tempHistory"] = history
            if config.get("previousTemp"):
                config["tempOwner"] = runtime.instance_id
        if not body.personalOnly:
            nas.listing(config, "")
        if config.get("tempFolder"):
            config["tempOwner"] = runtime.instance_id
            remote_temp.setup(config)
        with closing(runtime.database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            admin_access(runtime, request, db)
            if previous and previous != config:
                if db.execute(
                    "SELECT 1 FROM grants g JOIN files f ON g.file_id=f.id "
                    "JOIN sessions s ON g.id=s.grant_id WHERE f.kind='nas' "
                    "AND g.revoked=0 AND g.expires>? AND s.expires>? LIMIT 1",
                    (time.time(), time.time()),
                ).fetchone():
                    raise HTTPException(409, "FILE_IN_USE")
                db.execute(
                    "UPDATE grants SET revoked=1 WHERE file_id IN "
                    "(SELECT id FROM files WHERE kind='nas')"
                )
                nas_accounts.clear_sessions(db)
            runtime.preferences.set_setting(
                db,
                "nas",
                {"credentials": runtime.storage.profiles.encrypt(json.dumps(config))},
            )
    return public(config)


@router.get("/list")
def nas_list(request: Request, path: str = "", share: str = "", *, runtime: RuntimeDependency):
    _, config = settings(runtime, request)
    if not config:
        raise HTTPException(409, "NAS_SETUP")
    if config.get("personalOnly"):
        raise HTTPException(409, "NAS_PERSONAL_ONLY")
    key = nas.identity(config)
    if share and key != share:
        raise HTTPException(409, "NAS_CHANGED")
    return {
        "share": key,
        "root": config["folder"] or "/",
        "items": nas.listing(config, path),
        "manage": config.get("protocol") != "nfs",
    }


@router.post("/open")
def nas_open(request: Request, body: Entry, *, runtime: RuntimeDependency):
    _, config = settings(runtime, request)
    if not config or config.get("personalOnly") or body.share != nas.identity(config):
        raise HTTPException(409, "NAS_CHANGED")
    return register(runtime, request, config, body.path)
