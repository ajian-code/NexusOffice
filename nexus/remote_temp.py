"""Temporary files under a configured connection. Never walk document trees."""

from contextlib import closing, suppress
from datetime import datetime
from email.utils import parsedate_to_datetime

from fastapi import HTTPException
from loguru import logger

from nexus import nas, nas_temp, storage_temp
from nexus.object_store import ObjectStore
from nexus.office import extension, media_type, recovery_digest, validate_document


def dav_owned(config):
    marker = config["tempFolder"] + "/.nexus-office"
    try:
        data, _ = nas.request(config, "GET", marker, 64)
        return data == config["tempOwner"].encode()
    except HTTPException as exc:
        if exc.status_code == 404:
            return False
        raise


def setup(config, *, probe=False):
    try:
        if config["protocol"] != "webdav":
            return nas.shares().setup_temp(config, probe)
        base = config["tempFolder"]
        if probe:
            try:
                nas.listing(config, base, maintenance=True)
            except HTTPException as exc:
                if exc.status_code == 404:
                    return
                raise
            if not dav_owned(config):
                raise HTTPException(409, "TEMP_FOLDER_EXISTS")
            return
        _, status = nas.request(config, "MKCOL", base, 4096)
        if status == "existing":
            if not dav_owned(config):
                raise HTTPException(409, "TEMP_FOLDER_EXISTS")
        else:
            nas.request(
                config,
                "PUT",
                base + "/.nexus-office",
                4096,
                headers={"If-None-Match": "*"},
                content=config["tempOwner"].encode(),
            )
        for area in ("temp", "recovery"):
            nas.request(config, "MKCOL", base + "/" + area, 4096)
    except HTTPException as exc:
        if exc.status_code == 403:
            raise HTTPException(403, "TEMP_FOLDER_DENIED") from None
        raise


def failed_export(runtime, row, config, payload, digest):
    """A chart conflict can stop a presentation before the normal write is reached."""
    try:
        if row["kind"] == "managed":
            object_copy(runtime, row["id"], "pptx", payload, digest=digest)
        elif row["kind"] == "nas" and config.get("tempFolder"):
            if config["protocol"] == "webdav":
                dav_copy(config, payload)
                return
            with nas.shares().access(config, "") as share:
                folder, target = nas_temp.paths(share, config, config["path"], digest)
                tmp = folder + share.sep + storage_temp.temporary()
                share.put(tmp, payload)
                if share.read(len(payload), tmp) != payload:
                    share.remove(tmp)
                    raise HTTPException(502, "NAS_VERIFY_FAILED")
                share.commit(tmp, target)
    except Exception as exc:
        # The private recovery package has already been synced to disk.
        logger.warning("Remote presentation recovery unavailable: {}", type(exc).__name__)


def dav_copy(config, payload, *, discard=False):
    if not config.get("tempFolder") or config.get("protocol") != "webdav":
        return
    digest = config.get("recoveryDigest") or recovery_digest(payload)
    key = config["tempFolder"] + "/recovery/" + storage_temp.recovery(config["path"], digest)
    with suppress(HTTPException):
        if not dav_owned(config):
            return
        if discard:
            limit = 200 * 1024 * 1024
            data, etag = nas.request(config, "GET", key, limit)
            if (
                nas.editable(etag)
                and validate_document(data, extension(key), limit, fingerprint=True) == digest
            ):
                nas.request(config, "DELETE", key, 4096, headers={"If-Match": etag})
        else:
            nas.request(
                config,
                "PUT",
                key,
                4096,
                headers={"If-None-Match": "*", "Content-Type": media_type(key)},
                content=payload,
            )


def object_copy(runtime, file_id, ext, payload, *, discard=False, digest=None):
    with closing(runtime.database()) as db:
        profile = runtime.storage.profiles.active_profile(db)
        if not profile:
            return
        config = runtime.storage.profiles.profile(profile, db)
    if not config.get("tempFolder"):
        return
    name = storage_temp.recovery(file_id + "." + ext, digest or recovery_digest(payload))
    key = config["tempFolder"] + "/recovery/" + runtime.instance_id + "-" + name
    store = ObjectStore(config, probe=True)
    if discard:
        store.delete(key)
    else:
        store.upload(key, payload, media_type(key))


def collect_dav(config):
    if not dav_owned(config):
        return
    folder = config["tempFolder"] + "/recovery"
    for item in nas.listing(config, folder, maintenance=True):
        if not nas.editable(item["etag"]) or not storage_temp.COPY.fullmatch(item["name"]):
            continue
        with suppress(ValueError, TypeError, OverflowError):
            modified = parsedate_to_datetime(item["modified"]).timestamp()
            if storage_temp.expired("recovery", item["name"], modified):
                nas.request(
                    config,
                    "DELETE",
                    folder + "/" + item["name"],
                    4096,
                    headers={"If-Match": item["etag"]},
                )


def collect_objects(config, owner):
    store = ObjectStore(config, probe=True)
    for area in ("temp", "recovery"):
        prefix = f"{config['tempFolder']}/{area}/"
        owned = prefix + owner + "-"
        cursor = ""
        while True:
            page = store.list_objects(cursor=cursor, directory=prefix)
            for item in page["objects"]:
                key = item["name"]
                modified = datetime.fromisoformat(item["updatedAt"]).timestamp()
                if key.startswith(owned) and storage_temp.expired(
                    area, key[len(owned) :], modified
                ):
                    store.delete(key)
            cursor = page["nextCursor"]
            if not cursor:
                break


def collect(runtime):
    for config in storage_temp.folders(nas.saved_connection(runtime)):
        try:
            if config["protocol"] == "webdav":
                collect_dav(config)
            else:
                nas.shares().clean_temp(config)
        except HTTPException as exc:
            logger.warning("NAS temporary folder unavailable: {}", exc.detail)
    with closing(runtime.database()) as db:
        profiles = [row[0] for row in db.execute("SELECT id FROM storage_profiles")]
    for profile in profiles:
        try:
            for config in storage_temp.folders(runtime.storage.profiles.profile(profile)):
                collect_objects(config, runtime.instance_id)
        except Exception as exc:
            logger.warning("Object temporary folder unavailable: {}", type(exc).__name__)
