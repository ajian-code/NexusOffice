"""Regression coverage for clients settings."""

import os
from contextlib import closing
from unittest.mock import patch

from nexus.application.bootstrap import bootstrap_clients
from nexus.services.security import client_config, digest
from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def test_client_input_validation(self):
        admin = self.administrator()
        for client_id, name, origins, code in (
            ("../bad", "test", [], "INVALID_INPUT"),
            ("gamma", "  ", [], "INVALID_INPUT"),
            ("gamma", "test", ["https://gamma.example/path"], "INVALID_INPUT"),
            ("gamma", "test", ["*"], "INVALID_INPUT"),
        ):
            response = self.client.post(
                "/api/v1/admin/clients",
                headers=admin,
                json={
                    "clientId": client_id,
                    "name": name,
                    "origins": origins,
                },
            )
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json(), {"error": code})

    def test_managed_origins_apply_immediately_and_survive_bootstrap(self):
        admin = self.administrator()
        file_id = self.upload()
        new_origin = "https://new-caller.example:8443"
        body = {"name": "服务工作台", "origins": [new_origin], "enabled": True}
        self.assertEqual(
            self.client.patch("/api/v1/admin/clients/alpha", headers=admin, json=body).status_code,
            200,
        )
        bootstrap_clients(self.runtime)
        self.assertEqual(client_config(self.runtime, "alpha")["origins"], [new_origin])
        grant, ticket = self.grant(file_id, origin=new_origin)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        self.assertEqual(self.client.get(wopi).status_code, 200)
        embed_path = "/embed/" + grant["id"]
        self.assertIn(
            f"frame-ancestors {new_origin};",
            self.client.get(embed_path).headers["content-security-policy"],
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/embed/context", headers={**browser, "Origin": new_origin}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/embed/context", headers={**browser, "Origin": "https://unknown.example"}
            ).status_code,
            403,
        )
        body["origins"] = []
        self.assertEqual(
            self.client.patch("/api/v1/admin/clients/alpha", headers=admin, json=body).status_code,
            200,
        )
        self.assertEqual(self.client.get(wopi).status_code, 401)
        self.assertEqual(self.client.get("/api/v1/embed/context", headers=browser).status_code, 401)
        self.assertIn(
            "frame-ancestors 'none';",
            self.client.get(embed_path).headers["content-security-policy"],
        )

    def test_client_creation_hash_only_and_persistent_bootstrap(self):
        admin = self.administrator()
        key = self.new_client(admin)
        self.assertEqual(len(key), 64)
        self.assertRegex(key, r"^[A-Za-z0-9_-]+$")
        headers = {"X-Client-Id": "gamma", "Authorization": "Bearer " + key}
        self.assertEqual(self.client.get("/api/v1/files", headers=headers).status_code, 200)
        workspace = self.workspace("gamma", key)
        self.assertFalse(
            self.client.get("/api/v1/auth/session", headers=workspace).json()["isAdmin"]
        )
        listing = self.client.get("/api/v1/admin/clients", headers=admin)
        self.assertNotIn(key, listing.text)
        self.assertNotIn("key_hash", listing.text)
        self.assertNotIn("apiKey", listing.text)
        with closing(self.runtime.database()) as db:
            row = db.execute("SELECT * FROM clients WHERE id='gamma'").fetchone()
            self.assertEqual(row["key_hash"], digest(key.encode()))
            self.assertNotIn(key, str(dict(row)))
        # A restart must not restore environment keys or overwrite managed records.
        with patch.dict(os.environ, {"API_CLIENTS_JSON": "[]"}):
            bootstrap_clients(self.runtime)
        self.assertEqual(self.client.get("/api/v1/files", headers=headers).status_code, 200)
        duplicate = self.client.post(
            "/api/v1/admin/clients",
            headers=admin,
            json={
                "clientId": "gamma",
                "name": "other",
                "origins": [],
            },
        )
        self.assertEqual(duplicate.status_code, 409)

    def test_rotation_revokes_keys_sessions_grants_and_releases_locks(self):
        admin = self.administrator()
        normal = self.workspace("beta", "b" * 64)
        file_id = self.client.post(
            "/api/v1/files", headers=self.beta, files={"file": ("test.pptx", pptx())}
        ).json()["id"]
        grant = self.client.post(
            f"/api/v1/files/{file_id}/grants",
            headers=self.beta,
            json={
                "mode": "edit",
                "userId": "42",
                "displayName": "王小明",
                "parentOrigin": "https://beta.example",
            },
        ).json()
        browser = self.browser(
            {"grantId": grant["id"], "ticket": grant["url"].split("#ticket=")[1]}
        )
        wopi = self.wopi(browser, file_id)
        self.assertEqual(
            self.client.post(
                wopi,
                headers={
                    "X-WOPI-Override": "LOCK",
                    "X-WOPI-Lock": "test-lock",
                },
            ).status_code,
            200,
        )
        alpha_file = self.upload()
        _, ticket = self.grant(alpha_file)
        alpha_browser = self.browser(ticket)
        blocked = self.client.post("/api/v1/admin/clients/beta/rotate-key", headers=admin)
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(blocked.json()["error"], "CLIENT_IN_USE")
        self.assertEqual(self.client.get(wopi).status_code, 200)
        unlocked = self.client.post(
            wopi, headers={"X-WOPI-Override": "UNLOCK", "X-WOPI-Lock": "test-lock"}
        )
        self.assertEqual(unlocked.status_code, 200)
        rotated = self.client.post("/api/v1/admin/clients/beta/rotate-key", headers=admin)
        self.assertEqual(rotated.status_code, 200)
        new_key = rotated.json()["apiKey"]
        self.assertEqual(self.client.get("/api/v1/files", headers=self.beta).status_code, 401)
        self.assertEqual(self.client.get("/api/v1/files", headers=normal).status_code, 401)
        self.assertEqual(self.client.get("/api/v1/embed/context", headers=browser).status_code, 401)
        self.assertEqual(self.client.get(wopi).status_code, 401)
        with closing(self.runtime.database()) as db:
            self.assertIsNone(
                db.execute("SELECT 1 FROM file_locks WHERE file_id=?", (file_id,)).fetchone()
            )
        self.assertEqual(
            self.client.get("/api/v1/embed/context", headers=alpha_browser).status_code, 200
        )
        new_headers = {"X-Client-Id": "beta", "Authorization": "Bearer " + new_key}
        self.assertEqual(
            self.client.get(f"/api/v1/files/{file_id}", headers=new_headers).status_code, 200
        )
        self.assertEqual(
            self.client.get(f"/api/v1/files/{alpha_file}", headers=new_headers).status_code, 404
        )
        bootstrap_clients(self.runtime)
        self.assertEqual(self.client.get("/api/v1/files", headers=self.beta).status_code, 401)
        self.assertEqual(self.client.get("/api/v1/files", headers=new_headers).status_code, 200)
        # An administrator can rotate its own key and copy the result in the current session.
        self.assertEqual(
            self.client.post("/api/v1/admin/clients/alpha/rotate-key", headers=admin).status_code,
            200,
        )
        self.assertEqual(self.client.get("/api/v1/admin/clients", headers=admin).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/files", headers=self.alpha).status_code, 401)

    def test_disable_reenable_and_origin_changes_revoke_access(self):
        admin = self.administrator()
        file_id = self.upload()
        _, ticket = self.grant(file_id)
        # Use a non-admin client so disabling cannot affect the administrator.
        key = self.new_client(admin)
        headers = {"X-Client-Id": "gamma", "Authorization": "Bearer " + key}
        normal = self.workspace("gamma", key)
        gamma_file = self.client.post(
            "/api/v1/files", headers=headers, files={"file": ("test.pptx", pptx())}
        ).json()["id"]
        grant = self.client.post(
            f"/api/v1/files/{gamma_file}/grants",
            headers=headers,
            json={
                "userId": "alice",
                "displayName": "Alice",
                "mode": "edit",
                "parentOrigin": "https://gamma.example",
            },
        ).json()
        browser = self.browser(
            {"grantId": grant["id"], "ticket": grant["url"].split("#ticket=")[1]}
        )
        wopi = self.wopi(browser, gamma_file)
        body = {"name": "业务平台", "origins": ["https://gamma.example"], "enabled": False}
        self.assertEqual(
            self.client.patch("/api/v1/admin/clients/gamma", headers=admin, json=body).status_code,
            200,
        )
        for request_headers in (headers, normal):
            self.assertEqual(
                self.client.get("/api/v1/files", headers=request_headers).status_code, 401
            )
        self.assertEqual(self.client.get(wopi).status_code, 401)
        self.assertEqual(self.client.get("/api/v1/embed/context", headers=browser).status_code, 401)
        bootstrap_clients(self.runtime)
        self.assertIsNone(client_config(self.runtime, "gamma"))
        body["enabled"] = True
        self.assertEqual(
            self.client.patch("/api/v1/admin/clients/gamma", headers=admin, json=body).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(f"/api/v1/files/{gamma_file}", headers=headers).status_code, 200
        )
        self.assertEqual(self.client.get(wopi).status_code, 401)
        self.assertEqual(self.client.get("/api/v1/files", headers=normal).status_code, 401)
        normal = self.workspace("gamma", key)
        body["origins"] = []
        self.assertEqual(
            self.client.patch("/api/v1/admin/clients/gamma", headers=admin, json=body).status_code,
            200,
        )
        self.assertEqual(self.client.get("/api/v1/files", headers=normal).status_code, 401)
        self.assertEqual(
            self.client.post(
                f"/api/v1/files/{gamma_file}/grants",
                headers=headers,
                json={
                    "mode": "edit",
                    "userId": "alice",
                    "displayName": "Alice",
                    "parentOrigin": "https://gamma.example",
                },
            ).status_code,
            403,
        )
        self.assertEqual(self.client.post("/api/v1/embed/exchange", json=ticket).status_code, 200)
