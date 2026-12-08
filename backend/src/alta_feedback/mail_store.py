"""Tables of the «Почта» section in feedback.db: its users, sessions and the audit log.

They live in the same database as the forms so the nightly backup covers them too.
"""

import json
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from alta_feedback import uploads
from alta_feedback.mail_auth import EDITABLE_ROLES, OWNER, READER, ROLES
from alta_feedback.mail_compose import (
    DEFAULT_SETTINGS,
    DEFAULT_SIGNATURE_LANG,
    LEGACY_SIGNATURE_LANG,
    Recipient,
    Usage,
)
from alta_feedback.mail_files import Attachment
from alta_feedback.mail_inbound import Incoming
from alta_feedback.mail_template import LEGACY_SETTINGS, first_version
from alta_feedback.store import Store, iso

# Inbound attachments share the disk with the database and case files; Gmail keeps every original.
FILES_QUOTA = 2 * 1024**3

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

CREATE TABLE IF NOT EXISTS mail_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mail_drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    recipients TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    test INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'ready'
);

CREATE TABLE IF NOT EXISTS mail_sent (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_id INTEGER NOT NULL,
    tg_id INTEGER NOT NULL,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    at TEXT NOT NULL,
    test INTEGER NOT NULL DEFAULT 0,
    ok INTEGER NOT NULL,
    provider_id TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS mail_sent_time ON mail_sent (at);
CREATE INDEX IF NOT EXISTS mail_sent_author ON mail_sent (tg_id, at);
CREATE INDEX IF NOT EXISTS mail_sent_recipient ON mail_sent (recipient, at);

CREATE TABLE IF NOT EXISTS mail_inbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at TEXT NOT NULL,
    message_id TEXT NOT NULL UNIQUE,
    from_addr TEXT NOT NULL,
    from_name TEXT NOT NULL,
    to_addr TEXT NOT NULL,
    subject TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    in_reply_to TEXT NOT NULL,
    refs TEXT NOT NULL,
    text TEXT NOT NULL,
    html TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new'
);
CREATE INDEX IF NOT EXISTS mail_inbox_time ON mail_inbox (received_at);

CREATE TABLE IF NOT EXISTS mail_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inbox_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    content_type TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    path TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS mail_files_inbox ON mail_files (inbox_id);

CREATE TABLE IF NOT EXISTS mail_draft_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    content_type TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    path TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS mail_draft_files_draft ON mail_draft_files (draft_id);

CREATE TABLE IF NOT EXISTS mail_test_ok (
    tg_id INTEGER NOT NULL,
    version TEXT NOT NULL,
    at TEXT NOT NULL,
    PRIMARY KEY (tg_id, version)
);

