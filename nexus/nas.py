"""NAS access via SMB, NFS and HTTPS WebDAV. No managed copies or credentials in file records."""

import hashlib
import json
import re
from typing import Literal
from urllib.parse import quote, unquote, urlsplit

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from fastapi import HTTPException
from pydantic import BaseModel, Field

from nexus import storage_temp
from nexus.office import media_type, nas_entry

PROPERTIES = (
    b'<propfind xmlns="DAV:"><prop><resourcetype/><getcontentlength/>'
    b"<getlastmodified/><getetag/></prop></propfind>"
)


def shares():
    # Deployments bind-mount source files. The previous image can still serve WebDAV.
    try:
        from nexus import nas_shares
    except ModuleNotFoundError as exc:
        if exc.name not in ("smbclient", "smbprotocol"):
            raise
        raise HTTPException(503, "NAS_UPGRADE") from None
    return nas_shares


class Connection(BaseModel):
    protocol: Literal["smb", "nfs", "webdav"] = "webdav"
    server: str = Field(min_length=1, max_length=300)
    folder: str = Field(default="", max_length=1024)
    tempFolder: str | None = Field(default=None, max_length=80)
    username: str = Field(default="", max_length=128, pattern=r"^[^:\x00-\x1f]*$")
    password: str = Field(default="", max_length=1024)

    def resolve(self, saved, *, discover=False):
        temp = self.tempFolder
        if self.protocol == "webdav":
            server = endpoint(self.server)
            folder = clean(self.folder.strip("/"))
        else:
            server, folder = shares().location(
                self.protocol, self.server, self.folder, discover=discover
            )
            clean(folder)
        if temp is None and server == saved.get("server") and folder == saved.get("folder"):
            temp = saved.get("tempFolder")
        storage_temp.validate(temp)
        if self.protocol == "nfs":
            return dict(
                protocol="nfs",
                server=server,
                folder=folder,
                username="",
                password="",
                tempFolder=temp or "",
            )
        if not self.username.strip():
            raise HTTPException(422, "NAS_USERNAME")
        password = self.password
        if not password and (server, self.username) == (saved.get("server"), saved.get("username")):
            password = saved["password"]
        if not password:
            raise HTTPException(422, "NAS_PASSWORD")
        return dict(
            protocol=self.protocol,
            server=server,
            folder=folder,
            username=self.username,
            password=password,
            tempFolder=temp or "",
        )


def endpoint(address):
    address = address.strip()
    try:
        url = urlsplit(address if "://" in address else "https://" + address)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
            or url.port == 0
            or any(ord(c) < 32 for c in address)
            or not re.fullmatch(r"[a-z0-9.:-]+", url.hostname)
        ):
            raise ValueError
        host = f"[{url.hostname}]" if ":" in url.hostname else url.hostname
        path = clean(unquote(url.path.strip("/"), errors="strict"))
        base = f"https://{host}:{url.port or 443}"
        return base + "/" + quote(path) if path else base
    except ValueError:
        raise HTTPException(422, "NAS_ADDRESS") from None


def clean(path):
    if path and (
        len(path) > 2048
        or "\\" in path
        or any(ord(c) < 32 for c in path)
        or any(p in ("", ".", "..", "#recycle", "@eaDir") for p in path.split("/"))
    ):
        raise HTTPException(422, "NAS_PATH")
    return path


def saved_connection(runtime, db=None):
    setting = runtime.preferences.setting("nas", {}, db)
    if not setting:
        return {}
    return json.loads(runtime.storage.profiles.decrypt(setting["credentials"]))


def identity(config):
    target = [config[key] for key in ("server", "folder", "username")]
    return hashlib.sha256(json.dumps(target).encode()).hexdigest()


def file_config(runtime, row, db=None):
    config = saved_connection(runtime, db)
    link = json.loads(runtime.storage.profiles.decrypt(row["external_config"]))
    if (
        not config
        or config.get("personalOnly")
        or link.get("personal")
        or identity(config) != link["share"]
    ):
        raise HTTPException(409, "NAS_CHANGED")
    return {**config, "path": link["path"], "retry": bool(row["save_error"])}


