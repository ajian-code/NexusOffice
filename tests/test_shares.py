import time
from contextlib import closing
from unittest.mock import patch

from fastapi import HTTPException

from tests.support import ServiceCase, pptx


class ShareTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.admin = self.administrator()
        self.origin = {"Origin": self.runtime.config.app_origin}
        self.file = self.upload()
        self.options = {"audience": "anyone", "mode": "view", "duration": 3600}

    @property
    def path(self):
        return f"/api/v1/files/{self.file}/shares"

    def create(self, owner=None, **options):
        result = self.client.post(
            self.path, headers=owner or self.admin, json=self.options | options
        )
        self.assertEqual(result.status_code, 201, result.text)
        self.link = result.json()
        self.token = self.link["url"].split("#")[1]
        self.item = self.path + "/" + self.link["id"]

    def visit(self, headers=None, **options):
        return self.client.post(
            "/api/v1/shares/open",
            headers=headers or self.origin,
            json={"token": self.token, **options},
        )

    def join(self, headers=None, **options):
        result = self.visit(headers, **options)
        self.assertEqual(result.status_code, 200, result.text)
        ticket = result.json()
        return self.browser(ticket)

    def test_reusable_link_password_and_wopi_permissions(self):
        self.create(password="protect", allowCopy=True)
        self.assertNotIn("protect", str(self.link))
        self.assertEqual(self.visit(password="wrong").status_code, 403)
        one = self.join(password="protect")
        two = self.join(password="protect")
        url = self.wopi(one, self.file)
        info = self.client.get(url).json()
        self.assertFalse(info["UserCanWrite"])
        self.assertFalse(info["DisableCopy"])
        self.assertTrue(info["DisableExport"])
        self.assertNotEqual(
            info["UserId"], self.client.get(self.wopi(two, self.file)).json()["UserId"]
        )
        self.assertEqual(self.client.get("/api/v1/embed/download", headers=one).status_code, 403)
        self.assertGreaterEqual(self.client.get(self.path, headers=one).status_code, 400)
        self.assertGreaterEqual(
            self.client.post(self.path, headers=self.alpha, json=self.options).status_code, 400
        )
        listing = self.client.get(self.path, headers=self.admin).json()
        self.assertEqual(listing["links"], [self.link])

    def test_change_and_revoke_invalidate_sessions_and_unspent_tickets(self):
        self.create(mode="edit", allowDownload=True)
        writer = self.join()
        url = self.wopi(writer, self.file)
        self.assertTrue(self.client.get(url).json()["DisableCopy"])
        self.assertTrue(self.client.get(url).json()["UserCanWrite"])
        pending = self.visit().json()
        changed = self.client.put(self.item, headers=self.admin, json=self.options)
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(changed.json()["url"], self.link["url"])
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.post("/api/v1/embed/exchange", json=pending).status_code, 401)
        viewer = self.join()
        context = self.client.get("/api/v1/embed/context", headers=viewer).json()
        self.assertFalse(context["file"]["canEdit"])
        self.assertEqual(self.client.delete(self.item, headers=self.admin).status_code, 204)
        self.assertEqual(self.visit().status_code, 404)
        self.assertEqual(self.client.get("/api/v1/embed/context", headers=viewer).status_code, 401)

    def test_expiry_and_file_removal(self):
        self.create()
        context = self.client.get("/api/v1/embed/context", headers=self.join()).json()
        self.assertLessEqual(context["expiresAt"], self.link["expiresAt"])
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE share_links SET expires=?", (time.time() - 1,))
        self.assertEqual(self.visit().status_code, 404)
        self.create(duration=0)
        self.assertIsNone(self.link["expiresAt"])
        self.assertEqual(
            self.client.delete(self.path.removesuffix("/shares"), headers=self.admin).status_code,
            204,
        )
        self.assertEqual(self.visit().status_code, 404)

    def nas_login(self, username):
        result = self.client.post(
            "/api/v1/auth/nas",
            headers=self.origin,
            json={"username": username, "password": "test-password"},
        )
        return {**self.origin, "Authorization": "Bearer " + result.json()["token"]}

    def nas_document(self, username):
        headers = self.nas_login(username)
        listing = self.client.get("/api/v1/nas/list", headers=headers).json()
        result = self.client.post(
            "/api/v1/nas/open",
            headers=headers,
            json={"share": listing["share"], "path": "Team/doc.pptx"},
        )
        self.file = result.json()["id"]
        return headers

    def setup_nas(self):
        self.client.put(
            "/api/v1/admin/nas",
            headers=self.admin,
            json={"protocol": "smb", "server": "files", "personalOnly": True},
        )
        self.enterContext(patch("nexus.nas_accounts.browse", return_value=[]))
        return self.enterContext(
            patch(
                "nexus.nas.fetch",
                side_effect=lambda config, path, limit: (pptx(), config["username"] != "reader"),
            )
        )

    def test_nas_link_requires_recipient_acl_and_owner(self):
        fetch = self.setup_nas()
        owner = self.nas_document("author")
        self.create(owner, audience="nas", mode="edit")
        reader = self.nas_document("reader")
        self.assertEqual(self.client.get(self.path, headers=reader).json()["links"], [])
        self.assertEqual(self.client.delete(self.item, headers=reader).status_code, 404)
        self.assertEqual(
            self.client.post(
                self.path, headers=reader, json=self.options | {"mode": "edit"}
            ).status_code,
            403,
        )
        self.assertEqual(self.visit().status_code, 401)
        self.assertEqual(self.visit(self.admin).status_code, 401)
        viewer = self.join(reader)
        self.assertEqual(fetch.call_args.args[0]["username"], "reader")
        self.assertFalse(self.client.get(self.wopi(viewer, self.file)).json()["UserCanWrite"])
        writer = self.join(self.nas_login("writer"))
        self.assertTrue(self.client.get(self.wopi(writer, self.file)).json()["UserCanWrite"])
        fetch.side_effect = HTTPException(403, "NAS_DENIED")
        self.assertEqual(self.visit(reader).status_code, 403)

    def test_personal_public_link_bound_to_login_and_nas_only_link_survives(self):
        self.setup_nas()
        owner = self.nas_document("author")
        self.create(owner, audience="nas", duration=0)
        private = self.token
        self.create(owner, allowDownload=True, duration=0)
        self.assertLessEqual(self.link["expiresAt"], time.time() + 8 * 3600)
        guest = self.join()
        self.assertEqual(self.client.get("/api/v1/embed/download", headers=guest).content, pptx())
        self.assertEqual(self.client.delete("/api/v1/auth/logout", headers=owner).status_code, 204)
        self.assertEqual(self.visit().status_code, 404)
        self.assertEqual(self.client.get("/api/v1/embed/context", headers=guest).status_code, 401)
        self.token = private
        self.join(self.nas_login("reader"))
        self.assertEqual(self.visit().status_code, 401)

    def test_share_writes_to_nas_with_the_correct_identity(self):
        self.setup_nas()
        owner = self.nas_document("author")
        self.create(owner, audience="nas", mode="edit")
        self.assert_nas_write(self.join(self.nas_login("bob")), "bob")

    def test_guest_writes_to_nas_using_owner_session(self):
        self.setup_nas()
        owner = self.nas_document("author")
        self.create(owner, mode="edit")
        self.assert_nas_write(self.join(), "author")

    def assert_nas_write(self, browser, username):
        from nexus import nas

        url = self.wopi(browser, self.file)
        headers = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "shared-room"}
        self.assertEqual(self.client.post(url, headers=headers).status_code, 200)
        headers["X-WOPI-Override"] = "PUT"
        after = pptx("shared edit")
        with patch("nexus.nas.write", return_value=nas.version(after)) as write:
            result = self.client.post(
                url.replace("?", "/contents?"), headers=headers, content=after
            )
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(write.call_args.args[0]["username"], username)
            self.assertEqual(write.call_args.args[0]["path"], "Team/doc.pptx")

    def test_cannot_renew_and_read_only_write_is_rejected(self):
        self.create()
        viewer = self.join()
        context = self.client.get("/api/v1/embed/context", headers=viewer).json()
        renew = self.path.removesuffix("/shares") + "/grants/" + context["grantId"] + "/renew"
        self.assertEqual(self.client.post(renew, headers=self.admin, json={}).status_code, 403)
        url = self.wopi(viewer, self.file)
        result = self.client.post(
            url.replace("?", "/contents?"),
            headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "room"},
            content=pptx("denied"),
        )
        self.assertEqual(result.status_code, 403)

    def test_password_changes_and_failed_save_preserves_existing_access(self):
        self.create(password="first", mode="edit")
        guest = self.join(password="first")
        with patch(
            "nexus.routes.shares.save_departing_editor",
            side_effect=HTTPException(409, "SAVE_UNCONFIRMED"),
        ):
            self.assertEqual(self.client.delete(self.item, headers=self.admin).status_code, 409)
        self.assertEqual(self.client.get("/api/v1/embed/context", headers=guest).status_code, 200)
        result = self.client.put(
            self.item, headers=self.admin, json=self.options | {"password": "second"}
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.visit(password="first").status_code, 403)
        self.join(password="second")
        self.client.put(self.item, headers=self.admin, json=self.options | {"password": ""})
        self.join()

    def test_nas_only_managed_link_requires_configured_nas(self):
        policy = self.options | {"audience": "nas"}
        self.assertEqual(
            self.client.post(self.path, headers=self.admin, json=policy).status_code, 409
        )
        self.setup_nas()
        self.create(audience="nas")
        self.assertEqual(self.visit().status_code, 401)
        self.join(self.nas_login("bob"))
