"""Deletion guards, retry semantics and authorized recycle-bin metadata."""

from contextlib import closing

from tests.support import ServiceCase


class Tests(ServiceCase):
    def test_edit_session_blocks_delete_without_revoking_access(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id)
        wopi = self.wopi(self.browser(ticket), file_id)
        path = f"/api/v1/files/{file_id}"
        result = self.client.delete(path, headers=self.administrator())
        self.assertEqual(result.status_code, 409)
        self.assertEqual(result.json()["error"], "FILE_IN_USE")
        self.assertEqual(self.client.get(wopi).status_code, 200)
        self.assertIsNone(self.client.get(path, headers=self.alpha).json()["deletedAt"])
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE sessions SET expires=0 WHERE grant_id=?", (grant["id"],))
        self.assertEqual(self.client.delete(path, headers=self.alpha).status_code, 204)
        self.assertEqual(self.client.get(wopi).status_code, 401)

    def test_delete_retry_preserves_deadline_and_recycle_details_remain_private(self):
        file_id = self.upload()
        _, ticket = self.grant(file_id, mode="view")
        wopi = self.wopi(self.browser(ticket), file_id)
        path = f"/api/v1/files/{file_id}"
        self.assertEqual(self.client.delete(path, headers=self.alpha).status_code, 204)
        deleted = self.client.get(path + "?includeDeleted=true", headers=self.alpha).json()
        self.assertEqual(self.client.delete(path, headers=self.alpha).status_code, 204)
        again = self.client.get(path + "?includeDeleted=true", headers=self.alpha).json()
        self.assertEqual(deleted["deletedAt"], again["deletedAt"])
        self.assertEqual(self.client.get(path, headers=self.alpha).status_code, 404)
        self.assertEqual(
            self.client.get(path + "?includeDeleted=true", headers=self.beta).status_code, 404
        )
        self.assertEqual(self.client.get(wopi).status_code, 401)
        listing = self.client.get("/api/v1/files?page=1&deleted=true", headers=self.alpha).json()
        self.assertEqual(
            listing["trashRetentionDays"],
            self.runtime.storage.settings.general()["trashRetentionDays"],
        )
        for _ in range(2):
            self.assertEqual(
                self.client.post(path + "/restore", headers=self.alpha).status_code, 200
            )
        self.assertIsNone(self.client.get(path, headers=self.alpha).json()["deletedAt"])
        self.assertEqual(self.client.get(wopi).status_code, 401)

    def test_delete_does_not_wait_for_save_and_checks_owner_before_busy_status(self):
        file_id = self.upload()
        path = f"/api/v1/files/{file_id}"
        with self.runtime.storage.locks.hold(f"file:{file_id}"):
            self.assertEqual(self.client.delete(path, headers=self.beta).status_code, 404)
            result = self.client.delete(path, headers=self.alpha)
            self.assertEqual(result.status_code, 409)
            self.assertEqual(result.json()["error"], "SAVE_IN_PROGRESS")
        self.assertIsNone(self.client.get(path, headers=self.alpha).json()["deletedAt"])
        self.assertEqual(self.client.delete(path, headers=self.alpha).status_code, 204)
