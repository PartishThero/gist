"""SQLite persistence, safe migration, multi-user isolation, lifecycle & urgency logic."""

from __future__ import annotations

import hmac
import json
import logging
import re
import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    identifier TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL DEFAULT '',
    is_admin INTEGER NOT NULL DEFAULT 0,
    needs_claim INTEGER NOT NULL DEFAULT 0,
    timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    info_archive_days INTEGER NOT NULL DEFAULT 7,
    gemini_daily_limit INTEGER NOT NULL DEFAULT 250,
    telegram_api_id INTEGER,
    telegram_api_hash_enc TEXT NOT NULL DEFAULT '',
    telegram_session_string_enc TEXT NOT NULL DEFAULT '',
    telegram_phone_hint TEXT NOT NULL DEFAULT '',
    telegram_display_name TEXT NOT NULL DEFAULT '',
    gemini_api_key_enc TEXT NOT NULL DEFAULT '',
    gemini_key_hint TEXT NOT NULL DEFAULT '',
    recovery_key_hash TEXT NOT NULL DEFAULT '',
    group_title TEXT NOT NULL DEFAULT 'Workspace',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_user_sessions_user ON user_sessions(user_id);

CREATE TABLE IF NOT EXISTS password_reset_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'issued', 'completed', 'dismissed')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_pwd_reset_req_user ON password_reset_requests(user_id, status);

CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    issued_by_user_id INTEGER,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_pwd_reset_tok_user ON password_reset_tokens(user_id);

CREATE TABLE IF NOT EXISTS telegram_login_flows (
    flow_id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    phone TEXT NOT NULL,
    api_id INTEGER NOT NULL,
    api_hash_enc TEXT NOT NULL,
    phone_code_hash TEXT NOT NULL,
    temp_session_enc TEXT NOT NULL,
    step TEXT NOT NULL DEFAULT 'awaiting_code',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS monitored_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    chat_id TEXT NOT NULL,
    title TEXT NOT NULL,
    last_msg_id INTEGER NOT NULL DEFAULT 0,
    last_batch_tail TEXT NOT NULL DEFAULT '[]',
    enabled INTEGER NOT NULL DEFAULT 1,
    last_synced_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(user_id, chat_id)
);

CREATE INDEX IF NOT EXISTS idx_monitored_groups_user ON monitored_groups(user_id);

CREATE TABLE IF NOT EXISTS updates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    group_id INTEGER,
    group_title TEXT NOT NULL DEFAULT '',
    section TEXT NOT NULL CHECK(section IN ('academic', 'events', 'lost_found')),
    tag TEXT NOT NULL DEFAULT 'INFO',
    kind TEXT NOT NULL DEFAULT 'info' CHECK(kind IN ('deadline', 'event', 'info')),
    subject TEXT,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    urgency INTEGER NOT NULL DEFAULT 3 CHECK(urgency BETWEEN 1 AND 5),
    event_date TEXT,
    due_date TEXT,
    due_time TEXT,
    confidence REAL NOT NULL DEFAULT 1.0,
    supersedes_id INTEGER,
    sender_name TEXT NOT NULL,
    sender_role TEXT DEFAULT '',
    primary_msg_id INTEGER NOT NULL,
    source_msg_ids TEXT NOT NULL DEFAULT '[]',
    attachment_name TEXT DEFAULT '',
    original_excerpt TEXT NOT NULL DEFAULT '',
    telegram_link TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'done', 'pinned')),
    is_demo INTEGER NOT NULL DEFAULT 0,
    is_personal INTEGER NOT NULL DEFAULT 0,
    manual_order INTEGER,
    dismissed_at TEXT,
    edited_by_user INTEGER NOT NULL DEFAULT 0,
    acknowledged_at TEXT,
    first_seen_at TEXT,
    last_seen_at TEXT,
    snoozed_until TEXT,
    history TEXT NOT NULL DEFAULT '[]',
    suggested_change TEXT,
    msg_timestamp TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_updates_user_group_msg
    ON updates(user_id, COALESCE(group_id, 0), primary_msg_id);
CREATE INDEX IF NOT EXISTS idx_updates_user_section ON updates(user_id, section);
CREATE INDEX IF NOT EXISTS idx_updates_user_group ON updates(user_id, group_id);
CREATE INDEX IF NOT EXISTS idx_updates_status ON updates(status);
CREATE INDEX IF NOT EXISTS idx_updates_due_date ON updates(due_date);
CREATE INDEX IF NOT EXISTS idx_updates_dismissed ON updates(dismissed_at);
CREATE INDEX IF NOT EXISTS idx_updates_msg_ts ON updates(msg_timestamp DESC);

CREATE TABLE IF NOT EXISTS user_state (
    user_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY(user_id, key)
);

CREATE TABLE IF NOT EXISTS user_api_usage (
    user_id INTEGER NOT NULL,
    date_utc TEXT NOT NULL,
    requests_count INTEGER NOT NULL DEFAULT 0,
    messages_processed INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(user_id, date_utc)
);

CREATE TABLE IF NOT EXISTS sync_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS api_usage (
    date_utc TEXT PRIMARY KEY,
    requests_count INTEGER NOT NULL DEFAULT 0,
    messages_processed INTEGER NOT NULL DEFAULT 0
);
"""

MIGRATION_COLUMNS: list[tuple[str, str]] = [
    ("kind", "TEXT NOT NULL DEFAULT 'info'"),
    ("due_date", "TEXT"),
    ("due_time", "TEXT"),
    ("subject", "TEXT"),
    ("confidence", "REAL NOT NULL DEFAULT 1.0"),
    ("supersedes_id", "INTEGER"),
    ("dismissed_at", "TEXT"),
    ("edited_by_user", "INTEGER NOT NULL DEFAULT 0"),
    ("acknowledged_at", "TEXT"),
    ("first_seen_at", "TEXT"),
    ("last_seen_at", "TEXT"),
    ("snoozed_until", "TEXT"),
    ("history", "TEXT NOT NULL DEFAULT '[]'"),
    ("suggested_change", "TEXT"),
    ("is_personal", "INTEGER NOT NULL DEFAULT 0"),
    ("manual_order", "INTEGER"),
    ("user_id", "INTEGER NOT NULL DEFAULT 1"),
    ("group_id", "INTEGER"),
    ("group_title", "TEXT NOT NULL DEFAULT ''"),
]

USER_MIGRATION_COLUMNS: list[tuple[str, str]] = [
    ("recovery_key_hash", "TEXT NOT NULL DEFAULT ''"),
]

LIFECYCLE_ORDER: dict[str, int] = {
    "overdue": 0,
    "today": 1,
    "tomorrow": 2,
    "this_week": 3,
    "later": 4,
    "undated": 5,
    "past": 6,
}

LEGACY_TAG_TO_SUBJECT: dict[str, str] = {
    "JURY": "Jury",
    "LAB": "Lab",
    "CLASS": "Classes",
    "EXAM": "Exams",
    "DEADLINE": "Deadlines",
    "FORM": "Forms",
    "PDF": "Notes",
    "PROF": "Faculty",
    "EVENT": "Events",
    "LOST": "Lost",
    "FOUND": "Found",
}

DEADLINE_VERB_RE = re.compile(
    r"\b(submit|collect|verify|correct|bring|fill|register)\b",
    re.IGNORECASE,
)

PINNED_INFO_EXPIRE_DAYS = 30


def parse_dt_utc(iso_str: str | None) -> datetime:
    """Parse an ISO timestamp string into a UTC-aware datetime."""
    if not iso_str:
        return datetime.now(timezone.utc)
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)


def to_utc_iso(iso_str: str | None) -> str:
    """Normalize an ISO timestamp string to UTC ISO format."""
    return parse_dt_utc(iso_str).isoformat()


def compute_lifecycle(
    item: dict[str, Any],
    tz_name: str = "Asia/Kolkata",
    now_utc: datetime | None = None,
    info_archive_days: int = 7,
) -> str:
    """Compute the item's lifecycle bucket in the configured timezone."""
    tz = ZoneInfo(tz_name)
    now = (now_utc or datetime.now(timezone.utc)).astimezone(tz)
    today_tz = now.date()

    status = item.get("status", "active")
    if status == "done" or item.get("acknowledged_at"):
        return "past"

    kind = item.get("kind") or "info"
    due_date_str = item.get("due_date") or item.get("event_date")
    due_time_str = item.get("due_time")

    if due_date_str:
        try:
            d = date.fromisoformat(str(due_date_str))
        except ValueError:
            return "undated"

        day_diff = (d - today_tz).days
        is_passed = day_diff < 0

        if due_time_str and re.match(r"^\d{1,2}:\d{2}$", str(due_time_str).strip()):
            hh, mm = [int(p) for p in str(due_time_str).strip().split(":")]
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                due_dt = datetime(d.year, d.month, d.day, hh, mm, tzinfo=tz)
                is_passed = now > due_dt

        if kind == "deadline":
            if is_passed:
                return "overdue"
            if day_diff == 0:
                return "today"
            if day_diff == 1:
                return "tomorrow"
            if 2 <= day_diff <= 7:
                return "this_week"
            return "later"

        if is_passed:
            return "past"
        if day_diff == 0:
            return "today"
        if day_diff == 1:
            return "tomorrow"
        if 2 <= day_diff <= 7:
            return "this_week"
        return "later"

    if kind == "info":
        msg_dt_tz = parse_dt_utc(item.get("msg_timestamp")).astimezone(tz)
        age_days = (today_tz - msg_dt_tz.date()).days
        if status == "pinned":
            return "undated"
        if age_days >= info_archive_days:
            return "past"

    return "undated"


