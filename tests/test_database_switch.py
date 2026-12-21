import sqlite3
from contextlib import closing
from unittest.mock import MagicMock, patch

from nexus.database_switch import check_idle, database_access, persist, snapshot
from nexus.remote_database import ConnectionSettings, current, remote
from tests.support import ServiceCase

API = "/api/v1/admin/database"
CONFIG = {
    "engine": "postgresql",
    "host": "db.example",
    "port": 5432,
    "database": "office",
    "username": "owner",
    "password": "private-test-credential",
}


class DatabaseTests(ServiceCase):
    def test_only_admin_can_connect(self):
        with patch("nexus.routes.settings.remote") as connect:
            for endpoint in ("test", "switch"):
                response = self.client.post(f"{API}/{endpoint}", json=CONFIG, headers=self.alpha)
                self.assertIn(response.status_code, (401, 403))
            connect.assert_not_called()

    def test_connection_test_does_not_change_active_database(self):
        admin = self.administrator()
        with patch("nexus.routes.settings.remote") as connect:
            connect.return_value.execute.return_value.fetchone.return_value = (1,)
            result = self.client.post(f"{API}/test", json=CONFIG, headers=admin)
            self.assertEqual(result.json()["error"], "DATABASE_NOT_EMPTY")
            connect.side_effect = OSError(CONFIG["password"])
            result = self.client.post(f"{API}/test", json=CONFIG, headers=admin)
            self.assertEqual(result.status_code, 400)
            self.assertNotIn(CONFIG["password"], result.text)
        self.assertEqual(current(self.runtime.config.data).engine, "sqlite")

    def test_encrypted_configuration_omits_password(self):
        directory = self.runtime.config.data
        admin = self.administrator()
        config = ConnectionSettings(**CONFIG)
        persist(directory, config)
        self.assertNotIn(CONFIG["password"].encode(), (directory / "database.enc").read_bytes())
        self.assertEqual(current(directory), config)
        with patch("nexus.database.remote", side_effect=lambda _: self.local_database(directory)):
            response = self.client.get("/api/v1/admin/settings", headers=admin)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("password", response.json()["database"])
            self.assertNotIn(CONFIG["password"], response.text)
        persist(directory, ConnectionSettings(engine="sqlite"))

    @staticmethod
    def local_database(directory):
        db = sqlite3.connect(directory / "service.sqlite3")
        db.row_factory = sqlite3.Row
        return db

    def test_concurrent_request_and_editor_protect_migration(self):
        admin = self.administrator()
        with database_access(self.runtime.config.data):
            result = self.client.post(f"{API}/switch", json=CONFIG, headers=admin)
            self.assertEqual(result.json()["error"], "DATABASE_BUSY")
        file_id = self.upload()
        _, ticket = self.grant(file_id)
        self.wopi(self.browser(ticket), file_id)
        with patch("nexus.database_switch.remote") as connect:
            result = self.client.post(f"{API}/switch", json=CONFIG, headers=admin)
            self.assertEqual(result.json()["error"], "DATABASE_IN_USE")
            connect.assert_not_called()

    def test_failed_copy_preserves_source(self):
        admin = self.administrator()
        file_id = self.upload()
        with patch("nexus.database_switch.remote") as connect:
            connect.return_value.execute.return_value.fetchone.return_value = None
            with patch("nexus.database_switch.copy_tables", side_effect=OSError):
                result = self.client.post(f"{API}/switch", json=CONFIG, headers=admin)
        self.assertEqual(result.json()["error"], "DATABASE_SWITCH_FAILED")
        self.assertEqual(current(self.runtime.config.data).engine, "sqlite")
        with closing(self.runtime.database()) as source, closing(sqlite3.connect(":memory:")) as db:
            snapshot(source, db)
            self.assertEqual(db.execute("SELECT id FROM files").fetchone()[0], file_id)

    def test_migration_pages_composite_keys_and_retains_old_errors(self):
        file_id = self.upload()
        with closing(self.runtime.database()) as source, closing(sqlite3.connect(":memory:")) as db:
            source.execute(
                "UPDATE files SET save_error='NAS_CONFLICT',save_error_at=1 WHERE id=?", (file_id,)
            )
            source.executemany(
                "INSERT INTO request_buckets VALUES (?,?,?)", [("batch", i, i) for i in range(1001)]
            )
            source.commit()
            self.assertFalse(check_idle(source))
            self.assertTrue(check_idle(source, migration=True))
            snapshot(source, db)
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM request_buckets WHERE client_id='batch'"
                ).fetchone()[0],
                1001,
            )
            self.assertEqual(
                db.execute("SELECT save_error FROM files WHERE id=?", (file_id,)).fetchone()[0],
                "NAS_CONFLICT",
            )

    def test_mysql_save_waiter_can_read_peer_commit(self):
        with patch("pymysql.connect", return_value=MagicMock()) as connect:
            remote(ConnectionSettings(**(CONFIG | {"engine": "mysql", "port": 3306}))).close()
        self.assertIn("READ COMMITTED", connect.call_args.kwargs["init_command"])
