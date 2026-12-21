"""The upgrade helper must never swap a live image on a failed check."""

import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import office


class UpdateTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = folder / "compose.yaml"
        self.old = office.CONFIG.read_text()
        self.file.write_text(self.old)
        self.enterContext(patch.object(office, "CONFIG", self.file))
        self.image = office.REPO + ":latest@sha256:" + "b" * 64
        self.new = office.pinned(self.old, self.image)
        self.run = self.enterContext(patch.object(office, "run"))

    def test_only_official_numeric_tags_or_latest(self):
        for tag in ("10.0-beta", "../other", "10.0@sha256:bad", "nightly"):
            with self.assertRaises(ValueError):
                office.resolve(tag)
        self.run.assert_not_called()
        self.run.return_value = "Digest: " + self.image.split("@")[1] + "\n"
        self.assertEqual(office.resolve("latest"), self.image)
        self.run.assert_called_once_with(
            "docker",
            "buildx",
            "imagetools",
            "inspect",
            "onlyoffice/documentserver:latest",
            capture=True,
        )
        self.assertIn("image: docker.m.daocloud.io/onlyoffice/documentserver:latest@", self.new)
        self.run.return_value = "Manifests: missing"
        with self.assertRaises(ValueError):
            office.resolve("10.0")

    def test_same_digest_does_not_restart(self):
        digest = office.PIN.search(self.old)[1].split("@")[1]
        with (
            patch.object(sys, "argv", ["office.py", "update"]),
            patch.object(office, "resolve", return_value=office.REPO + ":latest@" + digest),
        ):
            office.main()
        self.run.assert_not_called()
        self.assertEqual(self.file.read_text(), self.old)

    def test_failed_browser_proof_never_switches(self):
        with (
            patch.object(sys, "argv", ["office.py", "update"]),
            patch.object(office, "resolve", return_value=self.image),
            patch.object(office, "verify", side_effect=ValueError),
            self.assertRaises(ValueError),
        ):
            office.main()
        self.run.assert_not_called()
        self.assertEqual(self.file.read_text(), self.old)

    def test_second_idle_check_and_failed_start_restore_config(self):
        failure = subprocess.CalledProcessError(1, "docker")
        for index in (0, 2, 3):
            self.run.reset_mock()
            self.run.side_effect = [None] * index + [failure, None]
            with self.assertRaises(subprocess.CalledProcessError):
                office.switch(self.old, self.new)
            self.assertEqual(self.file.read_text(), self.old)
            self.assertEqual(self.run.call_count, 1 if index == 0 else index + 2)

    def test_rollback_uses_last_digest_without_resolving_latest(self):
        old = office.PIN.search(self.old)[1]
        office.switch(self.old, self.new)
        self.assertEqual(office.PIN.findall(self.file.read_text()), [(self.image, old)])
        self.run.return_value = self.image
        with (
            patch.object(sys, "argv", ["office.py", "rollback"]),
            patch.object(office, "verify") as verify,
            patch.object(office, "resolve") as resolve,
        ):
            office.main()
        resolve.assert_not_called()
        self.assertEqual(verify.call_args.args[1], old)
        self.assertEqual(office.PIN.findall(self.file.read_text()), [(old, self.image)])

    def test_active_locks_and_sessions_block_switch(self):
        path = self.file.parent / "service.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            db.executescript((office.ROOT / "nexus/schema.sql").read_text())
            db.execute("ALTER TABLE files ADD COLUMN save_error TEXT")
            db.execute("INSERT INTO file_locks VALUES ('f', 'lock', unixepoch()+120)")
            db.commit()
            code = office.IDLE.replace("/data", str(path.parent))

            def idle():
                return subprocess.run([sys.executable, "-Bc", code], capture_output=True).returncode

            self.assertNotEqual(idle(), 0)
            db.execute("DELETE FROM file_locks")
            db.commit()
            self.assertEqual(idle(), 0)
            db.execute("INSERT INTO sessions VALUES ('t', 'g', unixepoch()+120)")
            db.commit()
            self.assertNotEqual(idle(), 0)