-- Every save of the letter template is a new row; the newest is what letters use. Rows are never
-- changed, a rollback adds a copy (restored_from). tg_id NULL: version 1, seeded from the code.
CREATE TABLE IF NOT EXISTS mail_template_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    texts TEXT NOT NULL,
    tg_id INTEGER,
    at TEXT NOT NULL,
    restored_from INTEGER
);
"""
ADDED_COLUMNS = (
    ("mail_users", "test_email", "TEXT"),
    ("mail_drafts", "inbound_id", "INTEGER"),
    ("mail_sent", "version", "TEXT"),
    ("mail_users", "bot_blocked_at", "TEXT"),
    ("mail_users", "test_email_pending", "TEXT"),
    ("mail_users", "test_email_token", "TEXT"),
    # File names of the letter as it went out, JSON list: the sent log shows what was attached.
    ("mail_sent", "attachments", "TEXT"),
    # sr / ru / en; NULL is a letter from before the choice, signed in Russian.
    ("mail_drafts", "signature_lang", "TEXT"),
    ("mail_sent", "signature_lang", "TEXT"),
    # 1: the author switched the template's greeting off; NULL is a letter from before the switch.
    ("mail_drafts", "no_greeting", "INTEGER"),
    # mail_sent.id of the test the author confirmed: times have one-second precision, so a new test
    # in the same second as the confirmation would otherwise look confirmed. NULL: a legacy row.
    ("mail_test_ok", "test_id", "INTEGER"),
)


def parse_time(raw: str | None) -> datetime | None:
    return datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) if raw else None


def sent_row(row: sqlite3.Row) -> dict:
    return {
        **dict(row),
        "attachments": json.loads(row["attachments"]) if row["attachments"] else [],
        "signature_lang": row["signature_lang"] or LEGACY_SIGNATURE_LANG,
    }


class MailStore:
    def __init__(self, store: Store, files_quota: int = FILES_QUOTA) -> None:
        self.store = store
        self.files_quota = files_quota
        with store.connect() as db:
            db.executescript(SCHEMA)
            for table, column, kind in ADDED_COLUMNS:
                if column not in {row[1] for row in db.execute(f"PRAGMA table_info({table})")}:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
            self.seed_template(db)

    @staticmethod
    def seed_template(db: sqlite3.Connection) -> None:
        """Version 1 on the first start: one statement, so two workers starting together add one row."""
        names = ",".join("?" * len(LEGACY_SETTINGS))
        rows = db.execute(
            f"SELECT key, value FROM mail_settings WHERE key IN ({names})", tuple(LEGACY_SETTINGS)
        )
        saved = {row["key"]: json.loads(row["value"]) for row in rows}
        db.execute(
            "INSERT INTO mail_template_versions (texts, tg_id, at) SELECT ?, NULL, ?"
            " WHERE NOT EXISTS (SELECT 1 FROM mail_template_versions)",
            (json.dumps(first_version(saved), ensure_ascii=False), iso(datetime.now(UTC))),
        )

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

    def grant(self, tg_id: int, role: str, now: datetime) -> bool:
        """Sets a role ahead of the first sign-in (the row is created) or for an existing user.

        It does not let anyone in: the sign-in checks stay as they are, and the owner is never changed.
        """
        if role not in EDITABLE_ROLES:
            return False
        with self.store.connect() as db:
            cur = db.execute(
                "INSERT INTO mail_users (tg_id, name, username, role, created_at) VALUES (?, '', '', ?, ?)"
                " ON CONFLICT (tg_id) DO UPDATE SET role = excluded.role WHERE mail_users.role != ?",
                (tg_id, role, iso(now), OWNER),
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

    def audit(self, tg_id: int, action: str, now: datetime, **detail: object) -> int:
        with self.store.connect() as db:
            cur = db.execute(
                "INSERT INTO mail_audit (at, tg_id, action, detail) VALUES (?, ?, ?, ?)",
                (iso(now), tg_id, action, json.dumps(detail, ensure_ascii=False)),
            )
            return int(cur.lastrowid or 0)

    def update_audit(self, entry_id: int, **detail: object) -> None:
        """Adds the outcome to an entry written before the send, so the link in the notice stays the same."""
        with self.store.connect() as db:
            row = db.execute("SELECT detail FROM mail_audit WHERE id = ?", (entry_id,)).fetchone()
            if row is not None:
                merged = {**json.loads(row["detail"]), **detail}
                db.execute(
                    "UPDATE mail_audit SET detail = ? WHERE id = ?",
                    (json.dumps(merged, ensure_ascii=False), entry_id),
                )

    def audit_entry(self, entry_id: int) -> dict | None:
        with self.store.connect() as db:
            row = db.execute(
                "SELECT a.*, u.name, u.username FROM mail_audit a LEFT JOIN mail_users u USING (tg_id)"
                " WHERE a.id = ?",
                (entry_id,),
            ).fetchone()
        return {**dict(row), "detail": json.loads(row["detail"])} if row else None

    def set_bot_reach(self, tg_id: int, blocked: bool, now: datetime) -> None:
        with self.store.connect() as db:
            db.execute(
                "UPDATE mail_users SET bot_blocked_at = ? WHERE tg_id = ?",
                (iso(now) if blocked else None, tg_id),
            )

    def audit_log(self, limit: int = 200) -> list[dict]:
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT a.*, u.name, u.username FROM mail_audit a LEFT JOIN mail_users u USING (tg_id)"
                " ORDER BY a.id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [{**dict(row), "detail": json.loads(row["detail"])} for row in rows]

    def set_test_email(self, tg_id: int, email: str) -> None:
        with self.store.connect() as db:
            db.execute(
                "UPDATE mail_users SET test_email = ?, test_email_pending = NULL, test_email_token = NULL"
                " WHERE tg_id = ?",
                (email, tg_id),
            )

    def propose_test_email(self, tg_id: int, email: str, token: str) -> None:
        """The new address waits for its link; until then tests still go to the confirmed one."""
        with self.store.connect() as db:
            db.execute(
                "UPDATE mail_users SET test_email_pending = ?, test_email_token = ? WHERE tg_id = ?",
                (email, token, tg_id),
            )

    def confirm_test_email(self, tg_id: int, token: str) -> str | None:
        with self.store.connect() as db:
            row = db.execute(
                "UPDATE mail_users SET test_email = test_email_pending, test_email_pending = NULL,"
                " test_email_token = NULL WHERE tg_id = ? AND test_email_token = ?"
                " AND test_email_pending IS NOT NULL RETURNING test_email",
                (tg_id, token),
            ).fetchone()
            return row["test_email"] if row else None

    def settings(self) -> dict:
        with self.store.connect() as db:
            rows = db.execute("SELECT key, value FROM mail_settings").fetchall()
        saved = {row["key"]: json.loads(row["value"]) for row in rows if row["key"] in DEFAULT_SETTINGS}
        return {**DEFAULT_SETTINGS, **saved}

    def save_settings(self, values: dict) -> None:
        with self.store.connect() as db:
            db.executemany(
                "INSERT INTO mail_settings (key, value) VALUES (?, ?)"
                " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                [(key, json.dumps(values[key], ensure_ascii=False)) for key in DEFAULT_SETTINGS],
            )

    @staticmethod
    def template_row(row: sqlite3.Row) -> dict:
        return {**dict(row), "texts": json.loads(row["texts"])}

    def template(self) -> dict:
        """The texts of the newest version: what every letter is rendered with."""
        with self.store.connect() as db:
            row = db.execute("SELECT texts FROM mail_template_versions ORDER BY id DESC LIMIT 1").fetchone()
        return json.loads(row["texts"]) if row else {}

    def template_version(self, version_id: int) -> dict | None:
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM mail_template_versions WHERE id = ?", (version_id,)).fetchone()
        return self.template_row(row) if row else None

    def template_versions(self) -> list[dict]:
        """Newest first, with the author's name (empty for version 1)."""
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT v.*, u.name FROM mail_template_versions v LEFT JOIN mail_users u USING (tg_id)"
                " ORDER BY v.id DESC"
            ).fetchall()
        return [self.template_row(row) for row in rows]

    def add_template_version(
        self, texts: dict, tg_id: int, now: datetime, restored_from: int | None = None
    ) -> int:
        with self.store.connect() as db:
            cur = db.execute(
                "INSERT INTO mail_template_versions (texts, tg_id, at, restored_from) VALUES (?, ?, ?, ?)",
                (json.dumps(texts, ensure_ascii=False), tg_id, iso(now), restored_from),
            )
            return int(cur.lastrowid or 0)

    def add_draft(
        self,
        tg_id: int,
        recipients: list[Recipient],
        subject: str,
        body: str,
        test: bool,
        now: datetime,
        inbound_id: int | None = None,
        signature_lang: str = DEFAULT_SIGNATURE_LANG,
        no_greeting: bool = False,
    ) -> int:
        packed = json.dumps([[item.email, item.name] for item in recipients], ensure_ascii=False)
        with self.store.connect() as db:
            cur = db.execute(
                "INSERT INTO mail_drafts"
                " (tg_id, created_at, recipients, subject, body, test, inbound_id, signature_lang,"
                " no_greeting) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    tg_id, iso(now), packed, subject, body, int(test), inbound_id, signature_lang,
                    int(no_greeting),
                ),
            )
            return int(cur.lastrowid or 0)

    def draft(self, draft_id: int) -> dict | None:
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM mail_drafts WHERE id = ?", (draft_id,)).fetchone()
        if row is None:
            return None
        recipients = [Recipient(email, name) for email, name in json.loads(row["recipients"])]
        return {
            **dict(row),
            "recipients": recipients,
            "files": self.draft_files(draft_id),
            "signature_lang": row["signature_lang"] or LEGACY_SIGNATURE_LANG,
            "no_greeting": bool(row["no_greeting"]),
        }

    @property
    def outgoing_dir(self) -> Path:
        return self.store.path.parent / "mail-out-files"

    def has_room_for(self, incoming: int) -> bool:
        return uploads.has_room(self.outgoing_dir, incoming, quota=self.files_quota)

    def add_draft_files(self, draft_id: int, files: list[Attachment]) -> None:
        """Files go to disk under a random name; the name the recipient sees stays in the table."""
        self.outgoing_dir.mkdir(parents=True, exist_ok=True)
        with self.store.connect() as db:
            for item in files:
                path = f"{draft_id}-{secrets.token_hex(8)}"
                (self.outgoing_dir / path).write_bytes(item.data)
                db.execute(
                    "INSERT INTO mail_draft_files (draft_id, name, content_type, bytes, sha256, path)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (draft_id, item.name, item.content_type, len(item.data), item.sha256, path),
                )

    def share_draft_files(self, from_draft: int, to_draft: int) -> None:
        """A test to self carries the same files: the rows point at the same stored bytes."""
        with self.store.connect() as db:
            db.execute(
                "INSERT INTO mail_draft_files (draft_id, name, content_type, bytes, sha256, path)"
                " SELECT ?, name, content_type, bytes, sha256, path FROM mail_draft_files"
                " WHERE draft_id = ? ORDER BY id",
                (to_draft, from_draft),
            )

    def draft_files(self, draft_id: int) -> list[dict]:
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT id, name, content_type, bytes, sha256, path FROM mail_draft_files"
                " WHERE draft_id = ? ORDER BY id",
                (draft_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def attachments_of(self, draft: dict) -> tuple[Attachment, ...]:
        return tuple(
            Attachment(item["name"], item["content_type"], (self.outgoing_dir / item["path"]).read_bytes())
            for item in draft["files"]
        )

    def claim_draft(self, draft_id: int, tg_id: int) -> bool:
        """ready → sending once: a second click on «Отправить» finds it taken."""
        with self.store.connect() as db:
            cur = db.execute(
                "UPDATE mail_drafts SET status = 'sending' WHERE id = ? AND tg_id = ? AND status = 'ready'",
                (draft_id, tg_id),
            )
            return cur.rowcount > 0

    def finish_draft(self, draft_id: int, status: str) -> None:
        with self.store.connect() as db:
            db.execute("UPDATE mail_drafts SET status = ? WHERE id = ?", (status, draft_id))

    def usage(self, tg_id: int, recipients: list[Recipient], digest: str, now: datetime) -> Usage:
        """Successful sends only: a failed attempt does not eat the limits."""
        hour, day = iso(now - timedelta(hours=1)), iso(now - timedelta(days=1))
        emails = [item.email for item in recipients]
        marks = ",".join("?" * len(emails)) or "''"
        with self.store.connect() as db:

            def count(sql: str, *args: object) -> int:
                return int(db.execute(sql, args).fetchone()[0])

            author_hour = count(
                "SELECT COUNT(*) FROM mail_sent WHERE ok = 1 AND tg_id = ? AND at > ?", tg_id, hour
            )
            author_day = count(
                "SELECT COUNT(*) FROM mail_sent WHERE ok = 1 AND tg_id = ? AND at > ?", tg_id, day
            )
            global_day = count("SELECT COUNT(*) FROM mail_sent WHERE ok = 1 AND at > ?", day)
            per_recipient = db.execute(
                f"SELECT recipient, COUNT(*) FROM mail_sent WHERE ok = 1 AND test = 0 AND at > ?"
                f" AND recipient IN ({marks}) GROUP BY recipient",
                (day, *emails),
            ).fetchall()
            duplicates = db.execute(
                f"SELECT DISTINCT recipient FROM mail_sent WHERE ok = 1 AND test = 0 AND content_hash = ?"
                f" AND recipient IN ({marks})",
                (digest, *emails),
            ).fetchall()
        return Usage(
            author_hour,
            author_day,
            global_day,
            {row[0]: row[1] for row in per_recipient},
            frozenset(row[0] for row in duplicates),
        )

    def record_sent(
        self,
        draft: dict,
        recipient: str,
        digest: str,
        ok: bool,
        provider_id: str,
        error: str,
        now: datetime,
        version: str = "",
        attachments: list[str] | None = None,
    ) -> None:
        with self.store.connect() as db:
            db.execute(
                "INSERT INTO mail_sent (draft_id, tg_id, recipient, subject, content_hash, at, test, ok,"
                " provider_id, error, version, attachments, signature_lang)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    draft["id"],
                    draft["tg_id"],
                    recipient,
                    draft["subject"],
                    digest,
                    iso(now),
                    draft["test"],
                    int(ok),
                    provider_id,
                    error,
                    version,
                    json.dumps(attachments, ensure_ascii=False) if attachments else None,
                    draft.get("signature_lang") or LEGACY_SIGNATURE_LANG,
                ),
            )

    def last_test(self, tg_id: int, version: str) -> datetime | None:
        """When the author last got a test of exactly this version of the letter."""
        with self.store.connect() as db:
            row = db.execute(
                "SELECT MAX(at) FROM mail_sent WHERE tg_id = ? AND test = 1 AND ok = 1 AND version = ?",
                (tg_id, version),
            ).fetchone()
        return parse_time(row[0])

    def approve_test(self, tg_id: int, version: str, now: datetime) -> None:
        """The author looked at the test of this version in their mailbox and said it is fine."""
        with self.store.connect() as db:
            db.execute(
                "INSERT INTO mail_test_ok (tg_id, version, at, test_id) VALUES (?, ?, ?,"
                " (SELECT MAX(id) FROM mail_sent WHERE tg_id = ? AND test = 1 AND ok = 1 AND version = ?))"
                " ON CONFLICT (tg_id, version) DO UPDATE SET at = excluded.at, test_id = excluded.test_id",
                (tg_id, version, iso(now), tg_id, version),
            )

    def latest_test_confirmed(self, tg_id: int, version: str) -> bool:
        """The author confirmed exactly the latest test of this version, not an earlier one."""
        with self.store.connect() as db:
            test = db.execute(
                "SELECT id, at FROM mail_sent WHERE tg_id = ? AND test = 1 AND ok = 1 AND version = ?"
                " ORDER BY id DESC LIMIT 1",
                (tg_id, version),
            ).fetchone()
            approval = db.execute(
                "SELECT at, test_id FROM mail_test_ok WHERE tg_id = ? AND version = ?", (tg_id, version)
            ).fetchone()
        if test is None or approval is None:
            return False
        if approval["test_id"] is not None:
            return approval["test_id"] == test["id"]
        # Legacy row without test_id: only a confirmation strictly later than the test counts.
        return parse_time(approval["at"]) > parse_time(test["at"])

    def sent_of(self, draft_id: int) -> list[dict]:
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT * FROM mail_sent WHERE draft_id = ? ORDER BY id", (draft_id,)
            ).fetchall()
            return [sent_row(row) for row in rows]

    def sent_log(self, limit: int = 200) -> list[dict]:
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT s.*, u.name FROM mail_sent s LEFT JOIN mail_users u USING (tg_id)"
                " ORDER BY s.id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [sent_row(row) for row in rows]

    def sent_by_drafts(self, draft_ids: list[int]) -> dict[int, list[dict]]:
        """Every recorded attempt of the given drafts, grouped by draft."""
        if not draft_ids:
            return {}
        marks = ",".join("?" * len(draft_ids))
        with self.store.connect() as db:
            rows = db.execute(
                f"SELECT * FROM mail_sent WHERE draft_id IN ({marks}) ORDER BY id", draft_ids
            ).fetchall()
        found: dict[int, list[dict]] = {}
        for row in rows:
            found.setdefault(row["draft_id"], []).append(sent_row(row))
        return found

    def unread(self) -> int:
        with self.store.connect() as db:
            return db.execute("SELECT COUNT(*) FROM mail_inbox WHERE status != 'answered'").fetchone()[0]

    def notified_today(self, action: str, now: datetime) -> bool:
        with self.store.connect() as db:
            row = db.execute(
                "SELECT 1 FROM mail_audit WHERE action = ? AND at > ?", (action, iso(now - timedelta(days=1)))
            ).fetchone()
            return row is not None

    @property
    def files_dir(self) -> Path:
        return self.store.path.parent / "mail-files"

    def add_incoming(self, item: Incoming, now: datetime) -> int | None:
        """Stores the letter and its files; None when the same Message-ID is already in the inbox.

        Over the quota or short of disk the letter is kept without its files: they stay in Gmail.
        """
        with self.store.connect() as db:
            cur = db.execute(
                "INSERT OR IGNORE INTO mail_inbox (received_at, message_id, from_addr, from_name, to_addr,"
                " subject, sent_at, in_reply_to, refs, text, html) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    iso(now),
                    item.message_id,
                    item.from_addr,
                    item.from_name,
                    item.to_addr,
                    item.subject,
                    item.sent_at,
                    item.in_reply_to,
                    item.references,
                    item.text,
                    item.html,
                ),
            )
            if not cur.rowcount:
                return None
            inbox_id = int(cur.lastrowid or 0)
            incoming_bytes = sum(len(attachment.data) for attachment in item.attachments)
            if not uploads.has_room(self.files_dir, incoming_bytes, quota=self.files_quota):
                return inbox_id
            for index, attachment in enumerate(item.attachments, start=1):
                path = self.files_dir / f"{inbox_id}-{index}"
                path.write_bytes(attachment.data)
                db.execute(
                    "INSERT INTO mail_files (inbox_id, name, content_type, bytes, path)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (inbox_id, attachment.name, attachment.content_type, len(attachment.data), path.name),
                )
            return inbox_id

    def inbox(self, limit: int = 200) -> list[dict]:
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT i.id, i.received_at, i.from_addr, i.from_name, i.subject, i.status,"
                " (SELECT COUNT(*) FROM mail_files f WHERE f.inbox_id = i.id) AS files"
                " FROM mail_inbox i ORDER BY i.id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(row) for row in rows]

    def incoming(self, inbox_id: int) -> dict | None:
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM mail_inbox WHERE id = ?", (inbox_id,)).fetchone()
            if row is None:
                return None
            files = db.execute(
                "SELECT * FROM mail_files WHERE inbox_id = ? ORDER BY id", (inbox_id,)
            ).fetchall()
            return {**dict(row), "references": row["refs"], "files": [dict(item) for item in files]}

    def file_of(self, inbox_id: int, file_id: int) -> tuple[dict, Path] | None:
        with self.store.connect() as db:
            row = db.execute(
                "SELECT * FROM mail_files WHERE id = ? AND inbox_id = ?", (file_id, inbox_id)
            ).fetchone()
        return (dict(row), self.files_dir / row["path"]) if row else None

    def mark_answered(self, inbox_id: int) -> None:
        with self.store.connect() as db:
            db.execute("UPDATE mail_inbox SET status = 'answered' WHERE id = ?", (inbox_id,))
