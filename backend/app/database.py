"""PostgreSQL persistence via psycopg v3 pool, transaction-local RLS, and timezone-aware lifecycle/urgency logic."""

from __future__ import annotations

import json
import logging
import re
import uuid
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterator
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

logger = logging.getLogger(__name__)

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

PINNED_INFO_EXPIRE_DAYS = 30


def parse_dt_utc(val: datetime | str | None) -> datetime:
    """Parse a datetime or ISO timestamp string into a UTC-aware datetime."""
    if isinstance(val, datetime):
        if val.tzinfo is None:
            return val.replace(tzinfo=timezone.utc)
        return val.astimezone(timezone.utc)
    if not val:
        return datetime.now(timezone.utc)
    try:
        dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)


def to_utc_iso(val: datetime | str | None) -> str:
    """Normalize a timestamp into an ISO-8601 UTC string."""
    return parse_dt_utc(val).isoformat()


def _coerce_date(val: date | datetime | str | None) -> date | None:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    try:
        return date.fromisoformat(str(val).strip())
    except ValueError:
        return None


def _coerce_time(val: time | datetime | str | None) -> time | None:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return time(val.hour, val.minute)
    if isinstance(val, time):
        return time(val.hour, val.minute)
    cleaned = str(val).strip()
    m = re.match(r"^(\d{1,2}):(\d{2})(?::\d{2})?$", cleaned)
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return time(hh, mm)
    return None


def compute_lifecycle(
    item: dict[str, Any],
    tz_name: str = "Asia/Kolkata",
    now_utc: datetime | None = None,
    info_archive_days: int = 7,
) -> str:
    """Compute an update's lifecycle bucket in the user's configured timezone."""
    tz = ZoneInfo(tz_name)
    now = (now_utc or datetime.now(timezone.utc)).astimezone(tz)
    today_tz = now.date()

    status = item.get("status", "active")
    if status == "done" or item.get("acknowledged_at"):
        return "past"

    kind = item.get("kind") or "info"
    d = _coerce_date(item.get("due_date") or item.get("event_date"))
    t = _coerce_time(item.get("due_time"))

    if d is not None:
        day_diff = (d - today_tz).days
        is_passed = day_diff < 0
        if t is not None:
            due_dt = datetime(d.year, d.month, d.day, t.hour, t.minute, tzinfo=tz)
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
    """Derive effective_urgency (1..5) and is_urgent flag from base urgency + time proximity."""
    base_urg = max(1, min(5, int(item.get("urgency", 3))))
    kind = item.get("kind") or "info"
    d = _coerce_date(item.get("due_date") or item.get("event_date"))
    t = _coerce_time(item.get("due_time"))

    if lifecycle == "past":
        return max(1, base_urg - 2), False

    if kind == "info" and d is None:
        return min(base_urg, 3), False

    if d is None:
        return min(base_urg, 4), False

    tz = ZoneInfo(tz_name)
    now = (now_utc or datetime.now(timezone.utc)).astimezone(tz)
    hh, mm = (t.hour, t.minute) if t is not None else (23, 59)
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


def _sanitize_like_pattern(value: str) -> str:
    """Escape SQL LIKE wildcards so user queries match literally."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _build_lifecycle_filter_params(
    *,
    user_id: str,
    tz_name: str,
    now_dt: datetime,
    info_archive_days: int,
    section: str | None = None,
    status: str | None = None,
    kind: str | None = None,
    subject: list[str] | str | None = None,
    tag: str | None = None,
    event_date: date | None = None,
    undated_only: bool = False,
    search: str | None = None,
    has_attachment: bool | None = None,
    sender: str | None = None,
    group_id: str | None = None,
    include_demo: bool | None = None,
) -> dict[str, Any]:
    subj_list: list[str] | None = None
    if subject:
        cleaned_subjects = [
            s.strip().lower()
            for s in (subject if isinstance(subject, list) else subject.split(","))
            if s.strip()
        ]
        if cleaned_subjects:
            subj_list = cleaned_subjects

    return {
        "user_id": user_id,
        "tz_name": tz_name,
        "now_utc": now_dt,
        "info_archive_days": int(info_archive_days),
        "hide_demo_when_real": include_demo is None,
        "exclude_demo": include_demo is False,
        "filter_group_id": group_id,
        "filter_section": section if (section and section != "all") else None,
        "filter_status": status if (status and status != "all") else None,
        "filter_kind": kind if (kind and kind != "all") else None,
        "filter_subjects": subj_list,
        "filter_tag": tag if (tag and tag != "ALL") else None,
        "filter_undated": bool(undated_only),
        "filter_event_date": event_date,
        "filter_has_attachment": has_attachment is True,
        "filter_sender_like": f"%{_sanitize_like_pattern(sender.strip().lower())}%" if (sender and sender.strip()) else None,
        "filter_search_like": f"%{_sanitize_like_pattern(search.strip().lower())}%" if (search and search.strip()) else None,
    }


_LIFECYCLE_CTE_SQL = """
    WITH base AS (
        SELECT
            u.*,
            (%(now_utc)s::timestamptz AT TIME ZONE %(tz_name)s)::date AS today_tz,
            (u.msg_timestamp AT TIME ZONE %(tz_name)s)::date AS msg_local_date,
            CASE
                WHEN u.due_date IS NULL THEN false
                WHEN u.due_time IS NOT NULL THEN
                    %(now_utc)s::timestamptz > ((u.due_date + date_trunc('minute', u.due_time)::time) AT TIME ZONE %(tz_name)s)
                ELSE u.due_date < (%(now_utc)s::timestamptz AT TIME ZONE %(tz_name)s)::date
            END AS is_passed,
            CASE
                WHEN u.due_date IS NULL THEN NULL::double precision
                ELSE EXTRACT(
                    EPOCH FROM (
                        ((u.due_date + COALESCE(date_trunc('minute', u.due_time)::time, TIME '23:59:00')) AT TIME ZONE %(tz_name)s)
                        - %(now_utc)s::timestamptz
                    )
                )::double precision / 3600.0
            END AS hours_until,
            GREATEST(1, LEAST(5, u.urgency)) AS base_urg
        FROM public.updates u
        WHERE u.user_id = %(user_id)s::uuid
          AND u.dismissed_at IS NULL
          AND (
              NOT %(hide_demo_when_real)s
              OR NOT u.is_demo
              OR NOT EXISTS (
                  SELECT 1 FROM public.updates r
                  WHERE r.user_id = %(user_id)s::uuid AND NOT r.is_demo AND r.dismissed_at IS NULL
              )
          )
          AND (NOT %(exclude_demo)s OR NOT u.is_demo)
          AND (%(filter_group_id)s::uuid IS NULL OR u.group_id = %(filter_group_id)s::uuid)
          AND (%(filter_section)s::text IS NULL OR u.section = %(filter_section)s::text)
          AND (%(filter_status)s::text IS NULL OR u.status = %(filter_status)s::text)
          AND (%(filter_kind)s::text IS NULL OR u.kind = %(filter_kind)s::text)
          AND (%(filter_subjects)s::text[] IS NULL OR LOWER(COALESCE(u.subject, '')) = ANY(%(filter_subjects)s::text[]))
          AND (%(filter_tag)s::text IS NULL OR u.tag = %(filter_tag)s::text)
          AND (NOT %(filter_undated)s OR u.due_date IS NULL)
          AND (%(filter_event_date)s::date IS NULL OR u.due_date = %(filter_event_date)s::date)
          AND (NOT %(filter_has_attachment)s OR u.attachment_name != '')
          AND (%(filter_sender_like)s::text IS NULL OR LOWER(u.sender_name) LIKE %(filter_sender_like)s::text ESCAPE '\\')
          AND (
              %(filter_search_like)s::text IS NULL
              OR LOWER(u.title) LIKE %(filter_search_like)s::text ESCAPE '\\'
              OR LOWER(u.summary) LIKE %(filter_search_like)s::text ESCAPE '\\'
              OR LOWER(u.sender_name) LIKE %(filter_search_like)s::text ESCAPE '\\'
              OR LOWER(u.attachment_name) LIKE %(filter_search_like)s::text ESCAPE '\\'
              OR LOWER(u.original_excerpt) LIKE %(filter_search_like)s::text ESCAPE '\\'
              OR LOWER(COALESCE(u.subject, '')) LIKE %(filter_search_like)s::text ESCAPE '\\'
              OR LOWER(COALESCE(u.group_title, '')) LIKE %(filter_search_like)s::text ESCAPE '\\'
          )
    ),
    with_lc AS (
        SELECT
            b.*,
            CASE
                WHEN b.status = 'done' OR b.acknowledged_at IS NOT NULL THEN 'past'
                WHEN b.due_date IS NOT NULL THEN
                    CASE
                        WHEN b.is_passed THEN
                            CASE WHEN b.kind = 'deadline' THEN 'overdue' ELSE 'past' END
                        WHEN (b.due_date - b.today_tz) = 0 THEN 'today'
                        WHEN (b.due_date - b.today_tz) = 1 THEN 'tomorrow'
                        WHEN (b.due_date - b.today_tz) BETWEEN 2 AND 7 THEN 'this_week'
                        ELSE 'later'
                    END
                WHEN b.kind = 'info' THEN
                    CASE
                        WHEN b.status = 'pinned' THEN 'undated'
                        WHEN (b.today_tz - b.msg_local_date) >= %(info_archive_days)s THEN 'past'
                        ELSE 'undated'
                    END
                ELSE 'undated'
            END AS lifecycle
        FROM base b
    ),
    enriched AS (
        SELECT
            w.*,
            CASE
                WHEN w.lifecycle = 'past' THEN GREATEST(1, w.base_urg - 2)
                WHEN w.kind = 'info' AND w.due_date IS NULL THEN LEAST(w.base_urg, 3)
                WHEN w.due_date IS NULL THEN LEAST(w.base_urg, 4)
                WHEN w.lifecycle = 'overdue' OR w.hours_until < 0 THEN
                    CASE
                        WHEN GREATEST(0.0::double precision, -w.hours_until / 24.0) <= 3.0 THEN
                            CASE WHEN w.kind = 'deadline' THEN GREATEST(w.base_urg, 4) ELSE w.base_urg END
                        WHEN GREATEST(0.0::double precision, -w.hours_until / 24.0) <= 7.0 THEN
                            GREATEST(1, w.base_urg - 1)
                        ELSE GREATEST(1, w.base_urg - 2)
                    END
                WHEN w.hours_until <= 24.0 THEN
                    LEAST(5, CASE WHEN w.kind = 'deadline' THEN w.base_urg + 1 ELSE w.base_urg END)
                WHEN w.hours_until <= 48.0 THEN
                    CASE WHEN w.kind = 'deadline' AND w.base_urg >= 3 THEN GREATEST(w.base_urg, 4) ELSE w.base_urg END
                WHEN w.hours_until > 168.0 THEN LEAST(w.base_urg, 3)
                ELSE w.base_urg
            END AS effective_urgency
        FROM with_lc w
    ),
    final_rows AS (
        SELECT
            e.*,
            CASE
                WHEN e.lifecycle = 'past' THEN false
                WHEN e.due_date IS NULL THEN false
                WHEN e.lifecycle = 'overdue' OR e.hours_until < 0 THEN
                    (e.effective_urgency >= 4 AND e.lifecycle = 'overdue')
                WHEN e.hours_until <= 48.0 THEN (e.effective_urgency >= 4)
                ELSE false
            END AS is_urgent
        FROM enriched e
    )
