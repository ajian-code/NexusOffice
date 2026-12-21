"""Application middleware."""

import json
import sqlite3
import time
import uuid
from contextlib import closing
from functools import partial

from fastapi import HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from loguru import logger

from nexus import monitoring
from nexus.database_switch import database_access
from nexus.origins import workspace_request_origin
from nexus.services.security import tenant_access


async def boundary(request: Request, call_next):
    runtime = request.app.state.runtime
    path = request.url.path
    request_origin = request.headers.get("origin")
    workspace_origin = workspace_request_origin(runtime.config, request)
    if path.startswith("/api/") and request_origin and not workspace_origin:
        if request_origin not in await run_in_threadpool(allowed_origins, runtime):
            return JSONResponse({"error": "INVALID_ORIGIN"}, status_code=403)
    if path.startswith("/api/") and request.headers.get("x-client-id") and request_origin:
        if not workspace_origin:
            return JSONResponse({"error": "BACKEND_ONLY"}, status_code=403)
    if path.startswith("/api/") and request.method == "OPTIONS":
        response = Response(status_code=204)
    elif (
        request.method == "GET"
        and path in request.app.state.assets
        and "content-length" not in request.headers
        and "range" not in request.headers
    ):
        body, media_type = request.app.state.assets[path]
        response = Response(body, media_type=media_type)
    else:
        try:
            length = int(request.headers.get("content-length", "0"))
            if length and length > await run_in_threadpool(runtime.preferences.limit) + 1024 * 1024:
                return JSONResponse({"error": "FILE_TOO_LARGE"}, status_code=413)
        except ValueError:
            return JSONResponse({"error": "INVALID_LENGTH"}, status_code=400)
        if path == "/api/v1/files" and request.method == "POST":
            try:
                await run_in_threadpool(partial(tenant_access, runtime), request)
            except HTTPException as error:
                request.state.error_code = error.detail
                return JSONResponse(
                    {"error": error.detail}, status_code=error.status_code, headers=error.headers
                )
        response = await call_next(request)
    ancestors = "'none'"
    if path.startswith("/embed/"):
        ancestors = await run_in_threadpool(frame_ancestors, runtime, path)
    editor = runtime.config.code_public_url
    frames = "'self' blob:" if editor == "self" else f"'self' blob: {editor}"
    action = "'self'" if editor == "self" else editor
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data: blob:; connect-src 'self'; "
        f"frame-src {frames}; "
        f"form-action {action}; "
        f"frame-ancestors {ancestors}; base-uri 'none'; object-src 'none'"
    )
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    if runtime.config.app_origin.startswith("https:"):
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    if workspace_origin:
        response.headers["Access-Control-Allow-Origin"] = request_origin
    response.headers["Vary"] = "Origin"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PATCH, DELETE, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type, X-Client-Id"
    return response


async def operation_log(request: Request, call_next):
    try:
        with database_access(request.app.state.runtime.config.data) as lock:
            request.state.database_lock = lock
            return await logged_request(request, call_next)
    except BlockingIOError:
        return JSONResponse({"error": "DATABASE_BUSY"}, status_code=409)


async def logged_request(request: Request, call_next):
    runtime = request.app.state.runtime
    request_id = uuid.uuid4().hex
    request.state.request_id = request_id
    try:
        response = await call_next(request)
    except sqlite3.OperationalError as error:
        code = "DATABASE_BUSY" if "locked" in str(error) else "DATABASE_UNAVAILABLE"
        request.state.error_code = code
        response = JSONResponse({"error": code}, status_code=503, headers={"Retry-After": "1"})
    except Exception as error:
        request.state.error_code = "INTERNAL_ERROR"
        logger.bind(request_id=request_id, error_type=type(error).__name__).error("Request failed")
        response = JSONResponse({"error": "INTERNAL_ERROR"}, status_code=500)
    response.headers["X-Request-Id"] = request_id
    if response.status_code < 400 and getattr(request.state, "grant_id", ""):
        await run_in_threadpool(monitoring.touch, runtime.database, request.state.grant_id)
    path = request.url.path
    tracked = path.startswith(("/api/", "/wopi/")) and (
        response.status_code >= 400
        or request.method in {"POST", "PATCH", "DELETE"}
        or (request.method == "PUT" and "/shares/" in path)
        or path.endswith("/download")
    )
    if action_is_tracked(request, tracked, response.status_code):
        action = getattr(request.scope.get("route"), "name", "request")
        state = request.state
        record = dict(
            action=action,
            status=response.status_code,
            request_id=request_id,
            client_id=getattr(state, "client_id", ""),
            actor=getattr(state, "actor", ""),
            display_name=getattr(state, "display_name", ""),
            file_id=getattr(state, "file_id", request.path_params.get("file_id", "")),
            file_name=getattr(state, "file_name", ""),
            mode=getattr(state, "mode", ""),
            grant_id=getattr(state, "grant_id", ""),
            address=request.client.host if request.client else "",
            error=getattr(state, "error_code", ""),
        )
        logger.bind(**record).info("Operation completed")
        try:
            await run_in_threadpool(runtime.audit.record, **record)
        except sqlite3.Error:
            logger.bind(request_id=request_id).error("Audit database unavailable")
    return response


async def error_response(request: Request, error: HTTPException):
    request.state.error_code = error.detail
    return JSONResponse(
        {"error": error.detail}, status_code=error.status_code, headers=error.headers
    )


async def validation_error(request: Request, error: RequestValidationError):
    request.state.error_code = "INVALID_INPUT"
    return JSONResponse({"error": "INVALID_INPUT"}, status_code=422)


def action_is_tracked(request, tracked, status):
    action = getattr(request.scope.get("route"), "name", "request")
    return tracked and (action != "editor_activity" or status >= 400)


def allowed_origins(runtime):
    with closing(runtime.database()) as db:
        return {runtime.config.app_origin} | {
            value
            for row in db.execute("SELECT origins FROM clients WHERE enabled=1")
            for value in json.loads(row[0])
        }


def frame_ancestors(runtime, path):
    with closing(runtime.database()) as db:
        grant = db.execute(
            "SELECT parent_origin FROM grants WHERE id=? AND revoked=0 AND expires>?",
            (path.rsplit("/", 1)[-1], time.time()),
        ).fetchone()
    return grant[0] if grant else "'none'"
