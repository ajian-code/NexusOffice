from __future__ import annotations

import time
from typing import TYPE_CHECKING

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from fastapi import HTTPException

from nexus.office import PARTS

if TYPE_CHECKING:
    from nexus.application.runtime import Runtime


async def editor_action(runtime: Runtime, ext: str, mode: str):
    async with runtime.discovery_lock:
        if not runtime.editor_actions or time.monotonic() - runtime.discovery_time >= 30:
            await check_editor(runtime)
        return runtime.editor_actions[ext, mode]


async def check_editor(runtime: Runtime):
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(f"{runtime.config.code_internal_url}/hosting/discovery")
        response.raise_for_status()
        root = ElementTree.fromstring(response.content)
        actions = {
            (a.get("ext"), a.get("name")): a.get("urlsrc")
            for a in root.iter("action")
            if a.get("urlsrc")
        }
        if any((ext, mode) not in actions for ext in PARTS for mode in ("edit", "view")):
            raise ValueError("Missing Office editor action")
    except (httpx.HTTPError, ElementTree.ParseError, DefusedXmlException, ValueError):
        runtime.editor_actions = {}
        raise HTTPException(503, "EDITOR_UNAVAILABLE") from None
    runtime.editor_actions = actions
    runtime.discovery_time = time.monotonic()
    return {"status": "ok"}
