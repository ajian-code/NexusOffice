"""Bounded, private recovery copies for unacknowledged external saves."""

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from zipfile import ZIP_STORED, BadZipFile, ZipFile

from fastapi import HTTPException

from nexus.office import recovery_digest

RETENTION_SECONDS = 7 * 86400
MAX_BYTES = 2 * 1024**3


class RecoveryStore:
    def __init__(self, directory, locks):
        self.directory = Path(directory) / "recovery"
        self.directory.mkdir(mode=0o700, exist_ok=True)
        self.locks = locks

    def _path(self, file_id, content=None, *, digest=None):
        # IDs come from authorized file rows, never from a requested filesystem path.
        if len(file_id) != 32 or any(char not in "0123456789abcdef" for char in file_id):
            raise ValueError("Invalid file identity")
        suffix = "" if content is None else "-" + (digest or recovery_digest(content))
        return self.directory / f"{file_id}{suffix}.zip"

    def contains(self, file_id, digest):
        return self._path(file_id).with_name(f"{file_id}-{digest}.zip").is_file()

    def _versions(self, file_id):
        self._path(file_id)
        paths = [
            path
            for path in self.directory.glob(f"{file_id}*.zip")
            if not path.is_symlink() and path.stat().st_mtime > time.time() - RETENTION_SECONDS
        ]
        return sorted(paths, key=lambda path: path.stat().st_mtime, reverse=True)

    def versions(self, file_id):
        with self.locks.hold("recovery-quota"):
            return [
                {"id": path.stem[33:] or "legacy", "createdAt": path.stat().st_mtime}
                for path in self._versions(file_id)
            ]

    def _latest(self, file_id, version=None):
        return next(
            (
                path
                for path in self._versions(file_id)
                if version is None or (path.stem[33:] or "legacy") == version
            ),
            None,
        )

    def prepare(self, file_id, version, content, ext="pptx", *, digest=None):
        """Caller holds the document lock. Publish bytes before attempting remote I/O."""
        target = self._path(file_id, content, digest=digest)
        temporary = None
        try:
            with self.locks.hold("recovery-quota"):
                self._collect()
                occupied = sum(
                    p.stat().st_size for p in self.directory.glob("*.zip") if p != target
                )
                if occupied + len(content) + 4096 > MAX_BYTES:
                    raise HTTPException(507, "RECOVERY_STORAGE_FULL")
                with tempfile.NamedTemporaryFile(
                    dir=self.directory, suffix=".pending", delete=False
                ) as output:
                    temporary = Path(output.name)
                    with ZipFile(output, "w", ZIP_STORED) as archive:
                        archive.writestr(f"content.{ext}", content)
                        archive.writestr(
                            "metadata.json",
                            json.dumps(
                                {
                                    "version": version,
                                    "format": ext,
                                    "createdAt": time.time(),
                                    "expiresAt": time.time() + RETENTION_SECONDS,
                                }
                            ),
                        )
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temporary, target)
                descriptor = os.open(self.directory, os.O_RDONLY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
        except OSError:
            raise HTTPException(507, "RECOVERY_STORAGE_UNAVAILABLE") from None
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)

    def info(self, file_id):
        try:
            path = self._latest(file_id)
            if path is None:
                return None
            with ZipFile(path) as archive:
                return json.loads(archive.read("metadata.json"))
        except FileNotFoundError:
            return None
        except (OSError, BadZipFile, KeyError, ValueError):
            raise HTTPException(503, "RECOVERY_STORAGE_UNAVAILABLE") from None

    def read(self, file_id, version=None):
        try:
            with self.locks.hold("recovery-quota"):
                path = self._latest(file_id, version)
                if path is None:
                    raise HTTPException(404, "RECOVERY_NOT_FOUND")
                with ZipFile(path) as archive:
                    ext = json.loads(archive.read("metadata.json")).get("format", "pptx")
                    return archive.read(f"content.{ext}")
        except (OSError, BadZipFile, KeyError, ValueError):
            raise HTTPException(503, "RECOVERY_STORAGE_UNAVAILABLE") from None

    def discard(self, file_id, content=None, *, digest=None):
        with self.locks.hold("recovery-quota"):
            self._path(file_id)
            if content is None:
                for path in self.directory.glob(f"{file_id}*.zip"):
                    path.unlink(missing_ok=True)
            else:
                self._path(file_id, content, digest=digest).unlink(missing_ok=True)
                # Also acknowledge exact-byte snapshots from older versions.
                self._path(file_id, content, digest=hashlib.sha256(content).hexdigest()).unlink(
                    missing_ok=True
                )
                # Older installations stored one snapshot without a content suffix.
                legacy = self._path(file_id)
                if legacy.exists():
                    with ZipFile(legacy) as archive:
                        if archive.read("content.pptx") == content:
                            legacy.unlink(missing_ok=True)

    def _collect(self):
        for path in self.directory.iterdir():
            age = time.time() - path.stat().st_mtime
            if (path.suffix == ".zip" and age >= RETENTION_SECONDS) or (
                path.suffix == ".pending" and age >= 3600
            ):
                path.unlink(missing_ok=True)

    def collect(self):
        with self.locks.hold("recovery-quota"):
            self._collect()
