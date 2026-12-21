"Per-application dependencies, initialized explicitly during application startup."

import asyncio
import json
from contextlib import closing
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, Request

from nexus.application.credentials import AdminCredentials
from nexus.application.pages import Pages
from nexus.audit import AuditLog
from nexus.database import connect_database, initialize_database
from nexus.maintenance import recover_restore
from nexus.recovery import RecoveryStore
from nexus.storage import Storage


class Runtime:
    def __init__(self, config):
        self.config = config
        self.pages = Pages(config.root)
        self.editor_actions = {}
        self.force_receipts = {}
        self.discovery_time = 0.0
        self.discovery_lock = asyncio.Lock()

    def database(self):
        return connect_database(self.config.data)

    def start(self):
        from nexus.application.bootstrap import bootstrap_clients

        recover_restore(self.config.data)
        initialize_database(self.config.data)
        self.storage = Storage(self.config.data)
        self.preferences = self.storage.settings
        self.recovery = RecoveryStore(self.config.data, self.storage.locks)
        self.audit = AuditLog(self.database)
        with closing(self.database()) as db, db:
            db.execute(
                "INSERT OR IGNORE INTO settings (name, value) VALUES ('instance', ?)",
                (json.dumps({"id": uuid4().hex}),),
            )
            self.instance_id = self.preferences.setting("instance", {}, db)["id"]
        bootstrap_clients(self)
        self.credentials = AdminCredentials(
            self.config, self.database, self.storage.key_path.read_bytes()
        )


def runtime_for(request: Request) -> Runtime:
    return request.app.state.runtime


RuntimeDependency = Annotated[Runtime, Depends(runtime_for)]
