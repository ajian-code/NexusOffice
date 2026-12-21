"""Dedicated per-share staging. Never adopt an existing business directory."""

from fastapi import HTTPException

from nexus import storage_temp


def directories(share, config, *, create=False):
    root = share.base + share.sep + config["tempFolder"]
    marker = root + share.sep + ".nexus-office"
    owner = config["tempOwner"].encode()
    try:
        is_folder, _ = share.inspect(root)
    except FileNotFoundError:
        if not create:
            raise HTTPException(409, "TEMP_FOLDER_MISSING") from None
        share.mkdir(root)
        share.put(marker, owner)
    else:
        try:
            if not is_folder or share.inspect(marker)[0] or share.read(64, marker) != owner:
                raise HTTPException(409, "TEMP_FOLDER_EXISTS")
        except FileNotFoundError:
            raise HTTPException(409, "TEMP_FOLDER_EXISTS") from None
    dirs = [root + share.sep + part for part in ("temp", "recovery")]
    for path in dirs:
        try:
            if not share.inspect(path)[0]:
                raise HTTPException(409, "TEMP_FOLDER_EXISTS")
        except FileNotFoundError:
            if not create:
                raise HTTPException(409, "TEMP_FOLDER_MISSING") from None
            share.mkdir(path)
    return dirs


def prepare(share, config, probe=False):
    if probe:
        try:
            share.inspect(share.base + share.sep + config["tempFolder"])
        except FileNotFoundError:
            return
    temp, _ = directories(share, config, create=not probe)
    probe = temp + share.sep + storage_temp.temporary()
    share.put(probe, b"test")
    share.remove(probe)


def paths(share, config, path, updated):
    temp, recovery = directories(share, config)
    return temp, recovery + share.sep + storage_temp.recovery(path, updated)


def collect(share, config):
    for area, folder in zip(("temp", "recovery"), directories(share, config), strict=True):
        for name, is_dir, _ in share.entries(folder):
            if not is_dir and (
                storage_temp.TEMP.fullmatch(name) or storage_temp.COPY.fullmatch(name)
            ):
                path = folder + share.sep + name
                directory, mtime = share.inspect(path)
                if not directory and storage_temp.expired(area, name, mtime):
                    share.remove(path)
