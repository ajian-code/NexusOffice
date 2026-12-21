"""Regression coverage for storage profiles."""

from contextlib import closing
from unittest.mock import patch

from nexus.services.security import digest
from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def test_migration_retains_source_copies_after_storage_recovers(self):
        config, objects = self.object_storage()
        with closing(self.runtime.database()) as db, db:
            self.runtime.storage.profiles.save_configuration(config, db)
        file_id = self.upload()
        with closing(self.runtime.database()) as db, db:
            self.runtime.storage.profiles.save_configuration({"provider": "local"}, db)
        with patch("nexus.storage.ObjectStore.delete", side_effect=OSError("temporary outage")):
            self.assertEqual(self.runtime.storage.migrate(), 1)
        self.assertEqual(len(objects), 1)
        self.assertEqual(
            self.client.get(
                f"/api/v1/files/{file_id}/download",
                headers=self.alpha,
            ).content,
            pptx(),
        )
        with closing(self.runtime.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM storage_cleanup").fetchone()[0], 1)
        self.runtime.storage.collect()
        self.assertEqual(len(objects), 1)
        with closing(self.runtime.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM storage_cleanup").fetchone()[0], 1)

    def test_storage_counts_all_tenants_and_keeps_documents_independent(self):
        admin = self.administrator()
        path = "/api/v1/admin/settings"
        file_id = self.upload(pptx("workspace"))
        response = self.client.post(
            "/api/v1/files",
            headers=self.beta,
            files={"file": ("caller.pptx", pptx("caller"))},
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            self.client.get(path, headers=admin).json()["files"],
            {"managed": 2, "managedObjects": 2, "objectObjects": 0, "external": 0},
        )
        _, ticket = self.grant(file_id)
        wopi = self.wopi(self.browser(ticket), file_id)
        self.assertEqual(
            self.client.post(
                wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "counts"}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                wopi.replace("?", "/contents?"),
                content=pptx("edited workspace"),
                headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "counts"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(path, headers=admin).json()["files"],
            {"managed": 2, "managedObjects": 3, "objectObjects": 0, "external": 0},
        )
        # Identical content in a different document has its own object.
        self.upload(pptx("caller"))
        counts = self.client.get(path, headers=admin).json()["files"]
        self.assertEqual((counts["managed"], counts["managedObjects"]), (3, 4))
        self.assertEqual(len(self.client.get("/api/v1/files", headers=admin).json()), 3)
        self.assertEqual(len(self.client.get("/api/v1/files", headers=self.beta).json()), 1)

    def test_object_storage_encryption_switch_and_migration(self):
        config, objects = self.object_storage()
        admin = self.administrator()
        local_content = pptx("local before switch")
        local_id = self.upload(local_content)
        local_hash = digest(local_content)
        path = "/api/v1/admin/settings/storage"
        self.assertEqual(self.client.post(path, headers=admin, json=config).status_code, 200)
        settings = self.client.get("/api/v1/admin/settings", headers=admin)
        self.assertNotIn("private-storage-secret", settings.text)
        self.assertNotIn("secretAccessKey", settings.text)
        self.assertTrue(settings.json()["storage"]["secretConfigured"])
        with closing(self.runtime.database()) as db:
            encrypted = db.execute("SELECT config FROM storage_profiles").fetchone()[0]
            self.assertNotIn("private-storage-secret", encrypted)
        object_content = pptx("stored in object bucket")
        object_id = self.upload(object_content)
        object_hash = digest(object_content)
        self.assertFalse(
            (self.runtime.config.data / self.object_key(object_id, object_hash)).exists()
        )
        self.assertEqual(
            self.client.get(f"/api/v1/files/{object_id}/download", headers=self.alpha).content,
            object_content,
        )
        self.assertEqual(
            self.client.post(path + "/migrate", headers=admin).json(), {"movedObjects": 1}
        )
        self.assertTrue((self.runtime.config.data / self.object_key(local_id, local_hash)).exists())
        self.assertEqual(
            self.client.get(f"/api/v1/files/{local_id}/download", headers=self.alpha).content,
            local_content,
        )
        config["secretAccessKey"] = ""
        self.assertEqual(
            self.client.post(path + "/test", headers=admin, json=config).status_code, 200
        )
        self.assertEqual(
            self.client.post(path, headers=admin, json={"provider": "local"}).status_code, 200
        )
        self.assertEqual(
            self.client.get(f"/api/v1/files/{object_id}/download", headers=self.alpha).content,
            object_content,
        )
        self.assertEqual(
            self.client.post(path + "/migrate", headers=admin).json(), {"movedObjects": 2}
        )
        self.assertTrue(objects)
        self.assertTrue(
            (self.runtime.config.data / self.object_key(object_id, object_hash)).exists()
        )

    def test_storage_connection_failure_preserves_configuration(self):
        config, _ = self.object_storage()
        admin = self.administrator()
        with patch("nexus.storage.ObjectStore.put", side_effect=OSError("unreachable")):
            response = self.client.post(
                "/api/v1/admin/settings/storage", headers=admin, json=config
            )
        self.assertEqual(response.status_code, 502)
        self.assertEqual(self.runtime.storage.profiles.configuration()["provider"], "local")
        self.assertNotIn(config["secretAccessKey"], response.text)

    def test_object_storage_credentials_rotate_for_existing_versions(self):
        config, _ = self.object_storage()
        admin = self.administrator()
        path = "/api/v1/admin/settings/storage"
        self.assertEqual(self.client.post(path, headers=admin, json=config).status_code, 200)
        content = pptx("old object version")
        file_id = self.upload(content)
        with closing(self.runtime.database()) as db:
            identifier = db.execute("SELECT profile_id FROM blobs").fetchone()[0]
        config["secretAccessKey"] = "rotated-storage-secret"
        self.assertEqual(self.client.post(path, headers=admin, json=config).status_code, 200)
        self.assertEqual(
            self.runtime.storage.profiles.profile(identifier)["secretAccessKey"],
            "rotated-storage-secret",
        )
        self.assertEqual(
            self.client.get(f"/api/v1/files/{file_id}/download", headers=self.alpha).content,
            content,
        )
