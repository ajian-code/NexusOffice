"""Direct NAS file operations. Never replace a destination on upload or rename."""

from contextlib import suppress
from urllib.parse import quote

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from fastapi import HTTPException

from nexus import nas, storage_temp


def upload(config, path, content):
    if config["protocol"] == "smb":
        parent, _, name = path.rpartition("/")
        with nas.shares().access(config, parent) as share:
            target = share.path.rstrip("\\") + "\\" + name
            tmp = share.path.rstrip("\\") + "\\" + storage_temp.temporary()
            try:
                share.put(tmp, content)
                if share.read(len(content), tmp) != content:
                    raise HTTPException(502, "NAS_VERIFY_FAILED")
                share.commit(tmp, target, overwrite=False)
            except Exception:
                with suppress(OSError, HTTPException):
                    share.remove(tmp)
                raise
    else:
        nas.request(config, "PUT", path, 65536, headers={"If-None-Match": "*"}, content=content)
        saved, _ = nas.request(config, "GET", path, len(content) + 1)
        if saved != content:
            raise HTTPException(502, "NAS_VERIFY_FAILED")


def file_etag(config, path):
    data, _ = nas.request(
        config,
        "PROPFIND",
        path,
        128 * 1024,
        headers={"Depth": "0", "Content-Type": "application/xml"},
        content=nas.PROPERTIES,
    )
    try:
        result = ElementTree.fromstring(data, forbid_dtd=True)
    except (ElementTree.ParseError, DefusedXmlException):
        raise HTTPException(502, "NAS_UNAVAILABLE") from None
    for stat in result.findall(".//{DAV:}propstat"):
        if " 200" not in stat.findtext("{DAV:}status", ""):
            continue
        kind = stat.find("{DAV:}prop/{DAV:}resourcetype")
        if kind is None or len(kind):
            continue
        etag = stat.findtext("{DAV:}prop/{DAV:}getetag", "")
        if nas.editable(etag):
            return etag
    raise HTTPException(409, "NAS_NO_ETAG")


def change(config, path, new_name):
    if config["protocol"] == "smb":
        with nas.shares().access(config, path) as share:
            if share.inspect(share.path)[0]:
                raise HTTPException(403, "NAS_PATH")
            if not share.writable():
                raise HTTPException(403, "NAS_DENIED")
            if new_name:
                target = share.path.rpartition("\\")[0] + "\\" + new_name
                share.commit(share.path, target, overwrite=False)
            else:
                share.remove(share.path)
        return
    headers = {"If-Match": file_etag(config, path)}
    if new_name:
        parts = (config["folder"], path.rpartition("/")[0], new_name)
        headers["Destination"] = config["server"] + "/" + quote("/".join(filter(None, parts)))
        headers["Overwrite"] = "F"
    nas.request(config, "MOVE" if new_name else "DELETE", path, 65536, headers=headers)
