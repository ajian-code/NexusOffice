"""Only authorized private HTTP hosts need CODE's TLS scheme compatibility."""

import unittest
from types import SimpleNamespace

from nexus.origins import wopi_message_origin


class Tests(unittest.TestCase):
    def test_only_private_http_with_https_editor_is_encoded(self):
        config = SimpleNamespace(allow_lan_access=True, code_public_url="https://ppt.example.com")
        for origin in (
            "http://192.168.101.241:8872",
            "http://localhost:8872",
            "http://[fd00::1]:8872",
        ):
            self.assertEqual(wopi_message_origin(config, origin), "HTTP" + origin[4:])
        for origin in (
            "https://ppt.example.com",
            "https://192.168.101.241:8872",
            "http://public.example",
        ):
            self.assertEqual(wopi_message_origin(config, origin), origin)
        config.allow_lan_access = False
        self.assertEqual(
            wopi_message_origin(config, "http://192.168.101.241:8872"),
            "http://192.168.101.241:8872",
        )
        config.allow_lan_access = True
        config.code_public_url = "http://localhost:9982"
        self.assertEqual(
            wopi_message_origin(config, "http://192.168.101.241:8872"),
            "http://192.168.101.241:8872",
        )
