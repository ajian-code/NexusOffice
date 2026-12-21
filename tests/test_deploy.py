"""Deployment orchestration tests; Docker and service data remain untouched."""

import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from tools.package import FILES, OPTIONAL_FILES, package

PROJECT = Path(__file__).resolve().parents[1]


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="nexus-deploy-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.project = self.root / "project with spaces"
        self.project.mkdir()
        shutil.copyfile(PROJECT / "deploy.sh", self.project / "deploy.sh")
        shutil.copyfile(PROJECT / ".env.example", self.project / ".env.example")
        (self.project / "compose.yaml").write_text("services: {}\n")
        self.commands = self.root / "commands.jsonl"
        executable = self.root / "bin"
        executable.mkdir()
        docker = executable / "docker"
        shutil.copyfile(PROJECT / "tests/fixtures/deploy_docker.py", docker)
        docker.chmod(0o755)
        self.environment = {
            **os.environ,
            "PATH": str(executable) + os.pathsep + os.environ["PATH"],
            "DEPLOY_TEST_LOG": str(self.commands),
        }

    def run_deploy(self, *arguments, failure=""):
        return subprocess.run(
            ["/bin/bash", str(self.project / "deploy.sh"), *arguments],
            cwd=self.root,
            env={**self.environment, "DEPLOY_TEST_FAIL": failure},
            capture_output=True,
            text=True,
            timeout=10,
        )

    def calls(self):
        return [json.loads(line) for line in self.commands.read_text().splitlines()]

    def test_active_current_server_warns_and_continues_to_health_check(self):
        self.environment["DEPLOY_TEST_CONTAINERS"] = "server current running"
        result = self.run_deploy(failure="busy")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("继续部署", result.stderr)
        self.assertTrue(any("up" in args and "--wait" in args for args in self.calls()))
        self.assertEqual(self.calls()[-1][-5:], ["exec", "-T", "server", "python", "-"])

    def copy_bundle_sources(self):
        for name in FILES:
            dest = self.project / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(PROJECT / name, dest)

    def test_bundle_excludes_local_data_and_has_runnable_launchers(self):
        self.copy_bundle_sources()
        for name in OPTIONAL_FILES:
            dest = self.project / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"bundled")
        for name in (
            ".env",
            "saved/private.xlsx",
            "fonts/custom.ttf",
            "output/sync/log.txt",
            "originals/private.docx",
            "static/private.pptx",
            "nexus/__pycache__/old.pyc",
        ):
            dest = self.project / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"private")
        with ZipFile(package(self.project)) as archive:
            self.assertIsNone(archive.testzip())
            self.assertNotIn("nexus_office/fonts/PingFang.ttc", archive.namelist())
            self.assertEqual(archive.read("nexus_office/prebuilt/office.zip"), b"bundled")
            for font in ("Fangsong.ttf", "Kaiti.ttf", "msyh.ttc", "Aptos-Narrow.ttf"):
                self.assertEqual(archive.read("nexus_office/fonts/" + font), b"bundled")
            self.assertEqual(
                set(archive.namelist()),
                {"nexus_office/" + n for n in FILES + OPTIONAL_FILES} | {"nexus_office/fonts/"},
            )
            for name in ("deploy.sh", "deploy.command"):
                self.assertTrue(
                    (archive.getinfo("nexus_office/" + name).external_attr >> 16) & 0o111
                )

    def test_bundle_from_clean_checkout_needs_no_local_fonts_or_cache(self):
        self.copy_bundle_sources()
        with ZipFile(package(self.project)) as archive:
            self.assertIn("nexus_office/fonts/bundled.txt", archive.namelist())
            self.assertNotIn("nexus_office/prebuilt/office.zip", archive.namelist())

    def test_first_deployment_initializes_private_environment_and_checks_health(self):
        result = self.run_deploy()
        self.assertEqual(result.returncode, 0, result.stderr)
        env = self.project / ".env"
        password = next(
            line.split("=", 1)[1]
            for line in env.read_text().splitlines()
            if line.startswith("ADMIN_PASSWORD=")
        )
        self.assertRegex(password, r"^[a-f0-9]{48}$")
        self.assertIn("ADMIN_USERNAME=admin\n", env.read_text())
        self.assertNotIn(password, result.stdout + result.stderr)
        self.assertRegex(env.read_text(), r"ONLYOFFICE_JWT_SECRET=[a-f0-9]{48}")
        self.assertNotIn("ONLYOFFICE_JWT_SECRET=", result.stdout + result.stderr)
        self.assertEqual(stat.S_IMODE(env.stat().st_mode), 0o600)
        operations = [call[7:] for call in self.calls() if "--project-directory" in call]
        self.assertEqual(
            operations,
            [
                ["config", "--quiet"],
                ["build"],
                ["ps", "-a", "--format", "{{.Service}} {{.ID}} {{.State}}"],
                ["up", "-d", "--no-build", "--wait", "--wait-timeout", "300"],
                ["exec", "-T", "server", "python", "-"],
            ],
        )
        self.assertIn("部署完成", result.stdout)

    def test_repeated_deployment_preserves_config_without_executing_or_printing_it(self):
        sentinel = self.root / "executed"
        content = f"ADMIN_PASSWORD=$(touch '{sentinel}')\nPRIVATE_KEY=keep-this-secret\n"
        env = self.project / ".env"
        env.write_text(content)
        for _ in range(2):
            result = self.run_deploy()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(env.read_text(), content)
            self.assertNotIn("keep-this-secret", result.stdout + result.stderr)
            self.assertFalse(sentinel.exists())
        restarts = [call[-1] for call in self.calls() if "restart" in call]
        self.assertEqual(restarts, [])
        self.assertEqual(sum("build" in call for call in self.calls()), 2)

    def test_explicit_build_refreshes_images(self):
        result = self.run_deploy("--build")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sum("build" in call for call in self.calls()), 1)

    def test_default_build_uses_domestic_mirrors_and_checks_hashes(self):
        source = (PROJECT / "Dockerfile").read_text()
        self.assertIn("ARG IMAGE_REGISTRY=docker.m.daocloud.io\n", source)
        self.assertRegex(
            source, r"FROM \$\{IMAGE_REGISTRY\}/library/python:[^@]+@sha256:[a-f0-9]{64}"
        )
        self.assertIn("https://mirrors.tuna.tsinghua.edu.cn", source)
        self.assertIn("https://pypi.tuna.tsinghua.edu.cn/simple", source)
        self.assertIn("--require-hashes -r requirements.txt", source)

    def test_registry_override_applies_only_to_build_and_preserves_environment(self):
        env = self.root / "production settings.env"
        content = "ADMIN_PASSWORD=custom-secret\n"
        env.write_text(content)
        for registry in (
            "mirror.example.com",
            "mirror.example.com:5443/dockerhub/",
            "localhost:5000",
        ):
            with self.subTest(registry=registry):
                self.commands.unlink(missing_ok=True)
                result = self.run_deploy("--registry", registry, "--env-file", env.name)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(env.read_text(), content)
                builds = [call for call in self.calls() if "build" in call]
                self.assertEqual(len(builds), 1)
                self.assertEqual(
                    builds[0][-3:],
                    ["build", "--build-arg", "IMAGE_REGISTRY=" + registry.rstrip("/")],
                )
                self.assertFalse(
                    any("--build-arg" in call for call in self.calls() if "build" not in call)
                )

    def test_invalid_registry_is_rejected_before_docker_or_config_changes(self):
        for registry in (
            "",
            "https://mirror.example.com",
            "user:secret@mirror.example.com",
            "mirror.example.com/path?token=secret",
            "mirror.example.com;touch injected",
            "mirror.example.com/path:tag",
            "mirror.example.com/../path",
            "mirror",
        ):
            with self.subTest(registry=registry):
                result = self.run_deploy("--registry", registry)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("secret", result.stderr)
                self.assertFalse(self.commands.exists())
                self.assertFalse((self.project / ".env").exists())

    def test_custom_environment_resolves_relative_path_from_callers_directory(self):
        env = self.root / "production settings.env"
        env.write_text("ADMIN_PASSWORD=custom-secret\n")
        result = self.run_deploy("--env-file", env.name)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.project / ".env").exists())
        for call in self.calls():
            if "--env-file" in call:
                self.assertEqual(call[call.index("--env-file") + 1], str(env))
                self.assertEqual(call[call.index("--project-directory") + 1], str(self.project))

    def test_missing_custom_environment_does_not_create_a_default_or_start_services(self):
        result = self.run_deploy("--env-file", "missing.env")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("不存在", result.stderr)
        self.assertFalse((self.project / ".env").exists())
        self.assertFalse(
            any("build" in call or "up" in call and "--help" not in call for call in self.calls())
        )

    def test_preflight_failures_stop_before_environment_initialization(self):
        for failure in ("daemon", "plugin", "unsupported"):
            with self.subTest(failure=failure):
                result = self.run_deploy(failure=failure)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.project / ".env").exists())

    def test_failed_deployment_returns_failure_and_does_not_report_success(self):
        for failure in ("config", "build", "wait", "exec"):
            with self.subTest(failure=failure):
                self.commands.unlink(missing_ok=True)
                result = self.run_deploy("--build", failure=failure)
                self.assertEqual(result.returncode, 23, result.stderr)
                self.assertIn("部署失败", result.stderr)
                self.assertNotIn("部署完成", result.stdout)
                self.assertTrue((self.project / ".env").is_file())
                self.assertTrue(any("ps" in call for call in self.calls()))
                self.assertFalse(any("down" in call for call in self.calls()))
                if failure in ("config", "build"):
                    self.assertFalse(
                        any("up" in call and "--help" not in call for call in self.calls())
                    )

    def test_help_and_invalid_arguments_do_not_touch_configuration(self):
        self.assertEqual(self.run_deploy("--help").returncode, 0)
        for arguments in (("--env-file",), ("--registry",), ("--unknown",)):
            self.assertNotEqual(self.run_deploy(*arguments).returncode, 0)
        self.assertFalse((self.project / ".env").exists())
        self.assertFalse(self.commands.exists())

    def test_service_names_match_containers_and_keep_existing_volume(self):
        compose = (PROJECT / "compose.yaml").read_text()
        self.assertTrue(compose.startswith("name: nexus_office\n"))
        for service in ("server", "editor"):
            self.assertIn(
                f"  {service}:\n    container_name: ${{COMPOSE_PROJECT_NAME}}-{service}\n", compose
            )
        self.assertIn("- document-data:/data", compose)
        self.assertIn("CODE_INTERNAL_URL: http://editor", compose)
        self.assertIn("WOPI_BASE_URL: http://server:8000", compose)
        self.assertIn("allow server; deny all", compose)
        nginx = (PROJECT / "onlyoffice/ds-office.conf").read_text()
        self.assertIn("set $workspace server:8000;", nginx)

    def test_upgrade_only_replaces_legacy_services_when_idle(self):
        self.environment["DEPLOY_TEST_CONTAINERS"] = (
            "oo ab12 running\nfiles cd34 running\nother ef56 running\n"
        )
        self.assertNotEqual(self.run_deploy(failure="busy").returncode, 0)
        self.assertFalse(any(call[0] in {"stop", "rm"} for call in self.calls()))
        self.assertEqual(self.run_deploy().returncode, 0)
        changes = [call for call in self.calls() if call[0] in {"stop", "rm"}]
        self.assertEqual(changes, [["stop", "ab12", "cd34"], ["rm", "ab12", "cd34"]])

    def test_single_listener_for_workspace_and_editor(self):
        compose = (PROJECT / "compose.yaml").read_text()
        example = (PROJECT / ".env.example").read_text()
        self.assertEqual(compose.count("ports:"), 1)
        self.assertIn('ports: ["${OFFICE_PORT:-19061}:80"]', compose)
        self.assertIn("CODE_PUBLIC_URL: self", compose)
        self.assertIn("OFFICE_PORT=19061", example)
        for obsolete in ("OFFICE_IP", "OFFICE_EDITOR_PORT"):
            self.assertNotIn(obsolete, compose + example)

    def test_official_engine_is_pinned_and_deployment_leaves_other_services_alone(self):
        self.assertRegex(
            (PROJECT / "compose.yaml").read_text(),
            r"image: docker\.m\.daocloud\.io/onlyoffice/documentserver:10[.]0@sha256:[a-f0-9]{64}",
        )
        self.assertNotIn("CODE_BASE_IMAGE=", (PROJECT / ".env.example").read_text())
        self.assertNotIn("nexus_ppt", (PROJECT / "compose.yaml").read_text())
        self.assertEqual(self.run_deploy().returncode, 0)
        for call in self.calls():
            self.assertFalse(set(call).intersection({"stop", "rm", "prune", "tag", "down"}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
