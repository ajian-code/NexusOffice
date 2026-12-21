"""Regression coverage for storage browser."""

import io
import json
from contextlib import closing
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from nexus.configuration import StorageSettings
from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def test_storage_browser_boundaries_pagination_and_managed_protection(self):
        from botocore.exceptions import ClientError

        config = {
            "provider": "s3",
            "endpoint": "https://objects.example",
            "bucket": "presentations",
            "accessKeyId": "test-id",
            "secretAccessKey": "private-secret",
            "prefix": "nexus-ppt",
        }
        path = "/api/v1/admin/settings/storage"
        self.assertEqual(self.client.post(path + "/objects", json=config).status_code, 403)
        self.assertEqual(
            self.client.post(path + "/objects", headers=self.alpha, json=config).status_code, 403
        )
        self.assertEqual(
            self.client.post(path + "/objects", headers=self.workspace(), json=config).status_code,
            403,
        )
        admin = self.administrator()
        file_id = self.upload()
        with closing(self.runtime.database()) as db, db:
            file_hash = db.execute(
                "SELECT current_hash FROM files WHERE id=?", (file_id,)
            ).fetchone()[0]
            self.runtime.storage.profiles.save_configuration(
                StorageSettings.model_validate(config).model_dump(), db
            )
            db.execute(
                "UPDATE blobs SET profile_id=? WHERE hash=?",
                (self.runtime.storage.profiles.active_profile(db), file_hash),
            )
        key = self.object_key(file_id, file_hash)
        client = MagicMock()
        client.list_objects_v2.return_value = {
            "Contents": [
                {
                    "Key": f"nexus-ppt/{key}",
                    "Size": 123,
                    "LastModified": datetime(2026, 10, 9, tzinfo=UTC),
                },
                {
                    "Key": "nexus-ppt-extra/outside.txt",
                    "Size": 0,
                    "LastModified": datetime(2026, 10, 9, tzinfo=UTC),
                },
            ],
            "NextContinuationToken": "next-page",
        }
        with patch("boto3.client", return_value=client):
            listed = self.client.post(
                path + "/objects", headers=admin, json={**config, "cursor": "page-two"}
            ).json()
            self.assertEqual(listed["nextCursor"], "next-page")
            self.assertEqual(len(listed["objects"]), 1)
            self.assertEqual(listed["objects"][0]["linkedDocuments"], 1)
            self.assertEqual(listed["objects"][0]["displayName"], "测试.pptx")
            self.assertEqual(client.list_objects_v2.call_args.kwargs["Prefix"], "nexus-ppt/")
            self.assertEqual(
                client.list_objects_v2.call_args.kwargs["ContinuationToken"], "page-two"
            )
            other_bucket = self.client.post(
                path + "/objects", headers=admin, json={**config, "bucket": "other-bucket"}
            ).json()
            self.assertTrue(other_bucket["objects"][0]["protected"])
            self.assertEqual(other_bucket["objects"][0]["linkedDocuments"], 0)
            protected = {**config, "name": key}
            deleted = self.client.post(path + "/object/delete", headers=admin, json=protected)
            self.assertEqual(deleted.status_code, 409)
            client.delete_object.assert_not_called()
            with closing(self.runtime.database()) as db:
                self.assertIsNotNone(
                    db.execute("SELECT id FROM files WHERE id=?", (file_id,)).fetchone()
                )
                self.assertIsNotNone(
                    db.execute("SELECT hash FROM blobs WHERE hash=?", (file_hash,)).fetchone()
                )
            for name in ("../outside", "/outside", "sub/../outside", "bad\\name"):
                invalid = self.client.post(
                    path + "/object/download", headers=admin, json={**config, "name": name}
                )
                self.assertEqual(invalid.status_code, 422)
            client.get_object.assert_not_called()
            client.list_objects_v2.side_effect = ClientError(
                {"Error": {"Code": "AccessDenied"}, "ResponseMetadata": {"HTTPStatusCode": 403}},
                "ListObjectsV2",
            )
            denied = self.client.post(path + "/objects", headers=admin, json=config)
            self.assertEqual(denied.json(), {"error": "STORAGE_ACCESS_DENIED"})
            self.assertNotIn(config["secretAccessKey"], denied.text)

    def test_storage_browser_cannot_delete_managed_original_or_revoke_sessions(self):
        config = {
            "provider": "s3",
            "endpoint": "https://objects.example",
            "bucket": "presentations",
            "accessKeyId": "test-id",
            "secretAccessKey": "private-secret",
            "prefix": "nexus-ppt",
        }
        admin = self.administrator()
        first = self.upload(pptx("original"))
        self.upload(pptx("shared"))
        _, ticket = self.grant(first)
        browser = self.browser(ticket)
        wopi = self.wopi(browser, first)
        with closing(self.runtime.database()) as db, db:
            self.runtime.storage.profiles.save_configuration(
                StorageSettings.model_validate(config).model_dump(), db
            )
            db.execute(
                "UPDATE blobs SET profile_id=?", (self.runtime.storage.profiles.active_profile(db),)
            )
            original = db.execute("SELECT current_hash FROM files WHERE id=?", (first,)).fetchone()[
                0
            ]
        client = MagicMock()
        with patch("boto3.client", return_value=client):
            path = "/api/v1/admin/settings/storage/object/delete"
            response = self.client.post(
                path, headers=admin, json={**config, "name": self.object_key(first, original)}
            )
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.json()["error"], "STORAGE_MANAGED_OBJECT")
            self.assertEqual(self.client.get(wopi).status_code, 200)
            with closing(self.runtime.database()) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM files").fetchone()[0], 2)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM blobs").fetchone()[0], 2)
            client.delete_object.assert_not_called()

    def test_storage_directory_listing_and_nested_upload(self):
        config = {
            "provider": "s3",
            "endpoint": "https://objects.example",
            "bucket": "presentations",
            "accessKeyId": "test-id",
            "secretAccessKey": "private-secret",
            "prefix": "nexus-ppt",
        }
        admin = self.administrator()
        client = MagicMock()
        client.list_objects_v2.return_value = {
            "Contents": [],
            "CommonPrefixes": [{"Prefix": "nexus-ppt/folder/child/"}],
        }
        path = "/api/v1/admin/settings/storage"
        with patch("boto3.client", return_value=client):
            response = self.client.post(
                path + "/objects", headers=admin, json={**config, "directory": "folder"}
            )
            self.assertEqual(response.json()["folders"], ["folder/child/"])
            self.assertEqual(client.list_objects_v2.call_args.kwargs["Prefix"], "nexus-ppt/folder/")
            self.assertEqual(client.list_objects_v2.call_args.kwargs["Delimiter"], "/")
            invalid = self.client.post(
                path + "/objects", headers=admin, json={**config, "directory": "../other"}
            )
            self.assertEqual(invalid.status_code, 422)
            response = self.client.post(
                path + "/object/upload",
                headers=admin,
                data={"config": json.dumps({**config, "name": "folder/file.txt"})},
                files={"file": ("file.txt", b"text")},
            )
            self.assertEqual(response.status_code, 201)
            self.assertEqual(client.put_object.call_args.kwargs["Key"], "nexus-ppt/folder/file.txt")

    def test_storage_browser_upload_download_delete_and_no_overwrite(self):
        from botocore.exceptions import ClientError

        config = {
            "provider": "s3",
            "endpoint": "https://objects.example",
            "bucket": "presentations",
            "accessKeyId": "test-id",
            "secretAccessKey": "private-secret",
            "prefix": "nexus-ppt",
        }
        path = "/api/v1/admin/settings/storage/object"
        admin = self.administrator()
        client = MagicMock()
        with patch("boto3.client", return_value=client):
            body = {**config, "name": "说明.txt"}
            response = self.client.post(
                path + "/upload",
                headers=admin,
                data={"config": json.dumps(body)},
                files={"file": ("说明.txt", b"hello", "text/plain")},
            )
            self.assertEqual(response.status_code, 201)
            arguments = client.put_object.call_args.kwargs
            self.assertEqual(arguments["IfNoneMatch"], "*")
            self.assertEqual(arguments["Key"], "nexus-ppt/说明.txt")
            self.assertEqual(arguments["ContentType"], "text/plain")
            stream = io.BytesIO(b"hello")
            client.get_object.return_value = {"Body": stream}
            response = self.client.post(path + "/download", headers=admin, json=body)
            self.assertEqual(response.content, b"hello")
            self.assertTrue(stream.closed)
            self.assertIn("filename*=UTF-8''", response.headers["Content-Disposition"])
            self.assertEqual(
                self.client.post(path + "/delete", headers=admin, json=body).status_code, 204
            )
            client.delete_object.assert_called_once_with(
                Bucket="presentations", Key="nexus-ppt/说明.txt"
            )
            client.put_object.side_effect = ClientError(
                {
                    "Error": {"Code": "PreconditionFailed"},
                    "ResponseMetadata": {"HTTPStatusCode": 412},
                },
                "PutObject",
            )
            exists = self.client.post(
                path + "/upload",
                headers=admin,
                data={"config": json.dumps(body)},
                files={"file": ("说明.txt", b"replacement")},
            )
            self.assertEqual(exists.json()["error"], "STORAGE_OBJECT_EXISTS")
