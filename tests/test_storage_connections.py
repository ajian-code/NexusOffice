"""Connection edits preserve identity; switching and migration remain explicit."""

from contextlib import closing
from unittest.mock import patch

from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def prepare(self):
        config, objects = self.object_storage()
        admin = self.administrator()
        self.path = "/api/v1/admin/settings/storage"
        self.client.post(self.path, headers=admin, json=config)
        file_id = self.upload()
        settings = self.client.get("/api/v1/admin/settings", headers=admin).json()
        connection = settings["storageConnections"][0]
        body = {
            **config,
            "expectedRevision": connection["revision"],
            "endpoint": "https://new.example",
            "secretAccessKey": "",
        }
        return config, objects, admin, file_id, connection, body

    def test_update_keeps_old_documents_and_history_on_same_identity(self):
        _, _, admin, file_id, connection, body = self.prepare()
        result = self.client.put(
            self.path + "/connections/" + connection["id"], headers=admin, json=body
        )
        self.assertEqual(result.status_code, 200, result.text)
        with closing(self.runtime.database()) as db:
            self.assertEqual(
                db.execute("SELECT profile_id FROM blobs").fetchone()[0], connection["id"]
            )
            self.assertEqual(db.execute("SELECT COUNT(*) FROM storage_profiles").fetchone()[0], 1)
        self.assertEqual(
            self.runtime.storage.profiles.profile(connection["id"])["endpoint"], body["endpoint"]
        )
        self.assertEqual(
            self.client.get(f"/api/v1/files/{file_id}/download", headers=admin).content, pptx()
        )
        history = self.client.get(f"/api/v1/files/{file_id}/versions", headers=admin).json()
        self.assertEqual(
            self.client.get(
                f"/api/v1/files/{file_id}/versions/{history[0]['id']}/download", headers=admin
            ).content,
            pptx(),
        )
        self.assertEqual(
            self.client.put(
                self.path + "/connections/" + connection["id"], headers=admin, json=body
            ).status_code,
            409,
        )

    def test_missing_existing_content_and_namespace_change_preserve_config(self):
        config, _, admin, _, connection, body = self.prepare()
        url = self.path + "/connections/" + connection["id"]
        self.assertEqual(
            self.client.put(
                url, headers=admin, json={**body, "bucket": "another-bucket"}
            ).status_code,
            409,
        )
        with patch.object(self.runtime.storage.profiles, "test_connection"):
            with patch("nexus.storage_profiles.ObjectStore.get", side_effect=OSError("missing")):
                result = self.client.put(url, headers=admin, json=body)
        self.assertEqual(result.status_code, 502)
        self.assertEqual(result.json()["error"], "STORAGE_EXISTING_OBJECT_UNAVAILABLE")
        self.assertEqual(
            self.runtime.storage.profiles.profile(connection["id"])["endpoint"], config["endpoint"]
        )

    def test_switch_and_alias_migration_do_not_delete_source(self):
        config, objects, admin, file_id, connection, body = self.prepare()
        self.client.post(self.path, headers=admin, json={**config, "endpoint": body["endpoint"]})
        with closing(self.runtime.database()) as db:
            self.assertEqual(
                db.execute("SELECT profile_id FROM blobs").fetchone()[0], connection["id"]
            )
        self.assertEqual(
            self.client.post(self.path + "/migrate", headers=admin).json(), {"movedObjects": 1}
        )
        self.runtime.storage.collect()
        self.assertTrue(objects, "aliases may reference the same physical object")
        self.assertEqual(
            self.client.get(f"/api/v1/files/{file_id}/download", headers=admin).content, pptx()
        )

    def test_unreachable_storage_fails_before_creating_editor_session(self):
        _, _, _, file_id, _, _ = self.prepare()
        _, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        with patch("nexus.storage.ObjectStore.size", side_effect=OSError("unreachable")):
            result = self.client.post("/api/v1/embed/session", headers=browser)
        self.assertEqual(result.status_code, 502)
        self.assertEqual(result.json()["error"], "STORAGE_UNAVAILABLE")
        with closing(self.runtime.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)
