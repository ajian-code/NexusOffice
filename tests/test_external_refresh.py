"""External version conflicts, scoped loading errors and safe metadata refresh."""

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx

from nexus import external_files
from nexus.database import initialize_database
from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def register(self, body):
        return self.client.post("/api/v1/files/external", headers=self.alpha, json=body)

    def open_external(self, mode="view", policy="latest"):
        body, remote = self.remote_file()
        body["versionPolicy"] = policy
        file_id = self.register(body).json()["id"]
        grant, ticket = self.grant(file_id, mode=mode)
        browser = self.browser(ticket)
        session = self.client.post("/api/v1/embed/session", headers=browser).json()
        source = urlsplit(parse_qs(urlsplit(session["editorUrl"]).query)["WOPISrc"][0])
        path = f"{source.path}/contents?access_token={session['accessToken']}"
        status = f"/api/v1/embed/load-status?loadId={session['loadId']}"
        return body, remote, file_id, grant, browser, path, status

    def test_failed_preview_reports_exact_error_and_refresh_reopens_latest(self):
        body, remote, file_id, _, browser, path, status = self.open_external()
        remote.update(content=pptx("business updated"), version="business-v2")
        self.assertEqual(self.client.get(path).status_code, 409)
        self.assertEqual(
            self.client.get(status, headers=browser).json(),
            {"error": "EXTERNAL_VERSION_CONFLICT"},
        )
        self.assertNotIn(body["callbackToken"], self.client.get(status, headers=browser).text)
        self.assertEqual(
            self.client.delete("/api/v1/embed/session", headers=browser).status_code, 204
        )
        body.update(version=remote["version"], size=len(remote["content"]))
        self.assertEqual(self.register(body).status_code, 201)
        self.assertEqual(self.client.get(status, headers=browser).status_code, 401)
        _, ticket = self.grant(file_id, mode="view")
        fresh = self.browser(ticket)
        wopi = self.wopi(fresh, file_id)
        self.assertEqual(
            self.client.get(wopi.replace("?", "/contents?")).content, remote["content"]
        )

    def test_loading_errors_are_scoped_to_grant_and_success_clears_error(self):
        _, remote, file_id, _, browser, path, status = self.open_external()
        remote["version"] = "v2"
        self.assertEqual(self.client.get(path).status_code, 409)
        _, ticket = self.grant(file_id, mode="view")
        other_browser = self.browser(ticket)
        self.assertEqual(self.client.get(status, headers=other_browser).status_code, 404)
        self.assertEqual(self.client.get(status).status_code, 401)
        self.assertEqual(
            self.client.get("/api/v1/embed/load-status?loadId=bad", headers=browser).status_code,
            422,
        )
        session = self.client.post("/api/v1/embed/session", headers=other_browser).json()
        fresh_status = f"/api/v1/embed/load-status?loadId={session['loadId']}"
        self.assertIsNone(self.client.get(fresh_status, headers=other_browser).json()["error"])
        remote["version"] = "v1"
        self.assertEqual(self.client.get(path).status_code, 200)
        self.assertIsNone(self.client.get(status, headers=browser).json()["error"])

    def test_disconnected_editors_block_refresh_until_all_sessions_close(self):
        body, remote, file_id, _, browser, _, _ = self.open_external(mode="edit")
        _, ticket = self.grant(file_id, mode="edit")
        second = self.browser(ticket)
        self.wopi(second, file_id)
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE sessions SET last_seen=?", (time.time() - 3600,))
        remote.update(content=pptx("upstream changed"), version="v2")
        body.update(version="v2", size=len(remote["content"]))
        self.assertEqual(self.register(body).json()["error"], "EXTERNAL_FILE_BUSY")
        self.client.delete("/api/v1/embed/session", headers=browser)
        self.assertEqual(self.register(body).json()["error"], "EXTERNAL_FILE_BUSY")
        self.client.delete("/api/v1/embed/session", headers=second)
        self.assertEqual(self.register(body).status_code, 201)

    def test_update_and_rebind_open_new_broker_for_the_same_external_document(self):
        body, remote, file_id, _, browser, path, _ = self.open_external(mode="edit")
        old_source = path.replace("/contents?", "?")
        lock = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "before-update"}
        self.assertEqual(self.client.post(old_source, headers=lock).status_code, 200)
        self.client.delete("/api/v1/embed/session", headers=browser)
        _, ticket = self.grant(file_id, mode="view")
        reader = self.browser(ticket)
        preview = self.wopi(reader, file_id)
        self.assertNotEqual(urlsplit(preview).path.split("/")[2], urlsplit(path).path.split("/")[2])
        remote.update(content=pptx("updated workbook values"), version="v2")
        body.update(version="v2", size=len(remote["content"]))
        self.assertEqual(self.register(body).json()["id"], file_id)
        _, ticket = self.grant(file_id, mode="edit")
        fresh = self.wopi(self.browser(ticket), file_id)
        self.assertNotEqual(
            urlsplit(fresh).path.split("/")[2], urlsplit(preview).path.split("/")[2]
        )
        self.assertEqual(self.client.get(preview).status_code, 401)
        self.assertEqual(
            self.client.get(fresh.replace("?", "/contents?")).content, remote["content"]
        )
        lock["X-WOPI-Lock"] = "after-update"
        self.assertEqual(self.client.post(fresh, headers=lock).status_code, 200)
        self.assertEqual(
            self.client.post(
                old_source,
                headers={
                    **lock,
                    "X-WOPI-Override": "UNLOCK",
                },
            ).status_code,
            401,
        )
        edited = pptx("user added a row after update")
        self.assertEqual(
            self.client.post(
                fresh.replace("?", "/contents?"),
                content=edited,
                headers={**lock, "X-WOPI-Override": "PUT"},
            ).status_code,
            200,
        )
        self.assertEqual(remote["content"], edited)
        self.assertEqual(
            self.client.get(f"/api/v1/files/{file_id}", headers=self.alpha).json()["id"], file_id
        )

    def test_save_conflict_preserves_recovery_and_blocks_metadata_refresh(self):
        body, remote, file_id, _, browser, path, _ = self.open_external(mode="edit")
        wopi = path.replace("/contents?", "?")
        lock = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "refresh-test"}
        self.assertEqual(self.client.post(wopi, headers=lock).status_code, 200)
        remote.update(content=pptx("business newer"), version="v2")
        edits = pptx("unsaved local edits")
        response = self.client.post(path, content=edits, headers={**lock, "X-WOPI-Override": "PUT"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(remote["writes"], 0)
        self.assertEqual(self.runtime.recovery.read(file_id), edits)
        self.client.delete("/api/v1/embed/session", headers=browser)
        body.update(version="v2", size=len(remote["content"]))
        self.assertEqual(self.register(body).json()["error"], "EXTERNAL_RECOVERY_REQUIRED")

    def test_pinned_history_never_reads_newer_content(self):
        _, remote, _, _, browser, path, status = self.open_external(policy="pinned")
        context = self.client.get("/api/v1/embed/context", headers=browser).json()
        self.assertEqual(context["versionPolicy"], "pinned")
        remote.update(content=pptx("newer content"), version="v2")
        self.assertEqual(self.client.get(path).status_code, 409)
        self.assertEqual(
            self.client.get(status, headers=browser).json()["error"],
            "EXTERNAL_VERSION_CONFLICT",
        )

    def test_load_error_migration_is_idempotent_and_preserves_sessions(self):
        _, _, _, _, browser, _, status = self.open_external()
        with closing(self.runtime.database()) as db, db:
            db.execute("ALTER TABLE sessions DROP COLUMN load_error")
        initialize_database(self.runtime.config.data)
        initialize_database(self.runtime.config.data)
        self.assertEqual(self.client.get(status, headers=browser).json(), {"error": None})

    def test_file_authorization_failure_is_reported_without_expiring_browser_auth(self):
        _, _, _, _, browser, path, status = self.open_external()
        with patch("nexus.external_files.httpx.Client") as factory:
            client = factory.return_value.__enter__.return_value
            client.stream.return_value.__enter__.return_value = httpx.Response(403)
            self.assertEqual(self.client.get(path).status_code, 502)
        self.assertEqual(
            self.client.get(status, headers=browser).json()["error"], "EXTERNAL_AUTH_REJECTED"
        )
        self.assertEqual(self.client.get("/api/v1/embed/context", headers=browser).status_code, 200)

    def test_registration_cannot_roll_metadata_back_during_business_save(self):
        body, _, file_id, _, _, path, _ = self.open_external(mode="edit")
        lock = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "race-test"}
        self.client.post(path.replace("/contents?", "?"), headers=lock)
        entered, release, read_started = Event(), Event(), Event()
        original_write, original_read = external_files.write, external_files.read

        def slow_write(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(5))
            return original_write(*args, **kwargs)

        def observe_read(*args, **kwargs):
            read_started.set()
            return original_read(*args, **kwargs)

        with (
            patch.object(external_files, "write", side_effect=slow_write),
            patch.object(external_files, "read", side_effect=observe_read),
            ThreadPoolExecutor() as pool,
        ):
            save = pool.submit(
                self.client.post,
                path,
                content=pptx("concurrent save"),
                headers={**lock, "X-WOPI-Override": "PUT"},
            )
            try:
                self.assertTrue(entered.wait(3))
                registration = pool.submit(self.register, body)
                self.assertEqual(
                    registration.result(timeout=1).json()["error"], "EXTERNAL_FILE_BUSY"
                )
                self.assertFalse(read_started.is_set())
                # The file lock must not block unrelated database writes.
                with closing(self.runtime.database()) as db, db:
                    db.execute("UPDATE clients SET name='still available' WHERE id='beta'")
            finally:
                release.set()
            self.assertEqual(save.result().status_code, 200)
            self.assertEqual(self.register(body).json()["error"], "EXTERNAL_VERSION_CONFLICT")
        metadata = self.client.get(f"/api/v1/files/{file_id}", headers=self.alpha).json()
        self.assertEqual(metadata["version"], "v2")
