from contextlib import closing
from unittest.mock import patch

from fastapi import HTTPException

from nexus import nas, nas_accounts, nas_files
from tests.support import ServiceCase, pptx

API = "/api/v1"


class NasLoginTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.admin = self.administrator()
        self.origin = {"Origin": self.runtime.config.app_origin}
        self.setup = {"protocol": "smb", "server": "files", "personalOnly": True}
        response = self.client.put(API + "/admin/nas", headers=self.admin, json=self.setup)
        self.assertEqual(response.status_code, 200)
        self.data = pptx("before")
        self.after = pptx("after")
        self.browse = self.enterContext(patch("nexus.nas_accounts.browse", return_value=[]))
        self.enterContext(
            patch(
                "nexus.nas.fetch",
                side_effect=lambda config, path, limit: (self.data, config["username"] != "reader"),
            )
        )

    def login(self, name):
        response = self.client.post(
            API + "/auth/nas",
            json={"username": name, "password": "test-secret-123"},
            headers=self.origin,
        )
        self.assertEqual(response.status_code, 200)
        return {**self.origin, "Authorization": "Bearer " + response.json()["token"]}

    def document(self, name, path="Team/doc.pptx"):
        headers = self.login(name)
        listing = self.client.get(API + "/nas/list", headers=headers)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(self.browse.call_args.args[0]["username"], name)
        response = self.client.post(
            API + "/nas/open",
            json={"share": listing.json()["share"], "path": path},
            headers=headers,
        )
        self.assertEqual(response.status_code, 200)
        file = response.json()
        return headers, file, {"Authorization": "Bearer " + file["access"]["token"]}

    def test_login_is_limited_to_nas_and_logout_revokes_grants(self):
        self.browse.side_effect = HTTPException(403, "NAS_LOGIN")
        denied = self.client.post(
            API + "/auth/nas",
            headers=self.origin,
            json={"username": "alice", "password": "incorrect"},
        )
        self.assertEqual(denied.status_code, 403)
        self.browse.side_effect = None
        headers, file, browser = self.document("alice")
        with closing(self.runtime.database()) as db:
            saved = db.execute(
                "SELECT nas_credentials FROM workspaces WHERE nas_credentials IS NOT NULL"
            ).fetchall()
            self.assertEqual(len(saved), 1)
            self.assertNotIn("test-secret-123", saved[0][0])
        session = self.client.get(API + "/auth/session", headers=headers).json()
        self.assertEqual(session, {"nasOnly": True, "isAdmin": False, "username": "alice"})
        for path in ["/admin/nas", "/files", "/files/" + file["id"]]:
            self.assertIn(self.client.get(API + path, headers=headers).status_code, (401, 403))
        self.assertIn(
            self.client.get(API + "/nas/list", headers=self.admin).status_code, (401, 403)
        )
        self.assertEqual(
            self.client.get(API + "/embed/download", headers=browser).content, self.data
        )
        self.assertEqual(self.client.delete(API + "/auth/logout", headers=headers).status_code, 204)
        self.assertEqual(self.client.get(API + "/nas/list", headers=headers).status_code, 401)
        self.assertGreaterEqual(
            self.client.get(API + "/embed/download", headers=browser).status_code, 400
        )
        with closing(self.runtime.database()) as db:
            self.assertIsNone(
                db.execute("SELECT 1 FROM workspaces WHERE nas_credentials IS NOT NULL").fetchone()
            )

    def test_participants_share_document_but_not_write_permission(self):
        headers, file, browser = self.document("alice")
        _, read_only, viewer = self.document("reader")
        self.assertEqual(file["id"], read_only["id"])
        self.assertEqual(file["access"]["mode"], "edit")
        self.assertEqual(read_only["access"]["mode"], "view")
        wopi = self.wopi(browser, file["id"])
        view = self.wopi(viewer, file["id"])
        self.assertEqual(self.client.delete(API + "/auth/logout", headers=headers).status_code, 409)
        self.assertFalse(self.client.get(view).json()["UserCanWrite"])
        self.lock_file(wopi)
        with patch("nexus.nas.write", return_value=nas.version(self.after)) as write:
            self.assertGreaterEqual(self.put_file(view).status_code, 400)
            write.assert_not_called()
            self.assertEqual(self.put_file(wopi).status_code, 200)
            self.assertEqual(write.call_args.args[0]["username"], "alice")

    def lock_file(self, wopi):
        headers = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "room"}
        self.assertEqual(self.client.post(wopi, headers=headers).status_code, 200)

    def put_file(self, wopi):
        return self.client.post(
            wopi.replace("?", "/contents?"),
            headers={"X-WOPI-Override": "PUT", "X-WOPI-Lock": "room"},
            content=self.after,
        )

    def test_revoked_writer_stops_merged_write_and_recovery_is_private(self):
        _, file, browser = self.document("alice")
        _, second, peer = self.document("bob")
        self.assertEqual(file["id"], second["id"])
        wopi = self.wopi(browser, file["id"])
        other = self.wopi(peer, file["id"])
        self.lock_file(wopi)
        with patch("nexus.nas_shares.access") as access, patch("nexus.nas.write") as write:
            access.return_value.__enter__.return_value.writable.return_value = False
            self.assertGreaterEqual(self.put_file(wopi).status_code, 400)
            write.assert_not_called()
            self.assertEqual(access.call_args.args[0]["username"], "bob")
        url = API + "/embed/recovery/download"
        self.assertEqual(self.client.get(url, headers=browser).content, self.after)
        self.assertGreaterEqual(self.client.get(url, headers=peer).status_code, 400)
        result = self.client.delete(API + "/embed/session?discardPending=true", headers=browser)
        self.assertEqual(result.status_code, 204)
        self.assertEqual([self.client.get(p).status_code for p in (wopi, other)], [401, 200])

    def configure_team(self):
        body = {
            "protocol": "smb",
            "server": "files",
            "folder": "Team",
            "username": "service",
            "password": "shared-test",
        }
        with patch("nexus.nas.listing", return_value=[]):
            saved = self.client.put(API + "/admin/nas", json=body, headers=self.admin)
        self.assertEqual(saved.status_code, 200)
        return saved.json()["share"]

    def test_write_outside_admin_folder_keeps_personal_path(self):
        self.configure_team()
        _, other, access = self.document("bob", "Design/doc.pptx")
        self.assertNotEqual(other["id"], self.document("alice", "Team/doc.pptx")[1]["id"])
        self.assertEqual(
            self.client.get(API + "/embed/download", headers=access).content, self.data
        )
        wopi = self.wopi(access, other["id"])
        self.lock_file(wopi)
        with patch("nexus.nas.write", return_value=nas.version(self.after)) as write:
            self.assertEqual(self.put_file(wopi).status_code, 200)
            dest = write.call_args.args[0]
            self.assertEqual(
                (dest["folder"], dest["path"], dest["username"]), ("", "Design/doc.pptx", "bob")
            )

    def test_configured_folder_uses_personal_credentials_and_change_revokes_login(self):
        share = self.configure_team()
        headers, file, browser = self.document("alice", "Team/doc.pptx")
        config = self.browse.call_args.args[0]
        self.assertEqual(
            (config["folder"], config["username"], config["password"]),
            ("", "alice", "test-secret-123"),
        )
        root = self.client.get(API + "/nas/list", headers=headers).json()
        self.assertEqual(root["root"], "NAS")
        admin_file = self.client.post(
            API + "/admin/nas/open",
            headers=self.admin,
            json={"path": "doc.pptx", "share": share},
        )
        self.assertEqual(admin_file.json()["id"], file["id"])
        with closing(self.runtime.database()) as db:
            grant = db.execute("SELECT id FROM grants WHERE file_id=?", (file["id"],)).fetchone()[0]
        result = self.client.post(
            f"{API}/files/{file['id']}/grants/{grant}/renew", headers=self.admin, json={}
        )
        self.assertEqual(result.status_code, 403)
        reset = self.client.put(API + "/admin/nas", json=self.setup, headers=self.admin)
        self.assertEqual(reset.status_code, 200)
        self.assertEqual(self.client.get(API + "/nas/list", headers=headers).status_code, 401)
        self.assertGreaterEqual(
            self.client.get(API + "/embed/download", headers=browser).status_code, 400
        )

    def test_virtual_home_is_per_user(self):
        _, first, _ = self.document("alice", "home/doc.pptx")
        _, second, _ = self.document("bob", "home/doc.pptx")
        self.assertNotEqual(first["id"], second["id"])

    def test_webdav_requires_explicit_write_privilege(self):
        for privilege in ("write-content", "read"):
            body = f"""<multistatus xmlns="DAV:"><response><propstat>
              <prop><current-user-privilege-set><privilege><{privilege}/></privilege>
              </current-user-privilege-set></prop><status>HTTP/1.1 200 OK</status>
              </propstat></response></multistatus>"""
            with patch("nexus.nas.request", return_value=(body.encode(), {})):
                self.assertEqual(
                    nas_accounts.dav_writable({}, "doc.pptx"), privilege == "write-content"
                )

    def test_file_changes_blocked_during_edit_or_pending_save(self):
        headers, file, browser = self.document("alice")
        edit = self.wopi(browser, file["id"])
        self.lock_file(edit)
        peer = self.login("bob")
        share = self.client.get(API + "/nas/list", headers=peer).json()["share"]
        item = {"share": share, "path": "Team/doc.pptx", "name": "renamed.pptx"}
        with patch("nexus.nas_files.change") as change:
            for action in ("rename", "delete"):
                r = self.client.post(API + "/nas/" + action, json=item, headers=peer)
                self.assertEqual(r.status_code, 409)
                self.assertEqual(r.json()["error"], "FILE_IN_USE")
            change.assert_not_called()
        _, second, _ = self.document("bob", "Team/other.pptx")
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE files SET save_error='NAS_CONFLICT' WHERE id=?", (second["id"],))
        item["path"] = "Team/other.pptx"
        with patch("nexus.nas_files.change") as change:
            r = self.client.post(API + "/nas/delete", headers=peer, json=item)
            self.assertEqual(r.status_code, 409)
            change.assert_not_called()
        self.assertEqual(self.client.get(API + "/nas/list", headers=headers).status_code, 200)

    def test_upload_download_and_rename_use_the_current_folder(self):
        self.configure_team()
        headers = self.login("bob")
        share = self.client.get(API + "/nas/list", headers=headers).json()["share"]
        args = {"path": "Design/演示", "share": share}
        with patch("nexus.nas_files.upload") as write:
            response = self.client.post(
                API + "/nas/upload",
                headers=headers,
                params=args,
                files={"file": ("封面.pptx", self.data)},
            )
            self.assertEqual(response.status_code, 201)
            config, path, data = write.call_args.args
            self.assertEqual(
                (config["username"], config["folder"], path, data),
                ("bob", "", "Design/演示/封面.pptx", self.data),
            )
        item = {"share": share, "path": path}
        self.assertEqual(
            self.client.post(API + "/nas/download", headers=headers, json=item).content, self.data
        )
        with patch("nexus.nas_files.change") as change:
            response = self.client.post(
                API + "/nas/rename", headers=headers, json={**item, "name": "../错.pptx"}
            )
            self.assertEqual(response.status_code, 422)
            response = self.client.post(
                API + "/nas/delete", headers=headers, json={**item, "path": "Team/../a.pptx"}
            )
            self.assertEqual(response.status_code, 422)
            change.assert_not_called()
            response = self.client.post(
                API + "/nas/rename", headers=headers, json={**item, "name": "标题.pptx"}
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(change.call_args.args, (config, path, "标题.pptx"))
        self.assertIn(
            self.client.post(API + "/admin/nas/download", json=item, headers=headers).status_code,
            (401, 403),
        )

    def test_webdav_file_changes_are_conditional_and_skip_collections(self):
        config = {"server": "https://example.test", "folder": "team", "protocol": "webdav"}
        props = b"""<multistatus xmlns="DAV:"><response><propstat><prop><resourcetype/>
            <getetag>"abc"</getetag></prop><status>HTTP/1.1 200 OK</status></propstat>
            </response></multistatus>"""
        with patch("nexus.nas.request", return_value=(props, "")) as request:
            nas_files.change(config, "docs/source.docx", "a b.docx")
            self.assertEqual(request.call_args.args[1], "MOVE")
            self.assertEqual(
                request.call_args.kwargs["headers"],
                {
                    "Overwrite": "F",
                    "If-Match": '"abc"',
                    "Destination": "https://example.test/team/docs/a%20b.docx",
                },
            )
            nas_files.change(config, "docs/source.docx", None)
            self.assertEqual(request.call_args.args[1], "DELETE")
            self.assertEqual(request.call_args.kwargs["headers"], {"If-Match": '"abc"'})
            request.return_value = (
                props.replace(b"<resourcetype/>", b"<resourcetype><collection/></resourcetype>"),
                "",
            )
            with self.assertRaises(HTTPException):
                nas_files.change(config, "folder.docx", None)
            self.assertEqual(request.call_args.args[1], "PROPFIND")

    def test_other_files_allow_download_but_not_edit_or_delete(self):
        headers = self.login("alice")
        share = self.client.get(API + "/nas/list", headers=headers).json()["share"]
        item = {"share": share, "path": "Team/合同.pdf"}
        response = self.client.post(API + "/nas/download", headers=headers, json=item)
        self.assertEqual(response.content, self.data)
        self.assertTrue(response.headers["content-disposition"].startswith("attachment;"))
        for op in ("open", "delete", "rename"):
            response = self.client.post(
                API + "/nas/" + op, headers=headers, json={**item, "name": "a.pdf"}
            )
            self.assertEqual(response.status_code, 422)
        for name in ("../合同.pdf", "a/b.txt", ".office-test.tmp", "~$cache.docx"):
            response = self.client.post(
                API + "/nas/archive",
                headers=headers,
                json={"share": share, "path": "Team", "names": [name]},
            )
            self.assertEqual(response.status_code, 422)
        with closing(self.runtime.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM files").fetchone()[0], 0)

    def test_mixed_uploads_keep_names_bytes_and_account_in_nested_directory(self):
        headers = self.login("alice")
        share = self.client.get(API + "/nas/list", headers=headers).json()["share"]
        path = "Team/项目交付/附件"
        with patch("nexus.nas_files.upload") as upload:
            batch = [("单据.pdf", b"pdf"), ("README", b""), ("a.bin", b"\x00")]
            for name, data in batch:
                result = self.client.post(
                    API + "/nas/upload",
                    headers=headers,
                    params={"share": share, "path": path},
                    files={"file": (name, data)},
                )
                self.assertEqual(result.status_code, 201)
                config, target, actual = upload.call_args.args
                self.assertEqual(
                    (config["username"], target, actual), ("alice", path + "/" + name, data)
                )
            for bad in ("Team/../other", "Team/.office-temp", "Team/#recycle"):
                result = self.client.post(
                    API + "/nas/upload",
                    headers=headers,
                    params={"share": share, "path": bad},
                    files={"file": ("a.txt", b"test")},
                )
                self.assertIn(result.status_code, (403, 422))
            self.assertEqual(upload.call_count, len(batch))
