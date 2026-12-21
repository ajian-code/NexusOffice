"""Authenticated, transient document rendering without creating edit grants."""

from threading import BoundedSemaphore

import httpx
from fastapi import APIRouter, HTTPException, Request, UploadFile
from fastapi.responses import Response

from nexus.application.runtime import RuntimeDependency
from nexus.office import MIME, extension, validate_document
from nexus.services.security import api_client

router = APIRouter()
_conversion_slots = BoundedSemaphore(1)
_OUTPUT_LIMIT = 150 * 1024 * 1024


def convert(request: Request, file: UploadFile, runtime, *, workbook: bool) -> Response:
    api_client(runtime, request)
    if not _conversion_slots.acquire(blocking=False):
        file.file.close()
        raise HTTPException(429, "CONVERSION_BUSY")
    try:
        content = file.file.read(runtime.preferences.limit() + 1)
        ext = "xlsx" if workbook else extension(file.filename or "")
        validate_document(content, ext, runtime.preferences.limit(), recalculate=workbook)
        target = "xlsx" if workbook else "pdf"
        name = f"document.{ext}"
        with httpx.Client(timeout=120, trust_env=False, follow_redirects=False) as client:
            with client.stream(
                "POST",
                f"{runtime.config.code_internal_url}/cool/convert-to/{target}",
                files={"data": (name, content)},
            ) as response:
                response.raise_for_status()
                result = bytearray()
                for chunk in response.iter_bytes():
                    result.extend(chunk)
                    if len(result) > _OUTPUT_LIMIT:
                        raise HTTPException(413, "CONVERSION_TOO_LARGE")
        if workbook:
            validate_document(bytes(result), "xlsx", _OUTPUT_LIMIT, recalculate=True)
        elif not result.startswith(b"%PDF-"):
            raise HTTPException(502, "CONVERSION_FAILED")
        media = MIME["xlsx"] if workbook else "application/pdf"
        return Response(bytes(result), media_type=media)
    except httpx.HTTPError:
        raise HTTPException(502, "CONVERSION_FAILED") from None
    finally:
        file.file.close()
        _conversion_slots.release()


@router.post("/api/v1/conversions/pdf", name="convert_presentation_pdf")
def convert_pdf(request: Request, file: UploadFile, *, runtime: RuntimeDependency):
    return convert(request, file, runtime, workbook=False)


@router.post("/api/v1/conversions/xlsx", name="recalculate_workbook")
def recalculate_workbook(request: Request, file: UploadFile, *, runtime: RuntimeDependency):
    return convert(request, file, runtime, workbook=True)
