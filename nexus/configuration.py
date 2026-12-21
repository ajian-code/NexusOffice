import re
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, model_validator

from nexus import storage_temp


class GeneralSettings(BaseModel):
    maxUploadMB: int = Field(default=150, ge=1, le=200, strict=True)
    grantMinutes: int = Field(default=240, ge=1, le=480, strict=True)
    adminSessionHours: int = Field(default=8, ge=1, le=24, strict=True)
    versionRetention: int = Field(default=20, ge=2, le=200, strict=True)
    trashRetentionDays: int = Field(default=30, ge=1, le=365, strict=True)
    auditRetentionDays: int = Field(default=90, ge=7, le=3650, strict=True)
    maxConnections: int = Field(default=20, ge=1, strict=True)
    maxDocuments: int = Field(default=10, ge=1, strict=True)
    maxDocumentSessions: int = Field(default=5, ge=1, le=20, strict=True)


class StorageSettings(BaseModel):
    tempFolder: str = Field(default="", max_length=80)
    provider: Literal["local", "s3", "aliyun"] = "local"
    endpoint: str = Field(default="", max_length=500)
    bucket: str = Field(default="", max_length=128)
    region: str = Field(default="", max_length=80)
    accessKeyId: str = Field(default="", max_length=256)
    secretAccessKey: str = Field(default="", max_length=512)
    prefix: str = Field(default="nexus-ppt", max_length=200)
    pathStyle: bool = Field(default=True, strict=True)
    cname: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def valid_connection(self):
        if self.provider == "local":
            return self
        storage_temp.validate(self.tempFolder)
        parsed = urlsplit(self.endpoint)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or (parsed.path not in {"", "/"})
            or parsed.query
            or parsed.fragment
            or any(c.isspace() or ord(c) < 32 for c in self.endpoint)
        ):
            raise ValueError("Invalid storage endpoint")
        _ = parsed.port
        self.endpoint = self.endpoint.rstrip("/")
        self.prefix = self.prefix.strip("/")
        if (
            not re.fullmatch("[A-Za-z0-9.-]{3,128}", self.bucket)
            or not re.fullmatch("[A-Za-z0-9_./-]*", self.prefix)
            or ".." in self.prefix.split("/")
            or (not self.accessKeyId)
            or (self.provider == "aliyun" and (not self.region))
            or any(ord(c) < 32 for c in self.accessKeyId + self.secretAccessKey)
        ):
            raise ValueError("Invalid storage configuration")
        return self


DEFAULTS = GeneralSettings().model_dump()


class StorageConnectionUpdate(StorageSettings):
    expectedRevision: str = Field(pattern=r"^[a-f0-9]{64}$")
