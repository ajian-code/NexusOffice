"""Office Open XML packages supported by the editor and WOPI host."""

import hashlib
import io
import re
import zipfile
import zlib
from collections import Counter
from typing import Literal

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from fastapi import HTTPException

OfficeFormat = Literal["docx", "xlsx", "pptx"]

PARTS = {
    "docx": "word/document.xml",
    "xlsx": "xl/workbook.xml",
    "pptx": "ppt/presentation.xml",
}
MIME = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


def extension(name: str) -> str:
    _, dot, suffix = name.rpartition(".")
    return suffix.lower() if dot else ""


def media_type(name: str) -> str:
    return MIME.get(extension(name), "application/octet-stream")


def nas_entry(name, folder, size, modified=""):
    result = dict(name=name, folder=folder, size=None if folder else size)
    if not folder:
        result["office"] = valid_name(name)
    if modified:
        result["modified"] = modified
    return result


def valid_name(name: str) -> bool:
    return (
        extension(name) in PARTS
        and len(name) <= 200
        and bool(name[:-5].strip())
        and "/" not in name
        and "\\" not in name
        and not any(ord(c) < 32 for c in name)
    )


# ONLYOFFICE regenerates these unreferenced IDs on close. Keep referenced IDs,
# positions, values and every other attribute in the recovery comparison.
_GENERATED = re.compile(
    rb'(<(?:x14:dataValidation xr:uid|p:cNvPr id|a:fld id)=")([0-9]+|\{[0-9a-fA-F-]{36}\})"'
)


def _stable_ids(data):
    if not _GENERATED.search(data) or b"<![CDATA[" in data or b"<!--" in data:
        return data
    ids = {match[2] for match in _GENERATED.finditer(data)}
    tokens = re.finditer(rb"[0-9]+|\{[0-9a-fA-F-]{36}\}", data)
    counts = Counter(token[0] for token in tokens if token[0] in ids)

    def substitute(match):
        key = match[2]
        if counts[key] != 1:
            return match[0]
        return match[1] + b'\0"'

    return _GENERATED.sub(substitute, data)


def _parts_digest(archive, *, embedded=False):
    # Order, compression and ZIP timestamps can change on the last editor callback.
    # Hash every part (including relationships, embedded books and media) in full.
    digest = hashlib.sha256()
    remaining = 200 * 1024 * 1024
    for name in sorted(archive.namelist()):
        digest.update(hashlib.sha256(name.encode()).digest())
        size = archive.getinfo(name).file_size
        if (
            name.endswith(".xml")
            and name.startswith(("xl/worksheets/", "ppt/"))
            and size <= 8 * 1024 * 1024
        ):
            digest.update(hashlib.sha256(_stable_ids(archive.read(name))).digest())
        elif (
            not embedded
            and name.startswith("ppt/embeddings/")
            and name.endswith(".xlsx")
            and size <= 16 * 1024 * 1024
        ):
            book = archive.read(name)
            try:
                with zipfile.ZipFile(io.BytesIO(book)) as nested:
                    remaining -= sum(item.file_size for item in nested.infolist())
                    if remaining >= 0 and len(set(nested.namelist())) == len(nested.infolist()):
                        digest.update(bytes.fromhex(_parts_digest(nested, embedded=True)))
                        continue
            except (zipfile.BadZipFile, RuntimeError, ValueError, EOFError, zlib.error):
                pass
            digest.update(hashlib.sha256(book).digest())
        else:
            with archive.open(name) as part:
                digest.update(hashlib.file_digest(part, "sha256").digest())
    return digest.hexdigest()


def recovery_digest(content):
    """For validated Office packages only. Original version checks remain byte-exact."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return _parts_digest(archive)


def validate_document(
    content: bytes, ext: str, limit: int, *, recalculate=False, fingerprint=False
) -> str | None:
    if ext not in PARTS:
        raise HTTPException(422, "UNSUPPORTED_FORMAT")
    if len(content) > limit:
        raise HTTPException(413, "FILE_TOO_LARGE")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 200 * 1024 * 1024:
                raise HTTPException(413, "FILE_TOO_LARGE")
            names = set(archive.namelist())
            if len(names) != len(archive.infolist()) or names.intersection(PARTS.values()) != {
                PARTS[ext]
            }:
                raise ValueError("Ambiguous or missing main document")
            if recalculate and any(name.startswith("xl/externalLinks/") for name in names):
                raise HTTPException(422, "EXTERNAL_FORMULAS_UNSUPPORTED")
            if any(name.lower().endswith("/vbaproject.bin") for name in names):
                raise ValueError("Macro-enabled package")
            main = PARTS[ext]
            types = ElementTree.fromstring(archive.read("[Content_Types].xml"))
            relations = ElementTree.fromstring(archive.read("_rels/.rels"))
            targets = [
                node.get("Target", "").removeprefix("/")
                for node in relations
                if node.get("Type", "").endswith("/officeDocument")
                and node.get("TargetMode", "Internal") == "Internal"
            ]
            declared = [
                node.get("ContentType") for node in types if node.get("PartName") == "/" + main
            ]
            if targets != [main] or declared != [MIME[ext] + ".main+xml"]:
                raise ValueError("Mismatched Office package metadata")
            root = ElementTree.fromstring(archive.read(main))
            if root.tag.split("}")[-1] != main.split("/")[1].removesuffix(".xml"):
                raise ValueError("Invalid document root")
            if fingerprint:
                # Reading each entry to EOF also checks its ZIP checksum.
                return _parts_digest(archive)
            if archive.testzip() is not None:
                raise ValueError("Invalid ZIP checksum")
    except (
        zipfile.BadZipFile,
        KeyError,
        ValueError,
        RuntimeError,
        EOFError,
        zlib.error,
        ElementTree.ParseError,
        DefusedXmlException,
    ):
        raise HTTPException(422, f"INVALID_{ext.upper()}") from None
