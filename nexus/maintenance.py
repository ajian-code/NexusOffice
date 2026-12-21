"""Portable service backups. Run while the web service is stopped."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import uuid
import zipfile
from contextlib import closing
from pathlib import Path

from cryptography.fernet import Fernet

from nexus.database import initialize_database
from nexus.recovery import RETENTION_SECONDS
from nexus.storage import Storage
from nexus.storage_paths import valid_object_key

RECOVERY = re.compile(r"recovery/[0-9a-f]{32}(?:-[0-9a-f]{64})?\.zip")


def backup(directory: Path, output, environment: bytes):
    store = Storage(directory)
    with tempfile.TemporaryDirectory() as temporary:
        snapshot = Path(temporary) / "service.sqlite3"
        with closing(store.database()) as source, closing(sqlite3.connect(snapshot)) as target:
            if isinstance(source, sqlite3.Connection):
                source.backup(target)
            else:
                from nexus.database_switch import snapshot as export_database

                export_database(source, target)
            initialize_database(Path(temporary))
            target.row_factory = sqlite3.Row
            with target:
                target.execute("DELETE FROM share_links")
                target.execute("DELETE FROM workspaces")
                target.execute("DELETE FROM sessions")
                target.execute("DELETE FROM file_locks")
                target.execute("DELETE FROM storage_cleanup")
                target.execute("UPDATE grants SET revoked=1, ticket_hash=NULL, browser_hash=NULL")
                target.execute("DELETE FROM files WHERE kind='storage-preview'")
                target.execute(
                    "DELETE FROM blobs WHERE NOT EXISTS (SELECT 1 FROM files WHERE "
                    "id=blobs.file_id "
                    "AND kind='managed' AND (original_hash=blobs.hash OR current_hash=blobs.hash)) "
                    "AND NOT EXISTS (SELECT 1 FROM file_versions WHERE "
                    "file_id=blobs.file_id AND hash=blobs.hash)"
                )
                target.execute("UPDATE blobs SET profile_id=NULL")
                target.execute(
                    "INSERT OR REPLACE INTO settings VALUES ('storage', ?)",
                    (json.dumps({"provider": "local"}),),
                )
            objects = target.execute("SELECT file_id, hash, object_key FROM blobs").fetchall()
        manifest = {"format": 2, "checksums": {}}
        with zipfile.ZipFile(
            output, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True
        ) as archive:

            def add(name, content):
                manifest["checksums"][name] = hashlib.sha256(content).hexdigest()
                archive.writestr(name, content)

            add("service.sqlite3", snapshot.read_bytes())
            add("settings.key", store.key_path.read_bytes())
            add(".env", environment)
            times = manifest["recoveryTimes"] = {}
            folder = directory / "recovery"
            if folder.is_symlink():
                raise ValueError("Invalid recovery folder")
            for path in folder.glob("*.zip"):
                key = "recovery/" + path.name
                if path.is_symlink() or not RECOVERY.fullmatch(key):
                    continue
                modified = path.stat().st_mtime
                if modified > time.time() - RETENTION_SECONDS:
                    times[key] = modified
                    add(key, path.read_bytes())
            for blob in objects:
                add(blob["object_key"], store.read(blob["file_id"], blob["hash"]))
            archive.writestr("manifest.json", json.dumps(manifest))


def unpack(source, destination: Path):
    (destination / "documents").mkdir(exist_ok=True)
    archive_path = destination / "backup.zip"
    with archive_path.open("wb") as stream:
        shutil.copyfileobj(source, stream)
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError("Duplicate archive entries")
        manifest = json.loads(archive.read("manifest.json"))
        checksums = manifest["checksums"]
        if manifest["format"] != 2 or set(names) != {*checksums, "manifest.json"}:
            raise ValueError("Invalid backup manifest")
        times = manifest.get("recoveryTimes", {})
        if set(times) != {key for key in checksums if RECOVERY.fullmatch(key)}:
            raise ValueError("Invalid recovery manifest")
        if "recoveryTimes" in manifest:
            (destination / "recovery").mkdir(mode=0o700)
        for name, expected in checksums.items():
            if name not in {"service.sqlite3", "settings.key", ".env"}:
                if name not in times and not valid_object_key(name):
                    raise ValueError("Invalid backup path")
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            with archive.open(name) as stream, target.open("wb") as output:
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
                    output.write(chunk)
            if digest.hexdigest() != expected:
                raise ValueError("Backup checksum mismatch")
            if name in times:
                target.chmod(0o600)
                stamp = min(float(times[name]), time.time())
                os.utime(target, (stamp, stamp))
        validate_backup_database(
            destination, {k: v for k, v in checksums.items() if k not in times}
        )


def validate_backup_database(destination, checksums):
    if not {"service.sqlite3", "settings.key", ".env"} <= set(checksums):
        raise ValueError("Incomplete backup")
    cipher = Fernet((destination / "settings.key").read_bytes())
    with closing(sqlite3.connect(destination / "service.sqlite3")) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Invalid backup database")
        if db.execute(
            "SELECT 1 FROM (SELECT id AS file_id, original_hash AS hash FROM files WHERE "
            "kind='managed' "
            "UNION SELECT id, current_hash FROM files WHERE kind='managed' "
            "UNION SELECT file_id, hash FROM file_versions) AS required "
            "LEFT JOIN blobs ON required.file_id=blobs.file_id AND required.hash=blobs.hash "
            "WHERE blobs.hash IS NULL LIMIT 1"
        ).fetchone():
            raise ValueError("Missing document metadata")
        for row in db.execute("SELECT config FROM storage_profiles"):
            cipher.decrypt(row[0].encode())
        for row in db.execute(
            "SELECT external_config FROM files WHERE external_config IS NOT NULL"
        ):
            cipher.decrypt(row[0].encode())
        keys = set()
        for file_id, file_hash, key, profile_id, size in db.execute("SELECT * FROM blobs"):
            file = db.execute(
                "SELECT storage_path FROM files WHERE id=? AND kind='managed'", (file_id,)
            ).fetchone()
            if (
                not file
                or not valid_object_key(key)
                or not key.startswith(file[0] + "/")
                or not file[0].endswith("__" + file_id)
                or profile_id is not None
                or checksums.get(key) != file_hash
                or (destination / key).stat().st_size != size
            ):
                raise ValueError("Invalid document content")
            keys.add(key)
        if keys != set(checksums) - {"service.sqlite3", "settings.key", ".env"}:
            raise ValueError("Unexpected document content")


def write_journal(directory, state):
    path = directory / ".restore.json"
    temporary = path.with_suffix(".tmp")
    with temporary.open("w") as stream:
        json.dump(state, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def recover_restore(directory: Path):
    journal = directory / ".restore.json"
    if not journal.exists():
        return
    state = json.loads(journal.read_text())
    name = state["stage"]
    if not name.startswith(".restore-") or "/" in name or ".." in name:
        raise ValueError("Invalid restore journal")
    allowed = {
        "documents",
        "settings.key",
        "service.sqlite3",
        "service.sqlite3-wal",
        "service.sqlite3-shm",
    }
    if "recovery" in state["assets"]:
        allowed.add("recovery")
    if "database.enc" in state["assets"]:
        allowed.add("database.enc")
    if set(state["assets"]) != allowed or not set(state["existing"]) <= allowed:
        raise ValueError("Invalid restore assets")
    staging = directory / name
    if not state["committed"]:
        for asset in state["assets"]:
            target = directory / asset
            old = staging / "previous" / asset
            if old.exists():
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink(missing_ok=True)
                os.replace(old, target)
            elif asset not in state["existing"]:
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink(missing_ok=True)
    shutil.rmtree(staging, ignore_errors=True)
    journal.unlink()


def restore(source, directory: Path, output):
    directory.mkdir(parents=True, exist_ok=True)
    recover_restore(directory)
    staging = directory / f".restore-{uuid.uuid4().hex}"
    staging.mkdir(mode=0o700)
    try:
        unpack(source, staging)
        environment = (staging / ".env").read_bytes()
        assets = [
            "documents",
            "settings.key",
            "database.enc",
            "service.sqlite3",
            "service.sqlite3-wal",
            "service.sqlite3-shm",
        ]
        if (staging / "recovery").is_dir():
            assets.append("recovery")
        state = {
            "stage": staging.name,
            "committed": False,
            "assets": assets,
            "existing": [name for name in assets if (directory / name).exists()],
        }
        (staging / "previous").mkdir()
        write_journal(directory, state)
        for asset in assets:
            target = directory / asset
            if target.exists():
                os.replace(target, staging / "previous" / asset)
            if (staging / asset).exists():
                os.replace(staging / asset, target)
        (directory / "settings.key").chmod(0o600)
        state["committed"] = True
        write_journal(directory, state)
        recover_restore(directory)
        output.write(environment)
    except BaseException:
        recover_restore(directory)
        shutil.rmtree(staging, ignore_errors=True)
        raise


if __name__ == "__main__":
    command = sys.argv[1]
    data = Path(os.environ.get("DATA_DIR", "/data"))
    try:
        if command == "backup":
            recover_restore(data)
            environment = sys.stdin.buffer.read(65537)
            if len(environment) > 65536:
                raise ValueError("Environment file is too large")
            backup(data, sys.stdout.buffer, environment)
        elif command == "verify":
            with tempfile.TemporaryDirectory() as temporary:
                unpack(sys.stdin.buffer, Path(temporary))
        elif command == "restore":
            restore(sys.stdin.buffer, data, sys.stdout.buffer)
        else:
            raise ValueError("Expected backup, verify or restore")
    except Exception as error:
        print(f"Backup operation failed: {type(error).__name__}", file=sys.stderr)
        sys.exit(1)
