from contextlib import closing
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse

from nexus import nas
from nexus.application.runtime import RuntimeDependency
from nexus.services.engine import check_editor
from nexus.services.security import api_client

router = APIRouter()


@router.get("/api/v1/service", name="service_identity")
def service_identity(request: Request, *, runtime: RuntimeDependency):
    client_id = api_client(runtime, request)
    return {"instanceId": runtime.instance_id, "clientId": client_id}


@router.get("/workspace", name="index")
@router.get("/embed/{grant_id}", name="index")
def index(*, runtime: RuntimeDependency):
    return HTMLResponse(runtime.pages.render("index"))


@router.get("/workspace/{section}", name="office_section")
def office_section(
    section: Literal["word", "excel", "powerpoint", "files", "trash", "nas"],
    *,
    runtime: RuntimeDependency,
):
    return HTMLResponse(runtime.pages.render("index", section=section))


@router.get("/", name="admin_index")
@router.get("/admin", name="admin_index")
@router.get("/settings", name="admin_index")
def admin_index(request: Request, *, runtime: RuntimeDependency):
    config = nas.saved_connection(runtime)
    enabled = bool(config and config.get("protocol", "webdav") in ("smb", "webdav"))
    return HTMLResponse(
        runtime.pages.render(
            "admin",
            nas_enabled=enabled,
            nas_login=enabled
            and request.url.path != "/settings"
            and request.query_params.get("login") != "admin",
        )
    )


@router.get("/docs", name="integration_docs")
def integration_docs(*, runtime: RuntimeDependency):
    return HTMLResponse(runtime.pages.render("docs"))


@router.get("/health", name="health")
def health(*, runtime: RuntimeDependency):
    with closing(runtime.database()) as db:
        db.execute("SELECT 1")
    return {"status": "ok"}


@router.get("/ready", name="ready")
async def ready(runtime: RuntimeDependency):
    await run_in_threadpool(check_database, runtime)
    return await check_editor(runtime)


def check_database(runtime):
    with closing(runtime.database()) as db:
        db.execute("SELECT 1")


@router.get("/edit/{ext}/{user}", name="preview_bookmark")
def preview_bookmark(ext: Literal["docx", "xlsx", "pptx"], user: int):
    app = {"docx": "word", "xlsx": "excel", "pptx": "powerpoint"}[ext]
    return RedirectResponse("/workspace/" + app)
