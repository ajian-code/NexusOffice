"""Regression coverage for storage previews."""

import io
import json
import time
from contextlib import closing
from functools import partial
from unittest.mock import MagicMock, patch

from nexus import monitoring
from nexus.services import catalog
from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def test_storage_preview_is_read_only_no_copy_and_cleanup(self):
        config = {
            "provider": "s3",
            "endpoint": "https://objects.example",
            "bucket": "presentations",
            "accessKeyId": "test-id",
            "secretAccessKey": "private-secret",
            "prefix": "nexus-ppt",
        }
        admin = self.administrator()
        content = pptx("cloud preview")
        client = MagicMock()
        client.get_object.side_effect = lambda **kwargs: {"Body": io.BytesIO(content)}
        path = "/api/v1/admin/settings/storage"
        with patch("boto3.client", return_value=client):
            response = self.client.post(
                path + "/object/preview",
                headers=admin,
                json={**config, "name": "folder/example.pptx"},
            )
            self.assertEqual(response.status_code, 201)
            result = response.json()
            expected_ttl = self.runtime.preferences.general()["grantMinutes"] * 60
            self.assertAlmostEqual(result["expiresAt"] - time.time(), expected_ttl, delta=2)
            ticket = result["url"].split("#ticket=")[1]
            browser = self.browser({"grantId": result["id"], "ticket": ticket})
            wopi = self.wopi(browser, result["fileId"])
            self.assertTrue(self.client.get(wopi).json()["ReadOnly"])
            self.assertEqual(self.client.get(wopi.replace("?", "/contents?")).content, content)
            self.assertEqual(
                self.client.post(
                    wopi.replace("?", "/contents?"),
                    content=pptx("unauthorized edit"),
                    headers={"X-WOPI-Override": "PUT"},
                ).status_code,
                403,
            )
            self.assertEqual(self.client.get("/api/v1/files", headers=admin).json(), [])
            with closing(self.runtime.database()) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM blobs").fetchone()[0], 0)
                row = db.execute(
                    "SELECT external_config FROM files WHERE id=?", (result["fileId"],)
                ).fetchone()
                self.assertNotIn(config["secretAccessKey"], row[0])
            changed = pptx("remote changed")
            client.get_object.side_effect = lambda **kwargs: {"Body": io.BytesIO(changed)}
            self.assertEqual(self.client.get(wopi.replace("?", "/contents?")).status_code, 409)
            client.get_object.side_effect = lambda **kwargs: {"Body": io.BytesIO(content)}
            closed = self.client.delete(path + "/preview/" + result["fileId"], headers=admin)
            self.assertEqual(closed.status_code, 204)
            self.assertEqual(
                self.client.get("/api/v1/embed/context", headers=browser).status_code, 401
            )
            client.put_object.assert_not_called()
            client.delete_object.assert_not_called()

    def test_housekeeping_preserves_preview_with_an_active_grant(self):
        file_id = self.upload()
        with closing(self.runtime.database()) as db, db:
            db.execute(
                "UPDATE files SET kind='storage-preview', external_config=? WHERE id=?",
                (self.runtime.storage.profiles.encrypt(json.dumps({"name": "测试.pptx"})), file_id),
            )
        revoked, _ = self.grant(file_id, mode="view")
        active, ticket = self.grant(file_id, mode="view")
        browser = self.browser(ticket)
        self.client.delete(f"/api/v1/files/{file_id}/grants/{revoked['id']}", headers=self.alpha)
        monitoring.housekeeping(
            self.runtime.database,
            self.runtime.storage,
            partial(catalog.forget_file, self.runtime),
            self.runtime.audit,
        )
        self.assertEqual(self.client.get("/api/v1/embed/context", headers=browser).status_code, 200)
        self.client.delete(f"/api/v1/files/{file_id}/grants/{active['id']}", headers=self.alpha)
        monitoring.housekeeping(
            self.runtime.database,
            self.runtime.storage,
            partial(catalog.forget_file, self.runtime),
            self.runtime.audit,
        )
        with closing(self.runtime.database()) as db:
            self.assertIsNone(db.execute("SELECT id FROM files WHERE id=?", (file_id,)).fetchone())
