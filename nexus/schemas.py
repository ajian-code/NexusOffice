"""Validated request contracts shared by service endpoints."""

import re
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator

from nexus.configuration import StorageSettings
from nexus.office import valid_name


def origin(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.netloc
        or not parsed.hostname
        or not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]+", parsed.netloc)
        or any(char.isspace() or ord(char) < 32 for char in value)
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Expected an HTTP(S) origin without path or credentials")
    port = parsed.port
    host = parsed.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    if port is not None and port != {"http": 80, "https": 443}[parsed.scheme]:
        host += f":{port}"
    return f"{parsed.scheme}://{host}"


class LoginRequest(BaseModel):
    client_id: str = Field(alias="clientId", max_length=64)
    api_key: str = Field(alias="apiKey", max_length=512)


class AdminLogin(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class ClientDetails(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    max_files: int | None = Field(default=None, alias="maxFiles", ge=0, le=100000, strict=True)
    max_storage_mb: int | None = Field(
        default=None, alias="maxStorageMB", ge=0, le=10000000, strict=True
    )
    max_sessions: int | None = Field(default=None, alias="maxSessions", ge=0, le=20, strict=True)
    requests_per_minute: int | None = Field(
        default=None, alias="requestsPerMinute", ge=0, le=100000, strict=True
    )
    origins: list[str] = Field(max_length=20)
    file_origins: list[str] | None = Field(default=None, alias="fileOrigins", max_length=20)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ord(char) < 32 for char in value):
            raise ValueError("Invalid name")
        return value

    @field_validator("origins", "file_origins")
    @classmethod
    def valid_origins(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        return list(dict.fromkeys(origin(value) for value in values))


class CreateClient(ClientDetails):
    client_id: str = Field(alias="clientId", pattern=r"^[A-Za-z0-9_-]{1,64}$")


class UpdateClient(ClientDetails):
    enabled: bool = Field(strict=True)


class StorageBrowse(StorageSettings):
    search: str = Field(default="", max_length=500)
    cursor: str = Field(default="", max_length=4096)
    directory: str = Field(default="", max_length=1024)

    @field_validator("directory")
    @classmethod
    def valid_directory(cls, value):
        if (
            value.startswith("/")
            or "\\" in value
            or ".." in value.split("/")
            or any(ord(char) < 32 for char in value)
        ):
            raise ValueError("Invalid directory")
        return value.rstrip("/") + "/" if value else ""


class StorageObject(StorageSettings):
    name: str = Field(min_length=1, max_length=1024)

    @field_validator("name")
    @classmethod
    def valid_object_name(cls, value):
        if (
            value.startswith("/")
            or "\\" in value
            or ".." in value.split("/")
            or any(ord(char) < 32 for char in value)
        ):
            raise ValueError("Invalid object name")
        return value


class GrantRequest(BaseModel):
    mode: Literal["view", "edit"]
    user_id: str = Field(alias="userId", min_length=1, max_length=128)
    display_name: str = Field(alias="displayName", min_length=1, max_length=40)
    expires_in: int | None = Field(default=None, alias="expiresIn", ge=60, le=28800)
    allow_download: bool = Field(default=False, alias="allowDownload")
    parent_origin: str = Field(alias="parentOrigin")
    service_origin: str | None = Field(default=None, alias="serviceOrigin")

    @field_validator("user_id", "display_name")
    @classmethod
    def valid_text(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ord(c) < 32 for c in value):
            raise ValueError("Invalid participant identity")
        return value

    @field_validator("service_origin")
    @classmethod
    def valid_service_origin(cls, value: str | None) -> str | None:
        return origin(value) if value is not None else None

    @field_validator("parent_origin")
    @classmethod
    def valid_origin(cls, value: str) -> str:
        return origin(value)


class TicketRequest(BaseModel):
    display_name: str | None = Field(default=None, alias="displayName", min_length=1, max_length=40)

    @field_validator("display_name")
    @classmethod
    def clean_name(cls, value):
        return GrantRequest.valid_text(value) if value is not None else None

    ticket: str = Field(min_length=32, max_length=128)
    grant_id: str = Field(alias="grantId", min_length=32, max_length=32)


class RenewGrant(BaseModel):
    expires_in: int | None = Field(default=None, alias="expiresIn", ge=60, le=28800)


class RenameFile(BaseModel):
    name: str = Field(min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def filename(cls, value):
        value = value.strip()
        if not valid_name(value):
            raise ValueError("Invalid document name")
        return value
