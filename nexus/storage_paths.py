"""Stable, human-readable document directories and strict managed object paths."""

import re
import unicodedata
from pathlib import PurePosixPath
from urllib.parse import quote

from nexus.office import PARTS, extension


def document_directory(tenant: str, file_id: str, name: str) -> str:
    title = unicodedata.normalize("NFC", name[:-5])
    title = re.sub(r"[^\w .()\-]", "_", title)
    title = title.encode("utf-8")[:120].decode("utf-8", errors="ignore").strip(" .")
    # Encode ASCII capitals as well: macOS local storage may ignore filename case.
    owner = "".join(
        f"%{ord(char):02X}" if "A" <= char <= "Z" else quote(char, safe="") for char in tenant
    )
    if owner in {".", ".."}:
        owner = owner.replace(".", "%2E")
    return f"documents/{owner}/{title or 'document'}__{file_id}"


def valid_object_key(key: str) -> bool:
    parts = PurePosixPath(key).parts
    if (
        "\\" in key
        or any(ord(char) < 32 for char in key)
        or "/".join(parts) != key
        or any(part in {".", ".."} for part in parts)
        or len(parts) not in {4, 5}
        or parts[0] != "documents"
        or not re.fullmatch(r".+__[a-f0-9]{32}", parts[2])
    ):
        return False
    ext = extension(parts[-1])
    if ext not in PARTS:
        return False
    return (len(parts) == 4 and parts[3] == f"original.{ext}") or (
        len(parts) == 5
        and parts[3] == "versions"
        and re.fullmatch(rf"[a-f0-9]{{32}}\.{ext}", parts[4]) is not None
    )
