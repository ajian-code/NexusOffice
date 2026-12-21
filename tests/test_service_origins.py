"""Multiple workspace origins keep authentication and WOPI bound to explicit entries."""

import os
from contextlib import closing
from dataclasses import replace
from unittest.mock import patch
from urllib.parse import urlsplit

from nexus.application.config import AppConfig
from nexus.database import initialize_database
from nexus.origins import private_origin
from tests.support import ServiceCase, pptx

PUBLIC = "https://ppt.example.com"
LAN = "http://192.168.101.241:8872"


class Tests(ServiceCase):
    def setUp(self):
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "APP_ORIGIN": PUBLIC,
                    "ALLOW_LAN_ACCESS": "true",
                    "CODE_PUBLIC_URL": "https://editor.example.com",
                },
            )
        )
        super().setUp()

    def login_at(self, origin):
        response = self.client.post(
            "/api/v1/admin/login",
            headers={"Origin": origin, "Host": urlsplit(origin).netloc},
            json={"username": "admin", "password": "Admin@123456"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["access-control-allow-origin"], origin)
        return {
            "Origin": origin,
            "Host": urlsplit(origin).netloc,
            "Authorization": "Bearer " + response.json()["token"],
        }

    def issue(self, file_id, headers, parent=LAN, **options):
        return self.client.post(
            f"/api/v1/files/{file_id}/grants",
            headers=headers,
            json={
                "mode": "edit",
                "userId": "alice",
                "displayName": "Alice",
                "parentOrigin": parent,
                "allowDownload": True,
                **options,
            },
        )

    def exchange_at(self, grant, origin):
        response = self.client.post(
            "/api/v1/embed/exchange",
            headers={"Origin": origin, "Host": urlsplit(origin).netloc},
            json={"grantId": grant["id"], "ticket": grant["url"].split("#ticket=")[1]},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return {
            "Origin": origin,
            "Host": urlsplit(origin).netloc,
            "Authorization": "Bearer " + response.json()["token"],
        }

    def test_single_port_uses_actual_host_for_editor_and_rejects_another_entry(self):
        with patch.dict(os.environ, {"CODE_PUBLIC_URL": "self"}):
            self.runtime.config = replace(
                self.runtime.config, code_public_url=AppConfig.from_environment().code_public_url
            )
        for entry in (LAN, "http://office.local:8080", "http://localhost:19061"):
            auth = self.login_at(entry)
            grant = self.issue(self.upload(), auth, entry).json()
            self.assertTrue(grant["url"].startswith(entry + "/embed/"))
            browser = self.exchange_at(grant, entry)
            wrong = {**browser, "Host": "other.local:8080", "Origin": "http://other.local:8080"}
            self.assertEqual(
                self.client.post("/api/v1/embed/session", headers=wrong).status_code, 403
            )
            result = self.client.post("/api/v1/embed/session", headers=browser)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()["editorOrigin"], entry)
            self.assertTrue(result.json()["editorUrl"].startswith(entry + "/"))
            self.assertIn("form-action 'self'", result.headers["content-security-policy"])
        mismatch = {"Host": "office.local", "Origin": PUBLIC, "X-Forwarded-Host": "ppt.example.com"}
        self.assertEqual(
            self.client.post(
                "/api/v1/admin/login",
                headers=mismatch,
                json={"username": "admin", "password": "Admin@123456"},
            ).status_code,
            403,
        )
        backend = {**self.alpha, "Host": "office.local:8080"}
        grant = self.issue(self.upload(), backend, "https://alpha.example").json()
        self.assertTrue(grant["url"].startswith("http://office.local:8080/embed/"))

    def test_public_and_lan_login_settings_and_logout(self):
        for origin in (PUBLIC, LAN):
            with self.subTest(origin=origin):
                auth = self.login_at(origin)
                self.assertEqual(self.client.get("/api/v1/files", headers=auth).status_code, 200)
                response = self.client.post(
                    "/api/v1/admin/settings/general",
                    headers=auth,
                    json={"grantMinutes": 120},
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    self.client.delete("/api/v1/auth/logout", headers=auth).status_code, 204
                )
                self.assertEqual(
                    self.client.get("/api/v1/auth/session", headers=auth).status_code, 401
                )
        response = self.client.post(
            "/api/v1/auth/login",
            headers={"Origin": LAN, "Host": urlsplit(LAN).netloc},
            json={"clientId": "alpha", "apiKey": "a" * 64},
        )
        self.assertEqual(response.status_code, 200)

    def test_unknown_origins_and_proxy_headers_cannot_bypass_login(self):
        for value in ("https://evil.example", "null", "https://alpha.example", LAN + ".evil"):
            response = self.client.post(
                "/api/v1/admin/login",
                headers={
                    "Origin": value,
                    "Host": "ppt.example.com",
                    "X-Forwarded-Host": "ppt.example.com",
                    "X-Forwarded-Proto": "https",
                },
                json={"username": "admin", "password": "Admin@123456"},
            )
            self.assertEqual(response.status_code, 403)
            self.assertNotIn("access-control-allow-origin", response.headers)
        response = self.client.options(
            "/api/v1/admin/login",
            headers={
                "Origin": LAN,
                "Host": urlsplit(LAN).netloc,
                "Access-Control-Request-Method": "POST",
            },
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.headers["access-control-allow-origin"], LAN)

    def test_each_grant_keeps_its_origin_through_save_renewal_and_reconnect(self):
        file_id = self.upload()
        sessions = []
        for origin in (LAN, PUBLIC):
            auth = self.login_at(origin)
            response = self.issue(file_id, auth, origin)
            self.assertEqual(response.status_code, 201, response.text)
            grant = response.json()
            self.assertTrue(grant["url"].startswith(origin + "/embed/"))
            browser = self.exchange_at(grant, origin)
            wopi = self.wopi(browser, file_id)
            info = self.client.get(wopi)
            self.assertEqual(urlsplit(info.json()["PostMessageOrigin"]).geturl(), origin)
            sessions.append((auth, grant, browser, wopi))
        auth, grant, browser, wopi = sessions[0]
        self.assertEqual(
            self.client.post(
                wopi,
                headers={
                    "X-WOPI-Override": "LOCK",
                    "X-WOPI-Lock": "dual-origin",
                },
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                wopi.replace("?", "/contents?"),
                headers={
                    "X-WOPI-Override": "PUT",
                    "X-WOPI-Lock": "dual-origin",
                },
                content=pptx("LAN edit"),
            ).status_code,
            200,
        )
        for auth, grant, browser, wopi in sessions:
            self.assertEqual(
                self.client.get(
                    "/api/v1/embed/download",
                    headers=browser,
                ).content,
                pptx("LAN edit"),
            )
            self.assertEqual(
                self.client.post(
                    f"/api/v1/files/{file_id}/grants/{grant['id']}/renew",
                    headers=auth,
                    json={"expiresIn": 14400},
                ).status_code,
                200,
            )
            refreshed = self.client.post("/api/v1/embed/session/refresh", headers=browser)
            self.assertEqual(refreshed.status_code, 200)
            refreshed_url = wopi.split("?")[0] + "?access_token=" + refreshed.json()["accessToken"]
            self.assertEqual(
                urlsplit(self.client.get(refreshed_url).json()["PostMessageOrigin"]).geturl(),
                browser["Origin"],
            )
            self.assertEqual(
                self.client.delete("/api/v1/embed/session", headers=browser).status_code, 204
            )
            reopened = self.wopi(browser, file_id)
            self.assertEqual(
                urlsplit(self.client.get(reopened).json()["PostMessageOrigin"]).geturl(),
                browser["Origin"],
            )

    def test_backend_chooses_link_origin_separately_from_parent_and_request_host(self):
        file_id = self.upload()
        headers = {**self.alpha, "Host": "untrusted.example", "X-Forwarded-Host": "evil.example"}
        default = self.issue(file_id, headers, "https://alpha.example")
        self.assertEqual(default.status_code, 201)
        self.assertTrue(default.json()["url"].startswith(PUBLIC + "/embed/"))
        response = self.issue(file_id, headers, "https://alpha.example", serviceOrigin=LAN)
        self.assertEqual(response.status_code, 201)
        grant = response.json()
        self.assertTrue(grant["url"].startswith(LAN + "/embed/"))
        browser = self.exchange_at(grant, LAN)
        self.assertEqual(
            self.client.get("/api/v1/embed/context", headers=browser).json()["parentOrigin"],
            "https://alpha.example",
        )
        self.assertEqual(
            urlsplit(
                self.client.get(self.wopi(browser, file_id)).json()["PostMessageOrigin"]
            ).geturl(),
            LAN,
        )
        for parent, selected in (
            ("https://evil.example", LAN),
            ("https://alpha.example", "http://evil.example"),
        ):
            self.assertEqual(
                self.issue(file_id, self.alpha, parent, serviceOrigin=selected).status_code, 403
            )
        auth = self.login_at(LAN)
        self.assertEqual(self.issue(file_id, auth, LAN, serviceOrigin=PUBLIC).status_code, 403)

    def test_wrong_entry_cannot_consume_ticket_or_move_active_grant(self):
        file_id = self.upload()
        grant = self.issue(file_id, self.alpha, "https://alpha.example", serviceOrigin=LAN).json()
        ticket = {"grantId": grant["id"], "ticket": grant["url"].split("#ticket=")[1]}
        self.assertEqual(
            self.client.post(
                "/api/v1/embed/exchange",
                headers={"Origin": PUBLIC},
                json=ticket,
            ).status_code,
            403,
        )
        browser = self.exchange_at(grant, LAN)
        self.assertEqual(
            self.client.post(
                "/api/v1/embed/session",
                headers={**browser, "Origin": PUBLIC},
            ).status_code,
            403,
        )
        self.assertEqual(
            urlsplit(
                self.client.get(self.wopi(browser, file_id)).json()["PostMessageOrigin"]
            ).geturl(),
            LAN,
        )

    def test_disabling_lan_disables_existing_private_grants(self):
        file_id = self.upload()
        grant = self.issue(file_id, self.alpha, "https://alpha.example", serviceOrigin=LAN).json()
        browser = self.exchange_at(grant, LAN)
        wopi = self.wopi(browser, file_id)
        self.runtime.config = replace(self.runtime.config, allow_lan_access=False)
        self.assertEqual(self.client.get(wopi).status_code, 403)
        self.assertEqual(
            self.client.post(
                f"/api/v1/files/{file_id}/grants/{grant['id']}/renew",
                headers=self.alpha,
                json={},
            ).status_code,
            403,
        )
        self.assertEqual(self.client.get("/api/v1/embed/context", headers=browser).status_code, 403)

    def test_existing_grants_migrate_without_losing_tickets_or_files(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id)
        with closing(self.runtime.database()) as db, db:
            db.execute("ALTER TABLE grants DROP COLUMN service_origin")
        initialize_database(self.runtime.config.data)
        initialize_database(self.runtime.config.data)
        browser = self.browser(ticket)
        self.assertEqual(
            self.client.get(self.wopi(browser, file_id)).json()["PostMessageOrigin"], PUBLIC
        )
        self.assertEqual(
            self.client.get(f"/api/v1/files/{file_id}/download", headers=self.alpha).content, pptx()
        )

    def test_default_lan_support_accepts_new_ip_without_configuration(self):
        for value in ("http://10.1.2.3:8872", "http://172.16.2.9:8872", LAN):
            auth = self.login_at(value)
            response = self.issue(self.upload(), auth, value)
            self.assertEqual(response.status_code, 201)
            self.assertTrue(response.json()["url"].startswith(value + "/embed/"))
        with patch.dict(os.environ, {"ALLOW_LAN_ACCESS": "true"}):
            self.assertTrue(AppConfig.from_environment().allow_lan_access)
        with patch.dict(os.environ, {"ALLOW_LAN_ACCESS": "invalid"}):
            with self.assertRaises(RuntimeError):
                AppConfig.from_environment()

    def test_private_origins_require_matching_host_and_port(self):
        for host in ("ppt.example.com", "192.168.101.241:80", "10.0.0.1:8872"):
            response = self.client.post(
                "/api/v1/admin/login",
                headers={"Origin": LAN, "Host": host, "X-Forwarded-Host": urlsplit(LAN).netloc},
                json={"username": "admin", "password": "Admin@123456"},
            )
            self.assertEqual(response.status_code, 403)
        for value in ("http://127.0.0.1:8872", "http://localhost:8872", LAN, "https://[fd00::1]"):
            self.assertTrue(private_origin(value), value)
        for value in (
            "http://8.8.8.8",
            "http://0.0.0.0",
            "http://192.0.2.1",
            "http://172.32.0.1",
            "http://192.168.1.1.evil.example",
            "http://router.local",
            "http://[::]",
            "*",
            LAN + "/workspace",
            "http://user:password@192.168.1.1",
        ):
            self.assertFalse(private_origin(value), value)
