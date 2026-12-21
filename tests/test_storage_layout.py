"""Document directories remain stable, isolated and recoverable across storage changes."""

import io
import json
import sqlite3
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from nexus import maintenance
from nexus.database import initialize_database
from nexus.services.security import digest
from nexus.storage_paths import document_directory, valid_object_key
from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def save(self, file_id, text):
        _, ticket = self.grant(file_id)
        wopi = self.wopi(self.browser(ticket), file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "layout"})
        return self.client.post(
            wopi.replace("?", "/contents?"),
            content=pptx(text),
            headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "layout"},
        )

    def test_local_health_uses_document_directory(self):
        status = self.client.get("/api/v1/admin/status", headers=self.administrator()).json()
        self.assertEqual(status["storage"]["status"], "ok")

    def test_object_browser_cannot_bypass_protection_with_nested_prefix(self):
        config, _ = self.object_storage()
        admin = self.administrator()
        config["prefix"] += "/documents/alpha"
        body = {**config, "name": "original.pptx"}
        with patch(
            "nexus.services.objects.ObjectStore",
            side_effect=lambda value: SimpleNamespace(config=value),
        ):
            result = self.client.post(
                "/api/v1/admin/settings/storage/object/delete", headers=admin, json=body
            )
            self.assertEqual(result.status_code, 409)
            upload = self.client.post(
                "/api/v1/admin/settings/storage/object/upload",
                headers=admin,
                data={"config": json.dumps(body)},
                files={"file": ("original.pptx", pptx())},
            )
            self.assertEqual(upload.status_code, 409)

    def test_same_names_and_content_are_isolated_across_callers_and_uploads(self):
        def upload(headers):
            result = self.client.post(
                "/api/v1/files", headers=headers, files={"file": ("经营月报.pptx", pptx())}
            )
            self.assertEqual(result.status_code, 201)
            return result.json()["id"]

        with ThreadPoolExecutor(max_workers=3) as pool:
            ids = list(pool.map(upload, [self.alpha, self.alpha, self.beta]))
        keys = [self.object_key(file_id, digest(pptx())) for file_id in ids]
        self.assertEqual(len(set(keys)), 3)
        for key, file_id, tenant in zip(keys, ids, ["alpha", "alpha", "beta"], strict=True):
            self.assertEqual(key, f"documents/{tenant}/经营月报__{file_id}/original.pptx")
            self.assertEqual((self.runtime.config.data / key).read_bytes(), pptx())
        self.client.delete(f"/api/v1/files/{ids[0]}", headers=self.alpha)
        self.client.delete(f"/api/v1/files/{ids[0]}/purge", headers=self.alpha)
        self.assertFalse((self.runtime.config.data / keys[0]).exists())
        self.assertTrue(all((self.runtime.config.data / key).exists() for key in keys[1:]))

    def test_rename_copy_and_restore_keep_correct_directories_without_duplicate_current(self):
        file_id = self.upload()
        original_key = self.object_key(file_id, digest(pptx()))
        path = f"/api/v1/files/{file_id}"
        self.client.patch(path, headers=self.alpha, json={"name": "改名.pptx"})
        self.assertEqual(self.save(file_id, "edited").status_code, 200)
        self.assertEqual(self.save(file_id, "edited").status_code, 200)
        key = self.object_key(file_id, digest(pptx("edited")))
        self.assertTrue(key.startswith(original_key.rsplit("/", 1)[0] + "/versions/"))
        self.assertTrue(valid_object_key(key))
        copied = self.client.post(path + "/copy", headers=self.alpha).json()
        copy_key = self.object_key(copied["id"], digest(pptx("edited")))
        self.assertIn("改名_副本__" + copied["id"], copy_key)
        with closing(self.runtime.database()) as db, db:
            db.execute("DELETE FROM sessions")
        history = self.client.get(path + "/versions", headers=self.alpha).json()
        restored = self.client.post(
            path + f"/versions/{history[-1]['id']}/restore",
            headers=self.alpha,
            json={"expectedRevision": history[0]["currentRevision"]},
        )
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(self.client.get(path + "/download", headers=self.alpha).content, pptx())
        self.assertEqual(self.save(file_id, "edited").status_code, 200)
        with closing(self.runtime.database()) as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM blobs WHERE file_id=?", (file_id,)).fetchone()[0],
                2,
            )
        self.assertEqual(len(list((self.runtime.config.data / "documents").rglob("*.pptx"))), 3)
        self.assertFalse(list((self.runtime.config.data / "documents").rglob("current.pptx")))

    def test_path_names_are_safe_bounded_and_keep_unicode_readability(self):
        file_id = "a" * 32
        self.assertNotEqual(
            document_directory("Alpha", file_id, "test.pptx").casefold(),
            document_directory("alpha", file_id, "test.pptx").casefold(),
        )
        directory = document_directory("../租户", file_id, "../季度:报告\\?*.pptx")
        self.assertTrue(valid_object_key(directory + "/original.pptx"))
        self.assertIn("季度_报告", directory)
        long = document_directory("alpha", file_id, "长" * 195 + ".pptx")
        self.assertLessEqual(len(long.split("/")[-1].encode()), 154)
        for key in (
            "../outside",
            "documents/alpha/../original.pptx",
            directory + "//original.pptx",
            directory + "/versions/../../original.pptx",
        ):
            self.assertFalse(valid_object_key(key))

    def test_failed_save_and_failed_cleanup_can_retry_without_reusing_partial_content(self):
        file_id = self.upload()
        original_write = self.runtime.storage.write_to

        def partial_write(key, content, profile_id, db=None):
            original_write(key, b"partial", profile_id, db)
            raise HTTPException(502, "STORAGE_UNAVAILABLE")

        with (
            patch.object(self.runtime.storage, "write_to", side_effect=partial_write),
            patch.object(
                self.runtime.storage, "delete_at", side_effect=OSError("cleanup unavailable")
            ),
        ):
            self.assertEqual(self.save(file_id, "retry").status_code, 502)
        self.assertEqual(self.save(file_id, "retry").status_code, 200)
        self.assertEqual(self.runtime.storage.read(file_id, digest(pptx("retry"))), pptx("retry"))
        with closing(self.runtime.database()) as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM blobs WHERE file_id=?", (file_id,)).fetchone()[0],
                2,
            )

    def test_migration_verifies_destination_and_preserves_key_and_source_on_failure(self):
        config, objects = self.object_storage()
        file_id = self.upload()
        key = self.object_key(file_id, digest(pptx()))
        with closing(self.runtime.database()) as db, db:
            self.runtime.storage.profiles.save_configuration(config, db)
        with patch("nexus.storage.ObjectStore.get", return_value=b"wrong"):
            with self.assertRaises(HTTPException):
                self.runtime.storage.migrate()
        with closing(self.runtime.database()) as db:
            self.assertIsNone(db.execute("SELECT profile_id FROM blobs").fetchone()[0])
        self.assertEqual(self.runtime.storage.migrate(), 1)
        self.assertEqual(self.runtime.storage.migrate(), 0)
        self.assertEqual(objects[(config["bucket"], config["prefix"], key)], pptx())
        self.assertEqual((self.runtime.config.data / key).read_bytes(), pptx())

    def test_no_cross_document_deduplication_discount_in_quota(self):
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE clients SET max_storage_mb=1 WHERE id='alpha'")
        content = pptx("x" * (512 * 1024))
        first = self.upload(content)
        result = self.client.post(
            "/api/v1/files", headers=self.alpha, files={"file": ("again.pptx", content)}
        )
        self.assertEqual(
            (result.status_code, result.json()["error"]), (409, "STORAGE_QUOTA_EXCEEDED")
        )
        self.assertEqual(self.runtime.storage.read(first, digest(content)), content)
        self.assertEqual(len(list((self.runtime.config.data / "documents").rglob("*.pptx"))), 1)

    def test_legacy_database_is_rejected_without_modifying_legacy_objects(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with closing(sqlite3.connect(directory / "service.sqlite3")) as db, db:
                db.execute(
                    "CREATE TABLE blobs (hash TEXT PRIMARY KEY, profile_id TEXT, size INTEGER)"
                )
            (directory / "blobs").mkdir()
            sentinel = directory / "blobs" / "original.pptx"
            sentinel.write_bytes(b"untouched")
            with self.assertRaisesRegex(RuntimeError, "Unsupported storage layout"):
                initialize_database(directory)
            self.assertEqual(sentinel.read_bytes(), b"untouched")
            with closing(sqlite3.connect(directory / "service.sqlite3")) as db:
                self.assertEqual(len(db.execute("PRAGMA table_info(blobs)").fetchall()), 3)

    def test_backup_v2_keeps_document_paths_and_rejects_old_format_and_unsafe_paths(self):
        file_id = self.upload()
        archive = io.BytesIO()
        maintenance.backup(self.runtime.config.data, archive, b"ADMIN_USERNAME=admin\n")
        key = self.object_key(file_id, digest(pptx()))
        with zipfile.ZipFile(io.BytesIO(archive.getvalue())) as source:
            self.assertIn(key, source.namelist())
            self.assertEqual(json.loads(source.read("manifest.json"))["format"], 2)
            for old_format in (True, False):
                invalid = io.BytesIO()
                with zipfile.ZipFile(invalid, "w") as target:
                    manifest = json.loads(source.read("manifest.json"))
                    if old_format:
                        manifest["format"] = 1
                    else:
                        manifest["checksums"]["../outside.pptx"] = manifest["checksums"].pop(key)
                    for name in source.namelist():
                        if name == "manifest.json":
                            target.writestr(name, json.dumps(manifest))
                        else:
                            target.writestr(
                                "../outside.pptx" if not old_format and name == key else name,
                                source.read(name),
                            )
                with tempfile.TemporaryDirectory() as temporary, self.assertRaises(ValueError):
                    maintenance.unpack(io.BytesIO(invalid.getvalue()), Path(temporary))
