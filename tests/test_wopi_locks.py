"""Regression coverage for wopi locks."""

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event
from unittest.mock import patch
from urllib.parse import urlsplit

from nexus.constants import LOCK_SECONDS
from nexus.database import initialize_database
from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def test_editor_epoch_initialization_keeps_existing_document(self):
        file_id = self.upload()
        with closing(self.runtime.database()) as db, db:
            db.execute("ALTER TABLE files DROP COLUMN editor_epoch")
        initialize_database(self.runtime.config.data)
        initialize_database(self.runtime.config.data)
        with closing(self.runtime.database()) as db:
            self.assertEqual(
                db.execute(
                    "SELECT editor_epoch FROM files WHERE id=?",
                    (file_id,),
                ).fetchone()[0],
                0,
            )
        self.assertEqual(
            self.client.get(f"/api/v1/files/{file_id}/download", headers=self.alpha).content, pptx()
        )

    def test_collaborators_shared_lock_persistence_and_blob_cleanup(self):
        file_id = self.upload()
        _, ticket = self.grant(file_id)
        alice_browser = self.browser(ticket)
        alice = self.wopi(alice_browser, file_id)
        _, ticket2 = self.grant(file_id)
        bob_browser = self.browser(ticket2)
        bob = self.wopi(bob_browser, file_id)
        lock = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "shared"}
        self.assertEqual(self.client.post(alice, headers=lock).status_code, 200)
        self.assertEqual(self.client.post(bob, headers=lock).status_code, 200)
        conflicting = self.client.post(bob, headers={**lock, "X-WOPI-Lock": "different"})
        self.assertEqual(conflicting.status_code, 409)
        self.assertEqual(conflicting.headers["x-wopi-lock"], "shared")
        contents = bob.replace("?", "/contents?")
        self.assertEqual(
            self.client.post(
                contents, headers={"X-WOPI-Override": "PUT"}, content=pptx("changed")
            ).status_code,
            409,
        )
        save = {"X-WOPI-Override": "PUT", "X-WOPI-Lock": "shared"}
        for text in ("first", "second", "second"):
            self.assertEqual(
                self.client.post(contents, headers=save, content=pptx(text)).status_code, 200
            )
        _, ticket3 = self.grant(file_id)
        joined_browser = self.browser(ticket3)
        joined_after_save = self.wopi(joined_browser, file_id)
        self.assertEqual(
            urlsplit(alice).path.split("/")[2], urlsplit(joined_after_save).path.split("/")[2]
        )
        details = self.client.get(f"/api/v1/files/{file_id}", headers=self.alpha).json()
        self.assertEqual(details["saveCount"], 2)
        self.assertEqual(
            self.client.get(f"/api/v1/files/{file_id}/download", headers=self.alpha).content,
            pptx("second"),
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/files/{file_id}/download?original=true", headers=self.alpha
            ).content,
            pptx(),
        )
        self.assertEqual(len(list((self.runtime.config.data / "documents").rglob("*.pptx"))), 3)
        for browser in (alice_browser, bob_browser, joined_browser):
            self.assertEqual(
                self.client.delete(f"/api/v1/files/{file_id}", headers=self.alpha).status_code, 409
            )
            self.assertEqual(
                self.client.delete("/api/v1/embed/session", headers=browser).status_code, 204
            )
        self.assertEqual(
            self.client.delete(f"/api/v1/files/{file_id}", headers=self.alpha).status_code, 204
        )
        self.assertEqual(self.client.get(alice).status_code, 401)
        self.assertEqual(len(list((self.runtime.config.data / "documents").rglob("*.pptx"))), 3)
        self.assertEqual(
            self.client.delete(f"/api/v1/files/{file_id}/purge", headers=self.alpha).status_code,
            204,
        )
        self.assertEqual(len(list((self.runtime.config.data / "documents").rglob("*.pptx"))), 0)

    def test_viewer_does_not_extend_an_old_edit_lock_or_allow_delayed_unlock(self):
        file_id = self.upload()
        first, ticket = self.grant(file_id)
        alice = self.wopi(self.browser(ticket), file_id)
        second, ticket = self.grant(file_id)
        bob = self.wopi(self.browser(ticket), file_id)
        _, ticket = self.grant(file_id, "view")
        preview = self.wopi(self.browser(ticket), file_id)
        lock = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "old-engine"}
        self.assertEqual(self.client.post(alice, headers=lock).status_code, 200)
        self.client.delete(f"/api/v1/files/{file_id}/grants/{first['id']}", headers=self.alpha)
        different = {**lock, "X-WOPI-Lock": "new-engine"}
        self.assertEqual(self.client.post(bob, headers=different).status_code, 409)
        self.assertEqual(self.client.post(bob, headers=lock).status_code, 200)
        self.client.delete(f"/api/v1/files/{file_id}/grants/{second['id']}", headers=self.alpha)
        _, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        reopened = self.wopi(browser, file_id)
        self.assertNotEqual(urlsplit(alice).path, urlsplit(reopened).path)
        self.assertEqual(self.client.get(preview).status_code, 200)
        self.assertEqual(self.client.post(reopened, headers=different).status_code, 200)
        self.assertEqual(
            self.client.post(
                bob,
                headers={
                    **lock,
                    "X-WOPI-Override": "UNLOCK",
                },
            ).status_code,
            401,
        )
        self.assertEqual(self.client.post(reopened, headers=lock).status_code, 409)
        self.assertEqual(
            self.client.delete("/api/v1/embed/session", headers=browser).status_code, 204
        )
        reopened = self.wopi(browser, file_id)
        self.assertEqual(
            self.client.post(reopened, headers=different).status_code,
            200,
        )
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE sessions SET expires=?", (time.time() - 1,))
        reopened = self.wopi(browser, file_id)
        self.assertEqual(
            self.client.post(reopened, headers={**lock, "X-WOPI-Lock": "after-expiry"}).status_code,
            200,
        )

    def test_reopening_replaces_broker_identity_but_preserves_the_same_document(self):
        file_id = self.upload()
        _, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        first = self.wopi(browser, file_id)
        lock = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "old-broker"}
        self.assertEqual(self.client.post(first, headers=lock).status_code, 200)
        self.client.delete("/api/v1/embed/session", headers=browser)
        reopened = self.wopi(browser, file_id)
        old_epoch = urlsplit(first).path.split("/")[2]
        new_epoch = urlsplit(reopened).path.split("/")[2]
        self.assertNotEqual(old_epoch, new_epoch)
        stale = reopened.replace(f"/wopi/{new_epoch}/", f"/wopi/{old_epoch}/")
        self.assertEqual(self.client.get(stale).status_code, 401)
        self.assertEqual(self.client.post(stale, headers=lock).status_code, 401)
        lock["X-WOPI-Lock"] = "new-broker"
        self.assertEqual(self.client.post(reopened, headers=lock).status_code, 200)
        content = pptx("saved into the original document")
        save = {**lock, "X-WOPI-Override": "PUT"}
        self.assertEqual(
            self.client.post(
                stale.replace("?", "/contents?"),
                headers=save,
                content=pptx("stale"),
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                reopened.replace("?", "/contents?"),
                headers=save,
                content=content,
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/files/{file_id}/download",
                headers=self.alpha,
            ).content,
            content,
        )
        self.assertEqual(len(self.client.get("/api/v1/files", headers=self.alpha).json()), 1)

    def test_revoked_editor_can_only_release_its_exact_lock(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id)
        first = self.wopi(self.browser(ticket), file_id)
        _, ticket = self.grant(file_id)
        second = self.wopi(self.browser(ticket), file_id)
        lock = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "old-engine"}
        self.assertEqual(self.client.post(first, headers=lock).status_code, 200)
        self.client.delete(f"/api/v1/files/{file_id}/grants/{grant['id']}", headers=self.alpha)
        self.assertEqual(self.client.get(first).status_code, 401)
        self.assertEqual(self.client.post(first, headers=lock).status_code, 401)
        unlock = {"X-WOPI-Override": "UNLOCK", "X-WOPI-Lock": "wrong"}
        self.assertEqual(self.client.post(first, headers=unlock).status_code, 409)
        unlock["X-WOPI-Lock"] = "old-engine"
        self.assertEqual(self.client.post(first, headers=unlock).status_code, 200)
        lock["X-WOPI-Lock"] = "new-engine"
        self.assertEqual(self.client.post(second, headers=lock).status_code, 200)
        self.assertEqual(self.client.post(first, headers=unlock).status_code, 409)
        with closing(self.runtime.database()) as db, db:
            db.execute(
                "UPDATE sessions SET expires=? WHERE grant_id=?",
                (
                    time.time() - LOCK_SECONDS - 1,
                    grant["id"],
                ),
            )
        self.assertEqual(self.client.post(first, headers=unlock).status_code, 401)

    def test_closed_session_allows_engine_unlock_without_restoring_access(self):
        file_id = self.upload()
        _, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        first = self.wopi(browser, file_id)
        _, ticket = self.grant(file_id)
        self.wopi(self.browser(ticket), file_id)
        lock = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "shared"}
        self.assertEqual(self.client.post(first, headers=lock).status_code, 200)
        self.client.delete("/api/v1/embed/session", headers=browser)
        self.assertEqual(self.client.get(first).status_code, 401)
        self.assertEqual(self.client.post(first, headers=lock).status_code, 401)
        lock["X-WOPI-Override"] = "UNLOCK"
        self.assertEqual(self.client.post(first, headers=lock).status_code, 200)

    def test_revocation_retries_after_authorized_inflight_save_finishes(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "shared"})
        entered, release = Event(), Event()
        original = self.runtime.storage.write_to

        def slow_write(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(5))
            return original(*args, **kwargs)

        contents = wopi.replace("?", "/contents?")
        with (
            patch.object(self.runtime.storage, "write_to", side_effect=slow_write),
            ThreadPoolExecutor() as pool,
        ):
            future = pool.submit(
                self.client.post,
                contents,
                content=pptx("accepted before revoke"),
                headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "shared"},
            )
            try:
                self.assertTrue(entered.wait(3))
                response = self.client.delete(
                    f"/api/v1/files/{file_id}/grants/{grant['id']}", headers=self.alpha
                )
                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.json()["error"], "SAVE_IN_PROGRESS")
                self.assertEqual(self.client.get(wopi).status_code, 200)
            finally:
                release.set()
            self.assertEqual(future.result().status_code, 200)
        self.assertEqual(
            self.client.get(f"/api/v1/files/{file_id}/download", headers=self.alpha).content,
            pptx("accepted before revoke"),
        )
        response = self.client.delete(
            f"/api/v1/files/{file_id}/grants/{grant['id']}", headers=self.alpha
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.client.get(wopi).status_code, 401)
        self.assertEqual(
            self.client.post(
                contents,
                content=pptx("later"),
                headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "shared"},
            ).status_code,
            401,
        )
