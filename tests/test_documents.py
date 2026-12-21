"""Regression coverage for documents."""

import os
import subprocess
import sys
from contextlib import closing

from tests.support import PROJECT, ServiceCase, pptx


class Tests(ServiceCase):
    def test_restore_rejects_stale_revision_even_if_content_returns_to_same_hash(self):
        file_id = self.upload()
        path = f"/api/v1/files/{file_id}"
        original = self.client.get(path + "/versions", headers=self.alpha).json()[0]
        restore = path + f"/versions/{original['id']}/restore"
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE files SET save_count=save_count+2 WHERE id=?", (file_id,))
        result = self.client.post(
            restore,
            headers=self.alpha,
            json={"expectedRevision": original["currentRevision"]},
        )
        self.assertEqual(result.status_code, 409)
        self.assertEqual(result.json()["error"], "FILE_VERSION_CONFLICT")
        self.assertEqual(self.client.post(restore, headers=self.alpha).status_code, 422)
        self.assertEqual(self.client.get(path + "/download", headers=self.alpha).content, pptx())

    def test_restart_preserves_new_layout_history_without_duplicating_records(self):
        file_id = self.upload()
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "from nexus.application.runtime import Runtime; "
                    "from nexus.application.config import "
                    "AppConfig; Runtime(AppConfig.from_environment()).start()"
                ),
            ],
            cwd=PROJECT,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        with closing(self.runtime.database()) as db:
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM file_versions WHERE file_id=?", (file_id,)
                ).fetchone()[0],
                1,
            )

    def test_history_retention_restore_and_recycle_bin(self):
        file_id = self.upload()
        _, ticket = self.grant(file_id)
        wopi = self.wopi(self.browser(ticket), file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "shared"})
        contents = wopi.replace("?", "/contents?")
        with closing(self.runtime.database()) as db, db:
            self.runtime.preferences.set_setting(db, "general", {"versionRetention": 3})
        for text in ("one", "two", "three"):
            self.assertEqual(
                self.client.post(
                    contents,
                    content=pptx(text),
                    headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "shared"},
                ).status_code,
                200,
            )
        path = f"/api/v1/files/{file_id}"
        history = self.client.get(path + "/versions", headers=self.alpha).json()
        self.assertEqual(len(history), 3)
        self.assertEqual(history[-1]["source"], "original")
        self.assertTrue(history[0]["current"])
        self.assertEqual(history[0]["displayName"], "Alice")
        restore = path + f"/versions/{history[-1]['id']}/restore"
        self.assertEqual(
            self.client.post(
                restore,
                headers=self.alpha,
                json={"expectedRevision": history[0]["currentRevision"]},
            ).status_code,
            409,
        )
        self.assertEqual(self.client.get(path + "/versions", headers=self.beta).status_code, 404)
        with closing(self.runtime.database()) as db, db:
            db.execute("DELETE FROM sessions")
        self.assertEqual(
            self.client.post(
                restore,
                headers=self.alpha,
                json={"expectedRevision": history[0]["currentRevision"]},
            ).status_code,
            200,
        )
        self.assertEqual(self.client.get(path + "/download", headers=self.alpha).content, pptx())
        self.assertEqual(self.client.delete(path + "/purge", headers=self.alpha).status_code, 409)
        self.client.delete(path, headers=self.alpha)
        self.assertEqual(self.client.get(path, headers=self.alpha).status_code, 404)
        self.assertEqual(
            len(self.client.get("/api/v1/files?deleted=true", headers=self.alpha).json()), 1
        )
        self.assertEqual(self.client.post(path + "/restore", headers=self.beta).status_code, 404)
        self.assertEqual(self.client.post(path + "/restore", headers=self.alpha).status_code, 200)
        self.assertEqual(self.client.get(wopi).status_code, 401)
        self.client.delete(path, headers=self.alpha)
        self.assertEqual(self.client.delete(path + "/purge", headers=self.alpha).status_code, 204)
        self.assertEqual(len(list((self.runtime.config.data / "documents").rglob("*.pptx"))), 0)

    def test_recent_files_require_admin_and_ignore_trash_and_unknown_ids(self):
        first = self.upload()
        second = self.upload(pptx("second"))
        admin = self.administrator()
        path = "/api/v1/admin/recent"
        ids = [second, "0" * 32, first]
        self.assertIn(self.client.post(path, headers=self.alpha, json=ids).status_code, (401, 403))
        files = self.client.post(path, headers=admin, json=ids).json()
        self.assertEqual([row["id"] for row in files], [second, first])
        self.client.delete(f"/api/v1/files/{second}", headers=self.alpha)
        files = self.client.post(path, headers=admin, json=ids).json()
        self.assertEqual([row["id"] for row in files], [first])

    def test_admin_workspace_cross_tenant_files_and_normal_isolation(self):
        local_id = self.upload()
        content = pptx("another caller")
        uploaded = self.client.post(
            "/api/v1/files",
            headers=self.beta,
            files={"file": ("caller.pptx", content)},
        )
        self.assertEqual(uploaded.status_code, 201)
        file_id = uploaded.json()["id"]
        path = f"/api/v1/files/{file_id}"
        admin = self.administrator()
        files = self.client.get("/api/v1/files", headers=admin).json()
        self.assertEqual({file["id"] for file in files}, {local_id, file_id})
        self.assertEqual({file["clientId"] for file in files}, {"alpha", "beta"})
        self.assertTrue(all(file["clientName"] for file in files))
        body = {
            "mode": "view",
            "userId": "admin-preview",
            "displayName": "Admin",
            "parentOrigin": self.runtime.config.app_origin,
            "allowDownload": True,
        }
        for credentials in (self.alpha, self.workspace()):
            self.assertEqual(len(self.client.get("/api/v1/files", headers=credentials).json()), 1)
            for suffix in ("", "/download", "/grants"):
                self.assertEqual(
                    self.client.get(path + suffix, headers=credentials).status_code, 404
                )
            self.assertEqual(
                self.client.post(path + "/grants", headers=credentials, json=body).status_code, 404
            )
            self.assertEqual(self.client.delete(path, headers=credentials).status_code, 404)
        self.assertEqual(self.client.get(path, headers=admin).json()["clientId"], "beta")
        self.assertEqual(self.client.get(path + "/download", headers=admin).content, content)
        for mode in ("view", "edit"):
            response = self.client.post(
                path + "/grants", headers=admin, json={**body, "mode": mode}
            )
            self.assertEqual(response.status_code, 201)
            grant = response.json()
            browser = self.browser(
                {"grantId": grant["id"], "ticket": grant["url"].split("#ticket=")[1]}
            )
            context = self.client.get("/api/v1/embed/context", headers=browser).json()
            self.assertEqual(context["file"]["id"], file_id)
            wopi = self.wopi(browser, file_id)
            info = self.client.get(wopi).json()
            self.assertEqual(info["UserCanWrite"], mode == "edit")
            self.assertFalse(info["HideSaveOption"])
            self.assertEqual(self.client.get(wopi.replace("?", "/contents?")).content, content)
            grants = self.client.get(path + "/grants", headers=admin).json()
            self.assertEqual([item["id"] for item in grants if not item["revoked"]], [grant["id"]])
            self.assertEqual(
                self.client.delete(path + "/grants/" + grant["id"], headers=admin).status_code, 204
            )
            self.assertEqual(self.client.get(wopi).status_code, 401)
        self.assertEqual(self.client.delete(path, headers=admin).status_code, 204)
        self.assertEqual(self.client.get("/api/v1/files", headers=self.beta).json(), [])

    def test_document_pagination_filters_and_rename_boundaries(self):
        first, second = self.upload(), self.upload(pptx("different"))
        self.assertEqual(
            self.client.patch(
                f"/api/v1/files/{first}", headers=self.alpha, json={"name": "A report.pptx"}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/v1/files/{first}", headers=self.beta, json={"name": "other.pptx"}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/v1/files/{first}", headers=self.alpha, json={"name": "../bad.pptx"}
            ).status_code,
            422,
        )
        result = self.client.get(
            "/api/v1/files?page=1&pageSize=1&sort=name", headers=self.alpha
        ).json()
        self.assertEqual((result["total"], result["items"][0]["id"]), (2, first))
        result = self.client.get(
            "/api/v1/files?page=2&pageSize=1&sort=name", headers=self.alpha
        ).json()
        self.assertEqual(result["items"][0]["id"], second)
        self.assertEqual(
            self.client.get("/api/v1/files?page=1&search=A%20report", headers=self.alpha).json()[
                "total"
            ],
            1,
        )
        self.assertEqual(
            self.client.get("/api/v1/files?page=1&clientId=alpha", headers=self.beta).json()[
                "total"
            ],
            0,
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/files?page=1&clientId=alpha", headers=self.administrator()
            ).json()["total"],
            2,
        )
        self.assertEqual(
            self.client.get("/api/v1/files?page=0", headers=self.alpha).status_code, 422
        )
