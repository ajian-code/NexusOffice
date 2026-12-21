"""Document saving keeps remote IO outside metadata transactions."""

import json
import time
from contextlib import closing, contextmanager, nullcontext, suppress

from fastapi import HTTPException

from nexus import documents, external_files, limits, nas, nas_accounts, remote_temp
from nexus.office import validate_document
from nexus.services.catalog import external_config, owned_file
from nexus.services.fidelity import faithful_save
from nexus.services.locks import current_lock, lock_conflict, wopi_session

RECENT_SAVE_LIMIT = 20


@contextmanager
def stage_managed(runtime, row, payload, ext, digest):
    file_id = row["id"]
    with runtime.storage.locks.hold("storage-configuration"):
        try:
            with runtime.storage.staged(file_id, row["storage_path"], payload, ext) as staged:
                yield staged
        except HTTPException as error:
            if error.detail == "STORAGE_UNAVAILABLE":
                runtime.recovery.prepare(file_id, row["current_hash"], payload, ext, digest=digest)
                with suppress(Exception):
                    remote_temp.object_copy(runtime, file_id, ext, payload, digest=digest)
            raise
        if runtime.recovery.contains(file_id, digest):
            with suppress(Exception):
                remote_temp.object_copy(runtime, file_id, ext, payload, discard=True, digest=digest)


def save_document(runtime, request, file_id, payload, ext, limit, save_request_id):
    digest = validate_document(payload, ext, limit, fingerprint=True)
    with runtime.storage.locks.hold(f"file:{file_id}"):
        with closing(runtime.database()) as db:
            row = wopi_session(runtime, db, request, file_id, write=True)
            lock_id = current_lock(db, file_id)
            db.commit()
            if not lock_id or request.headers.get("x-wopi-lock") != lock_id:
                return lock_conflict(lock_id)
            config = external_config(runtime, row, db) if row["kind"] == "external" else None
            if row["kind"] == "nas":
                config = nas_accounts.file_config(runtime, row, db)
        recovery_id = nas_accounts.recovery_id(row)
        submitted, submitted_digest = payload, digest
        if ext == "pptx":
            try:
                payload = faithful_save(runtime, row, payload)
            except HTTPException:
                remote_temp.failed_export(runtime, row, config, payload, digest)
                raise
            if payload is not submitted:
                digest = validate_document(payload, ext, limit, fingerprint=True)
        if config:
            runtime.recovery.prepare(recovery_id, row["current_hash"], payload, ext, digest=digest)
            if row["kind"] == "nas":
                config["recoveryDigest"] = digest
        with (
            nullcontext() if config else stage_managed(runtime, row, payload, ext, digest) as staged
        ):
            file_hash = write_external(runtime, row, config, payload) if config else staged
            # Authorization was checked before IO; finish an accepted save even if
            # its credential expires during the remote write. File revision still must match.
            with closing(runtime.database()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                fresh = owned_file(runtime, db, row["tenant"], file_id)
                if fresh["current_hash"] != row["current_hash"]:
                    raise HTTPException(409, "FILE_VERSION_CONFLICT")
                changed = int(file_hash != row["current_hash"])
                # An unchanged owner version retains its bytes, even if the editor
                # submitted an equivalent package with different ZIP metadata.
                size = len(payload) if changed else row["size"]
                # Another view may save again before the first one polls for its receipt.
                receipts = json.loads(fresh["recent_save_ids"])
                if save_request_id:
                    receipts.append(save_request_id)
                removed = set()
                db.execute(
                    (
                        "UPDATE files SET current_hash=?, saved_at=?, save_count=save_count+?, "
                        "size=?, save_request_id=?, recent_save_ids=?, "
                        "save_error=NULL, save_error_at=0 WHERE id=?"
                    ),
                    (
                        file_hash,
                        time.time(),
                        changed,
                        size,
                        save_request_id,
                        json.dumps(receipts[-RECENT_SAVE_LIMIT :]),
                        file_id,
                    ),
                )
                if changed and row["kind"] == "managed":
                    saved = owned_file(runtime, db, row["tenant"], file_id)
                    removed = documents.remember(
                        db,
                        saved,
                        "save",
                        row["user_id"],
                        row["user_name"],
                        runtime.preferences.general(db)["versionRetention"],
                    )
                if row["kind"] == "managed":
                    limits.check_storage(db, row["tenant"])
        runtime.recovery.discard(recovery_id, payload, digest=digest)
        if submitted is not payload:
            runtime.recovery.discard(recovery_id, submitted, digest=submitted_digest)
        for file_hash_to_prune in removed:
            runtime.storage.prune(file_id, file_hash_to_prune)
    return file_hash


def write_external(runtime, row, config, payload):
    try:
        if row["kind"] == "nas":
            nas_accounts.check_writers(runtime, row)
            result = nas.write(config, row["current_hash"], payload, runtime.preferences.limit())
            if config.get("retry"):
                remote_temp.dav_copy(config, payload, discard=True)
            return result
        return external_files.write(config, row["current_hash"], payload)
    except HTTPException as error:
        if row["kind"] == "nas":
            remote_temp.dav_copy(config, payload)
        with closing(runtime.database()) as db, db:
            db.execute(
                "UPDATE files SET save_error=?, save_error_at=? WHERE id=?",
                (error.detail, time.time(), row["id"]),
            )
        raise
