"""Persistence receipts and session changes during an active save."""

from contextlib import closing
from uuid import uuid4

from nexus.database import initialize_database
from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def test_receipt_migration_preserves_existing_content(self):
        file_id = self.upload()
        with closing(self.runtime.database()) as db, db:
            db.execute("ALTER TABLE files DROP COLUMN save_request_id")
            db.execute("ALTER TABLE files DROP COLUMN recent_save_ids")
        initialize_database(self.runtime.config.data)
        initialize_database(self.runtime.config.data)
        with closing(self.runtime.database()) as db:
            self.assertIsNone(db.execute("SELECT save_request_id FROM files").fetchone()[0])
            self.assertEqual(db.execute("SELECT recent_save_ids FROM files").fetchone()[0], "[]")
        response = self.client.get(f"/api/v1/files/{file_id}/download", headers=self.alpha)
        self.assertEqual(response.content, pptx())

    def test_only_successful_writes_publish_their_receipt(self):
        file_id = self.upload()
        _, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        headers = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "receipt"}
        self.assertEqual(self.client.post(wopi, headers=headers).status_code, 200)
        headers["X-WOPI-Override"] = "PUT"
        contents = wopi.replace("?", "/contents?")
        receipt = str(uuid4())
        headers["X-COOL-WOPI-ExtendedData"] = receipt
        self.assertEqual(
            self.client.post(contents, headers=headers, content=pptx()).status_code, 200
        )
        context = self.client.get("/api/v1/embed/context", headers=browser).json()
        self.assertEqual(context["saveRequestId"], receipt)
        self.assertEqual(context["file"]["saveCount"], 0)
        latest = str(uuid4())
        headers["X-COOL-WOPI-ExtendedData"] = latest
        self.assertEqual(
            self.client.post(contents, headers=headers, content=pptx()).status_code, 200
        )
        for marker, payload in [("invalid", pptx()), (str(uuid4()), b"invalid pptx")]:
            headers["X-COOL-WOPI-ExtendedData"] = marker
            self.assertGreaterEqual(
                self.client.post(contents, headers=headers, content=payload).status_code, 400
            )
            context = self.client.get("/api/v1/embed/context", headers=browser).json()
            self.assertEqual(context["saveRequestId"], latest)
            self.assertEqual(context["recentSaveIds"], [receipt, latest])

    def test_session_mutations_reject_busy_save_and_can_retry(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        self.wopi(browser, file_id)
        calls = [
            ("DELETE", "/api/v1/embed/session", browser),
            ("POST", f"/api/v1/files/{file_id}/grants/reconcile", self.alpha),
            ("DELETE", f"/api/v1/files/{file_id}/grants/{grant['id']}", self.alpha),
        ]
        with self.runtime.storage.locks.hold(f"file:{file_id}"):
            for method, url, headers in calls:
                response = self.client.request(method, url, headers=headers)
                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.json()["error"], "SAVE_IN_PROGRESS")
        self.assertEqual(self.client.get("/api/v1/embed/context", headers=browser).status_code, 200)
        for method, url, headers in calls:
            self.assertIn(self.client.request(method, url, headers=headers).status_code, (200, 204))
