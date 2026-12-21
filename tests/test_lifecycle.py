"""Application lifecycle regression tests against isolated databases."""

import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from nexus.application.config import AppConfig
from nexus.application.factory import create_app
from nexus.application.runtime import Runtime
from tests.support import PROJECT, ServiceCase


class ImportTests(unittest.TestCase):
    def test_import_does_not_require_credentials_or_create_data(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory) / "uninitialized"
            environment = {**os.environ, "DATA_DIR": str(data), "PYTHONDONTWRITEBYTECODE": "1"}
            environment.pop("ADMIN_PASSWORD", None)
            result = subprocess.run(
                [sys.executable, "-c", "import app"],
                cwd=PROJECT,
                env=environment,
                capture_output=True,
                timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertFalse(data.exists())


class LifecycleTests(ServiceCase):
    def test_same_credentials_preserve_sessions_across_process_startup(self):
        headers = self.administrator()
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from nexus.application.config import AppConfig; "
                "from nexus.application.runtime import Runtime; "
                "Runtime(AppConfig.from_environment()).start()",
            ],
            cwd=PROJECT,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(self.client.get("/api/v1/auth/session", headers=headers).status_code, 200)

    def test_changed_credentials_invalidate_old_sessions(self):
        headers = self.administrator()
        with patch.dict(
            os.environ,
            {"ADMIN_USERNAME": "updated-admin", "ADMIN_PASSWORD": "Changed-$test#password"},
        ):
            changed = AppConfig.from_environment()
        with TestClient(create_app(changed, background_tasks=False)) as second:
            self.assertEqual(second.get("/api/v1/auth/session", headers=headers).status_code, 401)
            old_login = second.post(
                "/api/v1/admin/login",
                headers={"Origin": changed.app_origin},
                json={
                    "username": self.runtime.config.admin_username,
                    "password": self.runtime.config.admin_password,
                },
            )
            self.assertEqual(old_login.status_code, 401)
            response = second.post(
                "/api/v1/admin/login",
                headers={"Origin": changed.app_origin},
                json={"username": changed.admin_username, "password": changed.admin_password},
            )
            self.assertEqual(response.status_code, 200)
            Runtime(changed).start()
            headers["Authorization"] = "Bearer " + response.json()["token"]
            self.assertEqual(second.get("/api/v1/auth/session", headers=headers).status_code, 200)

    def test_application_instances_do_not_share_data(self):
        self.upload()
        with tempfile.TemporaryDirectory() as directory:
            config = replace(self.runtime.config, data=Path(directory))
            with TestClient(create_app(config, background_tasks=False)) as second:
                self.assertEqual(second.get("/api/v1/files", headers=self.alpha).json(), [])
        self.assertEqual(len(self.client.get("/api/v1/files", headers=self.alpha).json()), 1)

    def test_readiness_requires_the_database(self):
        import sqlite3

        with patch.object(
            self.runtime, "database", side_effect=sqlite3.OperationalError("offline")
        ):
            self.assertEqual(self.client.get("/ready").status_code, 503)

    def test_successful_activity_is_not_an_audit_event(self):
        file_id = self.upload()
        _, ticket = self.grant(file_id)
        browser = self.browser(ticket)
        self.wopi(browser, file_id)
        response = self.client.post(
            "/api/v1/embed/activity",
            headers=browser,
            json={"active": True, "presenting": False, "dirty": False},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.runtime.audit.search(action="editor_activity")["total"], 0)

    def test_route_event_name_survives_handler_rename(self):
        from nexus.routes import auth

        route = next(
            r for r in auth.router.routes if getattr(r, "path", "") == "/api/v1/admin/login"
        )
        original = route.endpoint.__name__
        route.endpoint.__name__ = "renamed_login_handler"
        self.addCleanup(setattr, route.endpoint, "__name__", original)
        self.administrator()
        self.assertEqual(self.runtime.audit.search(action="admin_login")["total"], 1)
