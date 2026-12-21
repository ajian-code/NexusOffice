"""Persistent operation records without credentials, tickets or request bodies."""

import time
from contextlib import closing


class AuditLog:
    def __init__(self, database):
        self.database = database

    def record(
        self,
        *,
        action,
        status,
        request_id,
        client_id="",
        actor="",
        display_name="",
        file_id="",
        address="",
        error="",
        file_name="",
        mode="",
        grant_id="",
    ):
        with closing(self.database()) as db, db:
            db.execute(
                "INSERT INTO audit_events (created_at, action, status, request_id, client_id, "
                "actor, display_name, file_id, address, error, file_name, mode, grant_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    time.time(),
                    action,
                    status,
                    request_id,
                    client_id,
                    actor,
                    display_name,
                    file_id,
                    address,
                    error,
                    file_name,
                    mode,
                    grant_id,
                ),
            )

    def search(
        self,
        *,
        page=1,
        page_size=30,
        client_id="",
        action="",
        failed=False,
        important=False,
        search="",
    ):
        clauses, values = [], []
        if client_id:
            clauses.append("client_id=?")
            values.append(client_id)
        if action:
            clauses.append("action=?")
            values.append(action)
        if failed:
            clauses.append("status>=400")
        elif important:
            clauses.append(
                "(status>=400 OR action IN ('revoke_grant','delete_file','restore_file',"
                "'purge_file','delete_version','delete_versions','restore_version','delete_storage_object',"
                "'save_general_settings','save_storage_settings','update_storage_connection',"
                "'nas_save','migrate_storage','switch_database','create_client','update_client',"
                "'rotate_client_key'))"
            )
        if search:
            clauses.append(
                "(display_name LIKE ? ESCAPE '\\' OR file_id LIKE ? ESCAPE '\\' "
                "OR file_name LIKE ? ESCAPE '\\' OR request_id LIKE ? ESCAPE '\\' "
                "OR actor LIKE ? ESCAPE '\\' OR client_id LIKE ? ESCAPE '\\' "
                "OR grant_id LIKE ? ESCAPE '\\')"
            )
            escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            values.extend([f"%{escaped}%"] * 7)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with closing(self.database()) as db:
            total = db.execute("SELECT COUNT(*) FROM audit_events" + where, values).fetchone()[0]
            rows = db.execute(
                "SELECT * FROM audit_events" + where + " ORDER BY id DESC LIMIT ? OFFSET ?",
                (*values, page_size, (page - 1) * page_size),
            ).fetchall()
            return {
                "items": [dict(row) for row in rows],
                "total": total,
                "page": page,
                "pageSize": page_size,
            }
