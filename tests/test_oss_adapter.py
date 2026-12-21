"""Regression coverage for oss adapter."""

import io
import json
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from nexus.configuration import StorageSettings
from tests.support import ServiceCase


class Tests(ServiceCase):
    def test_native_oss_browser_listing_upload_and_error_mapping(self):
        import alibabacloud_oss_v2 as oss

        config = {
            "provider": "aliyun",
            "endpoint": "https://oss-cn-hangzhou.aliyuncs.com",
            "bucket": "presentations",
            "region": "cn-hangzhou",
            "accessKeyId": "test-id",
            "secretAccessKey": "private-secret",
            "prefix": "nexus-ppt",
        }
        client = MagicMock()
        client.list_objects_v2.return_value = oss.ListObjectsV2Result(
            contents=[
                oss.models.ObjectProperties(
                    key="nexus-ppt/hello.txt",
                    size=5,
                    last_modified=datetime(2026, 10, 9, tzinfo=UTC),
                )
            ],
            next_continuation_token="next-page",
        )
        admin = self.administrator()
        path = "/api/v1/admin/settings/storage"
        with patch("alibabacloud_oss_v2.Client", return_value=client):
            response = self.client.post(
                path + "/objects",
                headers=admin,
                json={**config, "search": "hello", "cursor": "page"},
            )
            self.assertEqual(response.json()["objects"][0]["name"], "hello.txt")
            request = client.list_objects_v2.call_args.args[0]
            self.assertEqual(request.prefix, "nexus-ppt/hello")
            self.assertEqual(request.continuation_token, "page")
            self.assertEqual(request.max_keys, 50)
            body = {**config, "name": "hello.txt"}
            self.assertEqual(
                self.client.post(
                    path + "/object/upload",
                    headers=admin,
                    data={"config": json.dumps(body)},
                    files={"file": ("hello.txt", b"hello")},
                ).status_code,
                201,
            )
            self.assertTrue(client.put_object.call_args.args[0].forbid_overwrite)
            client.list_objects_v2.side_effect = oss.exceptions.OperationError(
                name="ListObjectsV2",
                error=oss.exceptions.ServiceError(
                    status_code=403,
                    code="AccessDenied",
                    request_id="test",
                    message="Forbidden",
                    ec="",
                    timestamp="",
                    request_target="https://objects.example",
                ),
            )
            failed = self.client.post(path + "/objects", headers=admin, json=config)
            self.assertEqual(failed.json()["error"], "STORAGE_ACCESS_DENIED")

    def test_native_oss_adapter_uses_sdk_and_bounded_stream(self):
        from nexus.object_store import ObjectStore

        config = StorageSettings(
            provider="aliyun",
            endpoint="https://oss-cn-hangzhou.aliyuncs.com",
            bucket="nexus-presentations",
            region="cn-hangzhou",
            accessKeyId="test-id",
            secretAccessKey="test-secret",
            prefix="nexus-ppt",
            cname=True,
        ).model_dump()
        client = MagicMock()
        client.get_object.return_value.body = io.BytesIO(b"stored")
        with patch("alibabacloud_oss_v2.Client", return_value=client) as constructor:
            adapter = ObjectStore(config)
            adapter.put("file.pptx", b"stored")
            self.assertEqual(adapter.get("file.pptx", 6), b"stored")
            adapter.delete("file.pptx")
        sdk_config = constructor.call_args.args[0]
        self.assertTrue(sdk_config.use_cname)
        self.assertEqual(sdk_config.region, "cn-hangzhou")
        request = client.put_object.call_args.args[0]
        self.assertEqual(request.bucket, "nexus-presentations")
        self.assertEqual(request.key, "nexus-ppt/file.pptx")
        self.assertEqual(request.body, b"stored")
