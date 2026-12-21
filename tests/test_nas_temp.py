"""Per-connection temporary folders and bounded cleanup."""

from unittest.mock import MagicMock, call, patch

from fastapi import HTTPException

from nexus import remote_temp, storage_temp
from nexus.object_store import ObjectStore
from tests.support import ServiceCase


class Tests(ServiceCase):
    def test_object_connection_keeps_temp_folder(self):
        config, objects = self.object_storage()
        admin = self.administrator()
        path = "/api/v1/admin/settings"
        for provider in ("s3", "aliyun"):
            config.update(provider=provider, tempFolder="办公缓存")
            result = self.client.post(path + "/storage", headers=admin, json=config)
            self.assertEqual(result.status_code, 200, result.text)
            settings = self.client.get(path, headers=admin).json()
            self.assertEqual(settings["storage"]["tempFolder"], "办公缓存")
            self.assertFalse(objects)

    def test_same_share_keeps_old_owned_folders_for_cleanup(self):
        new = {"tempFolder": "new"}
        storage_temp.remember(new, {"tempFolder": "old"})
        self.assertTrue(storage_temp.reserved(new, "old/recovery/file.xlsx"))
        self.assertEqual([v["tempFolder"] for v in storage_temp.folders(new)], ["new", "old"])

    def test_names_are_single_components(self):
        for name in ("..", "../work", "a\\b", "Documents", "a.", "a/b"):
            with self.subTest(name=name), self.assertRaises(HTTPException):
                storage_temp.validate(name)
        self.assertEqual(storage_temp.validate(""), "")
        self.assertTrue(storage_temp.reserved({"tempFolder": "Cache"}, "cache/temp/a"))
        self.assertFalse(storage_temp.reserved({"tempFolder": "Cache"}, "cache2/report.xlsx"))

    @patch("nexus.remote_temp.ObjectStore")
    def test_collect_only_expired_generated_files(self, store):
        temp = "缓存/temp/mine-" + storage_temp.temporary()
        copy = "缓存/recovery/mine-" + storage_temp.recovery("a.xlsx", "a" * 64)

        def page(*names):
            return {
                "objects": [{"name": n, "updatedAt": "2000-01-01T00:00:00+00:00"} for n in names],
                "nextCursor": "",
            }

        client = store.return_value
        client.list_objects.side_effect = [
            page(temp, temp.replace("mine-", "foreign-"), "缓存/temp/notes.txt"),
            page(copy, "缓存/recovery/report.xlsx"),
        ]
        remote_temp.collect_objects({"tempFolder": "缓存"}, "mine")
        self.assertEqual(client.delete.call_args_list, [call(temp), call(copy)])

    def test_oss_read_limit(self):
        store = ObjectStore.__new__(ObjectStore)
        stream = MagicMock()
        stream.iter_bytes.return_value = [b"abc", b"de"]
        with patch.object(store, "open", return_value=stream):
            self.assertEqual(store.get("file", 5), b"abcde")
            with self.assertRaises(HTTPException) as raised:
                store.get("file", 4)
            self.assertEqual(raised.exception.status_code, 413)
        self.assertEqual(stream.close.call_count, 2)
