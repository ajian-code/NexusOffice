"""Document-scoped immutable content, shared only by versions of the same file."""

import hashlib
import os
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from fastapi import HTTPException

from nexus.database import connect_database
from nexus.locking import ResourceLocks
from nexus.object_store import ObjectStore
from nexus.preferences import Preferences
from nexus.storage_paths import valid_object_key
from nexus.storage_profiles import StorageProfiles


class Storage:
    def __init__(self, directory: Path):
        self.directory = directory
        self.locks = ResourceLocks(directory / "locks")
        self.settings = Preferences(directory)
        self.profiles = StorageProfiles(directory, self.locks, self.settings)
        self.key_path = self.profiles.key_path

    def database(self):
        return connect_database(self.directory)

    @contextmanager
    def staged(self, file_id: str, directory: str, content: bytes, ext: str, *, original=False):
        file_hash = hashlib.sha256(content).hexdigest()
        with (
            self.locks.hold("storage-configuration"),
            self.locks.hold(f"blob:{file_id}:{file_hash}"),
        ):
            with closing(self.database()) as db:
                existing = db.execute(
                    "SELECT * FROM blobs WHERE file_id=? AND hash=?", (file_id, file_hash)
                ).fetchone()
                profile_id = self.profiles.active_profile(db)
                needs_write = not existing or not self.referenced(db, file_id, file_hash)
            if not existing:
                suffix = f"original.{ext}" if original else f"versions/{uuid.uuid4().hex}.{ext}"
                key = f"{directory}/{suffix}"
                if not valid_object_key(key):
                    raise ValueError("Invalid document storage path")
                # Track pending objects before IO so collection can retry failed writes/deletes.
                with closing(self.database()) as db, db:
                    db.execute(
                        "INSERT INTO blobs VALUES (?, ?, ?, ?, ?)",
                        (file_id, file_hash, key, profile_id, len(content)),
                    )
            elif needs_write:
                key, profile_id = existing["object_key"], existing["profile_id"]
            try:
                if needs_write:
                    self.write_to(key, content, profile_id)
                yield file_hash
            finally:
                self.prune(file_id, file_hash)

    def local_path(self, key):
        if not valid_object_key(key):
            raise ValueError("Invalid document storage path")
        return self.directory / key

    def write_to(self, key: str, content: bytes, profile_id: str | None, db=None):
        if profile_id:
            try:
                ObjectStore(self.profiles.profile(profile_id, db)).put(key, content)
            except Exception:
                raise HTTPException(502, "STORAGE_UNAVAILABLE") from None
            return
        destination = self.local_path(key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(f".{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

    def blob(self, db, file_id, file_hash):
        row = db.execute(
            "SELECT * FROM blobs WHERE file_id=? AND hash=?", (file_id, file_hash)
        ).fetchone()
        if row is None:
            raise HTTPException(404, "FILE_NOT_FOUND")
        return row

    def read(self, file_id: str, file_hash: str) -> bytes:
        with self.locks.hold(f"blob:{file_id}:{file_hash}"), closing(self.database()) as db:
            row = self.blob(db, file_id, file_hash)
            return self.read_at(row, row["profile_id"], db)

    def read_at(self, row, profile_id, db=None):
        try:
            if profile_id:
                content = ObjectStore(self.profiles.profile(profile_id, db)).get(
                    row["object_key"], row["size"]
                )
            else:
                content = self.local_path(row["object_key"]).read_bytes()
            if len(content) != row["size"] or hashlib.sha256(content).hexdigest() != row["hash"]:
                raise HTTPException(502, "STORAGE_CHECK_FAILED")
            return content
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(502, "STORAGE_UNAVAILABLE") from None

    def check_available(self, file_id, file_hash):
        with self.locks.hold(f"blob:{file_id}:{file_hash}"), closing(self.database()) as db:
            row = self.blob(db, file_id, file_hash)
            try:
                if row["profile_id"]:
                    store = ObjectStore(self.profiles.profile(row["profile_id"], db), probe=True)
                    size = store.size(row["object_key"])
                else:
                    size = self.local_path(row["object_key"]).stat().st_size
                if size != row["size"]:
                    raise HTTPException(502, "STORAGE_CHECK_FAILED")
            except HTTPException:
                raise
            except Exception:
                raise HTTPException(502, "STORAGE_UNAVAILABLE") from None

    def delete_at(self, key: str, profile_id: str | None, db=None):
        if profile_id:
            try:
                ObjectStore(self.profiles.profile(profile_id, db)).delete(key)
            except Exception:
                raise HTTPException(502, "STORAGE_UNAVAILABLE") from None
        else:
            path = self.local_path(key)
            path.unlink(missing_ok=True)
            parent = path.parent
            while parent != self.directory / "documents":
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent

    def prune(self, file_id: str, file_hash: str):
        with (
            self.locks.hold("storage-configuration"),
            self.locks.hold(f"blob:{file_id}:{file_hash}"),
            closing(self.database()) as db,
        ):
            referenced = self.referenced(db, file_id, file_hash)
            row = db.execute(
                "SELECT * FROM blobs WHERE file_id=? AND hash=?", (file_id, file_hash)
            ).fetchone()
            if referenced or row is None:
                return
            try:
                self.delete_at(row["object_key"], row["profile_id"])
            except (HTTPException, OSError):
                return
            with db:
                db.execute("DELETE FROM blobs WHERE file_id=? AND hash=?", (file_id, file_hash))

    def referenced(self, db, file_id, file_hash):
        return db.execute(
            "SELECT 1 FROM files WHERE id=? AND kind='managed' AND (original_hash=? OR "
            "current_hash=?) "
            "UNION ALL SELECT 1 FROM file_versions WHERE file_id=? AND hash=? LIMIT 1",
            (file_id, file_hash, file_hash, file_id, file_hash),
        ).fetchone()

    def collect(self):
        with closing(self.database()) as db:
            rows = db.execute(
                "SELECT file_id, hash FROM blobs WHERE NOT EXISTS (SELECT 1 FROM files WHERE "
                "id=blobs.file_id AND kind='managed' AND (original_hash=blobs.hash OR "
                "current_hash=blobs.hash)) "
                "AND NOT EXISTS (SELECT 1 FROM file_versions WHERE file_id=blobs.file_id "
                "AND hash=blobs.hash)"
            ).fetchall()
        for row in rows:
            self.prune(row["file_id"], row["hash"])

    def migrate(self) -> int:
        with self.locks.hold("storage-configuration"):
            return self._migrate()

    def _migrate(self) -> int:
        moved = 0
        with closing(self.database()) as db:
            rows = db.execute("SELECT file_id, hash FROM blobs").fetchall()
        for identity in rows:
            file_id, file_hash = identity
            with self.locks.hold(f"blob:{file_id}:{file_hash}"), closing(self.database()) as db:
                target = self.profiles.active_profile(db)
                row = db.execute(
                    "SELECT * FROM blobs WHERE file_id=? AND hash=?", (file_id, file_hash)
                ).fetchone()
                if row is None or row["profile_id"] == target:
                    continue
                content = self.read_at(row, row["profile_id"], db)
                self.write_to(row["object_key"], content, target)
                self.read_at(row, target, db)
                with db:
                    db.execute(
                        "UPDATE blobs SET profile_id=? WHERE file_id=? AND hash=?",
                        (target, file_id, file_hash),
                    )
                    db.execute(
                        "INSERT OR IGNORE INTO storage_cleanup VALUES (?, ?)",
                        (row["object_key"], row["profile_id"] or ""),
                    )
                moved += 1
        # Retain source copies: two endpoints may address the same physical bucket.
        return moved