def request(config, method, path, limit, *, headers=None, content=None):
    relative = "/".join(filter(None, (config["folder"], clean(path))))
    url = config["server"] + "/" + quote(relative)
    if (
        method == "MKCOL" or (method == "PROPFIND" and (headers or {}).get("Depth") != "0")
    ) and not url.endswith("/"):
        url += "/"
    try:
        with (
            httpx.Client(
                auth=(config["username"], config["password"]),
                timeout=httpx.Timeout(30, connect=5),
                trust_env=False,
                follow_redirects=False,
            ) as client,
            client.stream(method, url, headers=headers, content=content) as res,
        ):
            if res.status_code in (401, 403):
                raise HTTPException(403, "NAS_DENIED")
            if res.status_code == 404:
                raise HTTPException(404, "NAS_MISSING")
            if res.status_code == 412 and (headers or {}).get("If-None-Match") == "*":
                raise HTTPException(409, "NAS_EXISTS")
            if res.status_code in (409, 412, 423):
                raise HTTPException(409, "NAS_CONFLICT")
            if method == "MKCOL" and res.status_code == 405:
                return b"", "existing"
            expected = {
                "PROPFIND": (207,),
                "GET": (200,),
                "PUT": (200, 201, 204),
                "MKCOL": (201,),
                "MOVE": (201, 204),
                "DELETE": (200, 204),
            }
            if res.status_code not in expected[method]:
                raise HTTPException(502, "NAS_UNAVAILABLE")
            data = bytearray()
            for chunk in res.iter_bytes():
                if len(data) + len(chunk) > limit:
                    raise HTTPException(
                        413, "NAS_DIRECTORY_LIMIT" if method == "PROPFIND" else "FILE_TOO_LARGE"
                    )
                data.extend(chunk)
            return bytes(data), res.headers.get("etag", "")
    except httpx.HTTPError as exc:
        if "CERTIFICATE_VERIFY_FAILED" in str(exc):
            raise HTTPException(502, "NAS_CERTIFICATE") from None
        raise HTTPException(502, "NAS_UNAVAILABLE") from None


def fetch(config, path, limit):
    if storage_temp.reserved(config, path):
        raise HTTPException(403, "NAS_PATH")
    if config.get("protocol", "webdav") != "webdav":
        return shares().fetch(config, clean(path), limit)
    data, etag = request(config, "GET", path, limit)
    return data, editable(etag)


def listing(config, path, *, maintenance=False):
    if not maintenance and storage_temp.reserved(config, path):
        raise HTTPException(403, "NAS_PATH")
    if config.get("protocol", "webdav") != "webdav":
        return shares().listing(config, clean(path))
    data, _ = request(
        config,
        "PROPFIND",
        path,
        32 * 1024 * 1024,
        headers={"Depth": "1", "Content-Type": "application/xml"},
        content=PROPERTIES,
    )
    service = unquote(urlsplit(config["server"]).path).strip("/")
    base = "/".join(filter(None, (service, config["folder"], path)))
    prefix = base + "/" if base else ""
    items = []
    try:
        tree = ElementTree.fromstring(data, forbid_dtd=True)
        if tree.tag != "{DAV:}multistatus":
            raise ValueError
        for response in tree.findall("{DAV:}response"):
            href = response.findtext("{DAV:}href", "")
            resource = urlsplit(href)
            key = unquote(resource.path, errors="strict").strip("/")
            if not resource.netloc and not resource.path.startswith("/"):
                key = prefix + key
            if not key.startswith(prefix):
                continue
            name = key[len(prefix) :]
            if not name or "/" in name or "\\" in name:
                continue
            if not maintenance and (
                name.startswith((".", "~$", "@eaDir", "#recycle"))
                or (not path and storage_temp.reserved(config, name))
            ):
                continue
            for stat in response.findall("{DAV:}propstat"):
                if " 200" not in stat.findtext("{DAV:}status", ""):
                    continue
                prop = stat.find("{DAV:}prop")
                if prop is None or prop.find("{DAV:}resourcetype") is None:
                    continue
                folder = prop.find("{DAV:}resourcetype/{DAV:}collection") is not None
                if maintenance:
                    if not folder:
                        items.append(
                            dict(
                                name=name,
                                folder=False,
                                modified=prop.findtext("{DAV:}getlastmodified", ""),
                                etag=prop.findtext("{DAV:}getetag", ""),
                            )
                        )
                else:
                    size = prop.findtext("{DAV:}getcontentlength", "")
                    items.append(
                        nas_entry(
                            name,
                            folder,
                            int(size) if size.isdecimal() else None,
                            prop.findtext("{DAV:}getlastmodified", ""),
                        )
                    )
                break
    except (ElementTree.ParseError, DefusedXmlException, ValueError):
        raise HTTPException(502, "NAS_UNAVAILABLE") from None
    return sorted(items, key=lambda item: (not item["folder"], item["name"].casefold()))


def version(data):
    return hashlib.sha256(data).hexdigest()


def editable(etag):
    return bool(re.fullmatch(r'"[!#-~]+"', etag))


def read(config, expected, limit):
    if config.get("protocol", "webdav") != "webdav":
        data, _ = fetch(config, config["path"], limit)
        etag = None
    else:
        data, etag = request(config, "GET", config["path"], limit)
    if version(data) != expected:
        raise HTTPException(409, "NAS_CONFLICT")
    return data, etag


def write(config, expected, payload, limit):
    path = clean(config["path"])
    if storage_temp.reserved(config, path):
        raise HTTPException(403, "NAS_PATH")
    if config.get("protocol", "webdav") != "webdav":
        return shares().save(config, path, expected, payload, limit)
    current, etag = read(config, expected, limit)
    if current == payload:
        return expected
    if not editable(etag):
        raise HTTPException(409, "NAS_NO_ETAG")
    request(
        config,
        "PUT",
        path,
        65536,
        content=payload,
        headers={"If-Match": etag, "Content-Type": media_type(path)},
    )
    updated = version(payload)
    read(config, updated, limit)
    return updated
