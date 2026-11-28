"""Tables of the «Почта» section in feedback.db: its users, sessions and the audit log.

They live in the same database as the forms so the nightly backup covers them too.
"""

import json
import sqlite3
from datetime import UTC, datetime

from alta_feedback.mail_auth import OWNER, READER, ROLES
from alta_feedback.store import Store, iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS mail_users (
    tg_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    username TEXT NOT NULL,
    role TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_login_at TEXT,
    checked_at TEXT,
    member_ok_at TEXT,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS mail_sessions (
    sid TEXT PRIMARY KEY,
    tg_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS mail_sessions_user ON mail_sessions (tg_id);

CREATE TABLE IF NOT EXISTS mail_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    tg_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS mail_audit_time ON mail_audit (at);
"""


def parse_time(raw: str | None) -> datetime | None:
    return datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) if raw else None


class MailStore:
    def __init__(self, store: Store) -> None:
        self.store = store
        with store.connect() as db:
            db.executescript(SCHEMA)

    def login(self, tg_id: int, name: str, username: str, owner_id: int, now: datetime) -> dict:
        """Creates the user on first sign-in (reader, or owner for the configured id) and returns them."""
        role = OWNER if tg_id == owner_id else READER
        with self.store.connect() as db:
            db.execute(
                "INSERT INTO mail_users (tg_id, name, username, role, created_at) VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT (tg_id) DO UPDATE SET name = excluded.name, username = excluded.username",
                (tg_id, name, username, role, iso(now)),
            )
            # The owner is whoever the configuration says, even if the row was created earlier.
            if tg_id == owner_id:
                db.execute("UPDATE mail_users SET role = ? WHERE tg_id = ?", (OWNER, tg_id))
            db.execute("UPDATE mail_users SET last_login_at = ? WHERE tg_id = ?", (iso(now), tg_id))
            return self.user_in(db, tg_id) or {}

    @staticmethod
    def user_in(db: sqlite3.Connection, tg_id: int) -> dict | None:
        row = db.execute("SELECT * FROM mail_users WHERE tg_id = ?", (tg_id,)).fetchone()
        return dict(row) if row else None

    def user(self, tg_id: int) -> dict | None:
        with self.store.connect() as db:
            return self.user_in(db, tg_id)

    def users(self) -> list[dict]:
        with self.store.connect() as db:
            rows = db.execute("SELECT * FROM mail_users ORDER BY active DESC, created_at").fetchall()
            return [dict(row) for row in rows]

    def set_role(self, tg_id: int, role: str) -> bool:
        if role not in ROLES or role == OWNER:
            return False
        with self.store.connect() as db:
            cur = db.execute(
                "UPDATE mail_users SET role = ? WHERE tg_id = ? AND role != ?", (role, tg_id, OWNER)
            )
            return cur.rowcount > 0

    def record_check(self, tg_id: int, member: bool, now: datetime) -> None:
        """A definite answer from Telegram: a non-member is switched off and their sessions end."""
        with self.store.connect() as db:
            if member:
                db.execute(
                    "UPDATE mail_users SET checked_at = ?, member_ok_at = ?, active = 1 WHERE tg_id = ?",
                    (iso(now), iso(now), tg_id),
                )
            else:
                db.execute(
                    "UPDATE mail_users SET checked_at = ?, active = 0 WHERE tg_id = ?", (iso(now), tg_id)
                )
                db.execute("UPDATE mail_sessions SET revoked = 1 WHERE tg_id = ?", (tg_id,))

    def open_session(self, sid: str, tg_id: int, now: datetime, expires: datetime) -> None:
        with self.store.connect() as db:
            db.execute("DELETE FROM mail_sessions WHERE expires_at < ?", (iso(now),))
            db.execute(
                "INSERT INTO mail_sessions (sid, tg_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (sid, tg_id, iso(now), iso(expires)),
            )

    def session_alive(self, sid: str, tg_id: int, now: datetime) -> bool:
        with self.store.connect() as db:
            row = db.execute(
                "SELECT 1 FROM mail_sessions WHERE sid = ? AND tg_id = ? AND revoked = 0 AND expires_at > ?",
                (sid, tg_id, iso(now)),
            ).fetchone()
            return row is not None

    def close_session(self, sid: str) -> None:
        with self.store.connect() as db:
            db.execute("UPDATE mail_sessions SET revoked = 1 WHERE sid = ?", (sid,))

    def audit(self, tg_id: int, action: str, now: datetime, **detail: object) -> None:
        with self.store.connect() as db:
            db.execute(
                "INSERT INTO mail_audit (at, tg_id, action, detail) VALUES (?, ?, ?, ?)",
                (iso(now), tg_id, action, json.dumps(detail, ensure_ascii=False)),
            )

    def audit_log(self, limit: int = 200) -> list[dict]:
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT a.*, u.name, u.username FROM mail_audit a LEFT JOIN mail_users u USING (tg_id)"
                " ORDER BY a.id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [{**dict(row), "detail": json.loads(row["detail"])} for row in rows]
