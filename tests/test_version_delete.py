"""Deleting history must preserve live content and shared storage objects."""

from contextlib import closing
from unittest.mock import patch

from fastapi import HTTPException

from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def test_local_delete_failure_does_not_report_committed_deletion_as_failed(self):
        file_id, path, history, _ = self.history_fixture()
        old = history[1]
        blob = self.runtime.config.data / self.object_key(file_id, old["version"])
        with patch.object(self.runtime.storage, "delete_at", side_effect=OSError("disk busy")):
            result = self.client.delete(path + f"/versions/{old['id']}", headers=self.alpha)
        self.assertEqual(result.status_code, 204)
        self.assertTrue(blob.exists())
        self.runtime.storage.collect()
        self.assertFalse(blob.exists())

    def history_fixture(self, contents=("old", "current")):
        file_id = self.upload()
        _, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "shared"})
        for text in contents:
            result = self.client.post(
                wopi.replace("?", "/contents?"),
                content=pptx(text),
                headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "shared"},
            )
            self.assertEqual(result.status_code, 200)
        path = f"/api/v1/files/{file_id}"
        history = self.client.get(path + "/versions", headers=self.alpha).json()
        return file_id, path, history, browser

    def test_delete_old_version_keeps_current_and_editing_session(self):
        file_id, path, history, browser = self.history_fixture()
        old = history[1]
        blob = self.runtime.config.data / self.object_key(file_id, old["version"])
        self.assertEqual([v["canDelete"] for v in history], [False, True, False])
        endpoint = path + f"/versions/{old['id']}"
        self.assertEqual(self.client.delete(endpoint, headers=self.alpha).status_code, 204)
        self.assertEqual(
            self.client.get(endpoint + "/download", headers=self.alpha).status_code, 404
        )
        self.assertEqual(self.client.delete(endpoint, headers=self.alpha).status_code, 404)
        self.assertEqual(
            self.client.get(path + "/download", headers=self.alpha).content, pptx("current")
        )
        self.assertEqual(self.client.get("/api/v1/embed/context", headers=browser).status_code, 200)
        self.assertFalse(blob.exists())

    def test_protected_versions_and_tenant_boundaries(self):
        file_id, path, history, browser = self.history_fixture()
        endpoint = path + f"/versions/{history[1]['id']}"
        self.assertEqual(self.client.delete(endpoint).status_code, 401)
        self.assertEqual(self.client.delete(endpoint, headers=self.beta).status_code, 404)
        self.assertNotEqual(self.client.delete(endpoint, headers=browser).status_code, 204)
        other = self.upload(pptx("other"))
        self.assertEqual(
            self.client.delete(
                f"/api/v1/files/{other}/versions/{history[1]['id']}",
                headers=self.alpha,
            ).status_code,
            404,
        )
        for version in (history[0], history[-1]):
            result = self.client.delete(path + f"/versions/{version['id']}", headers=self.alpha)
            self.assertEqual(
                (result.status_code, result.json()["error"]), (409, "VERSION_PROTECTED")
            )
        self.assertEqual(
            self.client.delete(endpoint, headers=self.administrator()).status_code, 204
        )

    def test_shared_object_is_not_removed(self):
        file_id, path, history, _ = self.history_fixture()
        copy_id = self.upload(pptx("old"))
        self.assertEqual(
            self.client.delete(
                path + f"/versions/{history[1]['id']}",
                headers=self.alpha,
            ).status_code,
            204,
        )
        result = self.client.get(f"/api/v1/files/{copy_id}/download", headers=self.alpha)
        self.assertEqual(result.content, pptx("old"))

    def test_rechecks_current_content_after_history_was_loaded(self):
        file_id, path, history, _ = self.history_fixture()
        old = history[1]
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE files SET current_hash=? WHERE id=?", (old["version"], file_id))
        result = self.client.delete(path + f"/versions/{old['id']}", headers=self.alpha)
        self.assertEqual((result.status_code, result.json()["error"]), (409, "VERSION_PROTECTED"))
        self.assertEqual(
            self.client.get(path + "/download", headers=self.alpha).content, pptx("old")
        )

    def test_storage_delete_failure_is_retried_by_collection(self):
        file_id, path, history, _ = self.history_fixture()
        old = history[1]
        blob = self.runtime.config.data / self.object_key(file_id, old["version"])
        with patch.object(self.runtime.storage, "delete_at", side_effect=HTTPException(502)):
            result = self.client.delete(path + f"/versions/{old['id']}", headers=self.alpha)
        self.assertEqual(result.status_code, 204)
        self.assertTrue(blob.exists())
        with closing(self.runtime.database()) as db:
            self.assertIsNotNone(
                db.execute("SELECT 1 FROM blobs WHERE hash=?", (old["version"],)).fetchone()
            )
        self.runtime.storage.collect()
        self.assertFalse(blob.exists())

    def test_batch_delete_cleans_unreferenced_objects_and_keeps_session(self):
        file_id, path, history, browser = self.history_fixture(("old", "middle", "current"))
        removed_path = self.runtime.config.data / self.object_key(file_id, history[1]["version"])
        copy_id = self.upload(pptx("old"))
        ids = [version["id"] for version in history if version["canDelete"]]
        result = self.client.post(
            path + "/versions/delete", headers=self.alpha, json={"versionIds": ids + ids}
        )
        self.assertEqual(result.status_code, 204)
        remaining = self.client.get(path + "/versions", headers=self.alpha).json()
        self.assertEqual([v["id"] for v in remaining], [history[0]["id"], history[-1]["id"]])
        self.assertEqual(
            self.client.get(path + "/download", headers=self.alpha).content, pptx("current")
        )
        self.assertEqual(
            self.client.get(f"/api/v1/files/{copy_id}/download", headers=self.alpha).content,
            pptx("old"),
        )
        self.assertEqual(self.client.get("/api/v1/embed/context", headers=browser).status_code, 200)
        self.assertFalse(removed_path.exists())

    def test_batch_rejection_leaves_all_versions_untouched(self):
        _, path, history, _ = self.history_fixture(("old", "middle", "current"))
        other = self.upload(pptx("other"))
        foreign = self.client.get(f"/api/v1/files/{other}/versions", headers=self.alpha).json()[0]
        valid = [v["id"] for v in history if v["canDelete"]]
        for invalid, code in [
            (history[0]["id"], 409),
            (history[-1]["id"], 409),
            (foreign["id"], 404),
            ("missing", 404),
        ]:
            with self.subTest(invalid=invalid):
                result = self.client.post(
                    path + "/versions/delete",
                    headers=self.alpha,
                    json={"versionIds": valid + [invalid]},
                )
                self.assertEqual(result.status_code, code)
                self.assertEqual(
                    self.client.get(path + "/versions", headers=self.alpha).json(), history
                )
                for version in history:
                    self.assertEqual(
                        self.client.get(
                            path + f"/versions/{version['id']}/download", headers=self.alpha
                        ).status_code,
                        200,
                    )

    def test_batch_validation_and_authorization(self):
        file_id, path, history, browser = self.history_fixture()
        endpoint = path + "/versions/delete"
        body = {"versionIds": [history[1]["id"]]}
        self.assertEqual(self.client.post(endpoint, json=body).status_code, 401)
        self.assertEqual(self.client.post(endpoint, headers=self.beta, json=body).status_code, 404)
        self.assertNotEqual(self.client.post(endpoint, headers=browser, json=body).status_code, 204)
        for ids in ([], [history[1]["id"]] * 201):
            self.assertEqual(
                self.client.post(
                    endpoint, headers=self.alpha, json={"versionIds": ids}
                ).status_code,
                422,
            )
        self.assertEqual(
            self.client.post(endpoint, headers=self.administrator(), json=body).status_code, 204
        )

    def test_batch_rechecks_current_content_before_deleting_any_version(self):
        file_id, path, history, _ = self.history_fixture(("old", "middle", "current"))
        ids = [v["id"] for v in history if v["canDelete"]]
        with closing(self.runtime.database()) as db, db:
            db.execute(
                "UPDATE files SET current_hash=? WHERE id=?", (history[1]["version"], file_id)
            )
        result = self.client.post(
            path + "/versions/delete", headers=self.alpha, json={"versionIds": ids}
        )
        self.assertEqual((result.status_code, result.json()["error"]), (409, "VERSION_PROTECTED"))
        remaining = self.client.get(path + "/versions", headers=self.alpha).json()
        self.assertEqual([v["id"] for v in remaining], [v["id"] for v in history])
