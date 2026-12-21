"""Regression coverage for presence."""

import time
from contextlib import closing

from nexus import limits, presence
from tests.support import ServiceCase


class Tests(ServiceCase):
    def test_idle_reaper_preserves_other_collaborator_and_requires_explicit_reopen(self):
        file_id = self.upload()
        first, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        second, ticket = self.grant(file_id)
        other = self.browser(ticket)
        other_wopi = self.wopi(other, file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "shared"})
        with closing(self.runtime.database()) as db, db:
            db.execute(
                "UPDATE editor_presence SET last_activity=?, dirty_at=0 WHERE grant_id=?",
                (time.time() - 901, first["id"]),
            )
            presence.reap(db)
            self.assertEqual(limits.document_capacity(db, file_id, 5)["connections"], 1)
            self.assertEqual(db.execute("SELECT lock_id FROM file_locks").fetchone()[0], "shared")
        self.assertEqual(self.client.get(wopi).status_code, 401)
        self.assertEqual(self.client.get(other_wopi).status_code, 200)
        self.assertEqual(
            self.client.get("/api/v1/embed/context", headers=browser).json()["presence"]["state"],
            "paused",
        )
        self.assertEqual(
            self.client.post("/api/v1/embed/session/refresh", headers=browser).status_code, 409
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/files/{file_id}/grants/{first['id']}/renew", headers=self.alpha, json={}
            ).status_code,
            409,
        )
        resumed, ticket = self.grant(file_id)
        self.wopi(self.browser(ticket), file_id)
        self.assertNotEqual(resumed["id"], first["id"])

    def test_idle_reaper_waits_for_storage_and_protects_live_slideshows(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        self.wopi(browser, file_id)
        with closing(self.runtime.database()) as db, db:
            now = time.time()
            db.execute("UPDATE editor_presence SET last_activity=?, dirty_at=?", (now - 901, now))
            presence.reap(db)
            self.assertEqual(presence.snapshot(db, grant["id"])["state"], "warning")
            db.execute("UPDATE files SET saved_at=? WHERE id=?", (now + 1, file_id))
            db.execute("UPDATE editor_presence SET presenting=1")
            presence.reap(db)
            self.assertEqual(presence.snapshot(db, grant["id"])["state"], "active")
            db.execute("UPDATE editor_presence SET last_seen=?", (now - 121,))
            presence.reap(db)
            self.assertEqual(presence.snapshot(db, grant["id"])["state"], "paused")

    def test_unloaded_editor_expires_without_a_dirty_report(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        with closing(self.runtime.database()) as db, db:
            db.execute(
                "UPDATE editor_presence SET last_seen=? WHERE grant_id=?",
                (time.time() - 121, grant["id"]),
            )
            presence.reap(db)
            self.assertEqual(presence.snapshot(db, grant["id"])["state"], "paused")
            self.assertEqual(limits.document_capacity(db, file_id, 5)["connections"], 0)
        self.assertEqual(self.client.get(wopi).status_code, 401)

    def test_activity_heartbeat_does_not_count_as_human_input(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        self.wopi(browser, file_id)
        with closing(self.runtime.database()) as db, db:
            old = time.time() - 400
            db.execute("UPDATE editor_presence SET last_activity=?", (old,))
        response = self.client.post(
            "/api/v1/embed/activity",
            headers=browser,
            json={"active": False, "presenting": False, "dirty": False},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["state"], "away")
        with closing(self.runtime.database()) as db:
            self.assertEqual(
                db.execute("SELECT last_activity FROM editor_presence").fetchone()[0], old
            )
        response = self.client.post(
            "/api/v1/embed/activity",
            headers=browser,
            json={"active": True, "presenting": False, "dirty": False},
        )
        self.assertEqual(response.json()["state"], "active")
        self.assertEqual(
            self.client.post(
                "/api/v1/embed/activity",
                headers=browser,
                json={"active": "false", "presenting": False, "dirty": False},
            ).status_code,
            422,
        )
