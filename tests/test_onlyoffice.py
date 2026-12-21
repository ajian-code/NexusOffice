"""Check ONLYOFFICE WOPI permissions, locks and chart formulas."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from nexus.chart_edits import workbook_part
from nexus.chart_preservation import ChartFidelityError, Package
from nexus.services.fidelity import native_workbooks
from nexus.services.onlyoffice import draft_key, encoded
from tests.support import ServiceCase, pptx


class OnlyOfficeTests(ServiceCase):
    @patch.dict("os.environ", ONLYOFFICE_JWT_SECRET="test-only")
    def test_local_draft_key_is_scoped_to_a_downloadable_editor(self):
        file_id = self.upload()
        row = dict(
            tenant="alpha",
            id=file_id,
            user_id=hashlib.sha256(b"alpha:alice").hexdigest(),
            access_mode="edit",
            allow_download=1,
        )
        key = draft_key(row)
        self.assertTrue(key)
        for change in ({"tenant": "beta"}, {"id": "other"}, {"user_id": "bob"}):
            self.assertNotEqual(draft_key({**row, **change}), key)
        for mode, download in [("view", True), ("edit", False), ("edit", True)]:
            _, ticket = self.grant(file_id, mode, download)
            response = self.client.get(self.wopi(self.browser(ticket), file_id))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json()["NexusDraftKey"], key if mode == "edit" and download else None
            )

    def test_requires_edit_grant_and_active_lock(self):
        file_id = self.upload()
        path = "/api/v1/embed/save"
        for mode, code in (("view", 403), ("edit", 409)):
            _, ticket = self.grant(file_id, mode=mode)
            auth = self.browser(ticket)
            self.wopi(auth, file_id)
            with patch.object(self.runtime.commands, "post") as command:
                response = self.client.post(path, headers=auth)
                self.assertEqual(response.status_code, code)
                command.assert_not_called()

    @patch("nexus.services.onlyoffice.sign", return_value="test")
    def test_concurrent_saves_wait_for_their_own_wopi_write(self, _sign):
        post = self.enterContext(patch.object(self.runtime.commands, "post"))
        file_id = self.upload()
        _, ticket = self.grant(file_id)
        auth = self.browser(ticket)
        path = self.wopi(auth, file_id)
        src = self.runtime.config.wopi_base_url + path.split("?")[0]
        key = json.dumps(["wopi/doc-id/v2", "edit", src], separators=(",", ":"))
        lock = "wopi_" + encoded(hashlib.sha256(key.encode()).digest())
        headers = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": lock}
        self.assertEqual(self.client.post(path, headers=headers).status_code, 200)
        issued = Event()

        def accepted():
            issued.set()
            return {"error": 0}

        post.return_value.json.side_effect = accepted
        with ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(self.client.post, "/api/v1/embed/save", headers=auth)
            self.assertTrue(issued.wait(2))
            second = workers.submit(self.client.post, "/api/v1/embed/save", headers=auth)
            for index, pending in enumerate((first, second)):
                self.assertTrue(issued.wait(2))
                issued.clear()
                self.assertFalse(issued.wait(0.1))
                self.assertFalse(pending.done())
                late = self.client.post(
                    path.replace("?", "/contents?"),
                    headers={**headers, "X-WOPI-Override": "PUT", "X-LOOL-WOPI-IsExitSave": "true"},
                    content=pptx(f"late {index}"),
                )
                self.assertEqual(late.status_code, 200)
                self.assertFalse(pending.done())
                saved = self.client.post(
                    path.replace("?", "/contents?"),
                    headers={**headers, "X-WOPI-Override": "PUT"},
                    content=pptx(f"write {index}"),
                )
                self.assertEqual(saved.status_code, 200)
                self.assertEqual(pending.result(3).status_code, 200)
        self.assertEqual(post.call_count, 2)

    def active_editor(self):
        file_id = self.upload()
        grant, ticket = self.grant(file_id)
        self.assertEqual((grant["fileId"], grant["mode"]), (file_id, "edit"))
        auth = self.browser(ticket)
        path = self.wopi(auth, file_id)
        src = self.runtime.config.wopi_base_url + path.split("?")[0]
        key = json.dumps(["wopi/doc-id/v2", "edit", src], separators=(",", ":"))
        lock = "wopi_" + encoded(hashlib.sha256(key.encode()).digest())
        headers = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": lock}
        self.assertEqual(self.client.post(path, headers=headers).status_code, 200)
        return file_id, f"/api/v1/files/{file_id}/grants/{grant['id']}", path, auth

    @patch("nexus.services.onlyoffice.sign", return_value="test")
    def test_failed_close_keeps_grant_until_retry_or_explicit_revocation(self, _):
        _, route, path, auth = self.active_editor()
        with patch.object(self.runtime.commands, "post") as post:
            post.return_value.json.return_value = {"error": 1}
            for url, headers in [(route, self.alpha), ("/api/v1/embed/session", auth)]:
                result = self.client.delete(url, headers=headers)
                self.assertEqual(result.status_code, 502)
                self.assertEqual(self.client.get(path).status_code, 200)
            self.assertEqual(
                self.client.delete(route + "?discardPending=true", headers=self.alpha).status_code,
                204,
            )
            self.assertEqual(post.call_count, 2)
        self.assertEqual(self.client.get(path).status_code, 401)

    @patch("nexus.services.onlyoffice.sign", return_value="test")
    def test_departing_writer_is_saved_before_its_token_is_revoked(self, _):
        file_id, route, path, _auth = self.active_editor()
        _, ticket = self.grant(file_id)
        peer = self.browser(ticket)
        peer_path = self.wopi(peer, file_id)
        with patch.object(self.runtime.commands, "post") as post:
            post.return_value.json.return_value = {"error": 4}
            self.assertEqual(self.client.delete(route, headers=self.alpha).status_code, 204)
            self.assertEqual(self.client.get(path).status_code, 401)
            self.assertEqual(self.client.get(peer_path).status_code, 200)
            self.assertEqual(post.call_count, 2)
            post.reset_mock()
            response = self.client.delete("/api/v1/embed/session", headers=peer)
            self.assertEqual(response.status_code, 204)
            post.assert_called_once()
            self.assertEqual(self.client.get(peer_path).status_code, 401)

    @patch("nexus.services.onlyoffice.sign", return_value="test")
    def test_no_change_cannot_revoke_unconfirmed_input(self, _):
        _, route, path, auth = self.active_editor()
        report = {"active": True, "dirty": True, "presenting": False}
        self.assertEqual(
            self.client.post("/api/v1/embed/activity", headers=auth, json=report).status_code, 200
        )
        with patch.object(self.runtime.commands, "post") as post:
            post.return_value.json.return_value = {"error": 4}
            denied = self.client.delete(route, headers=self.alpha)
            self.assertEqual(denied.status_code, 409)
            self.assertEqual(denied.json()["error"], "SAVE_UNCONFIRMED")
            self.assertEqual(self.client.get(path).status_code, 200)

    @patch("nexus.services.onlyoffice.sign", return_value="test")
    def test_page_exit_cannot_close_reopened_or_dirty_session(self, _):
        file_id, _, path, auth = self.active_editor()
        token = path.split("access_token=")[1]
        load = hashlib.sha256(token.encode()).hexdigest()
        url = f"/api/v1/embed/session?loadId={load}"
        with patch.object(self.runtime.commands, "post") as post:
            post.return_value.json.return_value = {"error": 4}
            self.assertEqual(self.client.delete(url, headers=auth).status_code, 204)
            self.assertEqual(self.client.get(path).status_code, 401)
            reopened = self.wopi(auth, file_id)
            self.assertNotEqual(reopened.split("?")[0], path.split("?")[0])
            self.assertEqual(self.client.delete(url, headers=auth).status_code, 204)
            self.assertEqual(self.client.get(reopened).status_code, 200)
            report = {"active": True, "dirty": True, "presenting": False}
            self.client.post("/api/v1/embed/activity", headers=auth, json=report).raise_for_status()
            new_load = hashlib.sha256(reopened.split("access_token=")[1].encode()).hexdigest()
            denied = self.client.delete(url.replace(load, new_load), headers=auth)
            self.assertEqual(denied.status_code, 409)
            self.assertEqual(self.client.get(reopened).status_code, 200)
            post.assert_called_once()

    def test_workbook_formula_must_not_disappear(self):
        path = Path(__file__).resolve().parents[1] / "originals/sample.pptx"
        source = Package(path.read_bytes())
        edited = Package(path.read_bytes())
        self.assertTrue(native_workbooks(source, edited, 1_000_000))
        book = workbook_part(edited, next(iter(edited.charts())))
        sheets = Package(edited.parts[book])
        key = "xl/worksheets/sheet1.xml"
        sheets.parts[key] = sheets.parts[key].replace(b"<f>SUM(B2:B3)</f>", b"")
        edited.parts[book] = sheets.bytes()
        with self.assertRaises(ChartFidelityError):
            native_workbooks(source, edited, 1_000_000)

    def test_duplicate_chart_slide_requires_a_valid_independent_workbook(self):
        path = Path(__file__).resolve().parents[1] / "originals/sample.pptx"
        source = Package(path.read_bytes())
        edited = Package(path.read_bytes())
        files = edited.parts
        # Duplicate the chart slide with fresh chart and workbook relationships.
        files["ppt/slides/slide2.xml"] = files["ppt/slides/slide1.xml"]
        files["ppt/slides/_rels/slide2.xml.rels"] = files[
            "ppt/slides/_rels/slide1.xml.rels"
        ].replace(b"chart1.xml", b"chart2.xml")
        files["ppt/charts/chart2.xml"] = files["ppt/charts/chart1.xml"]
        rels = "ppt/charts/_rels/chart2.xml.rels"
        files[rels] = files["ppt/charts/_rels/chart1.xml.rels"]
        self.assertFalse(native_workbooks(source, edited, 1_000_000))
        book = workbook_part(edited, "ppt/charts/chart1.xml")
        files["ppt/embeddings/copy.xlsx"] = files[book]
        files[rels] = files[rels].replace(Path(book).name.encode(), b"copy.xlsx")
        self.assertTrue(native_workbooks(source, edited, 1_000_000))
        del files["ppt/embeddings/copy.xlsx"]
        self.assertFalse(native_workbooks(source, edited, 1_000_000))

    def test_slide_reorder_preserves_the_chart_and_rejects_data_or_formula_loss(self):
        data = (Path(__file__).resolve().parents[1] / "originals/sample.pptx").read_bytes()
        source, edited = Package(data), Package(data)
        files = edited.parts
        for pattern in ("ppt/slides/slide{}.xml", "ppt/slides/_rels/slide{}.xml.rels"):
            first, second = pattern.format(1), pattern.format(2)
            files[first], files[second] = files[second], files[first]
        self.assertTrue(native_workbooks(source, edited, 1_000_000))
        book = workbook_part(edited, next(iter(edited.charts())))
        for lost in (b"<f>SUM(B2:B3)</f>", b"<v>120</v>"):
            sheets = Package(source.parts[book])
            key = "xl/worksheets/sheet1.xml"
            self.assertIn(lost, sheets.parts[key])
            sheets.parts[key] = sheets.parts[key].replace(lost, b"")
            files[book] = sheets.bytes()
            with self.assertRaises(ChartFidelityError):
                native_workbooks(source, edited, 1_000_000)
