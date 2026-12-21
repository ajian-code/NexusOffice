import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi.testclient import TestClient

from nexus.application.config import AppConfig
from nexus.application.factory import create_app

PROJECT = Path(__file__).resolve().parents[1]


PPTX_DECLARATION = (
    '<ct:Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-'
    'officedocument.presentationml.presentation.main+xml"/>'
)
PPTX_RELS = (
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Target="ppt/presentation.xml" Type="http://schemas.openxmlformats.'
    'org/officeDocument/2006/relationships/officeDocument"/></Relationships>'
)


def pptx(text="original"):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for part, xml in {
            "[Content_Types].xml": '<ct:Types xmlns:ct="http://schemas.openxmlformats.org/'
            f'package/2006/content-types">{PPTX_DECLARATION}</ct:Types>',
            "_rels/.rels": PPTX_RELS,
            "ppt/presentation.xml": f"<presentation>{text}</presentation>",
        }.items():
            # Keep repeated fixtures byte-identical across ZIP timestamp boundaries.
            info = zipfile.ZipInfo(part, date_time=(2026, 1, 1, 0, 0, 0))
            archive.writestr(info, xml)
    return stream.getvalue()


class Discovery:
    def __init__(self, extensions=("docx", "xlsx", "pptx")):
        self.extensions = extensions

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def get(self, url):
        import httpx

        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            content=(
                "<wopi-discovery><app>"
                + "".join(
                    f'<action ext="{ext}" name="{mode}" urlsrc="http://code/browser/{ext}/cool.html?"/>'
                    for ext in self.extensions
                    for mode in ("edit", "view")
                )
                + "</app></wopi-discovery>"
            ).encode(),
        )


class ServiceCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="nexus-service-test-")
        self.addCleanup(directory.cleanup)
        env = {
            "DATA_DIR": directory.name,
            "ADMIN_CLIENT_ID": "alpha",
            "ADMIN_USERNAME": "admin",
            "ADMIN_PASSWORD": "Admin@123456",
            "API_CLIENTS_JSON": json.dumps(
                [
                    {
                        "id": "alpha",
                        "key_hash": hashlib.sha256(b"a" * 64).hexdigest(),
                        "origins": ["https://alpha.example"],
                    },
                    {
                        "id": "beta",
                        "key_hash": hashlib.sha256(b"b" * 64).hexdigest(),
                        "origins": ["https://beta.example"],
                    },
                ]
            ),
        }
        environment = patch.dict(os.environ, env)
        environment.start()
        self.addCleanup(environment.stop)
        self.application = create_app(AppConfig.from_environment(), background_tasks=False)
        self.client = TestClient(self.application)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.runtime = self.application.state.runtime
        self.alpha = {"X-Client-Id": "alpha", "Authorization": "Bearer " + "a" * 64}
        self.beta = {"X-Client-Id": "beta", "Authorization": "Bearer " + "b" * 64}
        self.discovery = patch.object(httpx, "AsyncClient", return_value=Discovery())
        self.discovery.start()
        self.addCleanup(self.discovery.stop)

    def upload(self, content=None):
        response = self.client.post(
            "/api/v1/files", headers=self.alpha, files={"file": ("测试.pptx", content or pptx())}
        )
        self.assertEqual(response.status_code, 201)
        return response.json()["id"]

    def grant(self, file_id, mode="edit", download=False, origin="https://alpha.example"):
        response = self.client.post(
            f"/api/v1/files/{file_id}/grants",
            headers=self.alpha,
            json={
                "mode": mode,
                "userId": "alice",
                "displayName": "Alice",
                "parentOrigin": origin,
                "allowDownload": download,
            },
        )
        self.assertEqual(response.status_code, 201)
        grant = response.json()
        ticket = grant["url"].split("#ticket=")[1]
        return grant, {"grantId": grant["id"], "ticket": ticket}

    def browser(self, ticket):
        response = self.client.post("/api/v1/embed/exchange", json=ticket)
        self.assertEqual(response.status_code, 200)
        return {"Authorization": "Bearer " + response.json()["token"]}

    def wopi(self, browser, file_id):
        response = self.client.post("/api/v1/embed/session", headers=browser)
        self.assertEqual(response.status_code, 200)
        session = response.json()
        source = urlsplit(parse_qs(urlsplit(session["editorUrl"]).query)["WOPISrc"][0])
        self.assertTrue(source.path.endswith(f"/files/{file_id}"))
        return f"{source.path}?access_token={session['accessToken']}"

    def workspace(self, tenant="alpha", key="a" * 64):
        response = self.client.post(
            "/api/v1/auth/login",
            headers={"Origin": self.runtime.config.app_origin},
            json={"clientId": tenant, "apiKey": key},
        )
        self.assertEqual(response.status_code, 200)
        return {
            "Authorization": "Bearer " + response.json()["token"],
            "Origin": self.runtime.config.app_origin,
        }

    def administrator(self):
        response = self.client.post(
            "/api/v1/admin/login",
            headers={"Origin": self.runtime.config.app_origin},
            json={"username": "admin", "password": "Admin@123456"},
        )
        self.assertEqual(response.status_code, 200)
        return {
            "Authorization": "Bearer " + response.json()["token"],
            "Origin": self.runtime.config.app_origin,
        }

    def new_client(self, admin):
        response = self.client.post(
            "/api/v1/admin/clients",
            headers=admin,
            json={"clientId": "gamma", "name": "业务平台", "origins": ["https://gamma.example"]},
        )
        self.assertEqual(response.status_code, 201)
        return response.json()["apiKey"]

    def object_key(self, file_id, file_hash):
        with closing(self.runtime.database()) as db:
            return db.execute(
                "SELECT object_key FROM blobs WHERE file_id=? AND hash=?", (file_id, file_hash)
            ).fetchone()[0]

    def object_storage(self):
        objects = {}

        class MemoryStore:
            def __init__(self, config, *, probe=False):
                self.config = config

            def key(self, name):
                return (self.config["bucket"], self.config["prefix"], name)

            def size(self, name):
                return len(objects[self.key(name)])

            def put(self, name, content):
                objects[self.key(name)] = content

            def get(self, name, limit):
                return objects[self.key(name)]

            def delete(self, name):
                objects.pop(self.key(name), None)

        for target in ("nexus.storage.ObjectStore", "nexus.storage_profiles.ObjectStore"):
            mocked = patch(target, MemoryStore)
            mocked.start()
            self.addCleanup(mocked.stop)
        config = {
            "provider": "s3",
            "endpoint": "https://objects.example",
            "bucket": "presentations",
            "region": "test-1",
            "accessKeyId": "test-id",
            "secretAccessKey": "private-storage-secret",
            "prefix": "nexus-ppt",
        }
        return config, objects

    def remote_file(self, writable=True):
        import httpx

        admin = self.administrator()
        self.client.patch(
            "/api/v1/admin/clients/alpha",
            headers=admin,
            json={
                "name": "alpha",
                "origins": ["https://alpha.example"],
                "enabled": True,
                "fileOrigins": ["https://files.example"],
            },
        )
        state = {
            "content": pptx("caller original"),
            "version": "v1",
            "failed": False,
            "writes": 0,
            "requests": 0,
        }
        callback_token = "private-caller-file-token"

        def handle(request):
            state["requests"] += 1
            self.assertEqual(request.headers["Authorization"], "Bearer " + callback_token)
            if request.headers["If-Match"] != '"' + state["version"] + '"':
                return httpx.Response(412)
            if request.method == "PUT":
                if state.get("status"):
                    return httpx.Response(state["status"])
                if state["failed"]:
                    return httpx.Response(503)
                self.assertTrue(request.headers["Idempotency-Key"])
                state["content"] = request.content
                state["version"] = "v2"
                state["writes"] += 1
                state["media"] = request.headers["Content-Type"]
            return httpx.Response(
                200,
                headers={"ETag": '"' + state["version"] + '"'},
                content=state["content"] if request.method == "GET" else b"",
            )

        client_class = httpx.Client
        mocked = patch(
            "nexus.external_files.httpx.Client",
            side_effect=lambda **kwargs: client_class(
                **kwargs, transport=httpx.MockTransport(handle)
            ),
        )
        mocked.start()
        self.addCleanup(mocked.stop)
        body = {
            "externalId": "caller-file-1",
            "name": "caller.pptx",
            "version": "v1",
            "size": len(state["content"]),
            "readUrl": "https://files.example/content/1",
            "writeUrl": "https://files.example/content/1" if writable else None,
            "callbackToken": callback_token,
        }
        return body, state
