"Validated process configuration; constructing it performs no filesystem writes."

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from nexus.schemas import origin


@dataclass(frozen=True)
class AppConfig:
    root: Path
    data: Path
    app_origin: str
    code_public_url: str
    code_internal_url: str
    wopi_base_url: str
    admin_client_id: str
    admin_username: str
    admin_password: str = field(repr=False)
    bootstrap_clients: list = field(default_factory=list, repr=False)

    allow_lan_access: bool = True

    @classmethod
    def from_environment(cls):
        root = Path(__file__).resolve().parents[2]
        username = os.environ.get("ADMIN_USERNAME", "admin").strip()
        password = os.environ.get("ADMIN_PASSWORD", "")
        if not username or len(username) > 64 or not 1 <= len(password) <= 256:
            raise RuntimeError("Set ADMIN_USERNAME and ADMIN_PASSWORD (1-256 characters) in .env")
        lan_access = os.environ.get("ALLOW_LAN_ACCESS", "true").lower()
        if lan_access not in {"true", "false"}:
            raise RuntimeError("ALLOW_LAN_ACCESS must be true or false")
        editor = os.environ.get("CODE_PUBLIC_URL", "http://127.0.0.1:9983")
        return cls(
            root,
            Path(os.environ.get("DATA_DIR", root / "data")),
            origin(os.environ.get("APP_ORIGIN", "http://127.0.0.1:8873")),
            editor if editor == "self" else origin(editor),
            os.environ.get("CODE_INTERNAL_URL", "http://127.0.0.1:9983").rstrip("/"),
            os.environ.get("WOPI_BASE_URL", "http://server:8000").rstrip("/"),
            os.environ.get("ADMIN_CLIENT_ID", "local"),
            username,
            password,
            json.loads(os.environ.get("API_CLIENTS_JSON", "[]")),
            lan_access == "true",
        )
