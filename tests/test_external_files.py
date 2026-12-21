"""Regression coverage for external files."""

from contextlib import closing
from io import BytesIO
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def test_unchanged_external_version_preserves_size_for_later_reads_and_saves(self):
        body, state = self.remote_file()
        file_id = self.client.post("/api/v1/files/external", headers=self.alpha, json=body).json()[
            "id"
        ]
        _, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        path = wopi.replace("?", "/contents?")
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "no-op"})
        stream = BytesIO()
        with (
            ZipFile(BytesIO(state["content"])) as source,
            ZipFile(stream, "w", compression=ZIP_DEFLATED) as target,
        ):
            for name in source.namelist():
                target.writestr(name, source.read(name))
        repacked = stream.getvalue()
        self.assertNotEqual(len(repacked), body["size"])
        headers = {"X-WOPI-Override": "PUT", "X-WOPI-Lock": "no-op"}
        # The owner accepts equivalent content but keeps its canonical bytes/version.
        with patch("nexus.external_files.write", return_value=state["version"]):
            saved = self.client.post(path, content=repacked, headers=headers)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.headers["X-WOPI-ItemVersion"], "v1")
        info = self.client.get(wopi).json()
        self.assertEqual(info["Size"], body["size"])
        read = self.client.get(path)
        self.assertEqual(read.status_code, 200)
        self.assertEqual(read.content, state["content"])
        context = self.client.get("/api/v1/embed/context", headers=browser).json()
        self.assertIsNone(context["saveError"])
        self.assertIsNone(context["recovery"])
        edited = pptx("a real edit after an unchanged save")
        saved = self.client.post(path, content=edited, headers=headers)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.headers["X-WOPI-ItemVersion"], "v2")
        self.assertEqual(self.client.get(wopi).json()["Size"], len(edited))
        self.assertEqual(self.client.get(path).content, edited)

    def test_external_edit_requires_business_backend_for_issue_and_renewal(self):
        body, _ = self.remote_file()
        file_id = self.client.post("/api/v1/files/external", headers=self.alpha, json=body).json()[
            "id"
        ]
        admin = self.administrator()
        request = {
            "mode": "edit",
            "userId": "admin",
            "displayName": "Admin",
            "parentOrigin": self.runtime.config.app_origin,
        }
        denied = self.client.post(f"/api/v1/files/{file_id}/grants", headers=admin, json=request)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["error"], "BUSINESS_AUTH_REQUIRED")
        preview = self.client.post(
            f"/api/v1/files/{file_id}/grants", headers=admin, json={**request, "mode": "view"}
        )
        self.assertEqual(preview.status_code, 201)
        grant, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        self.assertEqual(
            self.client.get("/api/v1/embed/context", headers=browser).json()["mode"], "edit"
        )
        path = f"/api/v1/files/{file_id}/grants/{grant['id']}/renew"
        self.assertEqual(self.client.post(path, headers=admin, json={}).status_code, 403)
        self.assertEqual(self.client.post(path, headers=self.beta, json={}).status_code, 404)
        self.assertEqual(self.client.post(path, headers=self.alpha, json={}).status_code, 200)

    def test_business_link_must_use_an_allowed_business_origin(self):
        body, _ = self.remote_file()
        for url in ("javascript:alert(1)", "https://untrusted.example/edit"):
            result = self.client.post(
                "/api/v1/files/external", headers=self.alpha, json={**body, "businessUrl": url}
            )
            self.assertIn(result.status_code, (403, 422))
        url = "https://alpha.example/documents/123"
        result = self.client.post(
            "/api/v1/files/external", headers=self.alpha, json={**body, "businessUrl": url}
        )
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.json()["businessUrl"], url)

    def test_upgrade_requires_existing_external_editors_to_reauthorize_once(self):
        from nexus.database import initialize_database

        body, _ = self.remote_file()
        file_id = self.client.post("/api/v1/files/external", headers=self.alpha, json=body).json()[
            "id"
        ]
        _, old_ticket = self.grant(file_id)
        _, managed_ticket = self.grant(self.upload())
        with closing(self.runtime.database()) as db, db:
            db.execute("ALTER TABLE grants DROP COLUMN backend_issued")
        initialize_database(self.runtime.config.data)
        self.assertEqual(
            self.client.post("/api/v1/embed/exchange", json=old_ticket).status_code, 401
        )
        self.assertEqual(
            self.client.post("/api/v1/embed/exchange", json=managed_ticket).status_code, 200
        )
        _, new_ticket = self.grant(file_id)
        initialize_database(self.runtime.config.data)
        self.assertEqual(
            self.client.post("/api/v1/embed/exchange", json=new_ticket).status_code, 200
        )

    def test_origin_normalization_and_malformed_external_urls(self):
        admin = self.administrator()
        result = self.client.patch(
            "/api/v1/admin/clients/alpha",
            headers=admin,
            json={"name": "调用方", "origins": ["HTTPS://ALPHA.EXAMPLE:443/"], "enabled": True},
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["origins"], ["https://alpha.example"])
        body, _ = self.remote_file()
        for url in ("https://[broken/path", "https://file.example:invalid/document"):
            with self.subTest(url=url):
                result = self.client.post(
                    "/api/v1/files/external", headers=self.alpha, json={**body, "readUrl": url}
                )
                self.assertEqual(result.status_code, 422)
                self.assertEqual(result.json()["error"], "INVALID_FILE_URL")

    def test_external_file_read_edit_save_and_no_managed_copy(self):
        body, state = self.remote_file()
        response = self.client.post("/api/v1/files/external", headers=self.alpha, json=body)
        self.assertEqual(response.status_code, 201)
        file_id = response.json()["id"]
        duplicate = self.client.post("/api/v1/files/external", headers=self.alpha, json=body)
        self.assertEqual(duplicate.json()["id"], file_id)
        self.assertEqual(response.json()["source"], "external")
        self.assertNotIn(
            body["callbackToken"], self.client.get("/api/v1/files", headers=self.alpha).text
        )
        _, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        self.assertEqual(self.client.get(wopi).json()["Version"], "v1")
        self.assertEqual(self.client.get(wopi.replace("?", "/contents?")).content, state["content"])
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "remote-lock"})
        edited = pptx("saved directly to caller")
        saved = self.client.post(
            wopi.replace("?", "/contents?"),
            content=edited,
            headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "remote-lock"},
        )
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.headers["X-WOPI-ItemVersion"], "v2")
        self.assertEqual(state["content"], edited)
        self.assertEqual(state["writes"], 1)
        with closing(self.runtime.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM blobs").fetchone()[0], 0)
            row = db.execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone()
            self.assertEqual(row["current_hash"], "v2")
            self.assertNotIn(body["callbackToken"], row["external_config"])
        self.assertFalse(list((self.runtime.config.data / "documents").rglob("*.pptx")))
        self.assertEqual(
            self.client.get(f"/api/v1/files/{file_id}", headers=self.beta).status_code, 404
        )
        self.assertEqual(
            self.client.delete(f"/api/v1/files/{file_id}", headers=self.alpha).status_code, 409
        )
        self.assertEqual(
            self.client.delete("/api/v1/embed/session", headers=browser).status_code, 204
        )
        self.assertEqual(
            self.client.delete(f"/api/v1/files/{file_id}", headers=self.alpha).status_code, 204
        )
        self.assertEqual(state["content"], edited)

    def test_external_registration_updates_metadata_and_revokes_stale_access(self):
        body, state = self.remote_file()
        original = self.client.post("/api/v1/files/external", headers=self.alpha, json=body).json()
        file_id = original["id"]
        _, ticket = self.grant(file_id, mode="view")
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE files SET saved_at=1 WHERE id=?", (file_id,))
        state["content"], state["version"] = pptx("updated upstream"), "upstream-v2"
        body.update(version=state["version"], size=len(state["content"]))
        refreshed = self.client.post("/api/v1/files/external", headers=self.alpha, json=body)
        self.assertEqual(refreshed.status_code, 201)
        updated = refreshed.json()
        self.assertEqual((updated["id"], updated["createdAt"]), (file_id, original["createdAt"]))
        self.assertGreater(updated["savedAt"], 1)
        self.assertEqual(self.client.get("/api/v1/embed/context", headers=browser).status_code, 401)
        self.assertEqual(self.client.get(wopi).status_code, 401)
        unchanged = self.client.post("/api/v1/files/external", headers=self.alpha, json=body).json()
        self.assertEqual(unchanged["savedAt"], updated["savedAt"])
        _, ticket = self.grant(file_id, mode="edit")
        body["writeUrl"] = None
        self.assertEqual(
            self.client.post("/api/v1/files/external", headers=self.alpha, json=body).status_code,
            201,
        )
        self.assertEqual(self.client.post("/api/v1/embed/exchange", json=ticket).status_code, 401)

    def test_external_file_failed_save_and_version_conflict(self):
        body, state = self.remote_file()
        file_id = self.client.post("/api/v1/files/external", headers=self.alpha, json=body).json()[
            "id"
        ]
        _, ticket = self.grant(file_id)
        wopi = self.wopi(self.browser(ticket), file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "remote-lock"})
        state["failed"] = True
        saved = self.client.post(
            wopi.replace("?", "/contents?"),
            content=pptx("edited"),
            headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "remote-lock"},
        )
        self.assertEqual(saved.status_code, 502)
        self.assertEqual(self.client.get(wopi).json()["Version"], "v1")
        self.assertEqual(state["writes"], 0)
        state["version"] = "externally-updated"
        self.assertEqual(self.client.get(wopi.replace("?", "/contents?")).status_code, 409)

    def test_external_file_read_only_and_callback_origin_boundaries(self):
        body, state = self.remote_file(writable=False)
        file_id = self.client.post("/api/v1/files/external", headers=self.alpha, json=body).json()[
            "id"
        ]
        self.assertFalse(
            self.client.get(f"/api/v1/files/{file_id}", headers=self.alpha).json()["canEdit"]
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/files/{file_id}/grants",
                headers=self.alpha,
                json={
                    "mode": "edit",
                    "userId": "alice",
                    "displayName": "Alice",
                    "parentOrigin": "https://alpha.example",
                },
            ).status_code,
            403,
        )
        _, ticket = self.grant(file_id, mode="view")
        wopi = self.wopi(self.browser(ticket), file_id)
        self.assertTrue(self.client.get(wopi).json()["ReadOnly"])
        before = state["requests"]
        body["readUrl"] = "http://169.254.169.254/latest/meta-data/"
        self.assertEqual(
            self.client.post("/api/v1/files/external", headers=self.alpha, json=body).status_code,
            403,
        )
        self.assertEqual(state["requests"], before)
