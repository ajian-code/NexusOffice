import base64
import hashlib
import json
import os
import secrets
import uuid
from contextlib import closing

from fastapi import HTTPException

from nexus import storage_temp
from nexus.configuration import StorageSettings
from nexus.database import connect_database
from nexus.object_store import ObjectStore


class StorageProfiles:
    def __init__(self, directory, locks, settings):
        self.directory = directory
        self.locks = locks
        self.settings = settings
        self.key_path = directory / "settings.key"
        with locks.hold("settings-key"):
            if not self.key_path.exists():
                fd = os.open(self.key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(base64.urlsafe_b64encode(secrets.token_bytes(32)))

    def database(self):
        return connect_database(self.directory)

    def encrypt(self, value: str) -> str:
        from cryptography.fernet import Fernet

        return Fernet(self.key_path.read_bytes()).encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str:
        from cryptography.fernet import Fernet

        return Fernet(self.key_path.read_bytes()).decrypt(value.encode()).decode()

    def profile(self, profile_id: str, db=None) -> dict:
        if db is None:
            with closing(self.database()) as connection:
                return self.profile(profile_id, connection)
        row = db.execute("SELECT config FROM storage_profiles WHERE id=?", (profile_id,)).fetchone()
        if row is None:
            raise HTTPException(503, "STORAGE_UNAVAILABLE")
        return json.loads(self.decrypt(row[0]))

    def configuration(self, db=None) -> dict:
        state = self.settings.setting("storage", {"provider": "local"}, db)
        config = StorageSettings().model_dump()
        if state.get("profileId"):
            config = self.profile(state["profileId"], db)
        configured = bool(config.pop("secretAccessKey", ""))
        config.pop("previousTemp", None)
        config = {**config, "provider": state["provider"], "secretConfigured": configured}
        return config

    def connections(self, db):
        result = []
        for row in db.execute("SELECT id, config FROM storage_profiles ORDER BY id"):
            config = json.loads(self.decrypt(row["config"]))
            configured = bool(config.pop("secretAccessKey", ""))
            config.pop("previousTemp", None)
            count = db.execute(
                "SELECT COUNT(*) FROM blobs WHERE profile_id=?", (row["id"],)
            ).fetchone()[0]
            result.append(
                {
                    **config,
                    "id": row["id"],
                    "secretConfigured": configured,
                    "revision": hashlib.sha256(row["config"].encode()).hexdigest(),
                    "objects": count,
                }
            )
        return result

    def update_connection(self, profile_id, body, *, save=True):
        with self.locks.hold("storage-configuration"):
            with closing(self.database()) as db:
                row = db.execute(
                    "SELECT config FROM storage_profiles WHERE id=?", (profile_id,)
                ).fetchone()
                if row is None:
                    raise HTTPException(404, "STORAGE_CONNECTION_NOT_FOUND")
                revision = hashlib.sha256(row[0].encode()).hexdigest()
                if revision != body.expectedRevision:
                    raise HTTPException(409, "STORAGE_CONNECTION_CHANGED")
                previous = json.loads(self.decrypt(row[0]))
                config = body.model_dump(exclude={"expectedRevision"})
                if "tempFolder" not in body.model_fields_set:
                    config["tempFolder"] = previous.get("tempFolder", "")
                if any(config[k] != previous[k] for k in ("provider", "bucket", "prefix")):
                    raise HTTPException(409, "STORAGE_LOCATION_CHANGED")
                if not config["secretAccessKey"]:
                    if config["accessKeyId"] != previous["accessKeyId"]:
                        raise HTTPException(422, "STORAGE_SECRET_REQUIRED")
                    config["secretAccessKey"] = previous["secretAccessKey"]
                sample = db.execute(
                    "SELECT hash, size, object_key FROM blobs WHERE profile_id=? ORDER BY "
                    "size, hash LIMIT 1",
                    (profile_id,),
                ).fetchone()
            storage_temp.remember(config, previous)
            self.test_connection(config)
            self.check_existing_object(config, sample)
            if not save:
                return
            with closing(self.database()) as db, db:
                updated = db.execute(
                    "UPDATE storage_profiles SET config=? WHERE id=? AND config=?",
                    (self.encrypt(json.dumps(config)), profile_id, row[0]),
                ).rowcount
                if updated != 1:
                    raise HTTPException(409, "STORAGE_CONNECTION_CHANGED")

    def check_existing_object(self, config, sample):
        if sample is None:
            return
        try:
            content = ObjectStore(config).get(sample["object_key"], sample["size"])
            if hashlib.sha256(content).hexdigest() != sample["hash"]:
                raise ValueError("Content differs")
        except Exception:
            raise HTTPException(502, "STORAGE_EXISTING_OBJECT_UNAVAILABLE") from None

    def connection_config(self, body: StorageSettings, db) -> dict:
        config = body.model_dump()
        if config["provider"] != "local" and (not config["secretAccessKey"]):
            state = self.settings.setting("storage", {}, db)
            if state.get("profileId"):
                previous = self.profile(state["profileId"], db)
                if (previous["provider"], previous["accessKeyId"]) == (
                    config["provider"],
                    config["accessKeyId"],
                ):
                    config["secretAccessKey"] = previous["secretAccessKey"]
            if not config["secretAccessKey"]:
                raise HTTPException(422, "STORAGE_SECRET_REQUIRED")
        return config

    def test_connection(self, config: dict):
        if config["provider"] == "local":
            return
        folder = config.get("tempFolder")
        if folder:
            owner = self.settings.setting("instance", {})["id"]
            name = f"{folder}/temp/{owner}-{storage_temp.temporary()}"
        else:
            name = f".connection-test/{uuid.uuid4().hex}"
        content = secrets.token_bytes(32)
        try:
            store = ObjectStore(config)
            try:
                store.put(name, content)
                if store.get(name, len(content)) != content:
                    raise HTTPException(502, "STORAGE_CHECK_FAILED")
            finally:
                store.delete(name)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(502, "STORAGE_CHECK_FAILED") from None

    def save_configuration(self, config: dict, db):
        state = self.settings.setting("storage", {}, db)
        if config["provider"] == "local":
            state["provider"] = "local"
        else:
            location = ("provider", "endpoint", "bucket", "prefix")
            matching = []
            for row in db.execute("SELECT id, config FROM storage_profiles"):
                previous = json.loads(self.decrypt(row["config"]))
                if all(previous[key] == config[key] for key in location):
                    storage_temp.remember(config, previous)
                    matching.append(row["id"])
            profile_id = matching[0] if matching else uuid.uuid4().hex
            for identifier in matching or [profile_id]:
                db.execute(
                    "INSERT OR REPLACE INTO storage_profiles VALUES (?, ?)",
                    (identifier, self.encrypt(json.dumps(config))),
                )
            state = {"provider": config["provider"], "profileId": profile_id}
        self.settings.set_setting(db, "storage", state)

    def active_profile(self, db) -> str | None:
        state = self.settings.setting("storage", {"provider": "local"}, db)
        return state.get("profileId") if state["provider"] != "local" else None
