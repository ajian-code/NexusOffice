"""Regression coverage for capacity limits."""

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def test_general_limits_apply_to_new_grants_and_launches_without_kicking_editors(self):
        admin = self.administrator()
        settings = "/api/v1/admin/settings"
        first, second = self.upload(), self.upload(pptx("second"))
        _, ticket = self.grant(first)
        active = self.wopi(self.browser(ticket), first)
        _, pending = self.grant(second)
        browser = self.browser(pending)

        def update(connections, documents, per_file):
            values = {
                "maxConnections": connections,
                "maxDocuments": documents,
                "maxDocumentSessions": per_file,
            }
            response = self.client.post(settings + "/general", headers=admin, json=values)
            self.assertEqual(response.status_code, 200)
            stored = self.client.get(settings, headers=admin).json()["general"]
            self.assertEqual({key: stored[key] for key in values}, values)
            status = self.client.get("/api/v1/admin/status", headers=admin).json()
            self.assertEqual(
                status["capacity"],
                {
                    "sessions": connections,
                    "documents": documents,
                    "perDocument": per_file,
                },
            )

        update(1, 2, 1)
        self.assertEqual(self.client.get(active).status_code, 200)
        launch = "/api/v1/embed/session"
        self.assertEqual(self.client.post(launch, headers=browser).status_code, 503)
        update(3, 1, 1)
        self.assertEqual(self.client.post(launch, headers=browser).status_code, 503)
        body = {
            "mode": "view",
            "userId": "bob",
            "displayName": "Bob",
            "parentOrigin": "https://alpha.example",
        }
        path = f"/api/v1/files/{first}/grants"
        self.assertEqual(self.client.post(path, headers=self.alpha, json=body).status_code, 429)
        update(3, 2, 2)
        self.assertEqual(self.client.post(launch, headers=browser).status_code, 200)
        self.assertEqual(self.client.post(path, headers=self.alpha, json=body).status_code, 201)
        self.assertEqual(self.client.post(path, headers=self.alpha, json=body).status_code, 503)

    def test_invalid_capacity_settings_are_rejected(self):
        admin = self.administrator()
        for field in ("maxConnections", "maxDocuments", "maxDocumentSessions"):
            for value in (0, -1, 1.5, True):
                result = self.client.post(
                    "/api/v1/admin/settings/general", headers=admin, json={field: value}
                )
                self.assertEqual(result.status_code, 422, (field, value))

    def test_document_capacity_reserves_atomically_and_releases_on_revoke(self):
        file_id = self.upload()
        with closing(self.runtime.database()) as db, db:
            self.runtime.preferences.set_setting(db, "general", {"maxDocumentSessions": 2})

        def reserve(index):
            return self.client.post(
                f"/api/v1/files/{file_id}/grants",
                headers=self.alpha,
                json={
                    "mode": "view" if index % 2 else "edit",
                    "userId": "same-user",
                    "displayName": "Alice",
                    "parentOrigin": "https://alpha.example",
                },
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(reserve, range(4)))
        self.assertEqual(sorted(r.status_code for r in responses), [201, 201, 429, 429])
        denied = next(r for r in responses if r.status_code == 429)
        self.assertEqual(denied.json()["error"], "DOCUMENT_CAPACITY_EXCEEDED")
        self.assertIn("Retry-After", denied.headers)
        accepted = next(r.json() for r in responses if r.status_code == 201)
        self.client.delete(f"/api/v1/files/{file_id}/grants/{accepted['id']}", headers=self.alpha)
        self.assertEqual(reserve(4).status_code, 201)

    def test_stale_session_cannot_reclaim_a_released_capacity_slot(self):
        file_id = self.upload()
        with closing(self.runtime.database()) as db, db:
            self.runtime.preferences.set_setting(db, "general", {"maxDocumentSessions": 1})
        _, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "stale"})
        duplicate = self.client.post("/api/v1/embed/session", headers=browser)
        self.assertEqual(duplicate.json()["error"], "EDITOR_ALREADY_OPEN")
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE sessions SET last_seen=?", (time.time() - 121,))
        _, replacement = self.grant(file_id)
        context = self.client.get("/api/v1/embed/context", headers=browser).json()
        self.assertFalse(context["editorActive"])
        self.assertEqual(self.client.get(wopi).status_code, 401)
        self.assertEqual(
            self.client.post("/api/v1/embed/session/refresh", headers=browser).status_code, 409
        )
        self.assertEqual(
            self.client.post("/api/v1/embed/session", headers=browser).status_code, 429
        )
        replacement_wopi = self.wopi(self.browser(replacement), file_id)
        self.assertEqual(
            self.client.post(
                replacement_wopi,
                headers={
                    "X-WOPI-Override": "LOCK",
                    "X-WOPI-Lock": "replacement",
                },
            ).status_code,
            200,
        )

    def test_global_capacity_counts_unopened_grants_and_expired_reservations(self):
        files = [self.upload(pptx(str(i))) for i in range(11)]
        for file_id in files[:10]:
            self.grant(file_id)
        body = {
            "mode": "view",
            "userId": "alice",
            "displayName": "Alice",
            "parentOrigin": "https://alpha.example",
        }
        denied = self.client.post(
            f"/api/v1/files/{files[-1]}/grants", headers=self.alpha, json=body
        )
        self.assertEqual(denied.json()["error"], "EDITOR_CAPACITY_EXCEEDED")
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE grants SET ticket_expires=?", (time.time() - 1,))
        self.assertEqual(
            self.client.post(
                f"/api/v1/files/{files[-1]}/grants", headers=self.alpha, json=body
            ).status_code,
            201,
        )
        with closing(self.runtime.database()) as db, db:
            db.execute("DELETE FROM grants")
        for i in range(20):
            self.grant(files[i % 4])
        denied = self.client.post(
            f"/api/v1/files/{files[-1]}/grants", headers=self.alpha, json=body
        )
        self.assertEqual(denied.json()["error"], "EDITOR_CAPACITY_EXCEEDED")

    def test_storage_quota_rejects_without_changing_original(self):
        file_id = self.upload()
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE clients SET max_storage_mb=1 WHERE id='alpha'")
        _, ticket = self.grant(file_id)
        wopi = self.wopi(self.browser(ticket), file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "shared"})
        response = self.client.post(
            wopi.replace("?", "/contents?"),
            content=pptx("x" * (1024 * 1024)),
            headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "shared"},
        )
        self.assertEqual(response.json()["error"], "STORAGE_QUOTA_EXCEEDED")
        self.assertEqual(
            self.client.get(f"/api/v1/files/{file_id}/download", headers=self.alpha).content, pptx()
        )
        self.assertEqual(len(list((self.runtime.config.data / "documents").rglob("*.pptx"))), 1)

    def test_atomic_caller_quotas_and_key_rate_limit(self):
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE clients SET max_files=1 WHERE id='alpha'")

        def upload_one(index):
            return self.client.post(
                "/api/v1/files",
                headers=self.alpha,
                files={"file": (f"{index}.pptx", pptx(str(index)))},
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(upload_one, range(2)))
        self.assertEqual(sorted(row.status_code for row in responses), [201, 409])
        file_id = next(row.json()["id"] for row in responses if row.status_code == 201)
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE clients SET max_sessions=1 WHERE id='alpha'")
        _, first = self.grant(file_id)
        first_browser = self.browser(first)
        self.wopi(first_browser, file_id)
        response = self.client.post(
            f"/api/v1/files/{file_id}/grants",
            headers=self.alpha,
            json={
                "mode": "edit",
                "userId": "bob",
                "displayName": "Bob",
                "parentOrigin": "https://alpha.example",
            },
        )
        self.assertEqual(response.json()["error"], "SESSION_QUOTA_EXCEEDED")
        self.client.delete("/api/v1/embed/session", headers=first_browser)
        _, second = self.grant(file_id)
        second_browser = self.browser(second)
        self.assertEqual(
            self.client.post("/api/v1/embed/session", headers=second_browser).status_code, 200
        )
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE clients SET requests_per_minute=1 WHERE id='alpha'")
            db.execute("DELETE FROM request_buckets")
        self.assertEqual(self.client.get("/api/v1/files", headers=self.alpha).status_code, 200)
        limited = self.client.get("/api/v1/files", headers=self.alpha)
        self.assertEqual(limited.status_code, 429)
        self.assertIn("Retry-After", limited.headers)
        self.assertEqual(self.client.get("/api/v1/files", headers=self.beta).status_code, 200)
