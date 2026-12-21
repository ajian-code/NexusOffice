"""Editor callbacks may repackage unchanged Office parts on close."""

from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZIP_STORED, ZipFile

from fastapi import HTTPException

from nexus import nas, nas_shares, remote_temp
from nexus.office import recovery_digest
from tests.support import ServiceCase


def repack(data, change=None):
    output = BytesIO()
    with ZipFile(BytesIO(data)) as source, ZipFile(output, "w", ZIP_STORED) as dest:
        for name in reversed(source.namelist()):
            part = source.read(name)
            dest.writestr(name, part + b" " if name == change else part)
    return output.getvalue()


def sample(ext):
    return (Path(__file__).parents[1] / "static" / "blank" / f"empty.{ext}").read_bytes()


class RecoveryTests(ServiceCase):
    def test_generated_ids_do_not_hide_formulas_images_or_shape_references(self):
        def book(uid, formula=b"A1*2"):
            buf = BytesIO()
            with ZipFile(buf, "w") as sheet:
                sheet.writestr(
                    "xl/worksheets/sheet1.xml",
                    b'<x14:dataValidation xr:uid="{'
                    + uid
                    + b'-0000-4000-8000-000000000000}"/><f>'
                    + formula
                    + b"</f>",
                )
            return buf.getvalue()

        def deck(shape, workbook, image=b"original", links=b""):
            buf = BytesIO()
            with ZipFile(buf, "w") as slides:
                slides.writestr(
                    "ppt/slides/slide1.xml", b'<p:cNvPr id="' + shape + b'" name="Chart"/>' + links
                )
                slides.writestr("ppt/media/picture.png", image)
                slides.writestr("ppt/embeddings/chart.xlsx", workbook)
            return recovery_digest(buf.getvalue())

        first, second = book(b"12345678"), book(b"87654321")
        anchor = deck(b"123456", first)
        self.assertEqual(anchor, deck(b"654321", second))
        self.assertNotEqual(anchor, deck(b"123456", book(b"12345678", b"A1*3")))
        self.assertNotEqual(anchor, deck(b"123456", first, b"changed"))
        link = b'<p:spTgt spid="123456"/>'
        self.assertNotEqual(deck(b"123456", first, links=link), deck(b"654321", first, links=link))

    def test_repacked_snapshot_and_ack_are_idempotent(self):
        store = self.runtime.recovery
        for ext in ("docx", "xlsx", "pptx"):
            with self.subTest(ext=ext):
                original = sample(ext)
                repacked = repack(original)
                changed = repack(original, "_rels/.rels")
                self.assertNotEqual(nas.version(original), nas.version(repacked))
                file_id = "a" * 32
                store.prepare(file_id, "base", original, ext)
                store.prepare(file_id, "base", repacked, ext)
                self.assertEqual(len(list(store.directory.glob("*.zip"))), 1)
                store.prepare(file_id, "base", changed, ext)
                self.assertEqual(len(list(store.directory.glob("*.zip"))), 2)
                store.discard(file_id, original)
                self.assertEqual(store.read(file_id), changed)
                store.discard(file_id, changed)

    def test_share_conflict_uses_the_same_path_after_repacking(self):
        original = sample("xlsx")
        for protocol, sep in (("nfs", "/"), ("smb", chr(92))):
            config = dict(protocol=protocol, tempFolder="cache")
            with (
                patch("nexus.nas_shares.access") as access,
                patch("nexus.nas_temp.directories", return_value=("temp", "recovery")),
            ):
                share = access.return_value.__enter__.return_value
                share.path = "docs" + sep + "data.xlsx"
                share.sep = sep
                for data in (original, repack(original), repack(original, "_rels/.rels")):
                    share.read.side_effect = [data, b"other version"]
                    with self.assertRaises(HTTPException) as raised:
                        nas_shares.save(config, "data.xlsx", "0" * 64, data, 2000000)
                    self.assertEqual(raised.exception.detail, "NAS_CONFLICT")
                a, b, c = [call.args[1] for call in share.commit.call_args_list]
                self.assertEqual(a, b)
                self.assertNotEqual(a, c)
                share.read.side_effect = [original, original]
                nas_shares.save(dict(config, retry=True), "data.xlsx", "0" * 64, original, 2000000)
                share.remove.assert_any_call(a)

    def test_webdav_retry_verifies_repacked_content_before_conditional_delete(self):
        config = dict(protocol="webdav", tempFolder="cache", path="report.docx")
        data = sample("docx")
        with (
            patch("nexus.remote_temp.dav_owned", return_value=True),
            patch("nexus.nas.request") as request,
        ):
            remote_temp.dav_copy(config, data)
            key = request.call_args.args[2]
            request.return_value = (repack(data, "_rels/.rels"), '"v1"')
            remote_temp.dav_copy(config, data, discard=True)
            self.assertEqual(request.call_args.args[1], "GET")
            request.return_value = (data, '"v2"')
            remote_temp.dav_copy(config, repack(data), discard=True)
            request.assert_called_with(config, "DELETE", key, 4096, headers={"If-Match": '"v2"'})

    def test_storage_retries_use_same_object_key(self):
        config, _ = self.object_storage()
        admin = self.administrator()
        for provider in ("s3", "aliyun"):
            config.update(provider=provider, tempFolder="cache")
            response = self.client.post(
                "/api/v1/admin/settings/storage", headers=admin, json=config
            )
            self.assertEqual(response.status_code, 200)
            with patch("nexus.remote_temp.ObjectStore") as store:
                data = sample("xlsx")
                for content in (data, repack(data), repack(data, "_rels/.rels")):
                    remote_temp.object_copy(self.runtime, "b" * 32, "xlsx", content)
                a, b, c = [call.args[0] for call in store.return_value.upload.call_args_list]
                self.assertEqual(a, b)
                self.assertNotEqual(a, c)
                remote_temp.object_copy(self.runtime, "b" * 32, "xlsx", repack(data), discard=True)
                store.return_value.delete.assert_called_once_with(a)