def compute_archive_prompt(
    item: dict[str, Any],
    lifecycle: str,
    tz_name: str = "Asia/Kolkata",
    now_utc: datetime | None = None,
) -> bool:
    """Return True if a pinned undated info item is >= 30 days old and not snoozed."""
    if lifecycle != "undated" or item.get("kind") != "info" or item.get("status") != "pinned":
        return False
    tz = ZoneInfo(tz_name)
    now = (now_utc or datetime.now(timezone.utc)).astimezone(tz)
    snoozed = item.get("snoozed_until")
    if snoozed and parse_dt_utc(snoozed).astimezone(tz) > now:
        return False
    msg_dt_tz = parse_dt_utc(item.get("msg_timestamp")).astimezone(tz)
    return (now.date() - msg_dt_tz.date()).days >= PINNED_INFO_EXPIRE_DAYS


def compute_urgency_metrics(
    item: dict[str, Any],
    lifecycle: str,
    tz_name: str = "Asia/Kolkata",
    now_utc: datetime | None = None,
) -> tuple[int, bool]:
    """Derive effective_urgency (1..5) and is_urgent flag from model score + time proximity."""
    base_urg = max(1, min(5, int(item.get("urgency", 3))))
    kind = item.get("kind") or "info"
    due_date_str = item.get("due_date") or item.get("event_date")
    due_time_str = item.get("due_time")

    if lifecycle == "past":
        return max(1, base_urg - 2), False

    if kind == "info" and not due_date_str:
        return min(base_urg, 3), False

    if not due_date_str:
        return min(base_urg, 4), False

    tz = ZoneInfo(tz_name)
    now = (now_utc or datetime.now(timezone.utc)).astimezone(tz)
    try:
        d = date.fromisoformat(str(due_date_str))
    except ValueError:
        return min(base_urg, 3), False

    hh, mm = 23, 59
    if due_time_str and re.match(r"^\d{1,2}:\d{2}$", str(due_time_str).strip()):
        ph, pm = [int(p) for p in str(due_time_str).strip().split(":")]
        if 0 <= ph <= 23 and 0 <= pm <= 59:
            hh, mm = ph, pm

    due_dt = datetime(d.year, d.month, d.day, hh, mm, tzinfo=tz)
    hours_until = (due_dt - now).total_seconds() / 3600.0

    if lifecycle == "overdue" or hours_until < 0:
        days_past = max(0.0, -hours_until / 24.0)
        if days_past <= 3:
            eff = max(base_urg, 4) if kind == "deadline" else base_urg
        elif days_past <= 7:
            eff = max(1, base_urg - 1)
        else:
            eff = max(1, base_urg - 2)
        return eff, (eff >= 4 and lifecycle == "overdue")

    if hours_until <= 24:
        eff = min(5, max(base_urg, base_urg + 1) if kind == "deadline" else base_urg)
    elif hours_until <= 48:
        eff = max(base_urg, 4) if (kind == "deadline" and base_urg >= 3) else base_urg
    elif hours_until > 7 * 24:
        eff = min(base_urg, 3)
    else:
        eff = base_urg

    is_urgent = eff >= 4 and hours_until <= 48
    return eff, is_urgent


def _infer_legacy_kind(section: str, tag: str, due_date: str | None) -> str:
    if section == "events" or tag == "EVENT":
        return "event"
    if tag in {"DEADLINE", "EXAM", "JURY", "FORM", "LAB"} and due_date:
        return "deadline"
    if tag == "DEADLINE":
        return "deadline"
    return "info"


