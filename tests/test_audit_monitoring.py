"""Regression coverage for audit monitoring."""

import json
import time
from contextlib import closing
from functools import partial

from nexus import monitoring
from nexus.services import catalog
from nexus.services.security import digest
from tests.support import ServiceCase


class Tests(ServiceCase):
    def test_invalid_embed_credentials_do_not_claim_a_user(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE grants SET revoked=1 WHERE id=?", (grant["id"],))
        responses = [self.client.post("/api/v1/embed/exchange", json=ticket)]
        for method in ("post", "delete"):
            responses.append(getattr(self.client, method)("/api/v1/embed/session", headers=browser))
        admin = self.administrator()
        for response in responses:
            self.assertEqual(response.status_code, 401)
            event = self.client.get(
                "/api/v1/admin/audit",
                params={"search": response.headers["X-Request-Id"]},
                headers=admin,
            ).json()["items"][0]
            self.assertEqual(
                (event["actor"], event["display_name"], event["file_id"]), ("", "", "")
            )

    def test_audit_preserves_document_name_and_verified_failure_identity(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id, mode="view")
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        denied = self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "lock"})
        self.assertEqual(denied.status_code, 403)
        self.client.delete("/api/v1/embed/session", headers=browser)
        admin = self.administrator()
        event = self.client.get(
            "/api/v1/admin/audit",
            params={"search": denied.headers["X-Request-Id"]},
            headers=admin,
        ).json()["items"][0]
        self.assertEqual(
            (event["display_name"], event["file_name"], event["mode"], event["grant_id"]),
            ("Alice", "测试.pptx", "view", grant["id"]),
        )
        self.client.patch(
            f"/api/v1/files/{file_id}", headers=self.alpha, json={"name": "新版.pptx"}
        )
        historical = self.client.get(
            "/api/v1/admin/audit", params={"search": grant["id"]}, headers=admin
        ).json()
        self.assertGreaterEqual(historical["total"], 4)
        self.assertTrue(all(row["file_name"] == "测试.pptx" for row in historical["items"]))

    def test_audit_identifies_admin_logout_without_changing_idempotence(self):
        admin = self.administrator()
        response = self.client.delete("/api/v1/auth/logout", headers=admin)
        self.assertEqual(response.status_code, 204)
        with closing(self.runtime.database()) as db:
            event = db.execute(
                "SELECT * FROM audit_events WHERE request_id=?", (response.headers["X-Request-Id"],)
            ).fetchone()
        self.assertEqual((event["actor"], event["display_name"]), ("admin", "admin"))
        self.assertEqual(self.client.delete("/api/v1/auth/logout", headers=admin).status_code, 204)

    def test_audit_trace_identity_and_secrets_are_not_recorded(self):
        file_id = self.upload()
        response = self.client.patch(
            f"/api/v1/files/{file_id}", headers=self.alpha, json={"name": "nexus.audit.pptx"}
        )
        request_id = response.headers["X-Request-Id"]
        self.client.patch(
            f"/api/v1/files/{file_id}", headers=self.beta, json={"name": "denied.pptx"}
        )
        admin = self.administrator()
        result = self.client.get("/api/v1/admin/audit?search=" + request_id, headers=admin).json()
        self.assertEqual(result["total"], 1)
        event = result["items"][0]
        self.assertEqual(
            (event["client_id"], event["file_id"], event["action"]),
            ("alpha", file_id, "rename_file"),
        )
        failures = self.client.get("/api/v1/admin/audit?failed=true", headers=admin).json()
        self.assertTrue(all(row["status"] >= 400 for row in failures["items"]))
        payload = json.dumps(self.client.get("/api/v1/admin/audit", headers=admin).json())
        self.assertNotIn("a" * 64, payload)
        self.assertNotIn("Admin@123456", payload)
        self.assertEqual(
            self.client.get("/api/v1/admin/audit", headers=self.alpha).status_code, 403
        )

    def test_housekeeping_retention_and_status_counts(self):
        file_id = self.upload()
        self.client.delete(f"/api/v1/files/{file_id}", headers=self.alpha)
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE files SET deleted_at=?", (time.time() - 31 * 86400,))
        monitoring.housekeeping(
            self.runtime.database,
            self.runtime.storage,
            partial(catalog.forget_file, self.runtime),
            self.runtime.audit,
        )
        self.assertEqual(
            self.client.get("/api/v1/files?deleted=true", headers=self.alpha).json(), []
        )
        self.assertEqual(len(list((self.runtime.config.data / "documents").rglob("*.pptx"))), 0)
        status = self.client.get("/api/v1/admin/status", headers=self.administrator()).json()
        self.assertEqual((status["files"], status["trashed"], status["storedObjects"]), (0, 0, 0))
        self.assertEqual(status["editor"]["status"], "ok")
        self.assertEqual(
            self.client.get("/api/v1/admin/status", headers=self.alpha).status_code, 403
        )

    def test_embed_audit_records_verified_user_document_and_mode(self):
        file_id = self.upload()
        admin = self.administrator()
        for headers, name, mode in ((admin, "admin", "view"), (self.alpha, "Alice", "edit")):
            with self.subTest(user=name):
                grant = self.client.post(
                    f"/api/v1/files/{file_id}/grants",
                    headers=headers,
                    json={
                        "mode": mode,
                        "userId": name,
                        "displayName": name,
                        "parentOrigin": self.runtime.config.app_origin,
                        "allowDownload": True,
                    },
                ).json()
                ticket = grant["url"].split("#ticket=")[1]
                exchanged = self.client.post(
                    "/api/v1/embed/exchange", json={"grantId": grant["id"], "ticket": ticket}
                )
                browser = {"Authorization": "Bearer " + exchanged.json()["token"]}
                responses = [exchanged]
                for method, path in (
                    ("post", "/api/v1/embed/session"),
                    ("post", "/api/v1/embed/session/refresh"),
                    ("get", "/api/v1/embed/download"),
                    ("delete", "/api/v1/embed/session"),
                ):
                    response = getattr(self.client, method)(path, headers=browser)
                    self.assertLess(response.status_code, 400)
                    responses.append(response)
                for response in responses:
                    event = self.client.get(
                        "/api/v1/admin/audit",
                        params={"search": response.headers["X-Request-Id"]},
                        headers=admin,
                    ).json()["items"][0]
                    self.assertEqual(event["display_name"], name)
                    self.assertEqual(event["actor"], digest(f"alpha:{name}".encode()))
                    self.assertEqual(event["client_id"], "alpha")
                    self.assertEqual(event["file_id"], file_id)
                    self.assertEqual(event["file_name"], "测试.pptx")
                    self.assertEqual(event["mode"], mode)
                    self.assertEqual(event["grant_id"], grant["id"])
                payload = json.dumps(self.client.get("/api/v1/admin/audit", headers=admin).json())
                for secret in (
                    ticket,
                    exchanged.json()["token"],
                    responses[1].json()["accessToken"],
                ):
                    self.assertNotIn(secret, payload)
                revoked = self.client.delete(
                    f"/api/v1/files/{file_id}/grants/{grant['id']}", headers=headers
                )
                self.assertEqual(revoked.status_code, 204)
                event = self.client.get(
                    "/api/v1/admin/audit",
                    params={"search": revoked.headers["X-Request-Id"]},
                    headers=admin,
                ).json()["items"][0]
                self.assertEqual((event["grant_id"], event["mode"]), (grant["id"], mode))
