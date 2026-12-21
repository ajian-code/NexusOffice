"""NAS folder access and conditional WOPI writes, without a NAS or network."""

from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

import httpx

from nexus.database import initialize_database
from tests.support import ServiceCase, pptx

API = "/api/v1/admin/nas"
CONFIG = {
    "server": "nas.example.com:5006",
    "username": "demo",
    "password": "secret",
    "folder": "共享",
}
NAME = "文件 #1.pptx"


class NasTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.admin = self.administrator()
        self.data = pptx("original")
        self.etag = '"a"'
        self.race = False
        self.calls = []
        self.port = 5006
        self.root = "/共享/"
        client = httpx.Client
        self.enterContext(
            patch(
                "nexus.nas.httpx.Client",
                side_effect=lambda **kw: client(transport=httpx.MockTransport(self.dav), **kw),
            )
        )

    def dav(self, req):
        self.assertEqual(req.url.host, "nas.example.com")
        self.assertEqual(req.url.port, self.port)
        self.assertIn("authorization", req.headers)
        self.calls.append(req.method)
        if req.method == "PROPFIND":
            self.assertEqual(req.headers["Depth"], "1")
            xml = '<multistatus xmlns="DAV:">'
            for name in ("", "子目录/", NAME, "副本.txt", "~$缓存.docx", "子目录/内部.xlsx"):
                item = "<collection/>" if name.endswith("/") else ""
                xml += (
                    f"<response><href>{req.url.raw_path.decode()}{quote(name)}</href>"
                    f"<propstat><prop><resourcetype>{item}</resourcetype></prop>"
                    "<status>HTTP/1.1 200 OK</status></propstat></response>"
                )
            return httpx.Response(207, content=(xml + "</multistatus>").encode())
        self.assertTrue(req.url.raw_path.startswith(quote(self.root).encode()))
        if req.method == "PUT":
            self.assertEqual(req.headers["If-Match"], self.etag)
            if self.race:
                return httpx.Response(412)
            self.data = req.content
            self.etag = '"b"'
            return httpx.Response(204)
        return httpx.Response(200, content=self.data, headers={"etag": self.etag})

    def configure(self):
        response = self.client.put(API, headers=self.admin, json=CONFIG)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("secret", response.text)
        self.share = response.json()["share"]

    def register(self, name=NAME):
        response = self.client.post(
            API + "/open", headers=self.admin, json={"share": self.share, "path": name}
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def session(self, file_id, user):
        response = self.client.post(
            f"/api/v1/files/{file_id}/grants",
            headers=self.admin,
            json={
                "mode": "edit",
                "userId": user,
                "displayName": user,
                "parentOrigin": self.runtime.config.app_origin,
                "allowDownload": True,
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        grant = response.json()
        browser = self.browser(
            {"grantId": grant["id"], "ticket": grant["url"].split("#ticket=")[1]}
        )
        wopi = self.wopi(browser, file_id)
        lock = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "room"}
        self.assertEqual(self.client.post(wopi, headers=lock).status_code, 200)
        return wopi.replace("?", "/contents?")

    def test_generic_dav_endpoint_with_path_and_explicit_root(self):
        self.port = None  # httpx normalizes default HTTPS port.
        self.root = "/dav/共享 文件/"
        config = dict(CONFIG, server="https://nas.example.com/dav/共享%20文件/", folder="/")
        result = self.client.put(API, headers=self.admin, json=config)
        self.assertEqual(result.status_code, 200, result.text)
        self.share = result.json()["share"]
        info = self.client.get(API + "/list", headers=self.admin).json()
        self.assertEqual(info["root"], "/")
        self.assertEqual([item["name"] for item in info["items"]], ["子目录", "副本.txt", NAME])
        file_id = self.register()["id"]
        writer = self.session(file_id, "remote")
        put = {"X-WOPI-Override": "PUT", "X-WOPI-Lock": "room"}
        changed = pptx("new content")
        self.assertEqual(self.client.post(writer, headers=put, content=changed).status_code, 200)
        self.assertEqual(self.data, changed)

    def test_custom_port_and_subdirectory(self):
        self.port = 8443
        self.root = "/webdav/共享/"
        config = dict(CONFIG, server="nas.example.com:8443/webdav")
        response = self.client.put(API, headers=self.admin, json=config)
        self.share = response.json()["share"]
        self.assertTrue(self.register()["canEdit"])
        self.assertEqual(
            self.client.post(
                API + "/test", headers=self.admin, json=dict(config, password="")
            ).json(),
            ["子目录"],
        )
        for address in (
            "http://nas.example.com",
            "https://name@nas.example.com",
            "nas.example.com/%2e%2e/private",
            "nas.example.com:70000",
        ):
            response = self.client.post(
                API + "/test", headers=self.admin, json=dict(config, server=address)
            )
            self.assertEqual(response.status_code, 422)

    def test_synology_upgrade_preserves_encrypted_credentials_and_open_file(self):
        self.configure()
        file_id = self.register()["id"]
        session = self.session(file_id, "original")
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE settings SET name='synology' WHERE name='nas'")
            db.execute("UPDATE files SET kind='synology' WHERE id=?", (file_id,))
        initialize_database(self.runtime.config.data)
        initialize_database(self.runtime.config.data)
        config = self.client.get(API, headers=self.admin).json()
        self.assertEqual(config["server"], "https://nas.example.com:5006")
        self.assertEqual(config["share"], self.share)
        self.assertNotIn("password", config)
        self.assertEqual(self.register()["id"], file_id)
        self.assertEqual(self.client.get(session).content, self.data)

    def test_list_is_metadata_only_and_credentials_stay_on_server(self):
        self.configure()
        self.assertNotIn("secret", self.client.get(API, headers=self.admin).text)
        result = self.client.get(API + "/list", headers=self.admin).json()
        self.assertEqual([item["name"] for item in result["items"]], ["子目录", "副本.txt", NAME])
        self.assertFalse(result["items"][1]["office"])
        self.assertTrue(result["items"][2]["office"])
        self.assertEqual(self.calls, ["PROPFIND", "PROPFIND"])
        for path in ("../other", "/other", "x/../file", r"x\file"):
            response = self.client.get(API + "/list", headers=self.admin, params={"path": path})
            self.assertEqual(response.status_code, 422)
        changed = dict(CONFIG, server="other.example.com", password="")
        self.assertEqual(self.client.put(API, headers=self.admin, json=changed).status_code, 422)
        self.assertEqual(self.client.get(API + "/list", headers=self.alpha).status_code, 403)
        self.assertEqual(len(self.calls), 2)

    def test_two_users_save_to_original_without_blobs(self):
        self.configure()
        file_id = self.register()["id"]
        a = self.session(file_id, "A")
        self.assertEqual(self.register()["id"], file_id)
        b = self.session(file_id, "B")
        self.assertEqual(self.client.get(a).content, self.data)
        changed = pptx("edited")
        put = {"X-WOPI-Override": "PUT", "X-WOPI-Lock": "room"}
        response = self.client.post(a, headers=put, content=changed)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.data, changed)
        self.assertEqual(self.client.get(b).content, changed)
        self.assertIsNone(self.runtime.recovery.info(file_id))
        with closing(self.runtime.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM blobs").fetchone()[0], 0)
        self.assertEqual(
            self.client.get(f"/api/v1/files/{file_id}", headers=self.alpha).status_code, 403
        )
        self.assertEqual(self.client.get("/api/v1/files", headers=self.alpha).json(), [])
        groups = self.client.get("/api/v1/admin/document-groups", headers=self.admin).json()
        self.assertFalse(any(row["active"] for row in groups["groups"]))

    def test_conflict_never_overwrites_and_keeps_recovery(self):
        self.configure()
        file_id = self.register()["id"]
        path = self.session(file_id, "A")
        original = self.data
        self.race = True
        put = {"X-WOPI-Override": "PUT", "X-WOPI-Lock": "room"}
        self.assertEqual(self.client.post(path, headers=put, content=pptx("a")).status_code, 409)
        self.assertEqual(original, self.data)
        self.assertTrue(self.runtime.recovery.info(file_id))
        self.data = pptx("external")
        self.assertEqual(self.client.post(path, headers=put, content=pptx("b")).status_code, 409)
        self.assertEqual(self.calls.count("PUT"), 1)
        reopen = self.client.post(
            API + "/open", headers=self.admin, json={"share": self.share, "path": NAME}
        )
        self.assertEqual(reopen.status_code, 409)
        self.assertEqual(reopen.json()["error"], "FILE_IN_USE")

    def test_missing_strong_etag_is_read_only_for_every_format(self):
        self.configure()
        self.etag = 'W/"a"'
        for path in Path("originals").glob("sample.*"):
            self.data = path.read_bytes()
            doc = self.register(path.name)
            self.assertFalse(doc["canEdit"])
            self.assertEqual(doc["source"], "nas")

    def test_default_smb_preserves_existing_webdav(self):
        self.assertEqual(self.client.get(API, headers=self.admin).json(), {"protocol": "smb"})
        self.configure()
        self.assertEqual(self.client.get(API, headers=self.admin).json()["protocol"], "webdav")

    def test_share_credentials_and_paths(self):
        config = dict(CONFIG, protocol="smb", server="NAS.local", folder=r"共享\财务")
        with patch("nexus.nas_shares.access") as access:
            result = self.client.put(API, headers=self.admin, json=config).json()
            self.assertEqual(result["server"], "smb://nas.local:445")
            self.assertEqual(result["folder"], "共享/财务")
            self.assertNotIn("password", result)
            for bad in (
                dict(server="other", password=""),
                dict(folder=r"共享\..\private"),
                dict(server="nas:65536"),
                dict(protocol="nfs", folder="../private"),
            ):
                response = self.client.post(API + "/test", headers=self.admin, json=config | bad)
                self.assertEqual(response.status_code, 422)
            access.assert_called_once()
            config.update(protocol="nfs", folder="/volume1/team")
            result = self.client.put(API, headers=self.admin, json=config).json()
            self.assertEqual(result["folder"], "/volume1/team")
            resolved = access.call_args.args[0]
            self.assertEqual((resolved["username"], resolved["password"]), ("", ""))
            self.assertNotIn("secret", self.client.get(API, headers=self.admin).text)

    def mock_share(self, protocol):
        access = self.enterContext(patch("nexus.nas_shares.access"))
        share = access.return_value.__enter__.return_value
        share.path = (r"\\nas\team" + "\\" if protocol == "smb" else "/") + NAME
        share.read.return_value = self.data
        share.writable.return_value = True
        config = dict(CONFIG, protocol=protocol, server="nas", folder="team")
        self.share = self.client.put(API, headers=self.admin, json=config).json()["share"]
        return share

    def test_smb_truncated_upload_and_retry_from_same_room(self):
        share = self.mock_share("smb")
        file_id = self.register()["id"]
        a = self.session(file_id, "A")
        b = self.session(file_id, "B")
        changed = pptx("changed")
        put = {"X-WOPI-Override": "PUT", "X-WOPI-Lock": "room"}
        share.read.side_effect = [changed[:20]]
        response = self.client.post(a, headers=put, content=changed)
        self.assertEqual(response.status_code, 502)
        share.commit.assert_not_called()
        share.remove.assert_called_once_with(share.put.call_args.args[0])
        self.assertTrue(self.runtime.recovery.info(file_id))
        share.read.side_effect = [changed, self.data, changed, changed]
        self.assertEqual(self.client.post(a, headers=put, content=changed).status_code, 200)
        share.commit.assert_called_once_with(
            share.put.call_args.args[0], revision=share.revision.return_value
        )
        self.assertEqual(self.client.get(b).content, changed)
        self.assertIsNone(self.runtime.recovery.info(file_id))

    def test_nfs_changed_while_uploading(self):
        share = self.mock_share("nfs")
        file_id = self.register()["id"]
        writer = self.session(file_id, "A")
        put = {"X-WOPI-Override": "PUT", "X-WOPI-Lock": "room"}
        changed = pptx("new")
        share.read.side_effect = [changed, pptx("external")]
        self.assertEqual(self.client.post(writer, headers=put, content=changed).status_code, 409)
        share.commit.assert_not_called()
        share.remove.assert_called_once_with(share.put.call_args.args[0])
        self.assertTrue(self.runtime.recovery.info(file_id))

    def test_nas_health_shows_failed_listing_separately(self):
        share = self.mock_share("smb")
        share.entries.side_effect = OSError("offline")
        result = self.client.get("/api/v1/admin/status", headers=self.admin).json()
        self.assertEqual(result["nas"]["status"], "unavailable")
        self.assertEqual(result["storage"]["status"], "ok")

    def test_share_read_only(self):
        share = self.mock_share("smb")
        share.writable.return_value = False
        self.assertFalse(self.register()["canEdit"])
        share.put.assert_not_called()

    def test_smb_browse_filters_inaccessible_shares_and_never_saves_root(self):
        config = dict(CONFIG, protocol="smb", server="files-test", folder="")
        with (
            patch("nexus.nas_shares.subprocess.run") as run,
            patch("nexus.nas_shares.smbclient.open_file") as opened,
        ):
            run.return_value.returncode = 0
            run.return_value.stdout = (
                "Disk|允许|team\nIPC|IPC$|\nDisk|拒绝|\nDisk|隐藏$|\n".encode()
            )
            opened.side_effect = [opened.return_value, PermissionError()]
            result = self.client.post(API + "/test", headers=self.admin, json=config)
            self.assertEqual(result.json(), ["允许"])
            self.assertNotIn(config["password"], str(run.call_args.args))
            self.assertEqual(self.client.put(API, headers=self.admin, json=config).status_code, 422)
            self.assertEqual(self.client.get(API, headers=self.admin).json(), {"protocol": "smb"})
            self.assertEqual(
                self.client.post(API + "/test", headers=self.alpha, json=config).status_code, 403
            )
            run.assert_called_once()

    def test_smb_browse_checks_child_directory_permissions(self):
        config = dict(CONFIG, protocol="smb", server="files-test", folder="team/财务部")
        with (
            patch("nexus.nas_shares.SMB.check"),
            patch("nexus.nas_shares.SMB.entries") as entries,
            patch("nexus.nas_shares.smbclient.open_file") as opened,
        ):
            entries.return_value = [("报销", True, 0), ("文件.xlsx", False, 50), ("拒绝", True, 0)]
            opened.side_effect = [opened.return_value, PermissionError()]
            result = self.client.post(API + "/test", headers=self.admin, json=config)
            self.assertEqual(result.json(), ["报销"])
            self.assertEqual(opened.call_args_list[0].args[0], r"\\files-test\team\财务部\报销")
