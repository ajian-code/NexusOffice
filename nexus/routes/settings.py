"""Routes settings."""

from contextlib import closing

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool

from nexus import database_switch, limits, monitoring, nas
from nexus.application.runtime import RuntimeDependency
from nexus.configuration import GeneralSettings, StorageConnectionUpdate, StorageSettings
from nexus.remote_database import ConnectionSettings, remote
from nexus.services.engine import check_editor
from nexus.services.security import admin_access

router = APIRouter()


@router.get("/api/v1/config", name="public_config")
def public_config(*, runtime: RuntimeDependency):
    return {"maxUploadBytes": runtime.preferences.limit()}


@router.get("/api/v1/admin/status", name="service_status")
async def service_status(request: Request, *, runtime: RuntimeDependency):

    def inspect():
        with closing(runtime.database()) as db:
            admin_access(runtime, request, db)
        return monitoring.snapshot(runtime.database, runtime.storage)

    status = await run_in_threadpool(inspect)
    try:
        await check_editor(runtime)
        status["editor"] = {"status": "ok"}
    except HTTPException:
        status["editor"] = {"status": "unavailable"}
    try:
        status["storage"] = await run_in_threadpool(monitoring.storage_health, runtime.storage)
    except Exception:
        status["storage"] = {"status": "unavailable"}
    try:
        nas_status = await run_in_threadpool(monitoring.nas_health, runtime)
        if nas_status:
            status["nas"] = nas_status
    except Exception:
        status["nas"] = {"status": "unavailable"}
    return status


@router.get("/api/v1/admin/usage", name="caller_usage")
def caller_usage(request: Request, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db:
        admin_access(runtime, request, db)
        return [
            {"clientId": row["id"], "name": row["name"], **limits.usage(db, row["id"])}
            for row in db.execute("SELECT id, name FROM clients ORDER BY is_admin DESC, name")
        ]


@router.get("/api/v1/admin/audit", name="list_audit")
def list_audit(
    request: Request,
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=30, ge=1, le=100),
    clientId: str = "",
    action: str = "",
    failed: bool = False,
    important: bool = False,
    search: str = Query(default="", max_length=200),
    *,
    runtime: RuntimeDependency,
):
    with closing(runtime.database()) as db:
        admin_access(runtime, request, db)
    return runtime.audit.search(
        page=page,
        page_size=pageSize,
        client_id=clientId,
        action=action,
        failed=failed,
        important=important,
        search=search,
    )


@router.get("/api/v1/admin/settings", name="get_settings")
def get_settings(request: Request, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db:
        admin_access(runtime, request, db)
        share = nas.saved_connection(runtime, db)
        profile = runtime.storage.profiles.active_profile(db)
        counts = db.execute("SELECT COUNT(*), COUNT(profile_id) FROM blobs").fetchone()
        return {
            "database": database_switch.current(runtime.config.data).model_dump(
                exclude={"password"}
            ),
            "general": runtime.preferences.general(db),
            "storage": runtime.storage.profiles.configuration(db),
            "storageConnections": runtime.storage.profiles.connections(db),
            "activeStorageId": profile,
            "nas": {
                "protocol": share.get("protocol", "webdav"),
                "folder": share["folder"],
                **({"personalOnly": True} if share.get("personalOnly") else {}),
                "tempFolder": share.get("tempFolder"),
            }
            if share
            else None,
            "retainedStorageCopies": db.execute("SELECT COUNT(*) FROM storage_cleanup").fetchone()[
                0
            ],
            "migratable": db.execute(
                "SELECT COUNT(DISTINCT file_id) FROM blobs WHERE COALESCE(profile_id, '')<>?",
                (profile or "",),
            ).fetchone()[0],
            "files": {
                "managed": db.execute("SELECT COUNT(*) FROM files WHERE kind='managed'").fetchone()[
                    0
                ],
                "managedObjects": counts[0],
                "objectObjects": counts[1],
                "external": db.execute(
                    "SELECT COUNT(*) FROM files WHERE kind='external'"
                ).fetchone()[0],
            },
        }


@router.post("/api/v1/admin/settings/general", name="save_general_settings")
def save_general_settings(request: Request, body: GeneralSettings, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db, db:
        admin_access(runtime, request, db)
        runtime.preferences.set_setting(db, "general", body.model_dump())
    return body.model_dump()


@router.post("/api/v1/admin/settings/storage/test", name="test_storage_settings")
def test_storage_settings(request: Request, body: StorageSettings, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db:
        admin_access(runtime, request, db)
        config = runtime.storage.profiles.connection_config(body, db)
    runtime.storage.profiles.test_connection(config)
    return {"ok": True}


@router.post("/api/v1/admin/settings/storage", name="save_storage_settings")
def save_storage_settings(request: Request, body: StorageSettings, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db:
        admin_access(runtime, request, db)
        config = runtime.storage.profiles.connection_config(body, db)
    with runtime.storage.locks.hold("storage-configuration"):
        runtime.storage.profiles.test_connection(config)
        with closing(runtime.database()) as db, db:
            admin_access(runtime, request, db)
            runtime.storage.profiles.save_configuration(config, db)
    return runtime.storage.profiles.configuration()


@router.put(
    "/api/v1/admin/settings/storage/connections/{profile_id}", name="update_storage_connection"
)
def update_storage_connection(
    request: Request, profile_id: str, body: StorageConnectionUpdate, *, runtime: RuntimeDependency
):
    with closing(runtime.database()) as db:
        admin_access(runtime, request, db)
    runtime.storage.profiles.update_connection(profile_id, body)
    return {"ok": True}


@router.post("/api/v1/admin/settings/storage/migrate", name="migrate_storage")
def migrate_storage(request: Request, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db:
        admin_access(runtime, request, db)
    return {"movedObjects": runtime.storage.migrate()}


@router.post(
    "/api/v1/admin/settings/storage/connections/{profile_id}/test", name="test_storage_connection"
)
def test_storage_connection(
    request: Request, profile_id: str, body: StorageConnectionUpdate, *, runtime: RuntimeDependency
):
    with closing(runtime.database()) as db:
        admin_access(runtime, request, db)
    runtime.storage.profiles.update_connection(profile_id, body, save=False)
    return {"ok": True}


@router.post("/api/v1/admin/database/test", name="test_database")
def test_database(request: Request, body: ConnectionSettings, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db:
        admin_access(runtime, request, db)
    if body.engine != "sqlite":
        try:
            with closing(remote(body)) as target:
                database_switch.check_empty(target)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(400, "DATABASE_CONNECTION_FAILED") from None
    return {"ok": True}


@router.post("/api/v1/admin/database/switch", name="switch_database")
def switch_database(request: Request, body: ConnectionSettings, *, runtime: RuntimeDependency):
    with closing(runtime.database()) as db:
        admin_access(runtime, request, db)
    database_switch.reserve_migration(request.state.database_lock)
    try:
        database_switch.switch(runtime.config.data, body)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(409, "DATABASE_SWITCH_FAILED") from None
    return {"engine": body.engine}
