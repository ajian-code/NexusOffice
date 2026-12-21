"""Regression coverage for concurrent io."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event
from unittest.mock import patch

from nexus.services import catalog
from nexus.services.security import digest
from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def test_slow_storage_does_not_hold_database_writer(self):
        file_id = self.upload()
        entered, release = Event(), Event()
        original = catalog.file_content

        def slow_read(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(5))
            return original(*args, **kwargs)

        with (
            patch.object(catalog, "file_content", side_effect=slow_read),
            ThreadPoolExecutor() as pool,
        ):
            future = pool.submit(
                self.client.get, f"/api/v1/files/{file_id}/download", headers=self.alpha
            )
            try:
                self.assertTrue(entered.wait(3))
                # A different caller must remain able to authorize a file while IO is pending.
                with closing(self.runtime.database()) as db, db:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute("UPDATE clients SET name='beta updated' WHERE id='beta'")
                self.assertEqual(
                    self.client.get("/api/v1/files", headers=self.beta).status_code, 200
                )
            finally:
                release.set()
            self.assertEqual(future.result().status_code, 200)

    def test_slow_upload_does_not_hold_database_writer(self):
        entered, release = Event(), Event()
        original = self.runtime.storage.write_to

        def slow_write(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(5))
            return original(*args, **kwargs)

        with (
            patch.object(self.runtime.storage, "write_to", side_effect=slow_write),
            ThreadPoolExecutor() as pool,
        ):
            future = pool.submit(self.upload)
            try:
                self.assertTrue(entered.wait(3))
                with closing(self.runtime.database()) as db, db:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute("UPDATE clients SET name='beta updated' WHERE id='beta'")
                self.assertEqual(self.client.get("/api/v1/files", headers=self.beta).json(), [])
            finally:
                release.set()
            self.assertTrue(future.result())

    def test_metadata_is_consistent_during_concurrent_saves(self):
        file_id = self.upload()
        _, ticket = self.grant(file_id)
        wopi = self.wopi(self.browser(ticket), file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "shared"})
        variants = [pptx("changed" * index) for index in range(1, 25)]
        expected = {digest(content): len(content) for content in [pptx(), *variants]}
        contents = wopi.replace("?", "/contents?")

        def operation(index):
            if index % 2:
                response = self.client.get(f"/api/v1/files/{file_id}", headers=self.alpha)
                self.assertEqual(response.status_code, 200)
                row = response.json()
                self.assertEqual(row["size"], expected[row["version"]])
            else:
                response = self.client.post(
                    contents,
                    content=variants[index // 2],
                    headers={
                        "X-WOPI-Override": "PUT",
                        "X-WOPI-Lock": "shared",
                    },
                )
                self.assertEqual(response.status_code, 200)

        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(operation, range(48)))
