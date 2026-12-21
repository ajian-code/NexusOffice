"""Backup orchestration failures, with no Docker or live data access."""

import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]


class OperationsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="nexus-ops-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "project with spaces"
        self.project.mkdir()
        shutil.copyfile(PROJECT / "ops.sh", self.project / "ops.sh")
        (self.project / "compose.yaml").write_text("services: {}\n")
        self.env = self.project / ".env"
        self.env.write_text("ADMIN_PASSWORD=private-value\n")
        self.archive = self.root / "backup with spaces.zip"
        self.log = self.root / "calls.jsonl"
        executables = self.root / "bin"
        executables.mkdir()
        docker = executables / "docker"
        docker.write_text("""#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ['OPS_TEST_LOG'], 'a') as log:
    log.write(json.dumps(args) + '\\n')
if 'exec' in args and os.environ.get('OPS_TEST_FAIL')=='busy': sys.exit(1)
if 'ps' in args:
    if os.environ.get('OPS_TEST_FAIL') == 'ps': sys.exit(23)
    print(os.environ.get('OPS_TEST_RUNNING', 'server\\neditor'))
if 'up' in args and os.environ.get('OPS_TEST_FAIL') == 'restart':
    if open(args[args.index('--env-file') + 1], 'rb').read() == b'replacement': sys.exit(25)
if 'run' in args:
    command = args[-1]
    content = sys.stdin.buffer.read()
    if command == 'backup': sys.stdout.buffer.write(b'archive:' + content)
    elif command == 'verify':
        if not content.startswith(b'archive:'): sys.exit(12)
    elif command == 'restore':
        if os.environ.get('OPS_TEST_FAIL') == 'restore' and content == b'archive:replacement':
            sys.exit(23)
        sys.stdout.buffer.write(content.removeprefix(b'archive:'))
if os.environ.get('OPS_TEST_FAIL') == 'backup' and args[-1] == 'backup': sys.exit(23)
""")
        docker.chmod(0o755)
        self.environment = {
            **os.environ,
            "PATH": str(executables) + os.pathsep + os.environ["PATH"],
            "OPS_TEST_LOG": str(self.log),
        }

    def run_ops(self, operation, *, failure="", running="server\neditor", extra=()):
        return subprocess.run(
            ["bash", str(self.project / "ops.sh"), operation, str(self.archive), *extra],
            cwd=self.root,
            env={**self.environment, "OPS_TEST_FAIL": failure, "OPS_TEST_RUNNING": running},
            capture_output=True,
            text=True,
            timeout=10,
        )

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_busy_backup_never_stops_services(self):
        self.assertNotEqual(self.run_ops("backup", failure="busy").returncode, 0)
        self.assertFalse(any("stop" in args for args in self.calls()))

    def test_backup_is_private_and_stops_engine_before_web(self):
        result = self.run_ops("backup")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.archive.read_bytes(), b"archive:" + self.env.read_bytes())
        self.assertEqual(stat.S_IMODE(self.archive.stat().st_mode), 0o600)
        stops = [call[-1] for call in self.calls() if "stop" in call]
        self.assertEqual(stops, ["editor", "server"])
        self.assertTrue(any("up" in call and "--wait" in call for call in self.calls()))
        self.assertNotIn("private-value", result.stdout + result.stderr)
        original = self.archive.read_bytes()
        self.assertNotEqual(self.run_ops("backup").returncode, 0)
        self.assertEqual(self.archive.read_bytes(), original)

    def test_failed_service_inventory_does_not_stop_services(self):
        self.assertEqual(self.run_ops("backup", failure="ps").returncode, 23)
        self.assertFalse(any("stop" in call for call in self.calls()))
        self.assertFalse(self.archive.exists())

    def test_verification_failure_does_not_stop_services(self):
        self.archive.write_bytes(b"damaged")
        self.assertNotEqual(self.run_ops("restore").returncode, 0)
        self.assertFalse(any("stop" in call for call in self.calls()))
        self.assertEqual(self.env.read_text(), "ADMIN_PASSWORD=private-value\n")

    def test_failed_backup_restarts_only_original_services(self):
        result = self.run_ops("backup", failure="backup", running="server")
        self.assertEqual(result.returncode, 23)
        self.assertFalse(self.archive.exists())
        starts = [call for call in self.calls() if "up" in call]
        self.assertEqual(starts[-1][-1], "server")
        self.assertNotIn("editor", starts[-1])

    def test_restore_keeps_safety_copy_and_replaces_environment_privately(self):
        self.archive.write_bytes(b"archive:replacement")
        result = self.run_ops("restore")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.env.read_bytes(), b"replacement")
        self.assertEqual(stat.S_IMODE(self.env.stat().st_mode), 0o600)
        copies = list(self.root.glob("*.before-restore-*"))
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].read_bytes(), b"archive:ADMIN_PASSWORD=private-value\n")
        self.assertNotIn("private-value", result.stdout + result.stderr)

    def test_failed_restore_rolls_back_before_restarting(self):
        self.archive.write_bytes(b"archive:replacement")
        result = self.run_ops("restore", failure="restore")
        self.assertEqual(result.returncode, 23)
        self.assertEqual(self.env.read_bytes(), b"ADMIN_PASSWORD=private-value\n")
        operations = [call[-1] for call in self.calls() if "run" in call]
        self.assertEqual(operations, ["verify", "backup", "verify", "restore", "restore"])
        self.assertTrue(any("up" in call for call in self.calls()))

    def test_unhealthy_restored_service_rolls_back_environment_and_data(self):
        self.archive.write_bytes(b"archive:replacement")
        result = self.run_ops("restore", failure="restart")
        self.assertEqual(result.returncode, 25)
        self.assertEqual(self.env.read_bytes(), b"ADMIN_PASSWORD=private-value\n")
        self.assertEqual(sum("up" in call for call in self.calls()), 2)
        self.assertEqual(sum(call[-1] == "restore" for call in self.calls()), 2)

    def test_custom_environment_path_and_stopped_service_remain_stopped(self):
        custom = self.root / "custom env"
        custom.write_bytes(b"custom")
        result = self.run_ops("backup", running="", extra=("--env-file", custom.name))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.archive.read_bytes(), b"archive:custom")
        self.assertFalse(any("up" in call for call in self.calls()))
        self.assertFalse(any("down" in call for call in self.calls()))


if __name__ == "__main__":
    unittest.main()
