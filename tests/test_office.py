"""Exercise the real blank packages across the upload, collaboration and recovery paths."""

import io
import zipfile
from urllib.parse import urlsplit
from uuid import uuid4

from nexus.office import MIME
from tests.support import PROJECT, Discovery, ServiceCase


def blank(ext):
    return (PROJECT / "static" / "blank" / f"empty.{ext}").read_bytes()


def revision(ext, value):
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(blank(ext))) as source, zipfile.ZipFile(output, "w") as dest:
        for entry in source.infolist():
            content = source.read(entry)
            if entry.filename == "docProps/core.xml":
                content += f"<!--{value}-->".encode()
            dest.writestr(entry, content)
    return output.getvalue()


class OfficeTests(ServiceCase):
    def create(self, ext):
        response = self.client.post(
            "/api/v1/files", headers=self.alpha, files={"file": ("季度." + ext.upper(), blank(ext))}
        )
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertTrue(self.object_key(data["id"], data["version"]).endswith(f"original.{ext}"))
        return data["id"]

    def open_session(self, file_id, mode="edit"):
        _, ticket = self.grant(file_id, mode=mode, download=True)
        auth = self.browser(ticket)
        return auth, self.wopi(auth, file_id)

    def test_discovery_requires_all_editor_actions(self):
        self.assertEqual(self.client.get("/ready").status_code, 200)
        self.discovery.target.AsyncClient.return_value = Discovery(("pptx",))
        self.assertEqual(self.client.get("/ready").status_code, 503)
        self.assertFalse(self.runtime.editor_actions)

    def test_validated_editor_urls_are_reused_until_expiry(self):
        file_id = self.create("docx")
        self.assertEqual(self.client.get("/ready").status_code, 200)
        self.open_session(file_id)
        self.open_session(file_id, "view")
        self.assertEqual(self.discovery.target.AsyncClient.call_count, 1)
        self.runtime.discovery_time -= 31
        self.open_session(file_id)
        self.assertEqual(self.discovery.target.AsyncClient.call_count, 2)

    def test_sessions_select_the_matching_editor(self):
        for ext in MIME:
            file_id = self.create(ext)
            for mode in ("view", "edit"):
                _, ticket = self.grant(file_id, mode=mode)
                result = self.client.post("/api/v1/embed/session", headers=self.browser(ticket))
                self.assertEqual(result.status_code, 200)
                self.assertEqual(
                    urlsplit(result.json()["editorUrl"]).path, f"/browser/{ext}/cool.html"
                )

    def test_content_must_match_name_on_upload_rename_and_save(self):
        for name in ["wrong.docx", "wrong.pptx", "old.xls", "macro.xlsm"]:
            result = self.client.post(
                "/api/v1/files", headers=self.alpha, files={"file": (name, blank("xlsx"))}
            )
            self.assertEqual(result.status_code, 422)
        file_id = self.create("xlsx")
        path = f"/api/v1/files/{file_id}"
        for name, status in [("a.docx", 422), ("表.xlsx", 200)]:
            response = self.client.patch(path, headers=self.alpha, json={"name": name})
            self.assertEqual(response.status_code, status)
        _, address = self.open_session(file_id)
        headers = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "sheet"}
        self.assertEqual(self.client.post(address, headers=headers).status_code, 200)
        headers["X-WOPI-Override"] = "PUT"
        response = self.client.post(
            address.replace("?", "/contents?"), headers=headers, content=blank("docx")
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            self.client.get(path + "/download", headers=self.alpha).content, blank("xlsx")
        )

    def test_corrupt_and_macro_packages_do_not_reach_the_editor(self):
        for part, content in [
            ("_rels/.rels", b"<Relationships/>"),
            ("[Content_Types].xml", b"<Types/>"),
            ("word/document.xml", b"<workbook/>"),
            ("word/vbaProject.bin", b"placeholder"),
        ]:
            with self.subTest(part=part):
                output = io.BytesIO()
                with (
                    zipfile.ZipFile(io.BytesIO(blank("docx"))) as source,
                    zipfile.ZipFile(output, "w") as dest,
                ):
                    for entry in source.infolist():
                        if entry.filename != part:
                            dest.writestr(entry, source.read(entry))
                    dest.writestr(part, content)
                result = self.client.post(
                    "/api/v1/files",
                    headers=self.alpha,
                    files={"file": ("bad.docx", output.getvalue())},
                )
                self.assertEqual(result.status_code, 422)
                self.assertEqual(result.json()["error"], "INVALID_DOCX")

    def test_editors_share_lock_and_retain_interleaved_receipts(self):
        for ext in MIME:
            with self.subTest(ext=ext):
                file_id = self.create(ext)
                path = f"/api/v1/files/{file_id}"
                users = [self.open_session(file_id, mode) for mode in ("edit", "edit", "view")]
                first, second, preview = (url.split("?")[0] for _, url in users)
                self.assertEqual(first, second)
                self.assertNotEqual(first, preview)
                headers = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "shared"}
                self.assertEqual(self.client.post(users[0][1], headers=headers).status_code, 200)
                receipts = []
                for i, (_, url) in enumerate(users):
                    contents = url.replace("?", "/contents?")
                    self.assertEqual(self.client.get(contents).headers["content-type"], MIME[ext])
                    receipt = str(uuid4())
                    response = self.client.post(
                        contents,
                        headers={
                            **headers,
                            "X-WOPI-Override": "PUT",
                            "X-COOL-WOPI-ExtendedData": receipt,
                        },
                        content=revision(ext, i),
                    )
                    self.assertEqual(response.status_code, 403 if i == 2 else 200)
                    if i < 2:
                        receipts.append(receipt)
                context = self.client.get("/api/v1/embed/context", headers=users[0][0]).json()
                self.assertEqual(context["recentSaveIds"], receipts)
                self.assertEqual(context["saveRequestId"], receipts[-1])
                self.assertEqual(
                    self.client.delete("/api/v1/embed/session", headers=users[0][0]).status_code,
                    204,
                )
                self.assertEqual(
                    self.client.post(
                        users[1][1], headers={**headers, "X-WOPI-Override": "REFRESH_LOCK"}
                    ).status_code,
                    200,
                )
                copied = self.client.post(path + "/copy", headers=self.alpha).json()
                self.assertTrue(copied["name"].lower().endswith("." + ext))
                versions = self.client.get(path + "/versions", headers=self.alpha).json()
                self.assertEqual(len(versions), 3)
                for version, expected in zip(
                    versions, [revision(ext, 1), revision(ext, 0), blank(ext)], strict=True
                ):
                    self.assertTrue(
                        self.object_key(file_id, version["version"]).endswith("." + ext)
                    )
                    download = self.client.get(
                        path + "/versions/" + version["id"] + "/download", headers=self.alpha
                    )
                    self.assertEqual(download.content, expected)
                    self.assertEqual(download.headers["content-type"], MIME[ext])

    def test_external_word_and_excel_recovery_and_write_mime(self):
        body, state = self.remote_file()
        for ext in ("docx", "xlsx"):
            with self.subTest(ext=ext):
                state.update(content=blank(ext), version="v1", failed=True)
                body.update(name="external." + ext, externalId=ext, size=len(state["content"]))
                response = self.client.post("/api/v1/files/external", headers=self.alpha, json=body)
                self.assertEqual(response.status_code, 201)
                auth, url = self.open_session(response.json()["id"])
                headers = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "external"}
                self.assertEqual(self.client.post(url, headers=headers).status_code, 200)
                headers["X-WOPI-Override"] = "PUT"
                updated = revision(ext, "changed")
                path = url.replace("?", "/contents?")
                self.assertEqual(
                    self.client.post(path, headers=headers, content=updated).status_code, 502
                )
                restored = self.client.get("/api/v1/embed/recovery/download", headers=auth)
                self.assertEqual(restored.content, updated)
                self.assertEqual(restored.headers["content-type"], MIME[ext])
                self.assertEqual(state["content"], blank(ext))
                state["failed"] = False
                self.assertEqual(
                    self.client.post(path, headers=headers, content=updated).status_code, 200
                )
                self.assertEqual(state["content"], updated)
                self.assertEqual(state["media"], MIME[ext])
                self.assertEqual(
                    self.client.get("/api/v1/embed/recovery/download", headers=auth).status_code,
                    404,
                )

    def test_workspace_sections_have_separate_entry_points(self):
        for area, ext in (("word", "docx"), ("excel", "xlsx"), ("powerpoint", "pptx")):
            response = self.client.get(f"/workspace/{area}")
            self.assertEqual(response.status_code, 200)
            self.assertIn(f'data-section="{area}"', response.text)
            self.assertIn(f'accept=".{ext}"', response.text)
            self.assertIn(f'href="/workspace/{area}"', self.client.get("/workspace").text)
        for section in ("files", "trash"):
            self.assertEqual(self.client.get("/workspace/" + section).status_code, 200)

    def test_format_filters_before_pagination_and_preserves_access_scope(self):
        word = self.create("docx")
        second = self.create("docx")
        self.create("xlsx")
        self.create("pptx")
        self.client.post(
            "/api/v1/files", headers=self.beta, files={"file": ("beta.docx", blank("docx"))}
        )
        params = {"page": 1, "pageSize": 1, "format": "docx", "search": "季度"}
        listing = self.client.get("/api/v1/files", params=params, headers=self.alpha).json()
        self.assertEqual(listing["total"], 2)
        self.assertEqual([f["id"] for f in listing["items"]], [second])
        params["page"] = 2
        listing = self.client.get("/api/v1/files", params=params, headers=self.alpha).json()
        self.assertEqual([f["id"] for f in listing["items"]], [word])
        params.update(page=1, search="")
        admin = self.administrator()
        listing = self.client.get("/api/v1/files", params=params, headers=admin).json()
        self.assertEqual(listing["total"], 3)
        self.client.delete(f"/api/v1/files/{word}", headers=self.alpha)
        params.update(deleted=True, clientId="alpha")
        listing = self.client.get("/api/v1/files", params=params, headers=admin).json()
        self.assertEqual([f["id"] for f in listing["items"]], [word])
        result = self.client.get("/api/v1/admin/document-groups?format=docx", headers=admin)
        groups = {g["id"]: g for g in result.json()["groups"]}
        self.assertEqual((groups["alpha"]["active"], groups["alpha"]["deleted"]), (1, 1))
        self.assertEqual(groups["beta"]["active"], 1)
        invalid = self.client.get("/api/v1/files?format=exe", headers=self.alpha)
        self.assertEqual(invalid.status_code, 422)
