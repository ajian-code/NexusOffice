"""Prebuilt Docs resources must match the installed editor and fonts."""

import gzip
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from tools import office_assets as assets


class OfficeAssetTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.multiple(
                assets,
                ROOT=root,
                CACHE=root / "office.zip",
                STAMP=root / "key",
                CONFIG=root / "nginx.conf",
            )
        )
        assets.CONFIG.write_text("  # gzip_static on;\n")
        self.convert = self.enterContext(patch.object(assets.subprocess, "run"))

    def bundle(self, extra=None, headers=b"y" * 32 + b"z" * 32):
        folder = assets.ROOT / "core-fonts"
        folder.mkdir(exist_ok=True)
        fonts = [folder / "a.ttf", folder / "b.ttf"]
        for path in fonts:
            path.write_bytes(b"x" * 32 + path.name.encode())
        prefix = 'window["__fonts_files"] = '
        with ZipFile(assets.CACHE, "w") as z:
            z.comment = b"current"
            z.writestr(str(assets.CONVERTER_INDEX), prefix + json.dumps(list(map(str, fonts))))
            z.writestr(str(assets.INDEX), prefix + json.dumps(["001", "000"]))
            z.writestr(str(assets.BIN / "font_selection.bin"), b"index")
            z.writestr(str(assets.THEMES / "themes.js"), b"theme")
            z.writestr(str(assets.HEADERS), headers)
            if extra:
                z.writestr(extra, b"unexpected")

    def test_installs_font_and_gzip_and_generates_host_bytecode(self):
        self.bundle()
        self.assertTrue(assets.restore(b"current"))
        for name, data in (("000", b"y" * 32 + b"b.ttf"), ("001", b"z" * 32 + b"a.ttf")):
            path = assets.ROOT / "fonts" / name
            self.assertEqual(path.read_bytes(), data)
            self.assertEqual(gzip.decompress(path.with_suffix(".gz").read_bytes()), data)
        self.assertEqual(assets.font_headers(), b"y" * 32 + b"z" * 32)
        self.assertTrue(assets.gzip_enabled())
        self.assertIn("-create-js-cache", self.convert.call_args.args[0])

    def test_deduplication_rejects_truncated_headers_or_changed_font_body(self):
        self.bundle(headers=b"short")
        self.assertFalse(assets.restore(b"current"))
        self.bundle()
        self.assertTrue(assets.restore(b"current"))
        (assets.ROOT / "fonts/000").write_bytes(b"y" * 32 + b"wrong")
        with self.assertRaises(ValueError):
            assets.font_headers()

    def test_cache_omits_duplicate_fonts_and_uncommon_dictionaries(self):
        self.assertFalse(assets.portable(Path("fonts/000.gz")))
        self.assertFalse(assets.portable(Path("dictionaries/fr_FR/fr_FR.dic.gz")))
        self.assertTrue(assets.portable(Path("dictionaries/en_US/en_US.dic.gz")))

    def test_mismatch_and_unsafe_entries_are_rejected_before_install(self):
        self.bundle()
        self.assertFalse(assets.restore(b"stale"))
        for entry in ("../foreign.gz", "/etc/passwd", "sdkjs/word/sdk-all.cache", str(assets.API)):
            self.bundle(entry)
            self.assertFalse(assets.restore(b"current"))
        self.assertFalse((assets.ROOT / assets.INDEX).exists())
        self.convert.assert_not_called()

    def test_corrupt_cache_resets_health_marker_and_runs_native_generator(self):
        assets.CONFIG.write_text("  gzip_static on;\n")
        assets.CACHE.write_bytes(b"corrupt")
        with (
            patch.object(assets, "fingerprint", return_value=b"current"),
            patch.dict(assets.os.environ, {}, clear=True),
            patch.object(assets.os, "execv") as launch,
        ):
            assets.start()
            self.assertEqual(assets.os.environ["GENERATE_FONTS"], "true")
            self.assertFalse(assets.gzip_enabled())
            launch.assert_called_once()

    def test_same_size_font_and_editor_version_changes_invalidate_cache(self):
        font = assets.ROOT / "core-fonts/example.ttf"
        font.parent.mkdir()
        with patch.object(assets.subprocess, "check_output", return_value=b"version1") as version:
            font.write_bytes(b"font1")
            original = assets.fingerprint()
            font.write_bytes(b"font2")
            self.assertNotEqual(assets.fingerprint(), original)
            font.write_bytes(b"font1")
            version.return_value = b"version2"
            self.assertNotEqual(assets.fingerprint(), original)
