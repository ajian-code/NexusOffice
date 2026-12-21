"""Regression coverage for authentication."""

import os
import time
from contextlib import closing
from unittest.mock import patch

from nexus.application.bootstrap import bootstrap_clients
from nexus.configuration import GeneralSettings
from nexus.services.security import client_config
from tests.support import ServiceCase


class Tests(ServiceCase):
    def test_settings_admin_boundary_and_general_limits(self):
        path = "/api/v1/admin/settings"
        self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(self.client.get(path, headers=self.alpha).status_code, 403)
        self.assertEqual(self.client.get(path, headers=self.workspace()).status_code, 403)
        admin = self.administrator()
        body = {"maxUploadMB": 1, "grantMinutes": 2, "adminSessionHours": 1}
        self.assertEqual(
            self.client.post(path + "/general", headers=admin, json=body).status_code, 200
        )
        self.assertEqual(
            self.client.get(path, headers=admin).json()["general"],
            GeneralSettings(**body).model_dump(),
        )
        self.assertEqual(self.client.get("/api/v1/config").json(), {"maxUploadBytes": 1024 * 1024})
        self.assertEqual(
            self.client.post(
                "/api/v1/files",
                headers=self.alpha,
                files={"file": ("large.pptx", b"a" * (1024 * 1024 + 1))},
            ).status_code,
            413,
        )
        file_id = self.upload()
        grant, _ = self.grant(file_id)
        self.assertAlmostEqual(grant["expiresAt"] - time.time(), 120, delta=3)
        invalid = {**body, "maxUploadMB": 0}
        self.assertEqual(
            self.client.post(path + "/general", headers=admin, json=invalid).status_code, 422
        )

    def test_admin_password_login_logout_and_default_entry(self):
        page = self.client.get("/")
        self.assertIn("管理员登录", page.text)
        self.assertNotIn("管理访问密钥", page.text)
        self.assertEqual(page.text, self.client.get("/admin").text)
        payload = {"username": "admin", "password": "Admin@123456"}
        self.assertEqual(self.client.post("/api/v1/admin/login", json=payload).status_code, 403)
        headers = {"Origin": self.runtime.config.app_origin}
        for invalid in (
            {"username": "local", "password": payload["password"]},
            {"username": "admin", "password": "wrong-password"},
        ):
            response = self.client.post("/api/v1/admin/login", json=invalid, headers=headers)
            self.assertEqual(response.json(), {"error": "INVALID_CREDENTIALS"})
        response = self.client.post("/api/v1/admin/login", json=payload, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(payload["password"], response.text)
        admin = {**headers, "Authorization": "Bearer " + response.json()["token"]}
        self.assertEqual(
            self.client.get("/api/v1/auth/session", headers=admin).json(),
            {"clientId": "alpha", "username": "admin", "isAdmin": True},
        )
        self.assertEqual(self.client.get("/api/v1/admin/clients", headers=admin).status_code, 200)
        with closing(self.runtime.database()) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM admin_login_failures").fetchone())
            self.assertNotIn(
                payload["password"], str(db.execute("SELECT * FROM workspaces").fetchall())
            )
        self.assertEqual(self.client.delete("/api/v1/auth/logout", headers=admin).status_code, 204)
        self.assertEqual(self.client.get("/api/v1/admin/clients", headers=admin).status_code, 401)

    def test_admin_password_attempt_limit_and_expiry(self):
        headers = {"Origin": self.runtime.config.app_origin}
        payload = {"username": "admin", "password": "wrong-password"}
        for _ in range(10):
            self.assertEqual(
                self.client.post("/api/v1/admin/login", json=payload, headers=headers).status_code,
                401,
            )
        payload["password"] = "Admin@123456"
        self.assertEqual(
            self.client.post("/api/v1/admin/login", json=payload, headers=headers).status_code, 429
        )
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE admin_login_failures SET expires=?", (time.time() - 1,))
        self.assertEqual(
            self.client.post("/api/v1/admin/login", json=payload, headers=headers).status_code, 200
        )

    def test_fresh_service_initializes_without_a_management_key(self):
        with closing(self.runtime.database()) as db, db:
            db.execute("DELETE FROM clients")
        with patch.dict(os.environ, {"API_CLIENTS_JSON": "[]"}):
            bootstrap_clients(self.runtime)
        config = client_config(self.runtime, "alpha")
        self.assertTrue(config["is_admin"])
        self.assertEqual(len(config["key_hash"]), 64)
        self.assertEqual(
            self.client.get("/api/v1/admin/clients", headers=self.administrator()).status_code, 200
        )

    def test_admin_boundary_and_no_privilege_escalation(self):
        admin = self.administrator()
        normal = self.workspace("beta", "b" * 64)
        path = "/api/v1/admin/clients"
        self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(self.client.get(path, headers=self.alpha).status_code, 403)
        legacy_admin = self.workspace()
        self.assertEqual(self.client.get(path, headers=legacy_admin).status_code, 403)
        self.assertFalse(
            self.client.get("/api/v1/auth/session", headers=legacy_admin).json()["isAdmin"]
        )
        for suffix, method, body in (
            ("", "GET", None),
            ("", "POST", {"clientId": "gamma", "name": "test", "origins": []}),
            ("/alpha", "PATCH", {"name": "test", "origins": [], "enabled": True}),
            ("/alpha/rotate-key", "POST", None),
        ):
            self.assertEqual(
                self.client.request(method, path + suffix, headers=normal, json=body).status_code,
                403,
            )
        no_origin = {"Authorization": admin["Authorization"]}
        self.assertEqual(
            self.client.post(
                path,
                headers=no_origin,
                json={
                    "clientId": "gamma",
                    "name": "test",
                    "origins": [],
                },
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch(
                path + "/alpha",
                headers=admin,
                json={
                    "name": "管理员",
                    "origins": [],
                    "enabled": False,
                },
            ).json(),
            {"error": "ADMIN_DISABLE_DENIED"},
        )
        self.assertTrue(self.client.get("/api/v1/auth/session", headers=admin).json()["isAdmin"])
        self.assertFalse(self.client.get("/api/v1/auth/session", headers=normal).json()["isAdmin"])
        self.assertIn(
            "frame-ancestors 'none'", self.client.get("/admin").headers["content-security-policy"]
        )

    def test_workspace_login_never_echoes_key_and_logout(self):
        payload = {"clientId": "alpha", "apiKey": "a" * 64}
        self.assertEqual(self.client.post("/api/v1/auth/login", json=payload).status_code, 403)
        response = self.client.post(
            "/api/v1/auth/login", json=payload, headers={"Origin": self.runtime.config.app_origin}
        )
        self.assertEqual(response.status_code, 200)
        browser = {"Authorization": "Bearer " + response.json()["token"]}
        self.assertEqual(self.client.get("/api/v1/files", headers=browser).status_code, 200)
        self.assertEqual(
            self.client.delete("/api/v1/auth/logout", headers=browser).status_code, 204
        )
        self.assertEqual(self.client.get("/api/v1/files", headers=browser).status_code, 401)
        response = self.client.post(
            "/api/v1/auth/login", json={"clientId": "alpha", "apiKey": "a" * 600}
        )
        self.assertEqual(response.json(), {"error": "INVALID_INPUT"})

    def test_tenant_isolation_and_backend_only_keys(self):
        file_id = self.upload()
        self.assertEqual(self.client.get("/api/v1/files").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/files", headers=self.beta).json(), [])
        for path in ("", "/download", "/grants"):
            self.assertEqual(
                self.client.get(f"/api/v1/files/{file_id}{path}", headers=self.beta).status_code,
                404,
            )
        self.assertEqual(
            self.client.delete(f"/api/v1/files/{file_id}", headers=self.beta).status_code, 404
        )
        headers = {**self.alpha, "Origin": "https://alpha.example"}
        self.assertEqual(self.client.get("/api/v1/files", headers=headers).status_code, 403)
        self.assertEqual(
            self.client.get(
                "/api/v1/files", headers={**self.alpha, "Origin": "https://evil.example"}
            ).status_code,
            403,
        )
