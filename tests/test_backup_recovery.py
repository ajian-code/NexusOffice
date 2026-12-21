"""Regression coverage for backup recovery."""

import io
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from nexus.services.security import digest
from nexus.storage import Storage
from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def test_recovery_versions_are_scoped_to_each_document(self):
        file_id = self.upload()
        store = self.runtime.recovery
        for value in ("first", "second"):
            store.prepare(file_id, "base", pptx(value))
        versions = store.versions(file_id)
        self.assertEqual(len(versions), 2)
        self.assertEqual(
            {store.read(file_id, v["id"]) for v in versions}, {pptx("first"), pptx("second")}
        )
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as invalid:
            store.read(file_id, "../settings.key")
        self.assertEqual(invalid.exception.status_code, 404)

    def test_portable_backup_preserves_pending_recovery_and_expiry(self):
        from nexus import maintenance

        file_id = self.upload()
        store = self.runtime.recovery
        store.prepare(file_id, "base", pptx("pending"))
        source = next(store.directory.glob("*.zip"))
        archive = io.BytesIO()
        maintenance.backup(self.runtime.config.data, archive, b"ADMIN_USERNAME=admin\n")
        with tempfile.TemporaryDirectory() as temporary:
            archive.seek(0)
            maintenance.restore(archive, Path(temporary), io.BytesIO())
            restored = Path(temporary) / "recovery" / source.name
            self.assertEqual(source.read_bytes(), restored.read_bytes())
            self.assertAlmostEqual(source.stat().st_mtime, restored.stat().st_mtime, places=5)

    def test_backup_validation_rejects_missing_content_references(self):
        from nexus import maintenance

        self.upload()
        with closing(self.runtime.database()) as db, db:
            db.execute("DELETE FROM blobs")
        for blob in (self.runtime.config.data / "documents").rglob("*.pptx"):
            blob.unlink()
        archive = io.BytesIO()
        maintenance.backup(self.runtime.config.data, archive, b"ADMIN_USERNAME=admin\n")
        with tempfile.TemporaryDirectory() as temporary, self.assertRaises(ValueError):
            maintenance.unpack(io.BytesIO(archive.getvalue()), Path(temporary))

    def test_portable_backup_and_validation_before_restore(self):
        from nexus import maintenance

        file_id = self.upload()
        self.client.delete(f"/api/v1/files/{file_id}", headers=self.alpha)
        archive = io.BytesIO()
        environment = b"ADMIN_USERNAME=backup-admin\n"
        maintenance.backup(self.runtime.config.data, archive, environment)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            output = io.BytesIO()
            maintenance.restore(io.BytesIO(archive.getvalue()), directory, output)
            self.assertEqual(output.getvalue(), environment)
            with closing(sqlite3.connect(directory / "service.sqlite3")) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM files").fetchone()[0], 1)
                self.assertIsNotNone(db.execute("SELECT deleted_at FROM files").fetchone()[0])
            self.assertEqual(next((directory / "documents").rglob("*.pptx")).read_bytes(), pptx())
            before = (directory / "service.sqlite3").read_bytes()
            corrupt = io.BytesIO()
            with (
                zipfile.ZipFile(io.BytesIO(archive.getvalue())) as original,
                zipfile.ZipFile(corrupt, "w") as changed,
            ):
                for name in original.namelist():
                    changed.writestr(name, b"changed" if name == ".env" else original.read(name))
            with self.assertRaises(ValueError):
                maintenance.restore(io.BytesIO(corrupt.getvalue()), directory, io.BytesIO())
            self.assertEqual((directory / "service.sqlite3").read_bytes(), before)

    def test_object_storage_backup_restores_history_to_local(self):
        from nexus import maintenance

        config, _ = self.object_storage()
        with closing(self.runtime.database()) as db, db:
            self.runtime.storage.profiles.save_configuration(config, db)
        file_id = self.upload()
        grant, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "shared"})
        response = self.client.post(
            wopi.split("?")[0] + "/contents?" + wopi.split("?")[1],
            content=pptx("edited"),
            headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "shared"},
        )
        self.assertEqual(response.status_code, 200)
        archive = io.BytesIO()
        maintenance.backup(self.runtime.config.data, archive, b"ADMIN_USERNAME=admin\n")
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            maintenance.restore(io.BytesIO(archive.getvalue()), directory, io.BytesIO())
            restored = Storage(directory)
            self.assertEqual(restored.profiles.configuration()["provider"], "local")
            self.assertEqual(restored.read(file_id, digest(pptx())), pptx())
            self.assertEqual(restored.read(file_id, digest(pptx("edited"))), pptx("edited"))
            with closing(restored.database()) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM file_versions").fetchone()[0], 2)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT revoked FROM grants").fetchone()[0], 1)

    def test_restore_journal_recovers_interrupted_replacement_on_startup(self):
        from nexus import maintenance

        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            stage = directory / ".restore-interrupted"
            (stage / "previous").mkdir(parents=True)
            (stage / "previous" / "documents").mkdir()
            (stage / "previous" / "documents" / "original").write_bytes(b"original")
            (directory / "documents").mkdir()
            (directory / "documents" / "partial").write_bytes(b"new")
            (directory / "settings.key").write_bytes(b"untouched-old-key")
            maintenance.write_journal(
                directory,
                {
                    "stage": stage.name,
                    "committed": False,
                    "assets": [
                        "documents",
                        "settings.key",
                        "service.sqlite3",
                        "service.sqlite3-wal",
                        "service.sqlite3-shm",
                    ],
                    "existing": ["documents", "settings.key"],
                },
            )
            (directory / "service.sqlite3").write_bytes(b"partial-new-database")
            maintenance.recover_restore(directory)
            maintenance.recover_restore(directory)
            self.assertEqual((directory / "documents" / "original").read_bytes(), b"original")
            self.assertEqual((directory / "settings.key").read_bytes(), b"untouched-old-key")
            self.assertFalse((directory / "service.sqlite3").exists())
            self.assertFalse(stage.exists())
            self.assertFalse((directory / ".restore.json").exists())

    def test_restore_failure_rolls_back_complete_data(self):
        from nexus import maintenance

        self.upload()
        archive = io.BytesIO()
        maintenance.backup(self.runtime.config.data, archive, b"ADMIN_USERNAME=backup-admin\n")
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            maintenance.restore(io.BytesIO(archive.getvalue()), directory, io.BytesIO())
            original_db = (directory / "service.sqlite3").read_bytes()
            original_key = (directory / "settings.key").read_bytes()
            replace = maintenance.os.replace
            failed = False

            def fail_once(source, target):
                nonlocal failed
                if (
                    not failed
                    and Path(source).name == "settings.key"
                    and Path(source).parent.name.startswith(".restore-")
                ):
                    failed = True
                    raise OSError("simulated interrupted replacement")
                return replace(source, target)

            with (
                patch.object(maintenance.os, "replace", side_effect=fail_once),
                self.assertRaises(OSError),
            ):
                maintenance.restore(io.BytesIO(archive.getvalue()), directory, io.BytesIO())
            self.assertEqual((directory / "service.sqlite3").read_bytes(), original_db)
            self.assertEqual((directory / "settings.key").read_bytes(), original_key)
            self.assertEqual(next((directory / "documents").rglob("*.pptx")).read_bytes(), pptx())
            self.assertFalse((directory / ".restore.json").exists())
