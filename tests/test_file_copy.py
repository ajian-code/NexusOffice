"""Independent document copies preserve content, ownership and resource limits."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch

import httpx

from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def copy(self, file_id, headers=None):
        return self.client.post(f"/api/v1/files/{file_id}/copy", headers=headers or self.alpha)

    def save(self, file_id, content):
        _, ticket = self.grant(file_id)
        wopi = self.wopi(self.browser(ticket), file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "copy-test"})
        result = self.client.post(
            wopi.replace("?", "/contents?"),
            content=content,
            headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "copy-test"},
        )
        self.assertEqual(result.status_code, 200, result.text)

    def test_copy_uses_saved_content_and_has_independent_history_grants_and_edits(self):
        source = self.upload()
        saved = pptx("saved revision")
        self.save(source, saved)
        response = self.copy(source)
        self.assertEqual(response.status_code, 201, response.text)
        copied = response.json()
        self.assertNotEqual(copied["id"], source)
        self.assertEqual(copied["name"], "测试－副本.pptx")
        self.assertEqual(copied["saveCount"], 0)
        path = f"/api/v1/files/{copied['id']}"
        for suffix in ("/download", "/download?original=true"):
            self.assertEqual(self.client.get(path + suffix, headers=self.alpha).content, saved)
        history = self.client.get(path + "/versions", headers=self.alpha).json()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["source"], "original")
        self.assertEqual(self.client.get(path + "/grants", headers=self.alpha).json(), [])
        self.save(copied["id"], pptx("copy independently edited"))
        self.assertEqual(
            self.client.get(f"/api/v1/files/{source}/download", headers=self.alpha).content, saved
        )
        self.client.delete(f"/api/v1/files/{source}", headers=self.alpha)
        self.client.delete(f"/api/v1/files/{source}/purge", headers=self.alpha)
        self.assertEqual(
            self.client.get(path + "/download", headers=self.alpha).content,
            pptx("copy independently edited"),
        )

    def test_admin_copies_other_callers_into_local_group_and_non_admins_stay_isolated(self):
        source = self.client.post(
            "/api/v1/files", headers=self.beta, files={"file": ("business.pptx", pptx())}
        ).json()["id"]
        self.assertEqual(self.copy(source).status_code, 404)
        self.assertEqual(self.copy(source, self.workspace()).status_code, 404)
        self.assertEqual(self.copy(source, self.beta).json()["clientId"], "beta")
        admin = self.administrator()
        copied = self.copy(source, admin).json()
        self.assertEqual(copied["clientId"], "alpha")
        self.assertEqual(copied["source"], "managed")
        self.assertEqual(self.copy(copied["id"], self.beta).status_code, 404)
        self.assertEqual(self.client.post(f"/api/v1/files/{source}/copy").status_code, 401)
        self.client.delete(f"/api/v1/files/{source}", headers=self.beta)
        self.assertEqual(self.copy(source, admin).status_code, 404)

    def test_external_copy_drops_callback_configuration_and_remains_readable_without_host(self):
        body, state = self.remote_file()
        source = self.client.post("/api/v1/files/external", headers=self.alpha, json=body).json()[
            "id"
        ]
        copied = self.copy(source, self.administrator()).json()
        self.assertEqual(copied["source"], "managed")
        self.assertTrue(copied["canEdit"])
        self.assertIsNone(copied["businessUrl"])
        with closing(self.runtime.database()) as db:
            row = db.execute("SELECT * FROM files WHERE id=?", (copied["id"],)).fetchone()
            self.assertFalse(row["external_config"])
            self.assertFalse(row["external_id"])
        requests = state["requests"]
        self.save(copied["id"], pptx("local copy edit"))
        self.assertEqual(state["requests"], requests)
        self.assertEqual(state["writes"], 0)
        self.assertEqual(state["content"], pptx("caller original"))

    def test_external_read_failures_leave_no_copy_and_successful_retry_creates_one(self):
        client_class = httpx.Client
        body, state = self.remote_file()
        source = self.client.post("/api/v1/files/external", headers=self.alpha, json=body).json()[
            "id"
        ]
        for status, code in (
            (403, "EXTERNAL_AUTH_REJECTED"),
            (412, "EXTERNAL_VERSION_CONFLICT"),
            (503, "EXTERNAL_FILE_UNAVAILABLE"),
        ):
            transport = httpx.MockTransport(lambda request, status=status: httpx.Response(status))
            with patch(
                "nexus.external_files.httpx.Client",
                side_effect=lambda transport=transport, **kwargs: client_class(
                    **kwargs, transport=transport
                ),
            ):
                response = self.copy(source)
            self.assertEqual(response.json()["error"], code)
            with closing(self.runtime.database()) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM files").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM blobs").fetchone()[0], 0)
        self.assertEqual(self.copy(source).status_code, 201)
        self.assertEqual(state["writes"], 0)

    def test_concurrent_copy_names_are_unique_and_bounded(self):
        source = self.upload()
        self.client.patch(
            f"/api/v1/files/{source}", headers=self.alpha, json={"name": "长" * 195 + ".pptx"}
        )
        with ThreadPoolExecutor(max_workers=3) as executor:
            responses = list(executor.map(lambda _: self.copy(source), range(3)))
        self.assertTrue(all(result.status_code == 201 for result in responses))
        names = [result.json()["name"] for result in responses]
        self.assertEqual(len(set(names)), 3)
        self.assertTrue(all(len(name) <= 200 and name.endswith(".pptx") for name in names))
        self.assertTrue(any(name.endswith("－副本 (3).pptx") for name in names))

    def test_copy_enforces_target_count_and_storage_limits_without_leaking_blobs(self):
        source = self.upload()
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE clients SET max_files=1 WHERE id='alpha'")
        self.assertEqual(self.copy(source).json()["error"], "FILE_QUOTA_EXCEEDED")
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE clients SET max_files=0 WHERE id='alpha'")
        large = self.client.post(
            "/api/v1/files",
            headers=self.beta,
            files={"file": ("large.pptx", pptx("x" * (1024 * 1024)))},
        ).json()["id"]
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE clients SET max_storage_mb=1 WHERE id='alpha'")
        response = self.copy(large, self.administrator())
        self.assertEqual(response.json()["error"], "STORAGE_QUOTA_EXCEEDED")
        with closing(self.runtime.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM files").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM blobs").fetchone()[0], 2)
