"""Names reserved for temporary files within one external storage root."""

import hashlib
import re
import time
import uuid

from fastapi import HTTPException

TEMP = re.compile(r"\.office-[0-9a-f]{32}\.tmp")
COPY = re.compile(r"office-[0-9a-f]{32}-[0-9a-f]{64}\.(?:docx|xlsx|pptx)")


def validate(name):
    if name and (
        name.casefold() in {".", "..", "documents", "@eadir", "#recycle"}
        or name != name.strip()
        or name.endswith(".")
        or re.search(r'[\x00-\x1f\\/:*?"<>|]', name)
        or len(name.encode()) > 200
    ):
        raise HTTPException(422, "TEMP_FOLDER_INVALID")
    return name


def reserved(config, path):
    folder = config.get("tempFolder")
    root = path.split("/", 1)[0].casefold()
    return any(
        name and root == name.casefold() for name in [folder, *config.get("previousTemp", [])]
    )


def remember(config, previous):
    folders = set(previous.get("previousTemp", []))
    if previous.get("tempFolder"):
        folders.add(previous["tempFolder"])
    folders.discard(config.get("tempFolder"))
    if folders:
        config["previousTemp"] = sorted(folders)


def folders(config):
    if config.get("tempFolder"):
        yield config
    for name in config.get("previousTemp", []):
        yield dict(config, tempFolder=name)


def temporary():
    return f".office-{uuid.uuid4().hex}.tmp"


def recovery(path, digest):
    doc = hashlib.sha256(path.encode()).hexdigest()[:32]
    return f"office-{doc}-{digest}.{path.rsplit('.', 1)[-1].lower()}"


def expired(area, name, modified):
    match, age = (TEMP, 86400) if area == "temp" else (COPY, 7 * 86400)
    return match.fullmatch(name) and 0 < modified <= time.time() - age