class Database:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _backup_db_file(self) -> None:
        if self.db_path.exists():
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            backup_path = self.db_path.with_name(f"{self.db_path.name}.bak-{stamp}")
            shutil.copy2(self.db_path, backup_path)

    def _init_db(self) -> None:
        with self.connect() as conn:
            table_exists = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='updates'"
            ).fetchone()

            if not table_exists:
                missing: list[tuple[str, str]] = []
                conn.executescript(SCHEMA_SQL)
            else:
                existing_cols = {
                    row["name"] for row in conn.execute("PRAGMA table_info(updates)").fetchall()
                }
                missing = [(col, ddl) for col, ddl in MIGRATION_COLUMNS if col not in existing_cols]

                if missing:
                    self._backup_db_file()
                    for col, ddl in missing:
                        conn.execute(f"ALTER TABLE updates ADD COLUMN {col} {ddl}")

                    missing_names = {col for col, _ in missing}
                    if "due_date" in missing_names:
                        conn.execute(
                            "UPDATE updates SET due_date = event_date WHERE due_date IS NULL AND event_date IS NOT NULL"
                        )
                    if "first_seen_at" in missing_names:
                        conn.execute(
                            "UPDATE updates SET first_seen_at = created_at WHERE first_seen_at IS NULL"
                        )
                    if "kind" in missing_names:
                        legacy_rows = conn.execute("SELECT id, section, tag, due_date FROM updates").fetchall()
                        for lr in legacy_rows:
                            conn.execute(
                                "UPDATE updates SET kind = ? WHERE id = ?",
                                (_infer_legacy_kind(lr["section"], lr["tag"], lr["due_date"]), lr["id"]),
                            )

                # Ensure multi-user tables exist
                conn.executescript(SCHEMA_SQL)

                user_cols = {
                    row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()
                }
                user_missing = [
                    (col, ddl) for col, ddl in USER_MIGRATION_COLUMNS if col not in user_cols
                ]
                if user_missing:
                    if not missing:
                        self._backup_db_file()
                    for col, ddl in user_missing:
                        conn.execute(f"ALTER TABLE users ADD COLUMN {col} {ddl}")

                # If updates still has the legacy single-tenant UNIQUE constraint on primary_msg_id alone,
                # rebuild it cleanly so multiple groups / users never collide on message IDs.
                idx_list = conn.execute("PRAGMA index_list(updates)").fetchall()
                has_global_msg_unique = False
                for idx in idx_list:
                    if idx["unique"]:
                        idx_cols = [
                            c["name"] for c in conn.execute(f"PRAGMA index_info('{idx['name']}')").fetchall()
                        ]
                        if idx_cols == ["primary_msg_id"]:
                            has_global_msg_unique = True
                            break

                if has_global_msg_unique:
                    if not missing:
                        self._backup_db_file()
                    self._rebuild_updates_table_without_global_unique(conn)

            # Ensure indexes & state tables are up to date
            conn.executescript(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_updates_user_group_msg
                    ON updates(user_id, COALESCE(group_id, 0), primary_msg_id);
                CREATE INDEX IF NOT EXISTS idx_updates_user_section ON updates(user_id, section);
                CREATE INDEX IF NOT EXISTS idx_updates_user_group ON updates(user_id, group_id);
                """
            )

            # Backfill subjects from legacy tags if missing or 'General'
            rows_no_subj = conn.execute(
                "SELECT id, tag, subject FROM updates WHERE subject IS NULL OR TRIM(subject) = '' OR subject = 'General'"
            ).fetchall()
            for r in rows_no_subj:
                mapped = LEGACY_TAG_TO_SUBJECT.get(r["tag"], "General")
                if mapped != r["subject"]:
                    conn.execute("UPDATE updates SET subject = ? WHERE id = ?", (mapped, r["id"]))

            self._run_kind_verb_migration(conn)
            self._migrate_legacy_owner_workspace(conn)

    def _rebuild_updates_table_without_global_unique(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE updates_mt_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL DEFAULT 1,
                group_id INTEGER,
                group_title TEXT NOT NULL DEFAULT '',
                section TEXT NOT NULL CHECK(section IN ('academic', 'events', 'lost_found')),
                tag TEXT NOT NULL DEFAULT 'INFO',
                kind TEXT NOT NULL DEFAULT 'info' CHECK(kind IN ('deadline', 'event', 'info')),
                subject TEXT,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                urgency INTEGER NOT NULL DEFAULT 3 CHECK(urgency BETWEEN 1 AND 5),
                event_date TEXT,
                due_date TEXT,
                due_time TEXT,
                confidence REAL NOT NULL DEFAULT 1.0,
                supersedes_id INTEGER,
                sender_name TEXT NOT NULL,
                sender_role TEXT DEFAULT '',
                primary_msg_id INTEGER NOT NULL,
                source_msg_ids TEXT NOT NULL DEFAULT '[]',
                attachment_name TEXT DEFAULT '',
                original_excerpt TEXT NOT NULL DEFAULT '',
                telegram_link TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'done', 'pinned')),
                is_demo INTEGER NOT NULL DEFAULT 0,
                is_personal INTEGER NOT NULL DEFAULT 0,
                manual_order INTEGER,
                dismissed_at TEXT,
                edited_by_user INTEGER NOT NULL DEFAULT 0,
                acknowledged_at TEXT,
                first_seen_at TEXT,
                last_seen_at TEXT,
                snoozed_until TEXT,
                history TEXT NOT NULL DEFAULT '[]',
                suggested_change TEXT,
                msg_timestamp TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            INSERT INTO updates_mt_new (
                id, user_id, group_id, group_title, section, tag, kind, subject, title, summary,
                urgency, event_date, due_date, due_time, confidence, supersedes_id, sender_name,
                sender_role, primary_msg_id, source_msg_ids, attachment_name, original_excerpt,
                telegram_link, status, is_demo, is_personal, manual_order, dismissed_at,
                edited_by_user, acknowledged_at, first_seen_at, last_seen_at, snoozed_until,
                history, suggested_change, msg_timestamp, created_at
            )
            SELECT
                id, COALESCE(user_id, 1), group_id, COALESCE(group_title, ''),
                section, tag, kind, subject, title, summary,
                urgency, event_date, due_date, due_time, confidence, supersedes_id, sender_name,
                sender_role, primary_msg_id, source_msg_ids, attachment_name, original_excerpt,
                telegram_link, status, is_demo, COALESCE(is_personal, 0), manual_order, dismissed_at,
                edited_by_user, acknowledged_at, first_seen_at, last_seen_at, snoozed_until,
                history, suggested_change, msg_timestamp, created_at
            FROM updates;

            DROP TABLE updates;
            ALTER TABLE updates_mt_new RENAME TO updates;
            CREATE INDEX IF NOT EXISTS idx_updates_status ON updates(status);
            CREATE INDEX IF NOT EXISTS idx_updates_due_date ON updates(due_date);
            CREATE INDEX IF NOT EXISTS idx_updates_dismissed ON updates(dismissed_at);
            CREATE INDEX IF NOT EXISTS idx_updates_msg_ts ON updates(msg_timestamp DESC);
            """
        )

    def _migrate_legacy_owner_workspace(self, conn: sqlite3.Connection) -> None:
        """Preserve any pre-multi-tenant updates as an unclaimed admin workspace (user_id=1)."""
        done = conn.execute(
            "SELECT value FROM sync_state WHERE key = 'migration_multitenant_v1_done'"
        ).fetchone()
        if done and done["value"] == "1":
            return

        users_cnt = conn.execute("SELECT COUNT(*) as c FROM users").fetchone()["c"]
        updates_cnt = conn.execute("SELECT COUNT(*) as c FROM updates").fetchone()["c"]
        if users_cnt == 0 and updates_cnt > 0:
            now_iso = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """
                INSERT INTO users (
                    id, identifier, display_name, password_hash, is_admin, needs_claim,
                    group_title, created_at
                ) VALUES (1, '__unclaimed_admin__', 'Admin', '', 1, 1, 'FOD Batch 2026', ?)
                """,
                (now_iso,),
            )

            # Copy single-tenant sync_state & api_usage into user_id=1
            for st in conn.execute("SELECT key, value FROM sync_state").fetchall():
                conn.execute(
                    "INSERT OR IGNORE INTO user_state (user_id, key, value) VALUES (1, ?, ?)",
                    (st["key"], st["value"]),
                )
            for us in conn.execute("SELECT date_utc, requests_count, messages_processed FROM api_usage").fetchall():
                conn.execute(
                    "INSERT OR IGNORE INTO user_api_usage (user_id, date_utc, requests_count, messages_processed) VALUES (1, ?, ?, ?)",
                    (us["date_utc"], us["requests_count"], us["messages_processed"]),
                )

            real_cnt = conn.execute("SELECT COUNT(*) as c FROM updates WHERE is_demo = 0 AND is_personal = 0").fetchone()["c"]
            last_msg_row = conn.execute("SELECT value FROM sync_state WHERE key = 'last_msg_id'").fetchone()
            tail_row = conn.execute("SELECT value FROM sync_state WHERE key = 'last_batch_tail'").fetchone()
            last_msg = int(last_msg_row["value"]) if last_msg_row and last_msg_row["value"].isdigit() else 0
            tail_val = tail_row["value"] if tail_row else "[]"

            if real_cnt > 0 or last_msg > 0:
                cur = conn.execute(
                    """
                    INSERT INTO monitored_groups (user_id, chat_id, title, last_msg_id, last_batch_tail, enabled, created_at)
                    VALUES (1, 'legacy_primary', 'FOD Batch 2026', ?, ?, 1, ?)
                    """,
                    (last_msg, tail_val, now_iso),
                )
                grp_id = cur.lastrowid
                conn.execute(
                    "UPDATE updates SET user_id = 1, group_id = ?, group_title = 'FOD Batch 2026' WHERE user_id = 1 AND is_demo = 0 AND is_personal = 0 AND group_id IS NULL",
                    (grp_id,),
                )

        conn.execute(
            "INSERT INTO sync_state (key, value) VALUES ('migration_multitenant_v1_done', '1') "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )

    def _run_kind_verb_migration(self, conn: sqlite3.Connection) -> None:
        done_row = conn.execute(
            "SELECT value FROM sync_state WHERE key = 'migration_kind_v2_done'"
        ).fetchone()
        if done_row and done_row["value"] == "1":
            return

        candidates = conn.execute(
            "SELECT id, section, kind, title FROM updates WHERE kind = 'info' AND section != 'lost_found'"
        ).fetchall()

        dry_run_matches: list[dict[str, Any]] = []
        for r in candidates:
            if DEADLINE_VERB_RE.search(r["title"] or ""):
                dry_run_matches.append({"id": r["id"], "section": r["section"], "title": r["title"]})

        conn.execute(
            "INSERT INTO sync_state (key, value) VALUES ('migration_kind_v2_dry_run_log', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps(dry_run_matches),),
        )
        for m in dry_run_matches:
            conn.execute("UPDATE updates SET kind = 'deadline' WHERE id = ?", (m["id"],))
        conn.execute(
            "INSERT INTO sync_state (key, value) VALUES ('migration_kind_v2_done', '1') "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )

    # ------------------------------------------------------------------
    # Users, Sessions & Admin Claim
    # ------------------------------------------------------------------

    def has_unclaimed_admin(self) -> bool:
        with self.connect() as conn:
            row = conn.execute("SELECT 1 FROM users WHERE needs_claim = 1 LIMIT 1").fetchone()
            return row is not None

    def get_unclaimed_admin_summary(self) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT id, group_title FROM users WHERE needs_claim = 1 LIMIT 1").fetchone()
            if not row:
                return {"has_unclaimed_admin": False}
            cnt = conn.execute(
                "SELECT COUNT(*) as c FROM updates WHERE user_id = ? AND dismissed_at IS NULL",
                (row["id"],),
            ).fetchone()["c"]
            return {
                "has_unclaimed_admin": True,
                "group_title": row["group_title"],
                "update_count": int(cnt),
            }

    def create_user(
        self,
        identifier: str,
        password_hash: str,
        display_name: str = "",
        timezone_name: str = "Asia/Kolkata",
    ) -> dict[str, Any]:
        norm_id = identifier.strip().lower()
        name = (display_name or identifier.split("@")[0]).strip() or norm_id
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            has_any_user = conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None
            is_admin_val = 0 if has_any_user else 1
            cur = conn.execute(
                """
                INSERT INTO users (
                    identifier, display_name, password_hash, is_admin, needs_claim,
                    timezone, group_title, created_at
                ) VALUES (?, ?, ?, ?, 0, ?, 'All Groups', ?)
                """,
                (norm_id, name, password_hash, is_admin_val, timezone_name, now_iso),
            )
            row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def claim_admin_user(
        self,
        identifier: str,
        password_hash: str,
        display_name: str = "",
    ) -> dict[str, Any] | None:
        norm_id = identifier.strip().lower()
        name = (display_name or identifier.split("@")[0]).strip() or "Admin"
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE needs_claim = 1 LIMIT 1").fetchone()
            if not row:
                return None
            conn.execute(
                """
                UPDATE users SET
                    identifier = ?, display_name = ?, password_hash = ?,
                    needs_claim = 0, is_admin = 1
                WHERE id = ?
                """,
                (norm_id, name, password_hash, row["id"]),
            )
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
            return dict(updated) if updated else None

    def get_user_by_identifier(self, identifier: str) -> dict[str, Any] | None:
        norm_id = identifier.strip().lower()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE identifier = ? AND needs_claim = 0",
                (norm_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_user_by_id(self, user_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def create_session(self, user_id: int, token_hash: str, days: int = 30) -> None:
        now = datetime.now(timezone.utc)
        exp = now + timedelta(days=days)
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO user_sessions (user_id, token_hash, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (user_id, token_hash, now.isoformat(), exp.isoformat()),
            )

    def get_user_by_session_hash(self, token_hash: str) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc)
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT u.*, s.expires_at AS _session_expires_at
                FROM user_sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ? AND u.needs_claim = 0
                """,
                (token_hash,),
            ).fetchone()
            if not row:
                return None
            exp_raw = row["_session_expires_at"]
            if not exp_raw or parse_dt_utc(exp_raw) <= now:
                conn.execute("DELETE FROM user_sessions WHERE token_hash = ?", (token_hash,))
                return None
            user_dict = dict(row)
            user_dict.pop("_session_expires_at", None)
            return user_dict

    def refresh_session_if_needed(
        self,
        token_hash: str,
        days: int = 30,
        renew_if_remaining_less_than_days: int = 29,
    ) -> bool:
        """Extend session lifetime to `days` from now when less than threshold remains."""
        now = datetime.now(timezone.utc)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT expires_at FROM user_sessions WHERE token_hash = ?",
                (token_hash,),
            ).fetchone()
            if not row or not row["expires_at"]:
                return False
            exp_dt = parse_dt_utc(row["expires_at"])
            if exp_dt <= now:
                return False
            if (exp_dt - now) >= timedelta(days=renew_if_remaining_less_than_days):
                return False
            next_exp = (now + timedelta(days=days)).isoformat()
            conn.execute(
                "UPDATE user_sessions SET expires_at = ? WHERE token_hash = ?",
                (next_exp, token_hash),
            )
            return True

    def delete_session_by_hash(self, token_hash: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM user_sessions WHERE token_hash = ?", (token_hash,))

    def delete_user_sessions(self, user_id: int) -> None:
        """Invalidate every active session belonging to a user."""
        with self.connect() as conn:
            conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))

    def update_user_password(self, user_id: int, password_hash: str) -> None:
        """Replace a user's stored password hash."""
        with self.connect() as conn:
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (password_hash, user_id),
            )

    def set_user_recovery_key_hash(self, user_id: int, key_hash: str) -> None:
        """Set or replace a user's hashed personal recovery key."""
        with self.connect() as conn:
            conn.execute(
                "UPDATE users SET recovery_key_hash = ? WHERE id = ?",
                (key_hash, user_id),
            )

    def list_users_admin_summary(self) -> list[dict[str, Any]]:
        """List non-sensitive account summaries for admin user management."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    id,
                    identifier,
                    display_name,
                    is_admin,
                    created_at,
                    CASE WHEN recovery_key_hash != '' THEN 1 ELSE 0 END AS has_recovery_key
                FROM users
                WHERE needs_claim = 0
                ORDER BY is_admin DESC, created_at ASC
                """
            ).fetchall()
            return [
                {
                    "id": int(r["id"]),
                    "identifier": r["identifier"],
                    "display_name": r["display_name"],
                    "is_admin": bool(r["is_admin"]),
                    "has_recovery_key": bool(r["has_recovery_key"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def create_password_reset_request(self, user_id: int, note: str = "") -> dict[str, Any]:
        """Record or refresh a pending forgot-password request for an active user."""
        now_iso = datetime.now(timezone.utc).isoformat()
        cleaned_note = (note or "").strip()[:240]
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT id FROM password_reset_requests WHERE user_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE password_reset_requests SET note = ?, created_at = ? WHERE id = ?",
                    (cleaned_note, now_iso, existing["id"]),
                )
                req_id = int(existing["id"])
            else:
                cur = conn.execute(
                    """
                    INSERT INTO password_reset_requests (user_id, status, note, created_at)
                    VALUES (?, 'pending', ?, ?)
                    """,
                    (user_id, cleaned_note, now_iso),
                )
                req_id = int(cur.lastrowid or 0)
            row = conn.execute("SELECT * FROM password_reset_requests WHERE id = ?", (req_id,)).fetchone()
            return dict(row) if row else {}

    def list_password_reset_requests(self, include_resolved: bool = False) -> list[dict[str, Any]]:
        """Return forgot-password requests joined with public user metadata."""
        where_sql = "" if include_resolved else "WHERE r.status IN ('pending', 'issued')"
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    r.id,
                    r.user_id,
                    u.identifier,
                    u.display_name,
                    u.is_admin,
                    r.status,
                    r.note,
                    r.created_at,
                    r.resolved_at
                FROM password_reset_requests r
                JOIN users u ON u.id = r.user_id
                {where_sql}
                ORDER BY
                    CASE r.status WHEN 'pending' THEN 0 WHEN 'issued' THEN 1 ELSE 2 END,
                    r.created_at DESC
                """
            ).fetchall()
            return [
                {
                    "id": int(r["id"]),
                    "user_id": int(r["user_id"]),
                    "identifier": r["identifier"],
                    "display_name": r["display_name"],
                    "is_admin": bool(r["is_admin"]),
                    "status": r["status"],
                    "note": r["note"],
                    "created_at": r["created_at"],
                    "resolved_at": r["resolved_at"],
                }
                for r in rows
            ]

    def update_password_reset_request_status(self, request_id: int, status: str) -> bool:
        """Update the status of a forgot-password request."""
        now_iso = datetime.now(timezone.utc).isoformat()
        resolved = now_iso if status in {"completed", "dismissed"} else None
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE password_reset_requests SET status = ?, resolved_at = ? WHERE id = ?",
                (status, resolved, request_id),
            )
            return cur.rowcount > 0

    def create_password_reset_token(
        self,
        user_id: int,
        token_hash: str,
        issued_by_user_id: int | None,
        ttl_minutes: int = 30,
    ) -> dict[str, Any]:
        """Issue a single-use expiring password reset token and invalidate older open tokens."""
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        exp_iso = (now + timedelta(minutes=ttl_minutes)).isoformat()
        with self.connect() as conn:
            conn.execute(
                "UPDATE password_reset_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
                (now_iso, user_id),
            )
            cur = conn.execute(
                """
                INSERT INTO password_reset_tokens (
                    user_id, token_hash, issued_by_user_id, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, token_hash, issued_by_user_id, now_iso, exp_iso),
            )
            conn.execute(
                "UPDATE password_reset_requests SET status = 'issued' WHERE user_id = ? AND status = 'pending'",
                (user_id,),
            )
            return {
                "id": int(cur.lastrowid or 0),
                "user_id": user_id,
                "expires_at": exp_iso,
            }

    def consume_password_reset_token(self, user_id: int, candidate_hash: str) -> bool:
        """Atomically verify and consume an active reset token; burns token on excessive failures."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, token_hash, failed_attempts, max_attempts
                FROM password_reset_tokens
                WHERE user_id = ?
                  AND used_at IS NULL
                  AND expires_at > ?
                  AND failed_attempts < max_attempts
                """,
                (user_id, now_iso),
            ).fetchall()

            matched_id: int | None = None
            for row in rows:
                if hmac.compare_digest(row["token_hash"], candidate_hash):
                    matched_id = int(row["id"])

            if matched_id is None:
                for row in rows:
                    next_attempts = int(row["failed_attempts"]) + 1
                    burn_ts = now_iso if next_attempts >= int(row["max_attempts"]) else None
                    conn.execute(
                        """
                        UPDATE password_reset_tokens
                        SET failed_attempts = ?, used_at = COALESCE(used_at, ?)
                        WHERE id = ? AND used_at IS NULL
                        """,
                        (next_attempts, burn_ts, row["id"]),
                    )
                return False

            cur = conn.execute(
                "UPDATE password_reset_tokens SET used_at = ? WHERE id = ? AND used_at IS NULL",
                (now_iso, matched_id),
            )
            if cur.rowcount != 1:
                return False

            conn.execute(
                "UPDATE password_reset_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
                (now_iso, user_id),
            )
            conn.execute(
                """
                UPDATE password_reset_requests
                SET status = 'completed', resolved_at = ?
                WHERE user_id = ? AND status IN ('pending', 'issued')
                """,
                (now_iso, user_id),
            )
            return True

    def consume_recovery_key(self, user_id: int, candidate_hash: str) -> bool:
        """Atomically verify and consume a user's single-use personal recovery key."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT recovery_key_hash FROM users WHERE id = ? AND needs_claim = 0",
                (user_id,),
            ).fetchone()
            stored = row["recovery_key_hash"] if row else ""
            if not stored or not hmac.compare_digest(stored, candidate_hash):
                return False

            cur = conn.execute(
                "UPDATE users SET recovery_key_hash = '' WHERE id = ? AND recovery_key_hash = ?",
                (user_id, stored),
            )
            if cur.rowcount != 1:
                return False

            conn.execute(
                "UPDATE password_reset_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
                (now_iso, user_id),
            )
            conn.execute(
                """
                UPDATE password_reset_requests
                SET status = 'completed', resolved_at = ?
                WHERE user_id = ? AND status IN ('pending', 'issued')
                """,
                (now_iso, user_id),
            )
            return True

    def list_syncable_user_ids(self) -> list[int]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT u.id FROM users u
                JOIN monitored_groups g ON g.user_id = u.id
                WHERE u.needs_claim = 0
                  AND u.telegram_api_id IS NOT NULL
                  AND u.telegram_api_hash_enc != ''
                  AND u.telegram_session_string_enc != ''
                  AND u.gemini_api_key_enc != ''
                  AND g.enabled = 1
                """
            ).fetchall()
            return [int(r["id"]) for r in rows]

    def update_user_gemini_key(self, user_id: int, enc_key: str, hint: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE users SET gemini_api_key_enc = ?, gemini_key_hint = ? WHERE id = ?",
                (enc_key, hint, user_id),
            )

    def update_user_telegram(
        self,
        user_id: int,
        api_id: int | None,
        api_hash_enc: str,
        session_enc: str,
        phone_hint: str,
        display_name: str,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE users SET
                    telegram_api_id = ?, telegram_api_hash_enc = ?,
                    telegram_session_string_enc = ?, telegram_phone_hint = ?,
                    telegram_display_name = ?
                WHERE id = ?
                """,
                (api_id, api_hash_enc, session_enc, phone_hint, display_name, user_id),
            )

    # ------------------------------------------------------------------
    # Telegram Interactive OTP Flow
    # ------------------------------------------------------------------

    def create_telegram_flow(
        self,
        user_id: int,
        phone: str,
        api_id: int,
        api_hash_enc: str,
        phone_code_hash: str,
        temp_session_enc: str,
    ) -> str:
        flow_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc)
        exp = now + timedelta(minutes=15)
        with self.connect() as conn:
            conn.execute("DELETE FROM telegram_login_flows WHERE user_id = ?", (user_id,))
            conn.execute(
                """
                INSERT INTO telegram_login_flows (
                    flow_id, user_id, phone, api_id, api_hash_enc,
                    phone_code_hash, temp_session_enc, step, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'awaiting_code', ?, ?)
                """,
                (
                    flow_id,
                    user_id,
                    phone,
                    api_id,
                    api_hash_enc,
                    phone_code_hash,
                    temp_session_enc,
                    now.isoformat(),
                    exp.isoformat(),
                ),
            )
        return flow_id

    def get_telegram_flow(self, flow_id: str, user_id: int) -> dict[str, Any] | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM telegram_login_flows WHERE flow_id = ? AND user_id = ? AND expires_at > ?",
                (flow_id, user_id, now_iso),
            ).fetchone()
            return dict(row) if row else None

    def update_telegram_flow_step(self, flow_id: str, step: str, temp_session_enc: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE telegram_login_flows SET step = ?, temp_session_enc = ? WHERE flow_id = ?",
                (step, temp_session_enc, flow_id),
            )

    def delete_telegram_flow(self, flow_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM telegram_login_flows WHERE flow_id = ?", (flow_id,))

    # ------------------------------------------------------------------
    # Monitored Groups (Multi-Group per User)
    # ------------------------------------------------------------------

    def list_monitored_groups(self, user_id: int, enabled_only: bool = False) -> list[dict[str, Any]]:
        clause = "user_id = ?" + (" AND enabled = 1" if enabled_only else "")
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM monitored_groups WHERE {clause} ORDER BY enabled DESC, id ASC",
                (user_id,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["enabled"] = bool(d.get("enabled", 1))
                cnt = conn.execute(
                    "SELECT COUNT(*) as c FROM updates WHERE user_id = ? AND group_id = ? AND dismissed_at IS NULL AND is_demo = 0",
                    (user_id, d["id"]),
                ).fetchone()["c"]
                d["item_count"] = int(cnt)
                out.append(d)
            return out

    def save_monitored_groups(self, user_id: int, groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Upsert selected monitored groups; disable unselected ones while preserving cursors."""
        now_iso = datetime.now(timezone.utc).isoformat()
        incoming_chat_ids = {str(g["chat_id"]).strip() for g in groups if str(g.get("chat_id", "")).strip()}
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT id, chat_id FROM monitored_groups WHERE user_id = ?",
                (user_id,),
            ).fetchall()
            for ex in existing:
                if ex["chat_id"] not in incoming_chat_ids:
                    conn.execute(
                        "UPDATE monitored_groups SET enabled = 0 WHERE id = ?",
                        (ex["id"],),
                    )

            for g in groups:
                cid = str(g.get("chat_id", "")).strip()
                if not cid:
                    continue
                title = (g.get("title") or cid).strip()[:120]
                enabled = 1 if g.get("enabled", True) else 0
                conn.execute(
                    """
                    INSERT INTO monitored_groups (user_id, chat_id, title, enabled, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, chat_id) DO UPDATE SET
                        title = excluded.title,
                        enabled = excluded.enabled
                    """,
                    (user_id, cid, title, enabled, now_iso),
                )
        return self.list_monitored_groups(user_id)

    def add_manual_group(self, user_id: int, chat_id: str, title: str = "") -> dict[str, Any]:
        cid = chat_id.strip()
        grp_title = (title or cid).strip()[:120]
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO monitored_groups (user_id, chat_id, title, enabled, created_at)
                VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(user_id, chat_id) DO UPDATE SET
                    title = excluded.title,
                    enabled = 1
                """,
                (user_id, cid, grp_title, now_iso),
            )
            row = conn.execute(
                "SELECT * FROM monitored_groups WHERE user_id = ? AND chat_id = ?",
                (user_id, cid),
            ).fetchone()
            d = dict(row)
            d["enabled"] = bool(d["enabled"])
            d["item_count"] = 0
            return d

    def update_group_cursor(
        self,
        group_id: int,
        user_id: int,
        last_msg_id: int,
        tail_json: str,
        synced_at: str,
        resolved_title: str | None = None,
    ) -> None:
        with self.connect() as conn:
            if resolved_title:
                conn.execute(
                    """
                    UPDATE monitored_groups SET
                        last_msg_id = ?, last_batch_tail = ?, last_synced_at = ?, title = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (last_msg_id, tail_json, synced_at, resolved_title[:120], group_id, user_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE monitored_groups SET
                        last_msg_id = ?, last_batch_tail = ?, last_synced_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (last_msg_id, tail_json, synced_at, group_id, user_id),
                )

    def migrate_legacy_group_chat_id(self, user_id: int, chat_id: str, title: str) -> None:
        """Replace 'legacy_primary' placeholder with actual Telegram chat_id when importing .env."""
        cid = chat_id.strip()
        if not cid:
            return
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id FROM monitored_groups WHERE user_id = ? AND chat_id = 'legacy_primary'",
                (user_id,),
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE monitored_groups SET chat_id = ?, title = ? WHERE id = ?",
                    (cid, title or cid, row["id"]),
                )
                conn.execute(
                    "UPDATE updates SET group_title = ? WHERE user_id = ? AND group_id = ?",
                    (title or cid, user_id, row["id"]),
                )

    # ------------------------------------------------------------------
    # Per-User State & Quota Tracking
    # ------------------------------------------------------------------

    def get_state(self, key: str, default: str = "", user_id: int | None = None) -> str:
        with self.connect() as conn:
            if user_id is not None:
                row = conn.execute(
                    "SELECT value FROM user_state WHERE user_id = ? AND key = ?",
                    (user_id, key),
                ).fetchone()
                if row:
                    return row["value"]
                return default
            row = conn.execute("SELECT value FROM sync_state WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def set_state(self, key: str, value: str, user_id: int | None = None) -> None:
        with self.connect() as conn:
            if user_id is not None:
                conn.execute(
                    "INSERT INTO user_state (user_id, key, value) VALUES (?, ?, ?) "
                    "ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value",
                    (user_id, key, value),
                )
                return
            conn.execute(
                "INSERT INTO sync_state (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def record_api_usage(self, requests_inc: int, messages_inc: int, user_id: int = 1) -> None:
        today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO user_api_usage (user_id, date_utc, requests_count, messages_processed) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(user_id, date_utc) DO UPDATE SET "
                "requests_count = user_api_usage.requests_count + excluded.requests_count, "
                "messages_processed = user_api_usage.messages_processed + excluded.messages_processed",
                (user_id, today_utc, requests_inc, messages_inc),
            )

    def get_today_usage(self, user_id: int = 1) -> dict[str, int]:
        today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.connect() as conn:
            row = conn.execute(
                "SELECT requests_count, messages_processed FROM user_api_usage WHERE user_id = ? AND date_utc = ?",
                (user_id, today_utc),
            ).fetchone()
            return {
                "requests_today": int(row["requests_count"]) if row else 0,
                "messages_today": int(row["messages_processed"]) if row else 0,
            }

    def has_real_updates(self, user_id: int = 1) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM updates WHERE user_id = ? AND is_demo = 0 AND dismissed_at IS NULL LIMIT 1",
                (user_id,),
            ).fetchone()
            return row is not None

    # ------------------------------------------------------------------
    # Updates CRUD (User + Multi-Group Scoped)
    # ------------------------------------------------------------------

    def upsert_update(
        self,
        item: dict[str, Any],
        user_id: int | None = None,
        group_id: int | None = None,
        group_title: str | None = None,
    ) -> int:
        now_iso = datetime.now(timezone.utc).isoformat()
        uid = int(user_id if user_id is not None else item.get("user_id", 1))
        gid = group_id if group_id is not None else item.get("group_id")
        gtitle = (group_title if group_title is not None else item.get("group_title", "")) or ""
        primary_msg_id = int(item["primary_msg_id"])
        due_date = item.get("due_date") or item.get("event_date") or None
        due_time = item.get("due_time") or None
        kind = item.get("kind") or _infer_legacy_kind(item["section"], item.get("tag", "INFO"), due_date)
        subject = item.get("subject") or LEGACY_TAG_TO_SUBJECT.get(item.get("tag", ""), "General")
        msg_ts_utc = to_utc_iso(item.get("msg_timestamp", now_iso))

        with self.connect() as conn:
            existing = conn.execute(
                "SELECT id, dismissed_at, edited_by_user FROM updates WHERE user_id = ? AND COALESCE(group_id, 0) = COALESCE(?, 0) AND primary_msg_id = ?",
                (uid, gid, primary_msg_id),
            ).fetchone()

            if existing:
                if existing["dismissed_at"] is not None:
                    return 0
                if existing["edited_by_user"]:
                    return int(existing["id"])

                conn.execute(
                    """
                    UPDATE updates SET
                        group_title = ?, section = ?, tag = ?, kind = ?, subject = ?,
                        title = ?, summary = ?, urgency = ?,
                        event_date = ?, due_date = ?, due_time = ?,
                        confidence = ?, sender_name = ?, sender_role = ?,
                        source_msg_ids = ?, attachment_name = ?,
                        original_excerpt = ?, telegram_link = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        gtitle,
                        item["section"],
                        item.get("tag", subject.upper()[:10]),
                        kind,
                        subject,
                        item["title"],
                        item["summary"],
                        int(item.get("urgency", 3)),
                        due_date,
                        due_date,
                        due_time,
                        float(item.get("confidence", 1.0)),
                        item["sender_name"],
                        item.get("sender_role", ""),
                        json.dumps(item.get("source_msg_ids", [primary_msg_id])),
                        item.get("attachment_name", ""),
                        item.get("original_excerpt", ""),
                        item.get("telegram_link", ""),
                        existing["id"],
                        uid,
                    ),
                )
                return int(existing["id"])

            cur = conn.execute(
                """
                INSERT INTO updates (
                    user_id, group_id, group_title,
                    section, tag, kind, subject, title, summary, urgency,
                    event_date, due_date, due_time, confidence, supersedes_id,
                    sender_name, sender_role, primary_msg_id, source_msg_ids,
                    attachment_name, original_excerpt, telegram_link,
                    status, is_demo, dismissed_at, edited_by_user,
                    acknowledged_at, first_seen_at, last_seen_at,
                    snoozed_until, history, suggested_change, msg_timestamp, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 0, NULL, ?, NULL, NULL, ?, NULL, ?, ?)
                """,
                (
                    uid,
                    gid,
                    gtitle,
                    item["section"],
                    item.get("tag", subject.upper()[:10]),
                    kind,
                    subject,
                    item["title"],
                    item["summary"],
                    int(item.get("urgency", 3)),
                    due_date,
                    due_date,
                    due_time,
                    float(item.get("confidence", 1.0)),
                    item.get("supersedes_id"),
                    item["sender_name"],
                    item.get("sender_role", ""),
                    primary_msg_id,
                    json.dumps(item.get("source_msg_ids", [primary_msg_id])),
                    item.get("attachment_name", ""),
                    item.get("original_excerpt", ""),
                    item.get("telegram_link", ""),
                    item.get("status", "active"),
                    int(item.get("is_demo", 0)),
                    item.get("first_seen_at", now_iso),
                    json.dumps(item.get("history", [])),
                    msg_ts_utc,
                    now_iso,
                ),
            )
            return int(cur.lastrowid or 0)

    def apply_supersede(
        self,
        target_id: int,
        patch: dict[str, Any],
        source_msg_id: int,
        change_note: str = "",
        user_id: int = 1,
    ) -> dict[str, Any] | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM updates WHERE id = ? AND user_id = ? AND dismissed_at IS NULL",
                (target_id, user_id),
            ).fetchone()
            if not row:
                return None

            existing = self._row_to_dict(row)
            new_due_date = patch.get("due_date") if patch.get("due_date") is not None else existing.get("due_date")
            new_due_time = patch.get("due_time") if patch.get("due_time") is not None else existing.get("due_time")
            new_title = patch.get("title") or existing["title"]
            new_summary = patch.get("summary") or existing["summary"]
            note = change_note.strip() or (
                f"Updated due date from {existing.get('due_date') or 'undated'} to {new_due_date}"
                if new_due_date != existing.get("due_date")
                else "Updated from follow-up message"
            )

            if existing["edited_by_user"]:
                suggestion = {
                    "title": new_title,
                    "summary": new_summary,
                    "due_date": new_due_date,
                    "due_time": new_due_time,
                    "urgency": int(patch.get("urgency", existing["urgency"])),
                    "note": note,
                    "source_msg_id": source_msg_id,
                    "detected_at": now_iso,
                }
                conn.execute(
                    "UPDATE updates SET suggested_change = ? WHERE id = ? AND user_id = ?",
                    (json.dumps(suggestion), target_id, user_id),
                )
                updated_row = conn.execute(
                    "SELECT * FROM updates WHERE id = ? AND user_id = ?",
                    (target_id, user_id),
                ).fetchone()
                return self._row_to_dict(updated_row) if updated_row else None

            history = list(existing.get("history") or [])
            history.append(
                {
                    "changed_at": now_iso,
                    "note": note,
                    "old_title": existing["title"],
                    "old_due_date": existing.get("due_date"),
                    "old_due_time": existing.get("due_time"),
                    "new_due_date": new_due_date,
                    "new_due_time": new_due_time,
                    "source_msg_id": source_msg_id,
                }
            )
            sources = list(existing.get("source_msg_ids") or [])
            if source_msg_id not in sources:
                sources.append(source_msg_id)

            conn.execute(
                """
                UPDATE updates SET
                    title = ?, summary = ?, urgency = ?,
                    event_date = ?, due_date = ?, due_time = ?,
                    subject = ?, kind = ?, source_msg_ids = ?,
                    history = ?, supersedes_id = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    new_title,
                    new_summary,
                    max(existing["urgency"], int(patch.get("urgency", existing["urgency"]))),
                    new_due_date,
                    new_due_date,
                    new_due_time,
                    patch.get("subject") or existing.get("subject"),
                    patch.get("kind") or existing.get("kind"),
                    json.dumps(sources),
                    json.dumps(history),
                    source_msg_id,
                    target_id,
                    user_id,
                ),
            )
            updated_row = conn.execute(
                "SELECT * FROM updates WHERE id = ? AND user_id = ?",
                (target_id, user_id),
            ).fetchone()
            return self._row_to_dict(updated_row) if updated_row else None

    def accept_suggested_change(self, update_id: int, user_id: int = 1) -> dict[str, Any] | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM updates WHERE id = ? AND user_id = ?",
                (update_id, user_id),
            ).fetchone()
            if not row:
                return None
            existing = self._row_to_dict(row)
            sugg = existing.get("suggested_change")
            if not sugg:
                return existing

            history = list(existing.get("history") or [])
            history.append(
                {
                    "changed_at": now_iso,
                    "note": sugg.get("note", "Accepted suggested change"),
                    "old_due_date": existing.get("due_date"),
                    "new_due_date": sugg.get("due_date"),
                    "source_msg_id": sugg.get("source_msg_id"),
                }
            )
            sources = list(existing.get("source_msg_ids") or [])
            if sugg.get("source_msg_id") and sugg["source_msg_id"] not in sources:
                sources.append(sugg["source_msg_id"])

            conn.execute(
                """
                UPDATE updates SET
                    title = ?, summary = ?, due_date = ?, event_date = ?,
                    due_time = ?, urgency = ?, history = ?, source_msg_ids = ?,
                    suggested_change = NULL
                WHERE id = ? AND user_id = ?
                """,
                (
                    sugg.get("title") or existing["title"],
                    sugg.get("summary") or existing["summary"],
                    sugg.get("due_date"),
                    sugg.get("due_date"),
                    sugg.get("due_time"),
                    int(sugg.get("urgency", existing["urgency"])),
                    json.dumps(history),
                    json.dumps(sources),
                    update_id,
                    user_id,
                ),
            )
            updated = conn.execute(
                "SELECT * FROM updates WHERE id = ? AND user_id = ?",
                (update_id, user_id),
            ).fetchone()
            return self._row_to_dict(updated) if updated else None

    def ignore_suggested_change(self, update_id: int, user_id: int = 1) -> dict[str, Any] | None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE updates SET suggested_change = NULL WHERE id = ? AND user_id = ?",
                (update_id, user_id),
            )
            row = conn.execute(
                "SELECT * FROM updates WHERE id = ? AND user_id = ?",
                (update_id, user_id),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def snooze_archive_prompt(self, update_id: int, days: int = 30, user_id: int = 1) -> dict[str, Any] | None:
        until = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()
        with self.connect() as conn:
            conn.execute(
                "UPDATE updates SET snoozed_until = ? WHERE id = ? AND user_id = ?",
                (until, update_id, user_id),
            )
            row = conn.execute(
                "SELECT * FROM updates WHERE id = ? AND user_id = ?",
                (update_id, user_id),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def get_open_items_context(
        self,
        batch_text: str = "",
        tz_name: str = "Asia/Kolkata",
        now_utc: datetime | None = None,
        info_archive_days: int = 7,
        limit: int = 25,
        user_id: int = 1,
        group_id: int | None = None,
    ) -> list[dict[str, Any]]:
        items = self.list_updates(
            user_id=user_id,
            group_id=group_id,
            include_past=False,
            tz_name=tz_name,
            now_utc=now_utc,
            info_archive_days=info_archive_days,
        )
        batch_lower = batch_text.lower()
        batch_words = set(re.findall(r"[a-z0-9]{4,}", batch_lower))

        def relevance(item: dict[str, Any]) -> tuple:
            score = 0
            subj = (item.get("subject") or "").lower()
            if subj and subj in batch_lower:
                score += 50
            title_words = set(re.findall(r"[a-z0-9]{4,}", (item.get("title") or "").lower()))
            score += 15 * len(title_words & batch_words)
            lc = item.get("lifecycle", "undated")
            if lc in {"overdue", "today", "tomorrow", "this_week"}:
                score += 30
            elif item.get("due_date"):
                score += 10
            due_sort = item.get("due_date") or "9999-12-31"
            ts_epoch = parse_dt_utc(item.get("msg_timestamp")).timestamp()
            return (-score, due_sort, -ts_epoch)

        ranked = sorted(items, key=relevance)[:limit]
        return [
            {
                "id": it["id"],
                "title": it["title"],
                "due_date": it.get("due_date"),
                "due_time": it.get("due_time"),
                "kind": it.get("kind"),
                "subject": it.get("subject"),
            }
            for it in ranked
        ]

    def list_updates(
        self,
        section: str | None = None,
        status: str | None = None,
        kind: str | None = None,
        subject: list[str] | str | None = None,
        tag: str | None = None,
        event_date: str | None = None,
        search: str | None = None,
        min_urgency: int | None = None,
        has_attachment: bool | None = None,
        sender: str | None = None,
        group_id: int | None = None,
        include_past: bool = False,
        include_demo: bool | None = None,
        tz_name: str = "Asia/Kolkata",
        now_utc: datetime | None = None,
        info_archive_days: int = 7,
        user_id: int = 1,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?", "dismissed_at IS NULL"]
        params: list[Any] = [user_id]

        if include_demo is False or (include_demo is None and self.has_real_updates(user_id=user_id)):
            clauses.append("is_demo = 0")

        if group_id is not None:
            clauses.append("group_id = ?")
            params.append(group_id)
        if section and section != "all":
            clauses.append("section = ?")
            params.append(section)
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        if kind and kind != "all":
            clauses.append("kind = ?")
            params.append(kind)
        if subject:
            subj_list = [s.strip() for s in (subject if isinstance(subject, list) else subject.split(",")) if s.strip()]
            if subj_list:
                placeholders = ",".join("?" for _ in subj_list)
                clauses.append(f"LOWER(COALESCE(subject, '')) IN ({placeholders})")
                params.extend([s.lower() for s in subj_list])
        if tag and tag != "ALL":
            clauses.append("tag = ?")
            params.append(tag)
        if event_date:
            if event_date == "undated":
                clauses.append("due_date IS NULL")
            else:
                clauses.append("due_date = ?")
                params.append(event_date)
        if has_attachment is True:
            clauses.append("attachment_name IS NOT NULL AND attachment_name != ''")
        if sender:
            clauses.append("LOWER(sender_name) LIKE ?")
            params.append(f"%{sender.strip().lower()}%")
        if search:
            like = f"%{search.strip()}%"
            clauses.append(
                "(title LIKE ? OR summary LIKE ? OR sender_name LIKE ? OR attachment_name LIKE ? OR original_excerpt LIKE ? OR COALESCE(subject, '') LIKE ? OR COALESCE(group_title, '') LIKE ?)"
            )
            params.extend([like, like, like, like, like, like, like])

        last_visit_iso = self.get_state("last_visit_at", "", user_id=user_id)
        last_visit_dt = parse_dt_utc(last_visit_iso) if last_visit_iso else None

        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM updates WHERE {' AND '.join(clauses)}",
                params,
            ).fetchall()

        enriched: list[dict[str, Any]] = []
        for r in rows:
            d = self._row_to_dict(r)
            lc = compute_lifecycle(d, tz_name=tz_name, now_utc=now_utc, info_archive_days=info_archive_days)
            if not include_past and lc == "past":
                continue

            eff_urg, is_urg = compute_urgency_metrics(d, lc, tz_name=tz_name, now_utc=now_utc)
            if min_urgency is not None and eff_urg < min_urgency:
                continue

            d["lifecycle"] = lc
            d["effective_urgency"] = eff_urg
            d["is_urgent"] = is_urg
            d["archive_prompt"] = compute_archive_prompt(d, lc, tz_name=tz_name, now_utc=now_utc)
            d["has_attachment"] = bool(d.get("attachment_name"))
            if last_visit_dt and d.get("first_seen_at") and lc != "past":
                d["is_new"] = parse_dt_utc(d["first_seen_at"]) > last_visit_dt
            else:
                d["is_new"] = False
            enriched.append(d)

        def _sort_key(it: dict[str, Any]) -> tuple:
            lc = it["lifecycle"]
            pinned_rank = 0 if it["status"] == "pinned" else 1
            manual = it.get("manual_order")
            manual_rank = (0, int(manual)) if manual is not None else (1, 0)

            if lc == "overdue":
                dd = it.get("due_date") or "0000-01-01"
                dt_str = it.get("due_time") or "00:00"
                try:
                    d_ord = -date.fromisoformat(dd).toordinal()
                except ValueError:
                    d_ord = 0
                try:
                    hh, mm = [int(p) for p in dt_str.split(":")]
                    t_min = -(hh * 60 + mm)
                except Exception:
                    t_min = 0
                date_key: tuple = (d_ord, t_min)
            else:
                dd = it.get("due_date") or "9999-12-31"
                dt_str = it.get("due_time") or "23:59"
                try:
                    d_ord = date.fromisoformat(dd).toordinal()
                except ValueError:
                    d_ord = 9999999
                try:
                    hh, mm = [int(p) for p in dt_str.split(":")]
                    t_min = hh * 60 + mm
                except Exception:
                    t_min = 23 * 60 + 59
                date_key = (d_ord, t_min)

            return (
                0 if lc != "past" else 1,
                LIFECYCLE_ORDER.get(lc, 5),
                pinned_rank,
                manual_rank,
                date_key,
                -int(it.get("effective_urgency", it.get("urgency", 3))),
                -parse_dt_utc(it.get("msg_timestamp")).timestamp(),
            )

        enriched.sort(key=_sort_key)
        return enriched

    def get_counts(
        self,
        section: str | None = None,
        group_id: int | None = None,
        tz_name: str = "Asia/Kolkata",
        now_utc: datetime | None = None,
        info_archive_days: int = 7,
        user_id: int = 1,
    ) -> dict[str, Any]:
        all_items = self.list_updates(
            user_id=user_id,
            group_id=group_id,
            include_past=True,
            tz_name=tz_name,
            now_utc=now_utc,
            info_archive_days=info_archive_days,
        )

        counts: dict[str, Any] = {
            "academic": 0,
            "events": 0,
            "lost_found": 0,
            "all": 0,
            "done": 0,
            "past": 0,
            "urgent": 0,
            "overdue": 0,
            "old_overdue_count": 0,
            "due_today": 0,
            "undated": 0,
            "new_since_last_visit": 0,
            "active_section": section or "all",
            "subjects": [],
            "senders": [],
            "event_dates": [],
            "date_meta": {},
        }

        subjects_set: set[str] = set()
        senders_set: set[str] = set()
        date_meta: dict[str, dict[str, Any]] = {}
        target_sec = section if section and section != "all" else None

        tz = ZoneInfo(tz_name)
        today_tz = (now_utc or datetime.now(timezone.utc)).astimezone(tz).date()

        for it in all_items:
            lc = it["lifecycle"]
            sec = it["section"]
            if lc == "past":
                if target_sec is None or sec == target_sec:
                    counts["past"] += 1
                    if it["status"] == "done":
                        counts["done"] += 1
                continue

            counts[sec] += 1
            counts["all"] += 1

            if target_sec is not None and sec != target_sec:
                continue

            if it.get("is_new"):
                counts["new_since_last_visit"] += 1
            if it.get("is_urgent"):
                counts["urgent"] += 1
            if lc == "overdue":
                counts["overdue"] += 1
                if it.get("due_date"):
                    try:
                        if (today_tz - date.fromisoformat(it["due_date"])).days >= 14:
                            counts["old_overdue_count"] += 1
                    except ValueError:
                        pass
            elif lc == "today":
                counts["due_today"] += 1
            elif lc == "undated":
                counts["undated"] += 1

            if it.get("subject"):
                subjects_set.add(it["subject"])
            if it.get("sender_name"):
                senders_set.add(it["sender_name"])

            dd = it.get("due_date")
            if dd:
                entry = date_meta.setdefault(dd, {"count": 0, "has_urgent": False})
                entry["count"] += 1
                if it.get("is_urgent"):
                    entry["has_urgent"] = True

        counts["subjects"] = sorted(subjects_set)
        counts["senders"] = sorted(senders_set)
        counts["event_dates"] = sorted(date_meta.keys())
        counts["date_meta"] = date_meta
        return counts

    def update_status(self, update_id: int, status: str, user_id: int = 1) -> dict[str, Any] | None:
        if status not in {"active", "done", "pinned"}:
            raise ValueError("Invalid status")
        with self.connect() as conn:
            conn.execute(
                "UPDATE updates SET status = ? WHERE id = ? AND user_id = ?",
                (status, update_id, user_id),
            )
            row = conn.execute(
                "SELECT * FROM updates WHERE id = ? AND user_id = ?",
                (update_id, user_id),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def edit_update(self, update_id: int, fields: dict[str, Any], user_id: int = 1) -> dict[str, Any] | None:
        allowed = {"title", "summary", "due_date", "due_time", "section", "kind", "subject"}
        updates_map = {k: v for k, v in fields.items() if k in allowed}
        if "due_date" in updates_map:
            updates_map["event_date"] = updates_map["due_date"]
        if not updates_map:
            return None

        updates_map["edited_by_user"] = 1
        set_clause = ", ".join(f"{k} = ?" for k in updates_map)
        params = list(updates_map.values()) + [update_id, user_id]

        with self.connect() as conn:
            conn.execute(f"UPDATE updates SET {set_clause} WHERE id = ? AND user_id = ?", params)
            row = conn.execute(
                "SELECT * FROM updates WHERE id = ? AND user_id = ?",
                (update_id, user_id),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def acknowledge_update(self, update_id: int, user_id: int = 1) -> dict[str, Any] | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            conn.execute(
                "UPDATE updates SET acknowledged_at = ? WHERE id = ? AND user_id = ?",
                (now_iso, update_id, user_id),
            )
            row = conn.execute(
                "SELECT * FROM updates WHERE id = ? AND user_id = ?",
                (update_id, user_id),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def unacknowledge_update(self, update_id: int, user_id: int = 1) -> dict[str, Any] | None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE updates SET acknowledged_at = NULL, status = 'active' WHERE id = ? AND user_id = ?",
                (update_id, user_id),
            )
            row = conn.execute(
                "SELECT * FROM updates WHERE id = ? AND user_id = ?",
                (update_id, user_id),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def dismiss_update(self, update_id: int, user_id: int = 1) -> bool:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE updates SET dismissed_at = ? WHERE id = ? AND user_id = ? AND dismissed_at IS NULL",
                (now_iso, update_id, user_id),
            )
            return cur.rowcount > 0

    def restore_update(self, update_id: int, user_id: int = 1) -> dict[str, Any] | None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE updates SET dismissed_at = NULL WHERE id = ? AND user_id = ?",
                (update_id, user_id),
            )
            row = conn.execute(
                "SELECT * FROM updates WHERE id = ? AND user_id = ?",
                (update_id, user_id),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def clear_past(
        self,
        section: str | None = None,
        group_id: int | None = None,
        tz_name: str = "Asia/Kolkata",
        now_utc: datetime | None = None,
        info_archive_days: int = 7,
        user_id: int = 1,
    ) -> list[int]:
        all_items = self.list_updates(
            user_id=user_id,
            section=section,
            group_id=group_id,
            include_past=True,
            tz_name=tz_name,
            now_utc=now_utc,
            info_archive_days=info_archive_days,
        )
        past_ids = [it["id"] for it in all_items if it["lifecycle"] == "past"]
        if not past_ids:
            return []
        now_iso = datetime.now(timezone.utc).isoformat()
        placeholders = ",".join("?" for _ in past_ids)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE updates SET dismissed_at = ? WHERE user_id = ? AND id IN ({placeholders})",
                [now_iso, user_id, *past_ids],
            )
        return past_ids

    def dismiss_old_overdue(
        self,
        section: str | None = None,
        group_id: int | None = None,
        min_days: int = 14,
        tz_name: str = "Asia/Kolkata",
        now_utc: datetime | None = None,
        info_archive_days: int = 7,
        user_id: int = 1,
    ) -> list[int]:
        tz = ZoneInfo(tz_name)
        today_tz = (now_utc or datetime.now(timezone.utc)).astimezone(tz).date()
        all_items = self.list_updates(
            user_id=user_id,
            section=section,
            group_id=group_id,
            include_past=False,
            tz_name=tz_name,
            now_utc=now_utc,
            info_archive_days=info_archive_days,
        )
        old_ids: list[int] = []
        for it in all_items:
            if it["lifecycle"] == "overdue" and it.get("due_date"):
                try:
                    if (today_tz - date.fromisoformat(it["due_date"])).days >= min_days:
                        old_ids.append(it["id"])
                except ValueError:
                    pass
        if not old_ids:
            return []
        now_iso = datetime.now(timezone.utc).isoformat()
        placeholders = ",".join("?" for _ in old_ids)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE updates SET dismissed_at = ? WHERE user_id = ? AND id IN ({placeholders})",
                [now_iso, user_id, *old_ids],
            )
        return old_ids

    def create_personal_todo(
        self,
        title: str,
        due_date: str | None = None,
        due_time: str | None = None,
        section: str = "academic",
        subject: str | None = "Personal",
        user_id: int = 1,
    ) -> dict[str, Any]:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            min_row = conn.execute(
                "SELECT MIN(primary_msg_id) as m FROM updates WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            min_val = int(min_row["m"]) if min_row and min_row["m"] is not None else 0
            next_local_id = min(0, min_val) - 1
            cur = conn.execute(
                """
                INSERT INTO updates (
                    user_id, group_id, group_title,
                    section, tag, kind, subject, title, summary, urgency,
                    event_date, due_date, due_time, confidence, supersedes_id,
                    sender_name, sender_role, primary_msg_id, source_msg_ids,
                    attachment_name, original_excerpt, telegram_link,
                    status, is_demo, is_personal, manual_order, dismissed_at,
                    edited_by_user, acknowledged_at, first_seen_at, last_seen_at,
                    snoozed_until, history, suggested_change, msg_timestamp, created_at
                ) VALUES (?, NULL, '', ?, 'TODO', 'deadline', ?, ?, '', 3, ?, ?, ?, 1.0, NULL, 'You', 'Personal', ?, '[]', '', '', '', 'active', 0, 1, NULL, NULL, 1, NULL, ?, NULL, NULL, '[]', NULL, ?, ?)
                """,
                (
                    user_id,
                    section,
                    subject or "Personal",
                    title.strip(),
                    due_date,
                    due_date,
                    due_time,
                    next_local_id,
                    now_iso,
                    now_iso,
                    now_iso,
                ),
            )
            row = conn.execute("SELECT * FROM updates WHERE id = ?", (cur.lastrowid,)).fetchone()
            return self._row_to_dict(row)

    def reorder_bucket(self, ordered_ids: list[int], user_id: int = 1) -> int:
        with self.connect() as conn:
            updated = 0
            for idx, uid in enumerate(ordered_ids):
                cur = conn.execute(
                    "UPDATE updates SET manual_order = ? WHERE id = ? AND user_id = ?",
                    (idx, uid, user_id),
                )
                updated += cur.rowcount
            return updated

    def restore_many(self, ids: list[int], user_id: int = 1) -> int:
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self.connect() as conn:
            cur = conn.execute(
                f"UPDATE updates SET dismissed_at = NULL WHERE user_id = ? AND id IN ({placeholders})",
                [user_id, *ids],
            )
            return cur.rowcount

    def mark_seen(self, user_id: int = 1) -> str:
        now_iso = datetime.now(timezone.utc).isoformat()
        self.set_state("last_visit_at", now_iso, user_id=user_id)
        with self.connect() as conn:
            conn.execute(
                "UPDATE updates SET last_seen_at = ? WHERE user_id = ? AND dismissed_at IS NULL",
                (now_iso, user_id),
            )
        return now_iso

    def clear_demo(self, user_id: int = 1) -> int:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM updates WHERE user_id = ? AND is_demo = 1", (user_id,))
            return cur.rowcount

    def delete_update(self, update_id: int, user_id: int = 1) -> bool:
        return self.dismiss_update(update_id, user_id=user_id)

    def has_any_updates(self, user_id: int = 1) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) as cnt FROM updates WHERE user_id = ? AND dismissed_at IS NULL",
                (user_id,),
            ).fetchone()
            return bool(row and row["cnt"] > 0)

    def seed_demo_data(
        self,
        reference_now: datetime | None = None,
        tz_name: str = "Asia/Kolkata",
        user_id: int = 1,
    ) -> int:
        tz = ZoneInfo(tz_name)
        now = (reference_now or datetime.now(timezone.utc)).astimezone(tz)
        today = now.strftime("%Y-%m-%d")
        tomorrow = (now + timedelta(days=1)).strftime("%Y-%m-%d")
        in_two_days = (now + timedelta(days=2)).strftime("%Y-%m-%d")
        in_four_days = (now + timedelta(days=4)).strftime("%Y-%m-%d")

        samples = [
            {
                "section": "academic",
                "tag": "JURY",
                "kind": "deadline",
                "subject": "Jury",
                "title": "Design Jury guidelines & evaluation rubric PDF shared",
                "summary": "Review sheets and jury panel order for Thursday are in the attached PDF. Bring 2 printed A3 boards.",
                "urgency": 5,
                "due_date": in_two_days,
                "due_time": "10:00",
                "confidence": 0.96,
                "sender_name": "Ananya Verma",
                "sender_role": "CR",
                "primary_msg_id": 900101,
                "source_msg_ids": [900101, 900102],
                "attachment_name": "Sem5_Final_Jury_Schedule_v2.pdf",
                "original_excerpt": "guys this is all of the jury ka pdf, just check it out before thursday.. panel order bhi andar hai",
                "telegram_link": "",
                "status": "active",
                "is_demo": 1,
                "msg_timestamp": (now - timedelta(minutes=38)).astimezone(timezone.utc).isoformat(),
            },
            {
                "section": "academic",
                "tag": "PROF",
                "kind": "deadline",
                "subject": "DBMS",
                "title": "DBMS Lab record sign-off mandatory by tomorrow 4:00 PM",
                "summary": "Missing lab records will not be signed later and will forfeit internal evaluation marks.",
                "urgency": 5,
                "due_date": tomorrow,
                "due_time": "16:00",
                "confidence": 0.94,
                "sender_name": "Prof. R. Mehta",
                "sender_role": "Prof",
                "primary_msg_id": 900105,
                "source_msg_ids": [900105],
                "attachment_name": "",
                "original_excerpt": "If you think you can stroll in next week for lab signatures, don't bother coming to my cabin. Tomorrow 4 PM is the absolute cutoff.",
                "telegram_link": "",
                "status": "active",
                "is_demo": 1,
                "msg_timestamp": (now - timedelta(hours=2)).astimezone(timezone.utc).isoformat(),
            },
            {
                "section": "academic",
                "tag": "CLASS",
                "kind": "info",
                "subject": "Signals",
                "title": "Morning Signals lecture shifted to Room 204 at 9:30 AM",
                "summary": "Tomorrow's 9:00 AM Signals & Systems class starts 30 mins late in Block B, Room 204 instead of LT-1.",
                "urgency": 4,
                "due_date": tomorrow,
                "due_time": "09:30",
                "confidence": 0.92,
                "sender_name": "Kabir Nair",
                "sender_role": "CR",
                "primary_msg_id": 900112,
                "source_msg_ids": [900110, 900112],
                "attachment_name": "",
                "original_excerpt": "kal 9 baje signals class LT-1 me nahi hai, sir bole 9:30 pe 204 me aana hai",
                "telegram_link": "",
                "status": "active",
                "is_demo": 1,
                "msg_timestamp": (now - timedelta(hours=3, minutes=20)).astimezone(timezone.utc).isoformat(),
            },
            {
                "section": "academic",
                "tag": "FORM",
                "kind": "deadline",
                "subject": "Forms",
                "title": "Elective preference Google Form closes tonight 11:59 PM",
                "summary": "All 5th-semester students must lock their open-elective choices before midnight or get auto-assigned.",
                "urgency": 4,
                "due_date": today,
                "due_time": "23:59",
                "confidence": 0.95,
                "sender_name": "Academic Office",
                "sender_role": "Admin",
                "primary_msg_id": 900118,
                "source_msg_ids": [900118],
                "attachment_name": "",
                "original_excerpt": "Reminder: fill the open elective preference link tonight before 11:59 pm, portal locks automatically.",
                "telegram_link": "",
                "status": "active",
                "is_demo": 1,
                "msg_timestamp": (now - timedelta(hours=5)).astimezone(timezone.utc).isoformat(),
            },
            {
                "section": "academic",
                "tag": "PDF",
                "kind": "info",
                "subject": "Networks",
                "title": "Unit 3 & 4 Computer Networks handwritten notes + PYQs",
                "summary": "Compiled lecture slides and last 3 years' mid-sem question papers uploaded for next week's quiz.",
                "urgency": 3,
                "due_date": None,
                "due_time": None,
                "confidence": 0.91,
                "sender_name": "Devansh",
                "sender_role": "",
                "primary_msg_id": 900125,
                "source_msg_ids": [900125],
                "attachment_name": "CN_Unit3_Unit4_PYQ_Bundle.pdf",
                "original_excerpt": "here's the unit 3-4 notes + pyq pdf jo log maang rahe the",
                "telegram_link": "",
                "status": "active",
                "is_demo": 1,
                "msg_timestamp": (now - timedelta(hours=7)).astimezone(timezone.utc).isoformat(),
            },
            {
                "section": "events",
                "tag": "EVENT",
                "kind": "event",
                "subject": "HackSprint",
                "title": "HackSprint 24h internal team registration closes Friday",
                "summary": "Robotics & Dev Club qualifier round is this weekend in Auditorium 2. Teams of 2–4 members.",
                "urgency": 2,
                "due_date": in_four_days,
                "due_time": "18:00",
                "confidence": 0.9,
                "sender_name": "Tanya Kapoor",
                "sender_role": "Club Lead",
                "primary_msg_id": 900201,
                "source_msg_ids": [900201],
                "attachment_name": "",
                "original_excerpt": "Hey folks, HackSprint team registrations close this Friday evening, pizza + goodies for finalists!",
                "telegram_link": "",
                "status": "active",
                "is_demo": 1,
                "msg_timestamp": (now - timedelta(hours=4)).astimezone(timezone.utc).isoformat(),
            },
            {
                "section": "lost_found",
                "tag": "LOST",
                "kind": "info",
                "subject": "Lost",
                "title": "Lost black matte Milton bottle near Canteen table 4",
                "summary": "Left around 1:30 PM after lunch; has a blue sticker on the cap.",
                "urgency": 1,
                "due_date": None,
                "due_time": None,
                "confidence": 0.89,
                "sender_name": "Aarav S.",
                "sender_role": "",
                "primary_msg_id": 900301,
                "source_msg_ids": [900301],
                "attachment_name": "",
                "original_excerpt": "bhai canteen table 4 pe black milton bottle reh gayi kisi ko mili kya?",
                "telegram_link": "",
                "status": "active",
                "is_demo": 1,
                "msg_timestamp": (now - timedelta(hours=1, minutes=45)).astimezone(timezone.utc).isoformat(),
            },
        ]
        count = 0
        for item in samples:
            if self.upsert_update(item, user_id=user_id) > 0:
                count += 1
        return count

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        for json_key, fallback in [("source_msg_ids", []), ("history", []), ("suggested_change", None)]:
            raw_val = d.get(json_key)
            if raw_val:
                try:
                    d[json_key] = json.loads(raw_val)
                except json.JSONDecodeError:
                    d[json_key] = fallback
            else:
                d[json_key] = fallback

        d["is_demo"] = bool(d.get("is_demo", 0))
        d["is_personal"] = bool(d.get("is_personal", 0))
        d["edited_by_user"] = bool(d.get("edited_by_user", 0))
        d["due_date"] = d.get("due_date") or d.get("event_date")
        d["event_date"] = d["due_date"]
        return d
