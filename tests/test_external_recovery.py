"""Regression coverage for external recovery."""

import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from fastapi import HTTPException

from nexus.recovery import RecoveryStore
from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def test_nonblocking_recovery_read_respects_independent_lock_handles(self):
        from nexus.locking import ResourceLocks

        locks = self.runtime.storage.locks
        other = ResourceLocks(locks.directory)
        with locks.hold("file:recovery") as held:
            self.assertTrue(held)
            with other.hold("file:recovery", blocking=False) as available:
                self.assertFalse(available)
        with other.hold("file:recovery", blocking=False) as available:
            self.assertTrue(available)

    def test_inflight_backup_is_not_reported_as_failed_recovery(self):
        from nexus.services import persistence

        body, state = self.remote_file()
        file_id = self.client.post("/api/v1/files/external", headers=self.alpha, json=body).json()[
            "id"
        ]
        _, ticket = self.grant(file_id, download=True)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "saving"})
        write = persistence.write_external
        for failed in (False, True):
            with self.subTest(failed=failed):
                started, release = Event(), Event()
                state["failed"] = failed

                def paused_write(*args, started=started, release=release):
                    started.set()
                    if not release.wait(5):
                        raise TimeoutError("Save was not released")
                    return write(*args)

                with (
                    patch.object(persistence, "write_external", paused_write),
                    ThreadPoolExecutor() as pool,
                ):
                    saved = pool.submit(
                        self.client.post,
                        wopi.replace("?", "/contents?"),
                        content=pptx(f"edited {failed}"),
                        headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "saving"},
                    )
                    try:
                        self.assertTrue(started.wait(5))
                        self.assertIsNotNone(self.runtime.recovery.info(file_id))
                        context = self.client.get("/api/v1/embed/context", headers=browser).json()
                        self.assertIsNone(context["recovery"])
                        self.assertTrue(context["fileBusy"])
                    finally:
                        release.set()
                    self.assertEqual(saved.result().status_code, 502 if failed else 200)
                context = self.client.get("/api/v1/embed/context", headers=browser).json()
                self.assertEqual(context["recovery"] is not None, failed)
                self.assertFalse(context["fileBusy"])

    def test_callback_authorization_failures_are_distinct_and_recovery_survives_reauthorization(
        self,
    ):
        body, state = self.remote_file()
        file_id = self.client.post("/api/v1/files/external", headers=self.alpha, json=body).json()[
            "id"
        ]
        grant, ticket = self.grant(file_id, download=True)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "auth"})
        content = pptx("business authorization recovery")
        for status in (401, 403, 503, 412):
            state["status"] = status
            result = self.client.post(
                wopi.replace("?", "/contents?"),
                content=content,
                headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "auth"},
            )
            code = (
                "EXTERNAL_AUTH_REJECTED"
                if status in (401, 403)
                else ("EXTERNAL_VERSION_CONFLICT" if status == 412 else "EXTERNAL_FILE_UNAVAILABLE")
            )
            self.assertEqual(result.json()["error"], code)
            context = self.client.get("/api/v1/embed/context", headers=browser).json()
            self.assertEqual(context["saveError"]["code"], code)
            self.assertGreater(context["saveError"]["at"], 0)
            self.assertEqual(self.runtime.recovery.read(file_id), content)
            self.assertEqual(state["writes"], 0)
        self.client.delete(f"/api/v1/files/{file_id}/grants/{grant['id']}", headers=self.alpha)
        self.assertEqual(
            self.client.get("/api/v1/embed/recovery/download", headers=browser).status_code, 401
        )
        _, ticket = self.grant(file_id, download=True)
        browser = self.browser(ticket)
        self.assertEqual(
            self.client.get("/api/v1/embed/recovery/download", headers=browser).content, content
        )
        wopi = self.wopi(browser, file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "auth"})
        state["status"] = 0
        result = self.client.post(
            wopi.replace("?", "/contents?"),
            content=content,
            headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "auth"},
        )
        self.assertEqual(result.status_code, 200)
        context = self.client.get("/api/v1/embed/context", headers=browser).json()
        self.assertIsNone(context["saveError"])
        self.assertIsNone(context["recovery"])

    def test_failed_external_save_preserves_downloadable_recovery_until_acknowledged(self):
        body, state = self.remote_file()
        file_id = self.client.post("/api/v1/files/external", headers=self.alpha, json=body).json()[
            "id"
        ]
        grant, ticket = self.grant(file_id, download=True)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "recover"})
        state["failed"] = True
        payload = pptx("recover these edits")
        request = {
            "content": payload,
            "headers": {"X-WOPI-Override": "PUT", "X-WOPI-Lock": "recover"},
        }
        path = wopi.replace("?", "/contents?")
        self.assertEqual(self.client.post(path, **request).status_code, 502)
        context = self.client.get("/api/v1/embed/context", headers=browser).json()
        self.assertEqual(context["recovery"]["version"], "v1")
        # A fresh store instance reads the durable copy, independently of the editor.
        recovered = RecoveryStore(self.runtime.config.data, self.runtime.storage.locks)
        self.assertEqual(recovered.read(file_id), payload)
        self.assertEqual(
            self.client.get("/api/v1/embed/recovery/download", headers=browser).content, payload
        )
        _, view_ticket = self.grant(file_id, mode="view", download=True)
        self.assertEqual(
            self.client.get(
                "/api/v1/embed/recovery/download", headers=self.browser(view_ticket)
            ).status_code,
            403,
        )
        _, edit_ticket = self.grant(file_id, download=False)
        self.assertEqual(
            self.client.get(
                "/api/v1/embed/recovery/download", headers=self.browser(edit_ticket)
            ).status_code,
            403,
        )
        state["failed"] = False
        state["version"] = "someone-else-saved"
        self.assertEqual(self.client.post(path, **request).status_code, 409)
        self.assertEqual(recovered.read(file_id), payload)
        state["version"] = "v1"
        self.assertEqual(self.client.post(path, **request).status_code, 200)
        self.assertIsNone(recovered.info(file_id))
        self.assertEqual(state["content"], payload)
        self.client.delete(f"/api/v1/files/{file_id}/grants/{grant['id']}", headers=self.alpha)
        self.assertEqual(
            self.client.get("/api/v1/embed/recovery/download", headers=browser).status_code, 401
        )

    def test_recovery_retention_and_budget_do_not_silently_drop_new_edits(self):
        file_id = self.upload()
        content = pptx("recovery")
        self.runtime.recovery.prepare(file_id, "v1", content)
        path = self.runtime.recovery._path(file_id, content)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with patch("nexus.recovery.MAX_BYTES", 1):
            with self.assertRaises(HTTPException) as raised:
                self.runtime.recovery.prepare(file_id, "v2", pptx("newer"))
            self.assertEqual(raised.exception.status_code, 507)
        self.assertEqual(self.runtime.recovery.read(file_id), content)
        old = time.time() - 8 * 86400
        os.utime(path, (old, old))
        self.assertIsNone(self.runtime.recovery.info(file_id))
        self.runtime.recovery.collect()
        self.assertFalse(path.exists())

    def test_reopening_and_saving_different_bytes_preserves_failed_recovery(self):
        body, state = self.remote_file()
        file_id = self.client.post("/api/v1/files/external", headers=self.alpha, json=body).json()[
            "id"
        ]
        grant, ticket = self.grant(file_id, download=True)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        lock_headers = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "reopen"}
        self.client.post(wopi, headers=lock_headers)
        saved_copy = state["content"]
        failed_copy = pptx("must survive a later save from another editor")
        headers = {"X-WOPI-Override": "PUT", "X-WOPI-Lock": "reopen"}
        state["failed"] = True
        self.assertEqual(
            self.client.post(
                wopi.replace("?", "/contents?"), content=failed_copy, headers=headers
            ).status_code,
            502,
        )
        self.client.delete(f"/api/v1/files/{file_id}/grants/{grant['id']}", headers=self.alpha)
        _, ticket = self.grant(file_id, download=True)
        browser = self.browser(ticket)
        reopened = self.wopi(browser, file_id)
        self.client.post(reopened, headers=lock_headers)
        state["failed"] = False
        self.assertEqual(
            self.client.post(
                reopened.replace("?", "/contents?"), content=saved_copy, headers=headers
            ).status_code,
            200,
        )
        self.assertEqual(state["content"], saved_copy)
        self.assertEqual(
            self.client.get("/api/v1/embed/recovery/download", headers=browser).content, failed_copy
        )

    def test_acknowledgement_removes_only_matching_snapshot_and_delete_removes_all(self):
        store = self.runtime.recovery
        file_id = self.upload()
        first, second = pptx("first"), pptx("second")
        store.prepare(file_id, "v1", first)
        store.prepare(file_id, "v1", second)
        self.assertEqual(store.read(file_id), second)
        store.discard(file_id, second)
        self.assertEqual(store.read(file_id), first)
        store.discard(file_id)
        self.assertIsNone(store.info(file_id))

    def test_legacy_recovery_is_preserved_until_its_own_bytes_are_acknowledged(self):
        store = self.runtime.recovery
        file_id = self.upload()
        first, second = pptx("legacy"), pptx("new")
        store.prepare(file_id, "v1", first)
        store._path(file_id, first).rename(store._path(file_id))
        store.prepare(file_id, "v1", second)
        store.discard(file_id, second)
        self.assertEqual(store.read(file_id), first)
        store.discard(file_id, first)
        self.assertIsNone(store.info(file_id))
