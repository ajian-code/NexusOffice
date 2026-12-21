"""Regression coverage for grants."""

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch

from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def test_expired_grant_invalidates_wopi_and_corrupt_upload_is_rejected(self):
        response = self.client.post(
            "/api/v1/files", headers=self.alpha, files={"file": ("bad.pptx", b"not zip")}
        )
        self.assertEqual(response.status_code, 422)
        file_id = self.upload()
        grant, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE grants SET expires=? WHERE id=?", (time.time() - 1, grant["id"]))
        self.assertEqual(self.client.get(wopi).status_code, 401)
        self.assertEqual(self.client.get("/api/v1/embed/context", headers=browser).status_code, 401)

    def test_ticket_single_use_atomic_exchange_and_scope(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id)
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(
                executor.map(
                    lambda _: self.client.post("/api/v1/embed/exchange", json=ticket), range(2)
                )
            )
        self.assertEqual(sorted(r.status_code for r in results), [200, 401])
        token = next(r.json()["token"] for r in results if r.status_code == 200)
        browser = {"Authorization": "Bearer " + token}
        self.assertEqual(self.client.get("/api/v1/files", headers=browser).status_code, 401)
        context = self.client.get("/api/v1/embed/context", headers=browser).json()
        self.assertEqual(context["file"]["id"], file_id)
        self.assertEqual(context["mode"], "edit")
        self.assertEqual(
            self.client.get("/api/v1/embed/download", headers=browser).status_code, 403
        )
        headers = self.client.get(f"/embed/{grant['id']}").headers
        self.assertIn("frame-ancestors https://alpha.example;", headers["content-security-policy"])
        self.assertEqual(headers["referrer-policy"], "no-referrer")
        other_id = self.upload(pptx("other"))
        response = self.client.post(
            f"/api/v1/files/{other_id}/grants",
            headers=self.alpha,
            json={
                "mode": "edit",
                "userId": "alice",
                "displayName": "Alice",
                "parentOrigin": "https://beta.example",
            },
        )
        self.assertEqual(response.status_code, 403)

    def test_ticket_cannot_override_a_business_guests_name(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id)
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE grants SET user_name='访客' WHERE id=?", (grant["id"],))
        self.browser({**ticket, "displayName": "Other"})
        rows = self.client.get(f"/api/v1/files/{file_id}/grants", headers=self.alpha).json()
        self.assertEqual(rows[0]["displayName"], "访客")

    def test_ticket_mismatch_and_expiry(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id)
        other, _ = self.grant(file_id)
        self.assertEqual(
            self.client.post(
                "/api/v1/embed/exchange", json={**ticket, "grantId": other["id"]}
            ).status_code,
            401,
        )
        with closing(self.runtime.database()) as db, db:
            db.execute(
                "UPDATE grants SET ticket_expires=? WHERE id=?", (time.time() - 1, grant["id"])
            )
        self.assertEqual(self.client.post("/api/v1/embed/exchange", json=ticket).status_code, 401)

    def test_view_permission_wopi_download_and_revocation(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id, "view", True)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        info = self.client.get(wopi).json()
        self.assertEqual(info["BreadcrumbBrandName"], "nexus office")
        self.assertFalse(info["UserCanWrite"])
        self.assertTrue(info["ReadOnly"])
        self.assertFalse(info["EnableShare"])
        self.assertEqual(
            self.client.post(
                wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "lock"}
            ).status_code,
            403,
        )
        contents = wopi.replace("?", "/contents?")
        self.assertEqual(
            self.client.post(
                contents, headers={"X-WOPI-Override": "PUT"}, content=pptx("modified")
            ).status_code,
            403,
        )
        self.assertEqual(self.client.get("/api/v1/embed/download", headers=browser).content, pptx())
        self.assertEqual(
            self.client.delete(
                f"/api/v1/files/{file_id}/grants/{grant['id']}", headers=self.alpha
            ).status_code,
            204,
        )
        self.assertEqual(self.client.get("/api/v1/embed/context", headers=browser).status_code, 401)
        self.assertEqual(self.client.get(wopi).status_code, 401)
        self.assertEqual(self.client.get(contents).status_code, 401)
        self.assertEqual(
            self.client.post("/api/v1/embed/session", headers=browser).status_code, 401
        )

    def test_renewal_preserves_identity_permissions_and_revocation(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id, "view")
        browser = self.browser(ticket)
        wopi = self.wopi(browser, file_id)
        path = f"/api/v1/files/{file_id}/grants/{grant['id']}/renew"
        self.assertEqual(self.client.post(path, headers=browser, json={}).status_code, 401)
        self.assertEqual(self.client.post(path, headers=self.beta, json={}).status_code, 404)
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE grants SET expires=? WHERE id=?", (time.time() + 60, grant["id"]))
            db.execute("UPDATE sessions SET expires=?", (time.time() + 60,))
        renewed = self.client.post(path, headers=self.alpha, json={"expiresIn": 600})
        self.assertEqual(renewed.status_code, 200)
        self.assertGreater(renewed.json()["expiresAt"], time.time() + 590)
        token = self.client.post("/api/v1/embed/session/refresh", headers=browser).json()
        refreshed = wopi.split("?access_token=")[0] + "?access_token=" + token["accessToken"]
        info = self.client.get(refreshed).json()
        self.assertTrue(info["ReadOnly"])
        self.assertEqual(info["UserFriendlyName"], "Alice")
        self.assertEqual(self.client.get(wopi).status_code, 200)
        with patch("nexus.services.locks.time.time", return_value=time.time() + 61):
            self.assertEqual(self.client.get(wopi).status_code, 200)
            self.assertEqual(self.client.get(refreshed).status_code, 200)
        with patch("nexus.services.locks.time.time", return_value=time.time() + 601):
            self.assertEqual(self.client.get(wopi).status_code, 401)
            self.assertEqual(self.client.get(refreshed).status_code, 401)
        self.client.delete(path.removesuffix("/renew"), headers=self.alpha)
        self.assertEqual(self.client.post(path, headers=self.alpha, json={}).status_code, 401)
        self.assertEqual(self.client.get(refreshed).status_code, 401)
        self.assertEqual(self.client.get(wopi).status_code, 401)