"""


class Database:
    """PostgreSQL persistence backed by psycopg v3 ConnectionPool (Supavisor-safe)."""

    def __init__(self, dsn: str, *, min_size: int = 1, max_size: int = 10):
        self.dsn = dsn
        self.min_size = min_size
        self.max_size = max(min_size, max_size)
        self._pool: ConnectionPool[psycopg.Connection[dict[str, Any]]] | None = None

    def open(self) -> None:
        if self._pool is not None:
            return
        if not self.dsn:
            raise RuntimeError("Database connection string is not configured.")
        self._pool = ConnectionPool(
            conninfo=self.dsn,
            min_size=self.min_size,
            max_size=self.max_size,
            open=True,
            kwargs={
                "prepare_threshold": None,
                "row_factory": dict_row,
                "connect_timeout": 5,
            },
        )

    def close(self) -> None:
        if self._pool is not None:
            self._pool.close()
            self._pool = None

    def __enter__(self) -> Database:
        self.open()
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()

    def _require_pool(self) -> ConnectionPool[psycopg.Connection[dict[str, Any]]]:
        if self._pool is None:
            raise RuntimeError("Database pool is not initialized. Call db.open() inside lifespan.")
        return self._pool

    @contextmanager
    def user_transaction(self, user_id: str | uuid.UUID) -> Iterator[psycopg.Connection[dict[str, Any]]]:
        """Acquire a pooled connection, open a transaction, and bind transaction-local app.user_id."""
        uid = str(uuid.UUID(str(user_id)))
        with self._require_pool().connection() as conn:
            with conn.transaction():
                conn.execute("SELECT set_config('app.user_id', %s, true)", (uid,))
                yield conn

    @contextmanager
    def worker_transaction(self) -> Iterator[psycopg.Connection[dict[str, Any]]]:
        """Acquire a pooled connection inside a transaction for background worker tasks."""
        with self._require_pool().connection() as conn:
            with conn.transaction():
                yield conn

    def ping(self, timeout_ms: int = 2000) -> bool:
        """Run a short-timeout health probe against PostgreSQL."""
        timeout_val = max(250, int(timeout_ms))
        with self._require_pool().connection(timeout=max(1.0, timeout_val / 1000.0)) as conn:
            with conn.transaction():
                conn.execute("SELECT set_config('statement_timeout', %s, true)", (str(timeout_val),))
                row = conn.execute("SELECT 1 AS ok").fetchone()
                return bool(row and row.get("ok") == 1)

    # ------------------------------------------------------------------
    # Profiles, Connections & Secrets (RLS-scoped)
    # ------------------------------------------------------------------

    def ensure_profile(
        self,
        user_id: str,
        *,
        email: str = "",
        display_name: str = "",
        timezone_name: str = "Asia/Kolkata",
        group_title: str = "Workspace",
    ) -> dict[str, Any]:
        """Idempotently upsert the user's profile row on authenticated requests."""
        fallback_name = (display_name or (email.split("@")[0] if "@" in email else email)).strip() or "User"
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                INSERT INTO public.profiles (id, email, display_name, timezone, group_title)
                VALUES (%s::uuid, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    email = CASE WHEN EXCLUDED.email != '' THEN EXCLUDED.email ELSE public.profiles.email END,
                    updated_at = now()
                RETURNING *
                """,
                (user_id, email.strip().lower(), fallback_name, timezone_name, group_title),
            ).fetchone()
            assert row is not None
            return self._profile_to_dict(row)

    def get_profile(self, user_id: str) -> dict[str, Any] | None:
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                "SELECT * FROM public.profiles WHERE id = %s::uuid",
                (user_id,),
            ).fetchone()
            return self._profile_to_dict(row) if row else None

    def get_gemini_secret(self, user_id: str) -> dict[str, Any]:
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                "SELECT * FROM public.user_secrets WHERE user_id = %s::uuid",
                (user_id,),
            ).fetchone()
            if not row:
                return {
                    "user_id": user_id,
                    "gemini_api_key_enc": "",
                    "gemini_key_hint": "",
                    "gemini_key_status": "unset",
                    "last_error": "",
                }
            return self._normalize_row(row)

    def update_user_gemini_key(
        self,
        user_id: str,
        enc_key: str,
        hint: str,
        *,
        status: str | None = None,
        last_error: str = "",
    ) -> None:
        resolved_status = status or ("active" if enc_key else "unset")
        with self.user_transaction(user_id) as conn:
            conn.execute(
                """
                INSERT INTO public.user_secrets (
                    user_id, gemini_api_key_enc, gemini_key_hint, gemini_key_status, last_error, updated_at
                ) VALUES (%s::uuid, %s, %s, %s, %s, now())
                ON CONFLICT (user_id) DO UPDATE SET
                    gemini_api_key_enc = EXCLUDED.gemini_api_key_enc,
                    gemini_key_hint = EXCLUDED.gemini_key_hint,
                    gemini_key_status = EXCLUDED.gemini_key_status,
                    last_error = EXCLUDED.last_error,
                    updated_at = now()
                """,
                (user_id, enc_key, hint, resolved_status, last_error),
            )

    def get_telegram_connection(self, user_id: str) -> dict[str, Any]:
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                "SELECT * FROM public.telegram_connections WHERE user_id = %s::uuid",
                (user_id,),
            ).fetchone()
            if not row:
                return {
                    "user_id": user_id,
                    "telegram_api_id": None,
                    "telegram_api_hash_enc": "",
                    "telegram_session_string_enc": "",
                    "telegram_phone_hint": "",
                    "telegram_display_name": "",
                    "status": "disconnected",
                    "last_error": "",
                }
            return self._normalize_row(row)

    def update_user_telegram(
        self,
        user_id: str,
        api_id: int | None,
        api_hash_enc: str,
        session_enc: str,
        phone_hint: str,
        display_name: str,
        *,
        status: str | None = None,
        last_error: str = "",
    ) -> None:
        resolved_status = status or ("active" if (api_id and api_hash_enc and session_enc) else "disconnected")
        with self.user_transaction(user_id) as conn:
            conn.execute(
                """
                INSERT INTO public.telegram_connections (
                    user_id, telegram_api_id, telegram_api_hash_enc, telegram_session_string_enc,
                    telegram_phone_hint, telegram_display_name, status, last_error, updated_at
                ) VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, %s, now())
                ON CONFLICT (user_id) DO UPDATE SET
                    telegram_api_id = EXCLUDED.telegram_api_id,
                    telegram_api_hash_enc = EXCLUDED.telegram_api_hash_enc,
                    telegram_session_string_enc = EXCLUDED.telegram_session_string_enc,
                    telegram_phone_hint = EXCLUDED.telegram_phone_hint,
                    telegram_display_name = EXCLUDED.telegram_display_name,
                    status = EXCLUDED.status,
                    last_error = EXCLUDED.last_error,
                    updated_at = now()
                """,
                (
                    user_id,
                    api_id,
                    api_hash_enc,
                    session_enc,
                    phone_hint,
                    display_name,
                    resolved_status,
                    last_error,
                ),
            )

    def delete_user_data(self, user_id: str) -> None:
        """Delete all application rows belonging to a user inside an RLS-scoped transaction."""
        with self.user_transaction(user_id) as conn:
            conn.execute("DELETE FROM public.updates WHERE user_id = %s::uuid", (user_id,))
            conn.execute("DELETE FROM public.monitored_groups WHERE user_id = %s::uuid", (user_id,))
            conn.execute("DELETE FROM public.telegram_login_flows WHERE user_id = %s::uuid", (user_id,))
            conn.execute("DELETE FROM public.telegram_connections WHERE user_id = %s::uuid", (user_id,))
            conn.execute("DELETE FROM public.user_secrets WHERE user_id = %s::uuid", (user_id,))
            conn.execute("DELETE FROM public.user_state WHERE user_id = %s::uuid", (user_id,))
            conn.execute("DELETE FROM public.user_api_usage WHERE user_id = %s::uuid", (user_id,))
            conn.execute("DELETE FROM public.sync_jobs WHERE user_id = %s::uuid", (user_id,))
            conn.execute("DELETE FROM public.profiles WHERE id = %s::uuid", (user_id,))

    def get_user_export(self, user_id: str) -> dict[str, Any]:
        """Export all user-owned planner data in JSON form, strictly excluding secrets."""
        with self.user_transaction(user_id) as conn:
            profile_row = conn.execute(
                "SELECT * FROM public.profiles WHERE id = %s::uuid",
                (user_id,),
            ).fetchone()
            groups_rows = conn.execute(
                "SELECT * FROM public.monitored_groups WHERE user_id = %s::uuid ORDER BY created_at ASC, id ASC",
                (user_id,),
            ).fetchall()
            updates_rows = conn.execute(
                "SELECT * FROM public.updates WHERE user_id = %s::uuid ORDER BY created_at ASC, id ASC",
                (user_id,),
            ).fetchall()
            state_rows = conn.execute(
                "SELECT key, value, updated_at FROM public.user_state WHERE user_id = %s::uuid ORDER BY key ASC",
                (user_id,),
            ).fetchall()
            usage_rows = conn.execute(
                "SELECT usage_date, requests_count, messages_processed FROM public.user_api_usage WHERE user_id = %s::uuid ORDER BY usage_date DESC",
                (user_id,),
            ).fetchall()
            jobs_rows = conn.execute(
                "SELECT id, status, requested_at, started_at, finished_at, last_error, created_at FROM public.sync_jobs WHERE user_id = %s::uuid ORDER BY created_at DESC LIMIT 50",
                (user_id,),
            ).fetchall()
            tg_row = conn.execute(
                "SELECT telegram_phone_hint, telegram_display_name, status, last_error, updated_at FROM public.telegram_connections WHERE user_id = %s::uuid",
                (user_id,),
            ).fetchone()
            gem_row = conn.execute(
                "SELECT gemini_key_hint, gemini_key_status, last_error, updated_at FROM public.user_secrets WHERE user_id = %s::uuid",
                (user_id,),
            ).fetchone()

        return {
            "ok": True,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "profile": self._profile_to_dict(profile_row) if profile_row else None,
            "connections": {
                "telegram": self._normalize_row(tg_row) if tg_row else {"status": "disconnected"},
                "gemini": self._normalize_row(gem_row) if gem_row else {"gemini_key_status": "unset"},
            },
            "monitored_groups": [self._normalize_row(r) for r in groups_rows],
            "updates": [self._row_to_dict(r) for r in updates_rows],
            "user_state": [self._normalize_row(r) for r in state_rows],
            "api_usage": [self._normalize_row(r) for r in usage_rows],
            "sync_jobs": [self._normalize_row(r) for r in jobs_rows],
        }

    # ------------------------------------------------------------------
    # Telegram Interactive OTP Flow
    # ------------------------------------------------------------------

    def create_telegram_flow(
        self,
        user_id: str,
        phone: str,
        api_id: int,
        api_hash_enc: str,
        phone_code_hash: str,
        temp_session_enc: str,
    ) -> str:
        exp = datetime.now(timezone.utc) + timedelta(minutes=15)
        with self.user_transaction(user_id) as conn:
            conn.execute(
                "DELETE FROM public.telegram_login_flows WHERE user_id = %s::uuid",
                (user_id,),
            )
            row = conn.execute(
                """
                INSERT INTO public.telegram_login_flows (
                    user_id, phone, api_id, api_hash_enc,
                    phone_code_hash, temp_session_enc, step, expires_at
                ) VALUES (%s::uuid, %s, %s, %s, %s, %s, 'awaiting_code', %s)
                RETURNING flow_id
                """,
                (user_id, phone, api_id, api_hash_enc, phone_code_hash, temp_session_enc, exp),
            ).fetchone()
            assert row is not None
            return str(row["flow_id"])

    def get_telegram_flow(self, flow_id: str, user_id: str) -> dict[str, Any] | None:
        try:
            fid = str(uuid.UUID(str(flow_id)))
        except ValueError:
            return None
        now = datetime.now(timezone.utc)
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                SELECT * FROM public.telegram_login_flows
                WHERE flow_id = %s::uuid AND user_id = %s::uuid AND expires_at > %s
                """,
                (fid, user_id, now),
            ).fetchone()
            return self._normalize_row(row) if row else None

    def update_telegram_flow_step(
        self,
        flow_id: str,
        user_id: str,
        step: str,
        temp_session_enc: str,
    ) -> None:
        with self.user_transaction(user_id) as conn:
            conn.execute(
                """
                UPDATE public.telegram_login_flows
                SET step = %s, temp_session_enc = %s
                WHERE flow_id = %s::uuid AND user_id = %s::uuid
                """,
                (step, temp_session_enc, flow_id, user_id),
            )

    def delete_telegram_flow(self, flow_id: str, user_id: str) -> None:
        with self.user_transaction(user_id) as conn:
            conn.execute(
                "DELETE FROM public.telegram_login_flows WHERE flow_id = %s::uuid AND user_id = %s::uuid",
                (flow_id, user_id),
            )

    # ------------------------------------------------------------------
    # Monitored Groups (Single GROUP BY query; zero N+1)
    # ------------------------------------------------------------------

    def _query_monitored_groups(
        self,
        conn: psycopg.Connection[dict[str, Any]],
        user_id: str,
        *,
        enabled_only: bool = False,
        limit: int = 500,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT
                g.*,
                COUNT(u.id) FILTER (WHERE u.dismissed_at IS NULL AND NOT u.is_demo)::int AS item_count
            FROM public.monitored_groups g
            LEFT JOIN public.updates u
              ON u.group_id = g.id AND u.user_id = g.user_id
            WHERE g.user_id = %s::uuid
              AND (NOT %s OR g.enabled = true)
            GROUP BY g.id
            ORDER BY g.enabled DESC, g.created_at ASC, g.id ASC
            LIMIT %s OFFSET %s
            """,
            (user_id, bool(enabled_only), int(limit), int(offset)),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = self._normalize_row(r)
            d["enabled"] = bool(d.get("enabled", True))
            d["item_count"] = int(d.get("item_count") or 0)
            out.append(d)
        return out

    def list_monitored_groups(
        self,
        user_id: str,
        enabled_only: bool = False,
        *,
        limit: int = 500,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        with self.user_transaction(user_id) as conn:
            return self._query_monitored_groups(
                conn,
                user_id,
                enabled_only=enabled_only,
                limit=limit,
                offset=offset,
            )

    def save_monitored_groups(self, user_id: str, groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Upsert selected monitored groups and disable unselected ones while preserving cursors."""
        incoming_chat_ids = [
            str(g["chat_id"]).strip() for g in groups if str(g.get("chat_id", "")).strip()
        ]
        with self.user_transaction(user_id) as conn:
            if incoming_chat_ids:
                conn.execute(
                    """
                    UPDATE public.monitored_groups
                    SET enabled = false
                    WHERE user_id = %s::uuid AND NOT (chat_id = ANY(%s))
                    """,
                    (user_id, incoming_chat_ids),
                )
            else:
                conn.execute(
                    "UPDATE public.monitored_groups SET enabled = false WHERE user_id = %s::uuid",
                    (user_id,),
                )

            for g in groups:
                cid = str(g.get("chat_id", "")).strip()
                if not cid:
                    continue
                title = (g.get("title") or cid).strip()[:120]
                enabled = bool(g.get("enabled", True))
                conn.execute(
                    """
                    INSERT INTO public.monitored_groups (user_id, chat_id, title, enabled)
                    VALUES (%s::uuid, %s, %s, %s)
                    ON CONFLICT (user_id, chat_id) DO UPDATE SET
                        title = EXCLUDED.title,
                        enabled = EXCLUDED.enabled
                    """,
                    (user_id, cid, title, enabled),
                )
            return self._query_monitored_groups(conn, user_id)

    def add_manual_group(self, user_id: str, chat_id: str, title: str = "") -> dict[str, Any]:
        cid = chat_id.strip()
        grp_title = (title or cid).strip()[:120]
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                INSERT INTO public.monitored_groups (user_id, chat_id, title, enabled)
                VALUES (%s::uuid, %s, %s, true)
                ON CONFLICT (user_id, chat_id) DO UPDATE SET
                    title = EXCLUDED.title,
                    enabled = true
                RETURNING *
                """,
                (user_id, cid, grp_title),
            ).fetchone()
            assert row is not None
            d = self._normalize_row(row)
            d["enabled"] = bool(d["enabled"])
            d["item_count"] = 0
            return d

    @staticmethod
    def _update_group_cursor_in_conn(
        conn: psycopg.Connection[dict[str, Any]],
        *,
        group_id: str,
        user_id: str,
        last_msg_id: int,
        tail_json: str | list[dict[str, Any]],
        synced_at: datetime | str,
        resolved_title: str | None = None,
    ) -> None:
        tail_data = json.loads(tail_json) if isinstance(tail_json, str) else tail_json
        synced_dt = parse_dt_utc(synced_at)
        if resolved_title:
            conn.execute(
                """
                UPDATE public.monitored_groups
                SET last_msg_id = %s, last_batch_tail = %s, last_synced_at = %s, title = %s
                WHERE id = %s::uuid AND user_id = %s::uuid
                """,
                (last_msg_id, Jsonb(tail_data), synced_dt, resolved_title[:120], group_id, user_id),
            )
        else:
            conn.execute(
                """
                UPDATE public.monitored_groups
                SET last_msg_id = %s, last_batch_tail = %s, last_synced_at = %s
                WHERE id = %s::uuid AND user_id = %s::uuid
                """,
                (last_msg_id, Jsonb(tail_data), synced_dt, group_id, user_id),
            )

    def update_group_cursor(
        self,
        group_id: str,
        user_id: str,
        last_msg_id: int,
        tail_json: str | list[dict[str, Any]],
        synced_at: datetime | str,
        resolved_title: str | None = None,
    ) -> None:
        with self.user_transaction(user_id) as conn:
            self._update_group_cursor_in_conn(
                conn,
                group_id=group_id,
                user_id=user_id,
                last_msg_id=last_msg_id,
                tail_json=tail_json,
                synced_at=synced_at,
                resolved_title=resolved_title,
            )

    # ------------------------------------------------------------------
    # Per-User State & Usage Tracking
    # ------------------------------------------------------------------

    def get_state(self, key: str, default: str = "", *, user_id: str) -> str:
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                "SELECT value FROM public.user_state WHERE user_id = %s::uuid AND key = %s",
                (user_id, key),
            ).fetchone()
            return str(row["value"]) if row else default

    def set_state(self, key: str, value: str, *, user_id: str) -> None:
        with self.user_transaction(user_id) as conn:
            conn.execute(
                """
                INSERT INTO public.user_state (user_id, key, value, updated_at)
                VALUES (%s::uuid, %s, %s, now())
                ON CONFLICT (user_id, key) DO UPDATE SET
                    value = EXCLUDED.value,
                    updated_at = now()
                """,
                (user_id, key, value),
            )

    def record_api_usage(
        self,
        requests_inc: int,
        messages_inc: int,
        *,
        user_id: str,
        tz_name: str = "Asia/Kolkata",
    ) -> dict[str, int]:
        usage_date = datetime.now(timezone.utc).astimezone(ZoneInfo(tz_name)).date()
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                INSERT INTO public.user_api_usage (user_id, usage_date, requests_count, messages_processed)
                VALUES (%s::uuid, %s, %s, %s)
                ON CONFLICT (user_id, usage_date) DO UPDATE SET
                    requests_count = public.user_api_usage.requests_count + EXCLUDED.requests_count,
                    messages_processed = public.user_api_usage.messages_processed + EXCLUDED.messages_processed
                RETURNING requests_count, messages_processed
                """,
                (user_id, usage_date, requests_inc, messages_inc),
            ).fetchone()
            assert row is not None
            return {
                "requests_today": int(row["requests_count"]),
                "messages_today": int(row["messages_processed"]),
            }

    def get_today_usage(self, *, user_id: str, tz_name: str = "Asia/Kolkata") -> dict[str, int]:
        usage_date = datetime.now(timezone.utc).astimezone(ZoneInfo(tz_name)).date()
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                SELECT requests_count, messages_processed
                FROM public.user_api_usage
                WHERE user_id = %s::uuid AND usage_date = %s
                """,
                (user_id, usage_date),
            ).fetchone()
            return {
                "requests_today": int(row["requests_count"]) if row else 0,
                "messages_today": int(row["messages_processed"]) if row else 0,
            }

    def reserve_gemini_quota(
        self,
        *,
        user_id: str,
        tz_name: str = "Asia/Kolkata",
        daily_limit: int = 250,
        messages_inc: int = 0,
    ) -> tuple[bool, int]:
        """Atomically reserve 1 Gemini request against the user's local-date daily limit."""
        usage_date = datetime.now(timezone.utc).astimezone(ZoneInfo(tz_name)).date()
        limit = max(0, int(daily_limit))
        msg_inc = max(0, int(messages_inc))
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                INSERT INTO public.user_api_usage (user_id, usage_date, requests_count, messages_processed)
                SELECT %s::uuid, %s, 1, %s
                WHERE %s >= 1
                ON CONFLICT (user_id, usage_date) DO UPDATE SET
                    requests_count = public.user_api_usage.requests_count + 1,
                    messages_processed = public.user_api_usage.messages_processed + EXCLUDED.messages_processed
                WHERE public.user_api_usage.requests_count < %s
                RETURNING requests_count
                """,
                (user_id, usage_date, msg_inc, limit, limit),
            ).fetchone()
            if row is not None:
                return True, int(row["requests_count"])

            cur = conn.execute(
                """
                SELECT requests_count FROM public.user_api_usage
                WHERE user_id = %s::uuid AND usage_date = %s
                """,
                (user_id, usage_date),
            ).fetchone()
            return False, int(cur["requests_count"]) if cur else 0

    def mark_telegram_needs_reauth(self, user_id: str, error_msg: str) -> None:
        with self.user_transaction(user_id) as conn:
            conn.execute(
                """
                UPDATE public.telegram_connections
                SET status = 'needs_reauth', last_error = %s, updated_at = now()
                WHERE user_id = %s::uuid
                """,
                (error_msg[:500], user_id),
            )

    def mark_gemini_key_invalid(self, user_id: str, error_msg: str) -> None:
        with self.user_transaction(user_id) as conn:
            conn.execute(
                """
                UPDATE public.user_secrets
                SET gemini_key_status = 'invalid', last_error = %s, updated_at = now()
                WHERE user_id = %s::uuid
                """,
                (error_msg[:500], user_id),
            )

    def has_real_updates(self, *, user_id: str) -> bool:
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                SELECT 1 FROM public.updates
                WHERE user_id = %s::uuid AND NOT is_demo AND dismissed_at IS NULL
                LIMIT 1
                """,
                (user_id,),
            ).fetchone()
            return row is not None

    # ------------------------------------------------------------------
    # Updates CRUD, Atomic Upsert, Supersede & Atomic Chunk Commits
    # ------------------------------------------------------------------

    def _upsert_update_in_conn(
        self,
        conn: psycopg.Connection[dict[str, Any]],
        item: dict[str, Any],
        *,
        user_id: str,
        group_id: str | None = None,
        group_title: str | None = None,
    ) -> str | None:
        now_dt = datetime.now(timezone.utc)
        gid = group_id if group_id is not None else item.get("group_id")
        gtitle = (group_title if group_title is not None else item.get("group_title", "")) or ""
        primary_msg_id = item.get("primary_msg_id")
        if primary_msg_id is not None:
            primary_msg_id = int(primary_msg_id)
        due_date = _coerce_date(item.get("due_date") or item.get("event_date"))
        due_time = _coerce_time(item.get("due_time"))
        subject = item.get("subject") or LEGACY_TAG_TO_SUBJECT.get(item.get("tag", ""), "General")
        kind = item.get("kind") or "info"
        is_demo = bool(item.get("is_demo", False))
        source = item.get("source") or ("demo" if is_demo else "telegram")
        msg_ts = parse_dt_utc(item.get("msg_timestamp", now_dt))
        first_seen = parse_dt_utc(item.get("first_seen_at", now_dt))
        sources = item.get("source_msg_ids") or ([primary_msg_id] if primary_msg_id is not None else [])
        history = item.get("history") or []

        base_insert_sql = """
            INSERT INTO public.updates (
                user_id, group_id, group_title,
                section, tag, kind, subject, title, summary, urgency,
                due_date, due_time, confidence, supersedes_id,
                sender_name, sender_role, primary_msg_id, source, source_msg_ids,
                attachment_name, original_excerpt, telegram_link,
                status, is_demo, is_personal, first_seen_at, history,
                msg_timestamp, created_at
            ) VALUES (
                %s::uuid, %s::uuid, %s,
                %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s
            )
        """
        if gid is not None and primary_msg_id is not None:
            upsert_sql = (
                base_insert_sql
                + """
                ON CONFLICT (user_id, group_id, primary_msg_id) DO UPDATE SET
                    group_title = EXCLUDED.group_title,
                    section = EXCLUDED.section,
                    tag = EXCLUDED.tag,
                    kind = EXCLUDED.kind,
                    subject = EXCLUDED.subject,
                    title = EXCLUDED.title,
                    summary = EXCLUDED.summary,
                    urgency = EXCLUDED.urgency,
                    due_date = EXCLUDED.due_date,
                    due_time = EXCLUDED.due_time,
                    confidence = EXCLUDED.confidence,
                    sender_name = EXCLUDED.sender_name,
                    sender_role = EXCLUDED.sender_role,
                    source_msg_ids = EXCLUDED.source_msg_ids,
                    attachment_name = EXCLUDED.attachment_name,
                    original_excerpt = EXCLUDED.original_excerpt,
                    telegram_link = EXCLUDED.telegram_link
                WHERE NOT public.updates.edited_by_user
                  AND public.updates.dismissed_at IS NULL
                RETURNING id
                """
            )
        elif primary_msg_id is not None:
            upsert_sql = (
                base_insert_sql
                + " ON CONFLICT (user_id, primary_msg_id) WHERE group_id IS NULL AND primary_msg_id IS NOT NULL DO NOTHING RETURNING id"
            )
        else:
            upsert_sql = base_insert_sql + " RETURNING id"

        row = conn.execute(
            upsert_sql,
            (
                user_id,
                gid,
                gtitle,
                item["section"],
                item.get("tag", subject.upper()[:10]),
                kind,
                subject,
                item["title"],
                item.get("summary", ""),
                int(item.get("urgency", 3)),
                due_date,
                due_time,
                float(item.get("confidence", 1.0)),
                item.get("supersedes_id"),
                item.get("sender_name", ""),
                item.get("sender_role", ""),
                primary_msg_id,
                source,
                Jsonb(sources),
                item.get("attachment_name", ""),
                item.get("original_excerpt", ""),
                item.get("telegram_link", ""),
                item.get("status", "active"),
                is_demo,
                bool(item.get("is_personal", False)),
                first_seen,
                Jsonb(history),
                msg_ts,
                now_dt,
            ),
        ).fetchone()
        return str(row["id"]) if row else None

    def upsert_update(
        self,
        item: dict[str, Any],
        *,
        user_id: str,
        group_id: str | None = None,
        group_title: str | None = None,
    ) -> str | None:
        """Atomically insert or update an update row without overwriting edited or dismissed rows."""
        with self.user_transaction(user_id) as conn:
            return self._upsert_update_in_conn(
                conn,
                item,
                user_id=user_id,
                group_id=group_id,
                group_title=group_title,
            )

    def _apply_supersede_in_conn(
        self,
        conn: psycopg.Connection[dict[str, Any]],
        target_id: str,
        patch: dict[str, Any],
        source_msg_id: int,
        change_note: str = "",
        *,
        user_id: str,
    ) -> dict[str, Any] | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        row = conn.execute(
            """
            SELECT * FROM public.updates
            WHERE id = %s::uuid AND user_id = %s::uuid AND dismissed_at IS NULL
            FOR UPDATE
            """,
            (target_id, user_id),
        ).fetchone()
        if not row:
            return None

        existing = self._row_to_dict(row)
        history = list(existing.get("history") or [])
        if any(h.get("source_msg_id") == source_msg_id for h in history):
            return existing

        new_due_date = (
            _coerce_date(patch.get("due_date"))
            if patch.get("due_date") is not None
            else _coerce_date(existing.get("due_date"))
        )
        new_due_time = (
            _coerce_time(patch.get("due_time"))
            if patch.get("due_time") is not None
            else _coerce_time(existing.get("due_time"))
        )
        new_title = patch.get("title") or existing["title"]
        new_summary = patch.get("summary") or existing["summary"]
        new_due_str = new_due_date.isoformat() if new_due_date else None
        new_time_str = new_due_time.strftime("%H:%M") if new_due_time else None

        note = change_note.strip() or (
            f"Updated due date from {existing.get('due_date') or 'undated'} to {new_due_str}"
            if new_due_str != existing.get("due_date")
            else "Updated from follow-up message"
        )

        if existing["edited_by_user"]:
            suggestion = {
                "title": new_title,
                "summary": new_summary,
                "due_date": new_due_str,
                "due_time": new_time_str,
                "urgency": int(patch.get("urgency", existing["urgency"])),
                "note": note,
                "source_msg_id": source_msg_id,
                "detected_at": now_iso,
            }
            updated = conn.execute(
                """
                UPDATE public.updates SET suggested_change = %s
                WHERE id = %s::uuid AND user_id = %s::uuid
                RETURNING *
                """,
                (Jsonb(suggestion), target_id, user_id),
            ).fetchone()
            return self._row_to_dict(updated) if updated else None

        history.append(
            {
                "changed_at": now_iso,
                "note": note,
                "old_title": existing["title"],
                "old_due_date": existing.get("due_date"),
                "old_due_time": existing.get("due_time"),
                "new_due_date": new_due_str,
                "new_due_time": new_time_str,
                "source_msg_id": source_msg_id,
            }
        )
        sources = list(existing.get("source_msg_ids") or [])
        if source_msg_id not in sources:
            sources.append(source_msg_id)

        updated = conn.execute(
            """
            UPDATE public.updates SET
                title = %s, summary = %s, urgency = %s,
                due_date = %s, due_time = %s,
                subject = %s, kind = %s, source_msg_ids = %s,
                history = %s, supersedes_id = %s
            WHERE id = %s::uuid AND user_id = %s::uuid
            RETURNING *
            """,
            (
                new_title,
                new_summary,
                max(existing["urgency"], int(patch.get("urgency", existing["urgency"]))),
                new_due_date,
                new_due_time,
                patch.get("subject") or existing.get("subject"),
                patch.get("kind") or existing.get("kind"),
                Jsonb(sources),
                Jsonb(history),
                source_msg_id,
                target_id,
                user_id,
            ),
        ).fetchone()
        return self._row_to_dict(updated) if updated else None

    def apply_supersede(
        self,
        target_id: str,
        patch: dict[str, Any],
        source_msg_id: int,
        change_note: str = "",
        *,
        user_id: str,
    ) -> dict[str, Any] | None:
        with self.user_transaction(user_id) as conn:
            return self._apply_supersede_in_conn(
                conn,
                target_id,
                patch,
                source_msg_id,
                change_note=change_note,
                user_id=user_id,
            )

    def commit_extracted_chunk(
        self,
        items: list[dict[str, Any]],
        *,
        user_id: str,
        group_id: str | None,
        group_title: str,
        last_msg_id: int,
        tail_json: str | list[dict[str, Any]],
        synced_at: datetime | str,
        resolved_title: str | None = None,
    ) -> tuple[int, int]:
        """Persist extracted/superseded items and advance monitored_groups.last_msg_id in one transaction."""
        updates_saved = 0
        superseded_count = 0
        with self.user_transaction(user_id) as conn:
            for item in items:
                target_id = item.get("updates_item_id")
                if target_id:
                    try:
                        valid_target = str(uuid.UUID(str(target_id)))
                    except ValueError:
                        valid_target = ""
                    if valid_target:
                        res = self._apply_supersede_in_conn(
                            conn,
                            valid_target,
                            patch=item,
                            source_msg_id=int(item["primary_msg_id"]),
                            change_note=str(item.get("change_note") or ""),
                            user_id=user_id,
                        )
                        if res is not None:
                            superseded_count += 1
                            continue
                if self._upsert_update_in_conn(
                    conn,
                    item,
                    user_id=user_id,
                    group_id=group_id,
                    group_title=group_title,
                ) is not None:
                    updates_saved += 1

            if group_id is not None:
                self._update_group_cursor_in_conn(
                    conn,
                    group_id=group_id,
                    user_id=user_id,
                    last_msg_id=last_msg_id,
                    tail_json=tail_json,
                    synced_at=synced_at,
                    resolved_title=resolved_title,
                )
        return updates_saved, superseded_count

    def accept_suggested_change(self, update_id: str, *, user_id: str) -> dict[str, Any] | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                "SELECT * FROM public.updates WHERE id = %s::uuid AND user_id = %s::uuid FOR UPDATE",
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

            updated = conn.execute(
                """
                UPDATE public.updates SET
                    title = %s, summary = %s, due_date = %s,
                    due_time = %s, urgency = %s, history = %s, source_msg_ids = %s,
                    suggested_change = NULL
                WHERE id = %s::uuid AND user_id = %s::uuid
                RETURNING *
                """,
                (
                    sugg.get("title") or existing["title"],
                    sugg.get("summary") or existing["summary"],
                    _coerce_date(sugg.get("due_date")),
                    _coerce_time(sugg.get("due_time")),
                    int(sugg.get("urgency", existing["urgency"])),
                    Jsonb(history),
                    Jsonb(sources),
                    update_id,
                    user_id,
                ),
            ).fetchone()
            return self._row_to_dict(updated) if updated else None

    def ignore_suggested_change(self, update_id: str, *, user_id: str) -> dict[str, Any] | None:
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                UPDATE public.updates SET suggested_change = NULL
                WHERE id = %s::uuid AND user_id = %s::uuid
                RETURNING *
                """,
                (update_id, user_id),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def snooze_archive_prompt(self, update_id: str, days: int = 30, *, user_id: str) -> dict[str, Any] | None:
        until = datetime.now(timezone.utc) + timedelta(days=days)
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                UPDATE public.updates SET snoozed_until = %s
                WHERE id = %s::uuid AND user_id = %s::uuid
                RETURNING *
                """,
                (until, update_id, user_id),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def update_status(self, update_id: str, status: str, *, user_id: str) -> dict[str, Any] | None:
        if status not in {"active", "done", "pinned"}:
            raise ValueError("Invalid status")
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                UPDATE public.updates SET status = %s
                WHERE id = %s::uuid AND user_id = %s::uuid
                RETURNING *
                """,
                (status, update_id, user_id),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def get_update(self, update_id: str, *, user_id: str) -> dict[str, Any] | None:
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                "SELECT * FROM public.updates WHERE id = %s::uuid AND user_id = %s::uuid",
                (update_id, user_id),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def edit_update(self, update_id: str, fields: dict[str, Any], *, user_id: str) -> dict[str, Any] | None:
        allowed = {"title", "summary", "due_date", "due_time", "section", "kind", "subject"}
        updates_map: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == "due_date":
                updates_map[k] = _coerce_date(v)
            elif k == "due_time":
                updates_map[k] = _coerce_time(v)
            else:
                updates_map[k] = v
        if not updates_map:
            return None

        params = {
            "id": update_id,
            "user_id": user_id,
            "set_title": "title" in updates_map,
            "title": updates_map.get("title"),
            "set_summary": "summary" in updates_map,
            "summary": updates_map.get("summary"),
            "set_due_date": "due_date" in updates_map,
            "due_date": updates_map.get("due_date"),
            "set_due_time": "due_time" in updates_map,
            "due_time": updates_map.get("due_time"),
            "set_section": "section" in updates_map,
            "section": updates_map.get("section"),
            "set_kind": "kind" in updates_map,
            "kind": updates_map.get("kind"),
            "set_subject": "subject" in updates_map,
            "subject": updates_map.get("subject"),
        }

        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                UPDATE public.updates
                SET
                    title = CASE WHEN %(set_title)s THEN %(title)s::text ELSE title END,
                    summary = CASE WHEN %(set_summary)s THEN %(summary)s::text ELSE summary END,
                    due_date = CASE WHEN %(set_due_date)s THEN %(due_date)s::date ELSE due_date END,
                    due_time = CASE WHEN %(set_due_time)s THEN %(due_time)s::time ELSE due_time END,
                    section = CASE WHEN %(set_section)s THEN %(section)s::text ELSE section END,
                    kind = CASE WHEN %(set_kind)s THEN %(kind)s::text ELSE kind END,
                    subject = CASE WHEN %(set_subject)s THEN %(subject)s::text ELSE subject END,
                    edited_by_user = true
                WHERE id = %(id)s::uuid AND user_id = %(user_id)s::uuid
                RETURNING *
                """,
                params,
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def acknowledge_update(self, update_id: str, *, user_id: str) -> dict[str, Any] | None:
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                UPDATE public.updates SET acknowledged_at = now()
                WHERE id = %s::uuid AND user_id = %s::uuid
                RETURNING *
                """,
                (update_id, user_id),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def unacknowledge_update(self, update_id: str, *, user_id: str) -> dict[str, Any] | None:
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                UPDATE public.updates SET acknowledged_at = NULL, status = 'active'
                WHERE id = %s::uuid AND user_id = %s::uuid
                RETURNING *
                """,
                (update_id, user_id),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def dismiss_update(self, update_id: str, *, user_id: str) -> bool:
        with self.user_transaction(user_id) as conn:
            cur = conn.execute(
                """
                UPDATE public.updates SET dismissed_at = now()
                WHERE id = %s::uuid AND user_id = %s::uuid AND dismissed_at IS NULL
                """,
                (update_id, user_id),
            )
            return cur.rowcount > 0

    def restore_update(self, update_id: str, *, user_id: str) -> dict[str, Any] | None:
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                UPDATE public.updates SET dismissed_at = NULL
                WHERE id = %s::uuid AND user_id = %s::uuid
                RETURNING *
                """,
                (update_id, user_id),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def create_personal_todo(
        self,
        title: str,
        due_date: str | None = None,
        due_time: str | None = None,
        section: str = "academic",
        subject: str | None = "Personal",
        *,
        user_id: str,
    ) -> dict[str, Any]:
        now_dt = datetime.now(timezone.utc)
        d_val = _coerce_date(due_date)
        t_val = _coerce_time(due_time)
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                INSERT INTO public.updates (
                    user_id, group_id, group_title,
                    section, tag, kind, subject, title, summary, urgency,
                    due_date, due_time, confidence, supersedes_id,
                    sender_name, sender_role, primary_msg_id, source, source_msg_ids,
                    attachment_name, original_excerpt, telegram_link,
                    status, is_demo, is_personal, edited_by_user,
                    first_seen_at, history, msg_timestamp, created_at
                ) VALUES (
                    %s::uuid, NULL, '',
                    %s, 'TODO', 'deadline', %s, %s, '', 3,
                    %s, %s, 1.0, NULL,
                    'You', 'Personal', NULL, 'personal', '[]'::jsonb,
                    '', '', '',
                    'active', false, true, true,
                    %s, '[]'::jsonb, %s, %s
                )
                RETURNING *
                """,
                (
                    user_id,
                    section,
                    subject or "Personal",
                    title.strip(),
                    d_val,
                    t_val,
                    now_dt,
                    now_dt,
                    now_dt,
                ),
            ).fetchone()
            assert row is not None
            return self._row_to_dict(row)

    def reorder_bucket(self, ordered_ids: list[str], *, user_id: str) -> int:
        with self.user_transaction(user_id) as conn:
            updated = 0
            for idx, uid in enumerate(ordered_ids):
                cur = conn.execute(
                    "UPDATE public.updates SET manual_order = %s WHERE id = %s::uuid AND user_id = %s::uuid",
                    (idx, uid, user_id),
                )
                updated += cur.rowcount
            return updated

    def restore_many(self, ids: list[str], *, user_id: str) -> int:
        if not ids:
            return 0
        with self.user_transaction(user_id) as conn:
            cur = conn.execute(
                "UPDATE public.updates SET dismissed_at = NULL WHERE user_id = %s::uuid AND id = ANY(%s::uuid[])",
                (user_id, ids),
            )
            return cur.rowcount

    def mark_seen(self, *, user_id: str) -> str:
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        with self.user_transaction(user_id) as conn:
            conn.execute(
                """
                INSERT INTO public.user_state (user_id, key, value, updated_at)
                VALUES (%s::uuid, 'last_visit_at', %s, now())
                ON CONFLICT (user_id, key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
                """,
                (user_id, now_iso),
            )
            conn.execute(
                "UPDATE public.updates SET last_seen_at = %s WHERE user_id = %s::uuid AND dismissed_at IS NULL",
                (now_dt, user_id),
            )
        return now_iso

    def clear_past(
        self,
        section: str | None = None,
        group_id: str | None = None,
        tz_name: str = "Asia/Kolkata",
        now_utc: datetime | None = None,
        info_archive_days: int = 7,
        *,
        user_id: str,
    ) -> list[str]:
        now_dt = parse_dt_utc(now_utc) if now_utc else datetime.now(timezone.utc)
        params = _build_lifecycle_filter_params(
            user_id=user_id,
            tz_name=tz_name,
            now_dt=now_dt,
            info_archive_days=info_archive_days,
            section=section,
            group_id=group_id,
            include_demo=True,
        )
        sql = (
            _LIFECYCLE_CTE_SQL
            + """
            UPDATE public.updates target
            SET dismissed_at = now()
            FROM final_rows f
            WHERE target.id = f.id
              AND target.user_id = %(user_id)s::uuid
              AND f.lifecycle = 'past'
            RETURNING target.id
            """
        )
        with self.user_transaction(user_id) as conn:
            rows = conn.execute(sql, params).fetchall()
            return [str(r["id"]) for r in rows]

    def dismiss_old_overdue(
        self,
        section: str | None = None,
        group_id: str | None = None,
        min_days: int = 14,
        tz_name: str = "Asia/Kolkata",
        now_utc: datetime | None = None,
        info_archive_days: int = 7,
        *,
        user_id: str,
    ) -> list[str]:
        now_dt = parse_dt_utc(now_utc) if now_utc else datetime.now(timezone.utc)
        params = _build_lifecycle_filter_params(
            user_id=user_id,
            tz_name=tz_name,
            now_dt=now_dt,
            info_archive_days=info_archive_days,
            section=section,
            group_id=group_id,
            include_demo=True,
        )
        params["min_days"] = int(min_days)
        sql = (
            _LIFECYCLE_CTE_SQL
            + """
            UPDATE public.updates target
            SET dismissed_at = now()
            FROM final_rows f
            WHERE target.id = f.id
              AND target.user_id = %(user_id)s::uuid
              AND f.lifecycle = 'overdue'
              AND f.due_date IS NOT NULL
              AND (f.today_tz - f.due_date) >= %(min_days)s
            RETURNING target.id
            """
        )
        with self.user_transaction(user_id) as conn:
            rows = conn.execute(sql, params).fetchall()
            return [str(r["id"]) for r in rows]

    # ------------------------------------------------------------------
    # SQL-Computed Query Paths: list_updates, get_counts, get_bootstrap
    # ------------------------------------------------------------------

    def _query_updates_with_total_in_conn(
        self,
        conn: psycopg.Connection[dict[str, Any]],
        *,
        user_id: str,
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
        group_id: str | None = None,
        include_past: bool = False,
        include_demo: bool | None = None,
        tz_name: str = "Asia/Kolkata",
        now_utc: datetime | None = None,
        info_archive_days: int = 7,
        last_visit_dt: datetime | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        now_dt = parse_dt_utc(now_utc) if now_utc else datetime.now(timezone.utc)
        undated_only = event_date == "undated"
        parsed_event_date: date | None = None
        if event_date and not undated_only:
            parsed_event_date = _coerce_date(event_date)
            if parsed_event_date is None:
                return [], 0

        params = _build_lifecycle_filter_params(
            user_id=user_id,
            tz_name=tz_name,
            now_dt=now_dt,
            info_archive_days=info_archive_days,
            section=section,
            status=status,
            kind=kind,
            subject=subject,
            tag=tag,
            event_date=parsed_event_date,
            undated_only=undated_only,
            search=search,
            has_attachment=has_attachment,
            sender=sender,
            group_id=group_id,
            include_demo=include_demo,
        )
        params["exclude_past"] = not include_past
        params["min_urgency"] = int(min_urgency) if min_urgency is not None else None
        params["limit"] = int(limit)
        params["offset"] = int(offset)

        sql = (
            _LIFECYCLE_CTE_SQL
            + """
            SELECT f.*, COUNT(*) OVER()::int AS _total_count
            FROM final_rows f
            WHERE (NOT %(exclude_past)s OR f.lifecycle != 'past')
              AND (%(min_urgency)s::int IS NULL OR f.effective_urgency >= %(min_urgency)s::int)
            ORDER BY
                CASE WHEN f.lifecycle != 'past' THEN 0 ELSE 1 END,
                CASE f.lifecycle
                    WHEN 'overdue' THEN 0
                    WHEN 'today' THEN 1
                    WHEN 'tomorrow' THEN 2
                    WHEN 'this_week' THEN 3
                    WHEN 'later' THEN 4
                    WHEN 'undated' THEN 5
                    ELSE 6
                END,
                CASE WHEN f.status = 'pinned' THEN 0 ELSE 1 END,
                CASE WHEN f.manual_order IS NOT NULL THEN 0 ELSE 1 END,
                COALESCE(f.manual_order, 0),
                CASE WHEN f.lifecycle = 'overdue' THEN -EXTRACT(EPOCH FROM f.due_date::timestamp) ELSE EXTRACT(EPOCH FROM COALESCE(f.due_date, DATE '9999-12-31')::timestamp) END,
                CASE WHEN f.lifecycle = 'overdue' THEN -EXTRACT(EPOCH FROM COALESCE(f.due_time, TIME '00:00:00')) ELSE EXTRACT(EPOCH FROM COALESCE(f.due_time, TIME '23:59:00')) END,
                -f.effective_urgency,
                -EXTRACT(EPOCH FROM f.msg_timestamp)
            LIMIT %(limit)s OFFSET %(offset)s
            """
        )
        rows = conn.execute(sql, params).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = self._row_to_dict(r)
            d["lifecycle"] = r["lifecycle"]
            d["effective_urgency"] = int(r["effective_urgency"])
            d["is_urgent"] = bool(r["is_urgent"])
            d["archive_prompt"] = compute_archive_prompt(
                d, d["lifecycle"], tz_name=tz_name, now_utc=now_dt
            )
            d["has_attachment"] = bool(d.get("attachment_name"))
            if last_visit_dt and d.get("first_seen_at") and d["lifecycle"] != "past":
                d["is_new"] = parse_dt_utc(d["first_seen_at"]) > last_visit_dt
            else:
                d["is_new"] = False
            out.append(d)

        if rows:
            total = int(rows[0]["_total_count"])
        elif int(offset) > 0:
            count_row = conn.execute(
                _LIFECYCLE_CTE_SQL
                + """
                SELECT COUNT(*)::int AS total_cnt
                FROM final_rows f
                WHERE (NOT %(exclude_past)s OR f.lifecycle != 'past')
                  AND (%(min_urgency)s::int IS NULL OR f.effective_urgency >= %(min_urgency)s::int)
                """,
                params,
            ).fetchone()
            total = int(count_row["total_cnt"] if count_row else 0)
        else:
            total = 0

        return out, total

    def _query_updates_in_conn(
        self,
        conn: psycopg.Connection[dict[str, Any]],
        *,
        user_id: str,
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
        group_id: str | None = None,
        include_past: bool = False,
        include_demo: bool | None = None,
        tz_name: str = "Asia/Kolkata",
        now_utc: datetime | None = None,
        info_archive_days: int = 7,
        last_visit_dt: datetime | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        items, _total = self._query_updates_with_total_in_conn(
            conn,
            user_id=user_id,
            section=section,
            status=status,
            kind=kind,
            subject=subject,
            tag=tag,
            event_date=event_date,
            search=search,
            min_urgency=min_urgency,
            has_attachment=has_attachment,
            sender=sender,
            group_id=group_id,
            include_past=include_past,
            include_demo=include_demo,
            tz_name=tz_name,
            now_utc=now_utc,
            info_archive_days=info_archive_days,
            last_visit_dt=last_visit_dt,
            limit=limit,
            offset=offset,
        )
        return items

    def list_updates_paginated(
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
        group_id: str | None = None,
        include_past: bool = False,
        include_demo: bool | None = None,
        tz_name: str = "Asia/Kolkata",
        now_utc: datetime | None = None,
        info_archive_days: int = 7,
        *,
        user_id: str,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        with self.user_transaction(user_id) as conn:
            lv_row = conn.execute(
                "SELECT value FROM public.user_state WHERE user_id = %s::uuid AND key = 'last_visit_at'",
                (user_id,),
            ).fetchone()
            last_visit_dt = parse_dt_utc(lv_row["value"]) if (lv_row and lv_row["value"]) else None
            return self._query_updates_with_total_in_conn(
                conn,
                user_id=user_id,
                section=section,
                status=status,
                kind=kind,
                subject=subject,
                tag=tag,
                event_date=event_date,
                search=search,
                min_urgency=min_urgency,
                has_attachment=has_attachment,
                sender=sender,
                group_id=group_id,
                include_past=include_past,
                include_demo=include_demo,
                tz_name=tz_name,
                now_utc=now_utc,
                info_archive_days=info_archive_days,
                last_visit_dt=last_visit_dt,
                limit=limit,
                offset=offset,
            )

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
        group_id: str | None = None,
        include_past: bool = False,
        include_demo: bool | None = None,
        tz_name: str = "Asia/Kolkata",
        now_utc: datetime | None = None,
        info_archive_days: int = 7,
        *,
        user_id: str,
        limit: int = 200,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        items, _total = self.list_updates_paginated(
            section=section,
            status=status,
            kind=kind,
            subject=subject,
            tag=tag,
            event_date=event_date,
            search=search,
            min_urgency=min_urgency,
            has_attachment=has_attachment,
            sender=sender,
            group_id=group_id,
            include_past=include_past,
            include_demo=include_demo,
            tz_name=tz_name,
            now_utc=now_utc,
            info_archive_days=info_archive_days,
            user_id=user_id,
            limit=limit,
            offset=offset,
        )
        return items

    def _query_counts_in_conn(
        self,
        conn: psycopg.Connection[dict[str, Any]],
        *,
        user_id: str,
        section: str | None = None,
        group_id: str | None = None,
        tz_name: str = "Asia/Kolkata",
        now_utc: datetime | None = None,
        info_archive_days: int = 7,
        last_visit_dt: datetime | None = None,
    ) -> dict[str, Any]:
        """Compute all planner counts and date_meta in a single SQL aggregation query."""
        now_dt = parse_dt_utc(now_utc) if now_utc else datetime.now(timezone.utc)
        target_sec = section if section and section != "all" else None

        params = _build_lifecycle_filter_params(
            user_id=user_id,
            tz_name=tz_name,
            now_dt=now_dt,
            info_archive_days=info_archive_days,
            group_id=group_id,
            include_demo=None,
        )
        params["target_sec"] = target_sec
        params["last_visit_dt"] = last_visit_dt

        sql = (
            _LIFECYCLE_CTE_SQL
            + """
        ,
        scoped AS (
            SELECT
                f.*,
                (%(target_sec)s::text IS NULL OR f.section = %(target_sec)s::text) AS in_target_sec,
                (%(last_visit_dt)s::timestamptz IS NOT NULL AND f.first_seen_at IS NOT NULL AND f.first_seen_at > %(last_visit_dt)s::timestamptz) AS is_new_flag
            FROM final_rows f
        ),
        date_agg AS (
            SELECT
                to_char(s.due_date, 'YYYY-MM-DD') AS d_str,
                COUNT(*)::int AS cnt,
                BOOL_OR(s.is_urgent) AS has_urg
            FROM scoped s
            WHERE s.lifecycle != 'past'
              AND s.in_target_sec
              AND s.due_date IS NOT NULL
            GROUP BY s.due_date
        )
        SELECT
            COUNT(*) FILTER (WHERE lifecycle != 'past' AND section = 'academic')::int AS academic,
            COUNT(*) FILTER (WHERE lifecycle != 'past' AND section = 'events')::int AS events,
            COUNT(*) FILTER (WHERE lifecycle != 'past' AND section = 'lost_found')::int AS lost_found,
            COUNT(*) FILTER (WHERE lifecycle != 'past')::int AS "all",
            COUNT(*) FILTER (WHERE lifecycle = 'past' AND in_target_sec AND status = 'done')::int AS done,
            COUNT(*) FILTER (WHERE lifecycle = 'past' AND in_target_sec)::int AS past,
            COUNT(*) FILTER (WHERE lifecycle != 'past' AND in_target_sec AND is_urgent)::int AS urgent,
            COUNT(*) FILTER (WHERE lifecycle = 'overdue' AND in_target_sec)::int AS overdue,
            COUNT(*) FILTER (WHERE lifecycle = 'overdue' AND in_target_sec AND due_date IS NOT NULL AND (today_tz - due_date) >= 14)::int AS old_overdue_count,
            COUNT(*) FILTER (WHERE lifecycle = 'today' AND in_target_sec)::int AS due_today,
            COUNT(*) FILTER (WHERE lifecycle = 'undated' AND in_target_sec)::int AS undated,
            COUNT(*) FILTER (WHERE lifecycle != 'past' AND in_target_sec AND is_new_flag)::int AS new_since_last_visit,
            COALESCE(
                ARRAY(
                    SELECT DISTINCT subject
                    FROM scoped
                    WHERE lifecycle != 'past' AND in_target_sec AND subject IS NOT NULL AND subject != ''
                    ORDER BY subject
                ),
                ARRAY[]::text[]
            ) AS subjects,
            COALESCE(
                ARRAY(
                    SELECT DISTINCT sender_name
                    FROM scoped
                    WHERE lifecycle != 'past' AND in_target_sec AND sender_name IS NOT NULL AND sender_name != ''
                    ORDER BY sender_name
                ),
                ARRAY[]::text[]
            ) AS senders,
            COALESCE(
                (SELECT jsonb_object_agg(d_str, jsonb_build_object('count', cnt, 'has_urgent', has_urg)) FROM date_agg),
                '{}'::jsonb
            ) AS date_meta
        FROM scoped
        """
        )
        row = conn.execute(sql, params).fetchone()
        assert row is not None
        date_meta = dict(row["date_meta"] or {})
        return {
            "academic": int(row["academic"] or 0),
            "events": int(row["events"] or 0),
            "lost_found": int(row["lost_found"] or 0),
            "all": int(row["all"] or 0),
            "done": int(row["done"] or 0),
            "past": int(row["past"] or 0),
            "urgent": int(row["urgent"] or 0),
            "overdue": int(row["overdue"] or 0),
            "old_overdue_count": int(row["old_overdue_count"] or 0),
            "due_today": int(row["due_today"] or 0),
            "undated": int(row["undated"] or 0),
            "new_since_last_visit": int(row["new_since_last_visit"] or 0),
            "active_section": section or "all",
            "subjects": list(row["subjects"] or []),
            "senders": list(row["senders"] or []),
            "event_dates": sorted(date_meta.keys()),
            "date_meta": date_meta,
        }

    def get_counts(
        self,
        section: str | None = None,
        group_id: str | None = None,
        tz_name: str = "Asia/Kolkata",
        now_utc: datetime | None = None,
        info_archive_days: int = 7,
        *,
        user_id: str,
    ) -> dict[str, Any]:
        with self.user_transaction(user_id) as conn:
            lv_row = conn.execute(
                "SELECT value FROM public.user_state WHERE user_id = %s::uuid AND key = 'last_visit_at'",
                (user_id,),
            ).fetchone()
            last_visit_dt = parse_dt_utc(lv_row["value"]) if (lv_row and lv_row["value"]) else None
            return self._query_counts_in_conn(
                conn,
                user_id=user_id,
                section=section,
                group_id=group_id,
                tz_name=tz_name,
                now_utc=now_utc,
                info_archive_days=info_archive_days,
                last_visit_dt=last_visit_dt,
            )

    def _build_status_in_conn(
        self,
        conn: psycopg.Connection[dict[str, Any]],
        *,
        user_id: str,
        profile: dict[str, Any],
        groups: list[dict[str, Any]],
        counts: dict[str, Any],
        default_timezone: str,
        default_info_archive_days: int,
        default_gemini_daily_limit: int,
        gemini_model: str,
        batch_interval_minutes: int,
        batch_max_messages: int,
    ) -> dict[str, Any]:
        tz_name = profile.get("timezone") or default_timezone
        info_days = int(profile.get("info_archive_days") or default_info_archive_days)
        daily_limit = int(profile.get("gemini_daily_limit") or default_gemini_daily_limit)
        usage_date = datetime.now(timezone.utc).astimezone(ZoneInfo(tz_name)).date()

        meta = conn.execute(
            """
            SELECT
                tc.telegram_api_id,
                tc.telegram_api_hash_enc,
                tc.telegram_session_string_enc,
                tc.telegram_phone_hint,
                tc.telegram_display_name,
                COALESCE(tc.status, 'disconnected') AS telegram_status,
                COALESCE(tc.last_error, '') AS telegram_last_error,
                us.gemini_api_key_enc,
                us.gemini_key_hint,
                COALESCE(us.gemini_key_status, 'unset') AS gemini_key_status,
                COALESCE(us.last_error, '') AS gemini_last_error,
                COALESCE(uau.requests_count, 0) AS requests_today,
                COALESCE(uau.messages_processed, 0) AS messages_today,
                COALESCE(MAX(CASE WHEN st.key = 'last_sync_at' THEN st.value END), '') AS last_sync_at,
                COALESCE(MAX(CASE WHEN st.key = 'last_sync_error' THEN st.value END), '') AS last_sync_error,
                COALESCE(MAX(CASE WHEN st.key = 'last_sync_status' THEN st.value END), '') AS last_sync_status,
                EXISTS (
                    SELECT 1 FROM public.updates up
                    WHERE up.user_id = %s::uuid AND NOT up.is_demo AND up.dismissed_at IS NULL
                ) AS has_real_data,
                (
                    SELECT jsonb_build_object(
                        'id', sj.id::text,
                        'status', sj.status,
                        'requested_at', sj.requested_at,
                        'started_at', sj.started_at,
                        'finished_at', sj.finished_at,
                        'last_error', sj.last_error
                    )
                    FROM public.sync_jobs sj
                    WHERE sj.user_id = %s::uuid
                    ORDER BY sj.requested_at DESC
                    LIMIT 1
                ) AS latest_sync_job
            FROM public.profiles p
            LEFT JOIN public.telegram_connections tc ON tc.user_id = p.id
            LEFT JOIN public.user_secrets us ON us.user_id = p.id
            LEFT JOIN public.user_api_usage uau ON uau.user_id = p.id AND uau.usage_date = %s
            LEFT JOIN public.user_state st ON st.user_id = p.id
                AND st.key IN ('last_sync_at', 'last_sync_error', 'last_sync_status')
            WHERE p.id = %s::uuid
            GROUP BY
                p.id, tc.user_id, us.user_id, uau.user_id, uau.usage_date
            """,
            (user_id, user_id, usage_date, user_id),
        ).fetchone()
        assert meta is not None

        enabled_groups = [g for g in groups if g["enabled"]]
        telegram_connected = bool(
            meta["telegram_api_id"]
            and meta["telegram_api_hash_enc"]
            and meta["telegram_session_string_enc"]
            and meta["telegram_status"] == "active"
        )
        gemini_configured = bool(meta["gemini_api_key_enc"] and meta["gemini_key_status"] != "invalid")
        requests_today = int(meta["requests_today"] or 0)
        messages_today = int(meta["messages_today"] or 0)
        quota_pct = min(100, round((requests_today / max(1, daily_limit)) * 100))

        header_title = (
            enabled_groups[0]["title"]
            if len(enabled_groups) == 1
            else f"{len(enabled_groups)} groups"
            if len(enabled_groups) > 1
            else (profile.get("group_title") or "Workspace")
        )

        public_user = {
            "id": str(profile["id"]),
            "email": profile.get("email") or "",
            "identifier": profile.get("email") or profile.get("display_name") or "",
            "display_name": profile.get("display_name") or "",
            "timezone": tz_name,
            "telegram_connected": telegram_connected,
            "telegram_status": meta["telegram_status"],
            "telegram_phone_hint": meta["telegram_phone_hint"] or "",
            "telegram_display_name": meta["telegram_display_name"] or "",
            "gemini_configured": bool(meta["gemini_api_key_enc"]),
            "gemini_key_hint": meta["gemini_key_hint"] or "",
            "gemini_key_status": meta["gemini_key_status"],
        }

        default_sync_status = (
            "Ready to sync" if (telegram_connected and gemini_configured and enabled_groups) else "Setup needed"
        )

        return {
            "ok": True,
            "user": public_user,
            "group_title": header_title,
            "timezone": tz_name,
            "info_archive_days": info_days,
            "telegram_configured": telegram_connected,
            "telegram_status": meta["telegram_status"],
            "telegram_last_error": meta["telegram_last_error"],
            "telegram_phone_hint": meta["telegram_phone_hint"] or "",
            "telegram_display_name": meta["telegram_display_name"] or "",
            "gemini_configured": bool(meta["gemini_api_key_enc"]),
            "gemini_key_hint": meta["gemini_key_hint"] or "",
            "gemini_key_status": meta["gemini_key_status"],
            "gemini_last_error": meta["gemini_last_error"],
            "gemini_model": gemini_model,
            "gemini_daily_limit": daily_limit,
            "gemini_quota_pct": quota_pct,
            "batch_interval_minutes": batch_interval_minutes,
            "batch_max_messages": batch_max_messages,
            "monitored_groups": groups,
            "monitored_groups_count": len(enabled_groups),
            "last_synced_at": meta["last_sync_at"],
            "last_sync_at": meta["last_sync_at"],
            "last_error": meta["last_sync_error"],
            "last_sync_status": meta["last_sync_status"] or default_sync_status,
            "sync_job": meta["latest_sync_job"],
            "new_since_last_visit": counts["new_since_last_visit"],
            "has_real_data": bool(meta["has_real_data"]),
            "requests_today": requests_today,
            "messages_today": messages_today,
        }

    def get_status_payload(
        self,
        *,
        user_id: str,
        default_timezone: str = "Asia/Kolkata",
        default_info_archive_days: int = 7,
        default_gemini_daily_limit: int = 250,
        gemini_model: str = "gemini-2.5-flash",
        batch_interval_minutes: int = 12,
        batch_max_messages: int = 30,
    ) -> dict[str, Any]:
        with self.user_transaction(user_id) as conn:
            profile_row = conn.execute(
                "SELECT * FROM public.profiles WHERE id = %s::uuid",
                (user_id,),
            ).fetchone()
            if not profile_row:
                raise RuntimeError("Profile not found")
            profile = self._profile_to_dict(profile_row)
            tz_name = profile.get("timezone") or default_timezone
            info_days = int(profile.get("info_archive_days") or default_info_archive_days)
            lv_row = conn.execute(
                "SELECT value FROM public.user_state WHERE user_id = %s::uuid AND key = 'last_visit_at'",
                (user_id,),
            ).fetchone()
            last_visit_dt = parse_dt_utc(lv_row["value"]) if (lv_row and lv_row["value"]) else None
            groups = self._query_monitored_groups(conn, user_id)
            counts = self._query_counts_in_conn(
                conn,
                user_id=user_id,
                tz_name=tz_name,
                info_archive_days=info_days,
                last_visit_dt=last_visit_dt,
            )
            return self._build_status_in_conn(
                conn,
                user_id=user_id,
                profile=profile,
                groups=groups,
                counts=counts,
                default_timezone=default_timezone,
                default_info_archive_days=default_info_archive_days,
                default_gemini_daily_limit=default_gemini_daily_limit,
                gemini_model=gemini_model,
                batch_interval_minutes=batch_interval_minutes,
                batch_max_messages=batch_max_messages,
            )

    def get_bootstrap_payload(
        self,
        *,
        user_id: str,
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
        group_id: str | None = None,
        include_past: bool = True,
        default_timezone: str = "Asia/Kolkata",
        default_info_archive_days: int = 7,
        default_gemini_daily_limit: int = 250,
        gemini_model: str = "gemini-2.5-flash",
        batch_interval_minutes: int = 12,
        batch_max_messages: int = 30,
        now_utc: datetime | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Compute updates, counts, and status inside one RLS transaction."""
        with self.user_transaction(user_id) as conn:
            profile_row = conn.execute(
                "SELECT * FROM public.profiles WHERE id = %s::uuid",
                (user_id,),
            ).fetchone()
            if not profile_row:
                raise RuntimeError("Profile not found")
            profile = self._profile_to_dict(profile_row)
            tz_name = profile.get("timezone") or default_timezone
            info_days = int(profile.get("info_archive_days") or default_info_archive_days)

            lv_row = conn.execute(
                "SELECT value FROM public.user_state WHERE user_id = %s::uuid AND key = 'last_visit_at'",
                (user_id,),
            ).fetchone()
            last_visit_dt = parse_dt_utc(lv_row["value"]) if (lv_row and lv_row["value"]) else None

            groups = self._query_monitored_groups(conn, user_id)
            counts = self._query_counts_in_conn(
                conn,
                user_id=user_id,
                section=section,
                group_id=group_id,
                tz_name=tz_name,
                now_utc=now_utc,
                info_archive_days=info_days,
                last_visit_dt=last_visit_dt,
            )
            items, total = self._query_updates_with_total_in_conn(
                conn,
                user_id=user_id,
                section=section,
                status=status,
                kind=kind,
                subject=subject,
                tag=tag,
                event_date=event_date,
                search=search,
                min_urgency=min_urgency,
                has_attachment=has_attachment,
                sender=sender,
                group_id=group_id,
                include_past=include_past,
                tz_name=tz_name,
                now_utc=now_utc,
                info_archive_days=info_days,
                last_visit_dt=last_visit_dt,
                limit=limit,
                offset=offset,
            )
            status_payload = self._build_status_in_conn(
                conn,
                user_id=user_id,
                profile=profile,
                groups=groups,
                counts=counts,
                default_timezone=default_timezone,
                default_info_archive_days=default_info_archive_days,
                default_gemini_daily_limit=default_gemini_daily_limit,
                gemini_model=gemini_model,
                batch_interval_minutes=batch_interval_minutes,
                batch_max_messages=batch_max_messages,
            )
            return {
                "ok": True,
                "items": items,
                "total": total,
                "counts": counts,
                "status": status_payload,
            }

    def get_open_items_context(
        self,
        batch_text: str = "",
        tz_name: str = "Asia/Kolkata",
        now_utc: datetime | None = None,
        info_archive_days: int = 7,
        limit: int = 25,
        *,
        user_id: str,
        group_id: str | None = None,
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

    # ------------------------------------------------------------------
    # Sync Jobs Queue & Distributed Leases
    # ------------------------------------------------------------------

    def get_worker_profile(self, user_id: str) -> dict[str, Any] | None:
        with self.worker_transaction() as conn:
            row = conn.execute(
                "SELECT * FROM public.profiles WHERE id = %s::uuid",
                (user_id,),
            ).fetchone()
            return self._profile_to_dict(row) if row else None

    def enqueue_sync_job(self, user_id: str) -> tuple[dict[str, Any], bool]:
        """Enqueue a sync job unless the user already has a queued or running job."""
        with self.user_transaction(user_id) as conn:
            existing = conn.execute(
                """
                SELECT * FROM public.sync_jobs
                WHERE user_id = %s::uuid AND status IN ('queued', 'running')
                ORDER BY requested_at DESC
                LIMIT 1
                """,
                (user_id,),
            ).fetchone()
            if existing:
                return self._normalize_row(existing), False

            inserted = conn.execute(
                """
                INSERT INTO public.sync_jobs (user_id, status, requested_at)
                VALUES (%s::uuid, 'queued', now())
                ON CONFLICT (user_id) WHERE status IN ('queued', 'running') DO NOTHING
                RETURNING *
                """,
                (user_id,),
            ).fetchone()
            if inserted:
                return self._normalize_row(inserted), True

            raced = conn.execute(
                """
                SELECT * FROM public.sync_jobs
                WHERE user_id = %s::uuid AND status IN ('queued', 'running')
                ORDER BY requested_at DESC
                LIMIT 1
                """,
                (user_id,),
            ).fetchone()
            assert raced is not None
            return self._normalize_row(raced), False

    def get_latest_sync_job(self, user_id: str) -> dict[str, Any] | None:
        with self.user_transaction(user_id) as conn:
            row = conn.execute(
                """
                SELECT id, user_id, status, requested_at, started_at, finished_at,
                       last_error, cursor_group_id, result_summary, attempts, created_at
                FROM public.sync_jobs
                WHERE user_id = %s::uuid
                ORDER BY requested_at DESC
                LIMIT 1
                """,
                (user_id,),
            ).fetchone()
            return self._normalize_row(row) if row else None

    def enqueue_scheduled_sync_jobs(self) -> int:
        """Enqueue jobs for every eligible user with active Telegram + valid Gemini + enabled group."""
        with self.worker_transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO public.sync_jobs (user_id, status, requested_at)
                SELECT DISTINCT p.id, 'queued', now()
                FROM public.profiles p
                JOIN public.telegram_connections tc ON tc.user_id = p.id
                JOIN public.user_secrets us ON us.user_id = p.id
                JOIN public.monitored_groups mg ON mg.user_id = p.id
                WHERE tc.status = 'active'
                  AND tc.telegram_api_id IS NOT NULL
                  AND tc.telegram_api_hash_enc <> ''
                  AND tc.telegram_session_string_enc <> ''
                  AND us.gemini_key_status <> 'invalid'
                  AND us.gemini_api_key_enc <> ''
                  AND mg.enabled = true
                ON CONFLICT (user_id) WHERE status IN ('queued', 'running') DO NOTHING
                """
            )
            return int(cur.rowcount or 0)

    def reap_stuck_jobs_and_leases(
        self,
        *,
        stale_running_seconds: int = 360,
        max_attempts: int = 5,
    ) -> dict[str, int]:
        """Delete expired leases and reset stuck running jobs past TTL."""
        ttl_secs = max(5, int(stale_running_seconds))
        attempts_cap = max(1, int(max_attempts))
        with self.worker_transaction() as conn:
            del_cur = conn.execute("DELETE FROM public.sync_leases WHERE expires_at <= now()")
            stuck_cur = conn.execute(
                """
                UPDATE public.sync_jobs j
                SET status = CASE WHEN j.attempts >= %s THEN 'failed' ELSE 'queued' END,
                    finished_at = CASE WHEN j.attempts >= %s THEN now() ELSE NULL END,
                    started_at = CASE WHEN j.attempts >= %s THEN j.started_at ELSE NULL END,
                    last_error = CASE
                        WHEN j.attempts >= %s THEN 'Exceeded maximum sync worker attempts after stale lease'
                        ELSE 'Reclaimed after expired worker lease'
                    END
                WHERE j.status = 'running'
                  AND (
                      j.started_at IS NULL
                      OR j.started_at < now() - make_interval(secs => %s)
                      OR NOT EXISTS (
                          SELECT 1 FROM public.sync_leases l
                          WHERE l.lease_key = ('user:' || j.user_id::text)
                            AND l.expires_at > now()
                      )
                  )
                """,
                (attempts_cap, attempts_cap, attempts_cap, attempts_cap, ttl_secs),
            )
            return {
                "leases_deleted": int(del_cur.rowcount or 0),
                "jobs_reset": int(stuck_cur.rowcount or 0),
            }

    def claim_next_sync_job(self, holder_id: str, *, lease_ttl_seconds: int = 120) -> dict[str, Any] | None:
        """Atomically claim the next queued sync job using SKIP LOCKED and acquire a user lease."""
        ttl = max(5, int(lease_ttl_seconds))
        with self.worker_transaction() as conn:
            row = conn.execute(
                """
                SELECT j.*
                FROM public.sync_jobs j
                WHERE j.status = 'queued'
                  AND NOT EXISTS (
                      SELECT 1 FROM public.sync_leases l
                      WHERE l.lease_key = ('user:' || j.user_id::text)
                        AND l.expires_at > now()
                  )
                ORDER BY j.requested_at ASC, j.created_at ASC, j.id ASC
                FOR UPDATE OF j SKIP LOCKED
                LIMIT 1
                """
            ).fetchone()
            if not row:
                return None

            uid = str(row["user_id"])
            lease_key = f"user:{uid}"
            lease_row = conn.execute(
                """
                INSERT INTO public.sync_leases (
                    lease_key, user_id, holder_id, acquired_at, heartbeat_at, expires_at
                ) VALUES (
                    %s, %s::uuid, %s, now(), now(), now() + make_interval(secs => %s)
                )
                ON CONFLICT (lease_key) DO UPDATE SET
                    user_id = EXCLUDED.user_id,
                    holder_id = EXCLUDED.holder_id,
                    acquired_at = now(),
                    heartbeat_at = now(),
                    expires_at = EXCLUDED.expires_at
                WHERE public.sync_leases.expires_at <= now()
                RETURNING lease_key
                """,
                (lease_key, uid, holder_id, ttl),
            ).fetchone()
            if not lease_row:
                return None

            claimed = conn.execute(
                """
                UPDATE public.sync_jobs
                SET status = 'running',
                    started_at = now(),
                    finished_at = NULL,
                    attempts = attempts + 1
                WHERE id = %s::uuid
                RETURNING *
                """,
                (row["id"],),
            ).fetchone()
            assert claimed is not None
            out = self._normalize_row(claimed)
            out["lease_key"] = lease_key
            return out

    def heartbeat_sync_lease(self, lease_key: str, holder_id: str, *, lease_ttl_seconds: int = 120) -> bool:
        ttl = max(5, int(lease_ttl_seconds))
        with self.worker_transaction() as conn:
            cur = conn.execute(
                """
                UPDATE public.sync_leases
                SET heartbeat_at = now(),
                    expires_at = now() + make_interval(secs => %s)
                WHERE lease_key = %s AND holder_id = %s
                """,
                (ttl, lease_key, holder_id),
            )
            return bool(cur.rowcount)

    def release_sync_lease(self, lease_key: str, holder_id: str) -> None:
        with self.worker_transaction() as conn:
            conn.execute(
                "DELETE FROM public.sync_leases WHERE lease_key = %s AND holder_id = %s",
                (lease_key, holder_id),
            )

    def requeue_sync_job_at_cursor(
        self,
        job_id: str,
        *,
        cursor_group_id: str | None,
        last_error: str = "",
        result_summary: dict[str, Any] | None = None,
    ) -> None:
        with self.worker_transaction() as conn:
            conn.execute(
                """
                UPDATE public.sync_jobs
                SET status = 'queued',
                    started_at = NULL,
                    cursor_group_id = %s::uuid,
                    last_error = %s,
                    result_summary = %s
                WHERE id = %s::uuid
                """,
                (
                    cursor_group_id,
                    last_error[:500],
                    Jsonb(result_summary or {}),
                    job_id,
                ),
            )

    def finish_sync_job(
        self,
        job_id: str,
        *,
        status: str,
        last_error: str = "",
        result_summary: dict[str, Any] | None = None,
    ) -> None:
        with self.worker_transaction() as conn:
            conn.execute(
                """
                UPDATE public.sync_jobs
                SET status = %s,
                    finished_at = now(),
                    cursor_group_id = NULL,
                    last_error = %s,
                    result_summary = %s
                WHERE id = %s::uuid
                """,
                (
                    status,
                    last_error[:500],
                    Jsonb(result_summary or {}),
                    job_id,
                ),
            )

    # ------------------------------------------------------------------
    # Distributed Rate Limits & Worker Maintenance Purge
    # ------------------------------------------------------------------

    def check_rate_limit(
        self,
        bucket_key: str,
        *,
        limit: int,
        window_seconds: int,
        now_utc: datetime | None = None,
    ) -> tuple[bool, int]:
        """Atomically increment a shared Postgres fixed-window bucket; return (allowed, retry_after_s)."""
        effective_limit = max(1, int(limit))
        effective_window = max(1, int(window_seconds))
        now_dt = parse_dt_utc(now_utc) if now_utc else datetime.now(timezone.utc)
        expires_dt = now_dt + timedelta(seconds=effective_window)

        pool = self._require_pool()
        with pool.connection() as conn:
            with conn.transaction():
                row = conn.execute(
                    """
                    INSERT INTO public.rate_limits (bucket_key, hits, window_started_at, expires_at)
                    VALUES (%(bucket_key)s, 1, %(now_utc)s::timestamptz, %(expires_at)s::timestamptz)
                    ON CONFLICT (bucket_key) DO UPDATE SET
                        hits = CASE
                            WHEN public.rate_limits.expires_at <= %(now_utc)s::timestamptz THEN 1
                            ELSE public.rate_limits.hits + 1
                        END,
                        window_started_at = CASE
                            WHEN public.rate_limits.expires_at <= %(now_utc)s::timestamptz THEN %(now_utc)s::timestamptz
                            ELSE public.rate_limits.window_started_at
                        END,
                        expires_at = CASE
                            WHEN public.rate_limits.expires_at <= %(now_utc)s::timestamptz THEN %(expires_at)s::timestamptz
                            ELSE public.rate_limits.expires_at
                        END
                    RETURNING
                        hits,
                        GREATEST(1, CEIL(EXTRACT(EPOCH FROM (expires_at - %(now_utc)s::timestamptz)))::int) AS retry_after
                    """,
                    {
                        "bucket_key": bucket_key,
                        "now_utc": now_dt,
                        "expires_at": expires_dt,
                    },
                ).fetchone()
                hits = int(row["hits"]) if row else 1
                retry_after = int(row["retry_after"]) if row else effective_window
                return hits <= effective_limit, max(1, retry_after)

    def purge_expired_rows(
        self,
        *,
        sync_job_retention_days: int = 30,
        now_utc: datetime | None = None,
    ) -> dict[str, int]:
        """Delete expired login flows, rate limits, leases, and aged terminal sync jobs."""
        now_dt = parse_dt_utc(now_utc) if now_utc else datetime.now(timezone.utc)
        days = max(1, int(sync_job_retention_days))
        with self.worker_transaction() as conn:
            flows_cur = conn.execute(
                "DELETE FROM public.telegram_login_flows WHERE expires_at < %s::timestamptz",
                (now_dt,),
            )
            rl_cur = conn.execute(
                "DELETE FROM public.rate_limits WHERE expires_at < %s::timestamptz",
                (now_dt,),
            )
            jobs_cur = conn.execute(
                """
                DELETE FROM public.sync_jobs
                WHERE status IN ('succeeded', 'failed', 'quota_reached', 'needs_reauth')
                  AND COALESCE(finished_at, created_at) < (%s::timestamptz - make_interval(days => %s))
                """,
                (now_dt, days),
            )
            leases_cur = conn.execute(
                "DELETE FROM public.sync_leases WHERE expires_at <= %s::timestamptz",
                (now_dt,),
            )
            return {
                "telegram_login_flows": int(flows_cur.rowcount or 0),
                "rate_limits": int(rl_cur.rowcount or 0),
                "sync_jobs": int(jobs_cur.rowcount or 0),
                "sync_leases": int(leases_cur.rowcount or 0),
            }

    # ------------------------------------------------------------------
    # Row Normalization
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
        d = dict(row)
        for k, v in list(d.items()):
            if isinstance(v, uuid.UUID):
                d[k] = str(v)
            elif isinstance(v, datetime):
                d[k] = v.astimezone(timezone.utc).isoformat()
            elif isinstance(v, date):
                d[k] = v.isoformat()
            elif isinstance(v, time):
                d[k] = v.strftime("%H:%M")
        return d

    @classmethod
    def _profile_to_dict(cls, row: dict[str, Any]) -> dict[str, Any]:
        return cls._normalize_row(row)

    @classmethod
    def _row_to_dict(cls, row: dict[str, Any]) -> dict[str, Any]:
        d = cls._normalize_row(row)
        fallbacks: tuple[tuple[str, Any], ...] = (
            ("source_msg_ids", []),
            ("history", []),
            ("suggested_change", None),
        )
        for json_key, fallback in fallbacks:
            val = d.get(json_key)
            if isinstance(val, str):
                try:
                    d[json_key] = json.loads(val)
                except json.JSONDecodeError:
                    d[json_key] = fallback
            elif val is None:
                d[json_key] = fallback
        d["is_demo"] = bool(d.get("is_demo", False))
        d["is_personal"] = bool(d.get("is_personal", False))
        d["edited_by_user"] = bool(d.get("edited_by_user", False))
        d["event_date"] = d.get("due_date")
        for internal_col in ("today_tz", "msg_local_date", "is_passed", "hours_until", "base_urg", "_total_count"):
            d.pop(internal_col, None)
        return d
