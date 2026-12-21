"""Per-view activity leases, independent of WOPI traffic and document locks."""

import time

from fastapi import HTTPException
from pydantic import BaseModel, Field

AWAY_SECONDS = 300
WARNING_SECONDS = 780
PAUSE_SECONDS = 900
DISCONNECTED_SECONDS = 120


class Activity(BaseModel):
    active: bool = Field(strict=True)
    presenting: bool = Field(strict=True)
    dirty: bool = Field(strict=True)


def register(db, grant_id):
    now = time.time()
    db.execute(
        "INSERT INTO editor_presence VALUES (?, ?, ?, ?, 0, 0)",
        (grant_id, now, now, 0),
    )


def heartbeat(db, grant_id, report):
    now = time.time()
    row = db.execute("SELECT * FROM editor_presence WHERE grant_id=?", (grant_id,)).fetchone()
    if row is None or row["paused"]:
        raise HTTPException(409, "SESSION_PAUSED")
    db.execute(
        "UPDATE editor_presence SET last_seen=?, last_activity=?, dirty_at=?, presenting=? "
        "WHERE grant_id=?",
        (
            now,
            now if report.active or report.presenting else row["last_activity"],
            now if report.dirty else 0,
            report.presenting,
            grant_id,
        ),
    )
    return snapshot(db, grant_id)


def snapshot(db, grant_id):
    row = db.execute("SELECT * FROM editor_presence WHERE grant_id=?", (grant_id,)).fetchone()
    if row is None:
        return {"state": "opening"}
    remaining = max(0, row["last_activity"] + PAUSE_SECONDS - time.time())
    state = "active"
    if row["paused"]:
        state = "paused"
    elif not row["presenting"]:
        idle = PAUSE_SECONDS - remaining
        state = (
            "warning" if idle >= WARNING_SECONDS else "away" if idle >= AWAY_SECONDS else "active"
        )
    return {"state": state, "remainingSeconds": remaining}


def pause(db, grant_id):
    """End only this view; retain its grant for displaying the paused shell."""
    now = time.time()
    db.execute("UPDATE editor_presence SET paused=1 WHERE grant_id=?", (grant_id,))
    db.execute("UPDATE sessions SET expires=MIN(expires, ?) WHERE grant_id=?", (now, grant_id))
    db.execute("UPDATE grants SET ticket_expires=0 WHERE id=?", (grant_id,))


def reap(db):
    """Recover abandoned views only after their reported changes reached storage."""
    now = time.time()
    rows = db.execute(
        "SELECT p.grant_id FROM editor_presence p JOIN grants g ON g.id=p.grant_id "
        "JOIN files f ON f.id=g.file_id WHERE p.paused=0 AND "
        "(p.last_seen<? OR (p.presenting=0 AND p.last_activity<?)) "
        "AND (p.dirty_at=0 OR f.saved_at>p.dirty_at)",
        (now - DISCONNECTED_SECONDS, now - PAUSE_SECONDS),
    ).fetchall()
    for row in rows:
        pause(db, row["grant_id"])
    db.execute("DELETE FROM editor_presence WHERE grant_id NOT IN (SELECT id FROM grants)")


def members(db, file_id):
    now = time.time()
    rows = db.execute(
        "SELECT g.user_id, MAX(p.last_activity) AS active_at, MAX(p.presenting) AS presenting "
        "FROM editor_presence p JOIN grants g ON g.id=p.grant_id "
        "WHERE g.file_id=? AND g.revoked=0 AND g.expires>? AND p.paused=0 AND p.last_seen>? "
        "GROUP BY g.user_id",
        (file_id, now, now - DISCONNECTED_SECONDS),
    ).fetchall()
    return {
        row["user_id"]: "away"
        if not row["presenting"] and now - row["active_at"] >= AWAY_SECONDS
        else "active"
        for row in rows
    }
