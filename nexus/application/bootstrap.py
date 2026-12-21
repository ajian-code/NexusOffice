"""Application bootstrap."""

from __future__ import annotations

import json
import re
import secrets
import time
from contextlib import closing
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nexus.application.runtime import Runtime
from nexus.schemas import origin
from nexus.services.security import digest


def bootstrap_clients(runtime: Runtime) -> None:
    with closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM clients LIMIT 1").fetchone():
            return
        configs = runtime.config.bootstrap_clients
        ids = set()
        for config in configs:
            if (
                not re.fullmatch("[a-zA-Z0-9_-]{1,64}", config["id"])
                or not re.fullmatch("[a-f0-9]{64}", config["key_hash"])
                or config["id"] in ids
            ):
                raise RuntimeError("Invalid or duplicate API client configuration")
            ids.add(config["id"])
            db.execute(
                (
                    "INSERT INTO clients (id, name, key_hash, origins, enabled, is_admin, "
                    "created_at, key_updated_at) VALUES (?, ?, ?, ?, 1, ?, ?, ?)"
                ),
                (
                    config["id"],
                    config.get("name", config["id"]),
                    config["key_hash"],
                    json.dumps([origin(item) for item in config.get("origins", [])]),
                    int(config["id"] == runtime.config.admin_client_id),
                    time.time(),
                    time.time(),
                ),
            )
        if runtime.config.admin_client_id not in ids:
            db.execute(
                (
                    "INSERT INTO clients (id, name, key_hash, origins, enabled, is_admin, "
                    "created_at, key_updated_at) VALUES (?, ?, ?, ?, 1, 1, ?, ?)"
                ),
                (
                    runtime.config.admin_client_id,
                    "服务工作台",
                    digest(secrets.token_bytes(48)),
                    json.dumps([runtime.config.app_origin]),
                    time.time(),
                    time.time(),
                ),
            )
