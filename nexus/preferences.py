"""Persistent application preferences shared by HTTP and maintenance tasks."""

import json
from contextlib import closing

from nexus.configuration import DEFAULTS
from nexus.database import connect_database


class Preferences:
    def __init__(self, directory):
        self.directory = directory

    def database(self):
        return connect_database(self.directory)

    def setting(self, name: str, default: dict, db=None) -> dict:
        if db is None:
            with closing(self.database()) as connection:
                return self.setting(name, default, connection)
        row = db.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
        return json.loads(row[0]) if row else dict(default)

    def general(self, db=None) -> dict:
        return {**DEFAULTS, **self.setting("general", DEFAULTS, db)}

    def limit(self, db=None) -> int:
        return self.general(db)["maxUploadMB"] * 1024 * 1024

    def set_setting(self, db, name: str, value: dict):
        db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (name, json.dumps(value)))
