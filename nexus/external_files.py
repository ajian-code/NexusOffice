"""Read and conditionally save caller-owned files without managed blob storage."""

import hashlib
import re
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator

from nexus.office import media_type, valid_name
from nexus.schemas import origin


class ExternalFile(BaseModel):
    external_id: str = Field(alias="externalId", min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=128)
    version_policy: Literal["latest", "pinned"] = Field(default="latest", alias="versionPolicy")
    size: int = Field(ge=1, strict=True)
    read_url: str = Field(alias="readUrl", max_length=2048)
    write_url: str | None = Field(default=None, alias="writeUrl", max_length=2048)
    callback_token: str | None = Field(
        default=None, alias="callbackToken", min_length=16, max_length=2048
    )
    business_url: str | None = Field(default=None, alias="businessUrl", max_length=2048)

    @field_validator("name")
    @classmethod
    def filename(cls, value):
        if not valid_name(value):
            raise ValueError("Invalid document name")
        return value

    @field_validator("external_id", "callback_token")
    @classmethod
    def text(cls, value):
        if value is None:
            return value
        if any(ord(c) < 32 for c in value):
            raise ValueError("Invalid identity or token")
        return value

    @field_validator("version")
    @classmethod
    def version_text(cls, value):
        if not re.fullmatch(r"[A-Za-z0-9_.:\-]{1,128}", value):
            raise ValueError("Invalid file version")
        return value


def callback_origin(url: str) -> str:
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.fragment
            or any(c.isspace() or ord(c) < 32 for c in url)
        ):
            raise ValueError("Invalid callback URL")
        return origin(f"{parsed.scheme}://{parsed.netloc}")
    except ValueError:
        raise HTTPException(422, "INVALID_FILE_URL") from None


def check_callback_origins(config: dict, allowed: list[str]):
    for url in (config["readUrl"], config.get("writeUrl")):
        if url and callback_origin(url) not in allowed:
            raise HTTPException(403, "FILE_ORIGIN_NOT_ALLOWED")


def check_business_origin(config: dict, allowed: list[str]):
    if config.get("businessUrl") and callback_origin(config["businessUrl"]) not in allowed:
        raise HTTPException(403, "ORIGIN_NOT_ALLOWED")


def headers(config: dict, version: str) -> dict:
    result = {"If-Match": f'"{version}"'}
    if config.get("callbackToken"):
        result["Authorization"] = "Bearer " + config["callbackToken"]
    return result


def etag(response: httpx.Response) -> str:
    value = response.headers.get("etag", "").strip('"')
    if not re.fullmatch(r"[A-Za-z0-9_.:\-]{1,128}", value):
        raise HTTPException(502, "EXTERNAL_PROTOCOL_ERROR")
    return value


def check_status(response: httpx.Response):
    if response.status_code in {401, 403}:
        raise HTTPException(502, "EXTERNAL_AUTH_REJECTED")
    if response.status_code in {409, 412}:
        raise HTTPException(409, "EXTERNAL_VERSION_CONFLICT")
    if response.status_code not in {200, 204}:
        raise HTTPException(502, "EXTERNAL_FILE_UNAVAILABLE")


def read(config: dict, version: str, size: int, limit: int) -> bytes:
    try:
        with httpx.Client(timeout=20, follow_redirects=False, trust_env=False) as client:
            with client.stream(
                "GET", config["readUrl"], headers=headers(config, version)
            ) as response:
                check_status(response)
                if etag(response) != version:
                    raise HTTPException(409, "EXTERNAL_VERSION_CONFLICT")
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > limit:
                        raise HTTPException(413, "FILE_TOO_LARGE")
        if len(data) != size:
            raise HTTPException(502, "EXTERNAL_PROTOCOL_ERROR")
        return bytes(data)
    except httpx.HTTPError:
        raise HTTPException(502, "EXTERNAL_FILE_UNAVAILABLE") from None


def write(config: dict, version: str, content: bytes) -> str:
    if not config.get("writeUrl"):
        raise HTTPException(403, "EXTERNAL_READ_ONLY")
    try:
        with httpx.Client(timeout=20, follow_redirects=False, trust_env=False) as client:
            with client.stream(
                "PUT",
                config["writeUrl"],
                content=content,
                headers={
                    **headers(config, version),
                    "Content-Type": media_type(config["name"]),
                    "Idempotency-Key": hashlib.sha256(version.encode() + content).hexdigest(),
                },
            ) as response:
                check_status(response)
                return etag(response)
    except httpx.HTTPError:
        raise HTTPException(502, "EXTERNAL_FILE_UNAVAILABLE") from None
