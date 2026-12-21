"""Protect the startup bundle and public asset response paths."""

import gzip
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support import PROJECT, ServiceCase
from tools import prepare_editors


class AssetTests(ServiceCase):
    def test_workspace_assets_preserve_bytes_headers_and_ranges(self):
        for filename in ("app.js", "style.css"):
            expected = (PROJECT / "static" / filename).read_bytes()
            url = "/static/" + filename
            response = self.client.get(url)
            self.assertEqual(response.content, expected)
            self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
            partial = self.client.get(url, headers={"Range": "bytes=0-9"})
            self.assertEqual(partial.status_code, 206)
            self.assertEqual(partial.content, expected[:10])
        self.assertEqual(self.client.get("/static/nonexistent.js").status_code, 404)


class BundleTests(unittest.TestCase):
    def test_only_known_collaboration_timer_is_shortened(self):
        for call in (b"q.A6f", b"k.SPi", b"t.Sgi"):
            tick = b"IS_NATIVE_EDITOR||setInterval(function(){" + call + b"()},\n40)"
            other = b";setInterval(heartbeat,40);"
            changed = prepare_editors.sync_interval(tick + other)
            self.assertEqual(changed, tick[:-3] + b"20)" + other)
            self.assertEqual(prepare_editors.sync_interval(tick * 2), tick * 2)
            unknown = tick.replace(call, b"other.call")
            self.assertEqual(prepare_editors.sync_interval(unknown), unknown)

    def test_only_pinned_pre_auth_membership_callback_is_guarded(self):
        for sdk, (call, _, _, _) in prepare_editors.QUEUED_LIST.items():
            queued = ("push(function(){" + call + "})").encode()
            live = (call + ";").encode()
            source = live + queued
            guarded = prepare_editors.keep_auth_members(source, sdk)
            self.assertTrue(guarded.startswith(live))
            self.assertIn(b".waitAuth", guarded)
            self.assertIn(b".participants.every", guarded)
            self.assertEqual(prepare_editors.keep_auth_members(live, sdk), live)
            self.assertEqual(prepare_editors.keep_auth_members(source * 2, sdk), source * 2)

    def test_converter_recalculates_before_serialization_and_guards_other_versions(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cell = root / "cell"
        cell.mkdir()
        hook = b".fkj=function(){this.Ld.Ve.dka();"
        source = cell / "sdk-all-min.js"
        (cell / "sdk-all.js").write_bytes(b"this.Ve.ytb(H);this.Ve.dka()")
        extension = PROJECT / "onlyoffice/spreadsheet.js"
        for body in (b"", hook * 2):
            source.write_bytes(body)
            with self.assertRaises(SystemExit):
                prepare_editors.converter_scripts(root, extension)
        source.write_bytes(hook)
        built = prepare_editors.converter_scripts(root, extension)
        self.assertIn(b"ytb(this.Ld.hSa());this.Ld.Ve.dka()", built[source.name])
        self.assertNotIn(b"export function", built["sdk-all.js"])
        self.assertIn(b"installLet(window)", built["sdk-all.js"])
        self.assertEqual(source.read_bytes(), hook)

    def test_named_modules_keep_templates_and_defer_execution(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(prepare_editors, "APPS", root))
        self.enterContext(patch.object(prepare_editors, "OUTPUT", root / "out"))
        folder = root / "documenteditor/main"
        (folder / "app").mkdir(parents=True)
        entry = folder / "app.js"
        source = "require(['documenteditor/main/app/editor'], start);"
        entry.write_text(source)
        (folder / "app/editor.js").write_text(
            "define(['text!documenteditor/main/app/ui.template'], function (html) {});"
        )
        (folder / "app/ui.template").write_text('中文 "ok"')
        prepare_editors.bundle("document", "word")
        path = root / "out/documenteditor/main/app.js"
        data = path.read_text()
        self.assertIn("define('documenteditor/main/app/editor',", data)
        self.assertIn('中文 \\"ok\\"', data)
        self.assertIn("sdkjs/word/sdk-all.js", data)
        self.assertEqual(
            gzip.decompress(path.with_suffix(".js.gz").read_bytes()), path.read_bytes()
        )
        self.assertEqual(entry.read_text(), source)
