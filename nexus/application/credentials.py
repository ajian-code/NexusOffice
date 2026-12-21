"Administrator credentials and atomic invalidation only when credentials change."

import hashlib
import hmac
import json
import secrets
from contextlib import closing


class AdminCredentials:
    def __init__(self, config, database, key):
        self.salt = secrets.token_bytes(16)
        self.password_hash = self.hash_password(config.admin_password)
        identity = json.dumps(
            [config.admin_client_id, config.admin_username, config.admin_password]
        )
        fingerprint = hmac.new(key, identity.encode(), hashlib.sha256).hexdigest()
        with closing(database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT value FROM settings WHERE name='admin_credentials'"
            ).fetchone()
            if previous is None or not hmac.compare_digest(previous[0], fingerprint):
                db.execute("DELETE FROM workspaces WHERE is_admin=1")
                db.execute(
                    "INSERT OR REPLACE INTO settings VALUES ('admin_credentials', ?)",
                    (fingerprint,),
                )

    def hash_password(self, password):
        return hashlib.pbkdf2_hmac("sha256", password.encode(), self.salt, 600_000)
