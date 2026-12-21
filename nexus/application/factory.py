"""Application assembly. Importing the ASGI entry point does not initialize data."""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles

from nexus.application.lifecycle import lifespan
from nexus.application.middleware import boundary, error_response, operation_log, validation_error
from nexus.routes import (
    auth,
    clients,
    conversion,
    editor,
    embed,
    external,
    files,
    grants,
    nas,
    nas_login,
    objects,
    pages,
    previews,
    settings,
    shares,
    versions,
    wopi,
)


def create_app(config=None, *, background_tasks=True):
    app = FastAPI(
        title="nexus office",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.config = config
    app.state.background_tasks = background_tasks
    root = config.root if config else Path(__file__).resolve().parents[2]
    # The embedded page fetches many small modules in parallel from a read-only mount.
    types = {".js": "text/javascript", ".css": "text/css"}
    app.state.assets = {
        "/" + path.relative_to(root).as_posix(): (path.read_bytes(), types[path.suffix])
        for path in (root / "static").rglob("*")
        if path.suffix in types and path.is_file() and not path.is_symlink()
    }
    app.mount("/static", StaticFiles(directory=root / "static"), name="static")
    for module in (
        auth,
        clients,
        conversion,
        editor,
        embed,
        external,
        files,
        grants,
        nas,
        nas_login,
        objects,
        pages,
        previews,
        settings,
        shares,
        versions,
        wopi,
    ):
        app.include_router(module.router)
    app.middleware("http")(boundary)
    app.middleware("http")(operation_log)
    app.add_exception_handler(HTTPException, error_response)
    app.add_exception_handler(RequestValidationError, validation_error)
    return app
