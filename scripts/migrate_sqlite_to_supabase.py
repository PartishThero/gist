"""Idempotent SQLite -> Supabase (Auth + Postgres) migration and verification tool.

Dry-run by default. Pass --apply to create Supabase Auth users and write rows to Postgres.
Never imports scrypt password hashes, never writes to SQLite, and never logs secrets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.config import get_settings
from backend.app.security import SecretBox

MIGRATION_UUID_NAMESPACE = uuid.UUID("6b38f39e-2d1b-4d4a-8c0e-18d2e6f10001")


def _parse_legacy_dt_utc(raw: Any, legacy_tz_name: str = "Asia/Kolkata") -> datetime | None:
    """Convert a legacy SQLite timestamp string to UTC using the user's legacy timezone when naive."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    tz = ZoneInfo(legacy_tz_name)
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    dt: datetime | None = None
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                dt = None
        if dt is None:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(timezone.utc)


def _coerce_date(raw: Any) -> date | None:
    if raw is None:
        return None
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    text = str(raw).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _coerce_time(raw: Any) -> time | None:
    if raw is None:
        return None
    if isinstance(raw, time):
        return raw
    text = str(raw).strip()
    if not text:
        return None
    parts = text.split(":")
    if len(parts) < 2:
        return None
    try:
        hh, mm = int(parts[0]), int(parts[1])
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return time(hh, mm)
    except ValueError:
        return None
    return None


def _parse_json_value(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(str(raw))
    except Exception:
        return default


def _deterministic_uuid(user_id: str, table: str, legacy_id: int) -> str:
    return str(uuid.uuid5(MIGRATION_UUID_NAMESPACE, f"{user_id}:{table}:{legacy_id}"))


def _compute_updates_checksum(rows: list[tuple[int, str, str | None]]) -> str:
    """Compute SHA-256 checksum over sorted (legacy_id, title, due_date) tuples."""
    ordered = sorted((int(lid or 0), str(title or ""), str(due or "")) for lid, title, due in rows)
    payload = json.dumps(ordered, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _reencrypt_secret(raw_enc: str, old_key: str, new_key: str) -> str:
    if not raw_enc:
        return ""
    if not new_key:
        raise RuntimeError("APP_ENCRYPTION_KEY (or --new-encryption-key) is required to re-encrypt secrets.")
    old_box = SecretBox(env_key=old_key) if old_key else SecretBox(env_key=new_key)
    plaintext = old_box.decrypt(raw_enc)
    if not plaintext:
        # Fallback: try new_key directly in case ciphertext was already rotated under new_key
        plaintext = SecretBox(env_key=new_key).decrypt(raw_enc)
    if not plaintext:
        raise ValueError("Could not decrypt legacy secret with provided encryption key(s).")
    return SecretBox(env_key=new_key).encrypt(plaintext)


class SupabaseAdminMigrator:
    """Thin HTTP wrapper for idempotent Supabase user provisioning + password setup email."""

    def __init__(
        self,
        *,
        supabase_url: str,
        service_role_key: str,
        redirect_to: str = "",
        http_client: httpx.Client | None = None,
    ):
        self.supabase_url = (supabase_url or "").strip().rstrip("/")
        self.service_role_key = (service_role_key or "").strip()
        self.redirect_to = (redirect_to or "").strip()
        self._http_client = http_client

    def _headers(self) -> dict[str, str]:
        return {
            "apikey": self.service_role_key,
            "Authorization": f"Bearer {self.service_role_key}",
            "Content-Type": "application/json",
        }

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        if not self.supabase_url or not self.service_role_key:
            raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required for --apply.")
        url = f"{self.supabase_url}{path}"
        if self._http_client is not None:
            return self._http_client.request(method, url, headers=self._headers(), timeout=15.0, **kwargs)
        with httpx.Client(timeout=15.0) as client:
            return client.request(method, url, headers=self._headers(), **kwargs)

    def _find_user_id_by_email(self, email: str) -> str | None:
        target = email.strip().lower()
        page = 1
        while page <= 20:
            resp = self._request("GET", "/auth/v1/admin/users", params={"page": page, "per_page": 200})
            if resp.status_code != 200:
                break
            body = resp.json()
            users = body.get("users") if isinstance(body, dict) else []
            if not users:
                break
            for u in users:
                if str(u.get("email") or "").strip().lower() == target and u.get("id"):
                    return str(uuid.UUID(str(u["id"])))
            if len(users) < 200:
                break
            page += 1
        return None

    def ensure_user(
        self,
        *,
        email: str,
        display_name: str,
        legacy_id: int,
        known_existing_uuid: str | None = None,
    ) -> tuple[str, bool]:
        """Create user without a password and trigger recovery email on initial creation."""
        if known_existing_uuid:
            return str(uuid.UUID(known_existing_uuid)), False

        create_payload = {
            "email": email,
            "email_confirm": True,
            "user_metadata": {
                "display_name": display_name,
                "legacy_id": legacy_id,
            },
        }
        resp = self._request("POST", "/auth/v1/admin/users", json=create_payload)
        if resp.status_code in (200, 201):
            data = resp.json()
            uid = str(uuid.UUID(str(data["id"])))
            self.send_recovery_email(email)
            return uid, True

        if resp.status_code in (400, 409, 422):
            existing_uid = self._find_user_id_by_email(email)
            if existing_uid:
                return existing_uid, False

        raise RuntimeError(f"Failed to provision auth user for {email} (HTTP {resp.status_code}).")

    def send_recovery_email(self, email: str) -> None:
        path = "/auth/v1/recover"
        if self.redirect_to:
            path = f"{path}?{urlencode({'redirect_to': self.redirect_to})}"
        resp = self._request("POST", path, json={"email": email})
        if resp.status_code not in (200, 204):
            raise RuntimeError(f"Failed to trigger password setup email for {email} (HTTP {resp.status_code}).")


@dataclass
class MigrationOptions:
    sqlite_path: Path
    mapping_path: Path
    apply: bool = False
    target_db_url: str = ""
    supabase_url: str = ""
    service_role_key: str = ""
    old_encryption_key: str = ""
    new_encryption_key: str = ""
    redirect_to: str = "https://gist-steel.vercel.app/reset-password"
    http_client: httpx.Client | None = None
    admin_migrator: SupabaseAdminMigrator | None = None


def load_identifier_mapping(mapping_path: Path) -> dict[str, str]:
    raw = json.loads(mapping_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and isinstance(raw.get("users"), dict):
        raw = raw["users"]
    if not isinstance(raw, dict):
        raise ValueError("Mapping file must be a JSON object of { legacy_identifier: email }.")
    mapping: dict[str, str] = {}
    for k, v in raw.items():
        ident = str(k).strip().lower()
        email = str(v or "").strip().lower()
        if ident and email:
            mapping[ident] = email
    return mapping


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _sqlite_read_snapshot(sqlite_path: Path) -> dict[str, Any]:
    if not sqlite_path.exists():
        raise FileNotFoundError(f"SQLite file not found: {sqlite_path}")
    conn = sqlite3.connect(f"file:{sqlite_path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "users" not in tables:
            raise ValueError("SQLite database does not contain a 'users' table.")

        users = [dict(r) for r in conn.execute("SELECT * FROM users ORDER BY id ASC").fetchall()]
        groups = (
            [dict(r) for r in conn.execute("SELECT * FROM monitored_groups ORDER BY id ASC").fetchall()]
            if "monitored_groups" in tables
            else []
        )
        updates = (
            [dict(r) for r in conn.execute("SELECT * FROM updates ORDER BY id ASC").fetchall()]
            if "updates" in tables
            else []
        )
        user_state = (
            [dict(r) for r in conn.execute("SELECT * FROM user_state ORDER BY user_id ASC, key ASC").fetchall()]
            if "user_state" in tables
            else []
        )
        user_api_usage = (
            [dict(r) for r in conn.execute("SELECT * FROM user_api_usage ORDER BY user_id ASC, date_utc ASC").fetchall()]
            if "user_api_usage" in tables
            else []
        )
    finally:
        conn.close()

    return {
        "users": users,
        "monitored_groups": groups,
        "updates": updates,
        "user_state": user_state,
        "user_api_usage": user_api_usage,
    }


def _convert_update_row(
    row: dict[str, Any],
    *,
    new_user_id: str,
    group_map: dict[int, str],
    legacy_tz: str,
) -> dict[str, Any]:
    legacy_id = int(row["id"])
    raw_msg_id = int(row["primary_msg_id"]) if row.get("primary_msg_id") is not None else None
    is_personal = bool(row.get("is_personal")) or (raw_msg_id is not None and raw_msg_id < 0)
    is_demo = bool(row.get("is_demo"))

    if is_personal:
        primary_msg_id: int | None = None
        source = "personal"
    else:
        primary_msg_id = raw_msg_id
        source = "demo" if is_demo else "telegram"

    old_gid = int(row["group_id"]) if row.get("group_id") is not None else None
    new_gid = group_map.get(old_gid) if old_gid is not None else None

    due_date = _coerce_date(row.get("due_date") or row.get("event_date"))
    due_time = _coerce_time(row.get("due_time"))
    section = row.get("section") if row.get("section") in {"academic", "events", "lost_found"} else "academic"
    kind = row.get("kind") if row.get("kind") in {"deadline", "event", "info"} else "info"
    status = row.get("status") if row.get("status") in {"active", "done", "pinned"} else "active"

    return {
        "id": _deterministic_uuid(new_user_id, "updates", legacy_id),
        "user_id": new_user_id,
        "group_id": new_gid,
        "group_title": str(row.get("group_title") or ""),
        "section": section,
        "tag": str(row.get("tag") or "INFO"),
        "kind": kind,
        "subject": row.get("subject"),
        "title": str(row.get("title") or ""),
        "summary": str(row.get("summary") or ""),
        "urgency": max(1, min(5, int(row.get("urgency") or 3))),
        "due_date": due_date,
        "due_time": due_time,
        "confidence": max(0.0, min(1.0, float(row["confidence"]) if row.get("confidence") is not None else 1.0)),
        "supersedes_id": int(row["supersedes_id"]) if row.get("supersedes_id") is not None else None,
        "sender_name": str(row.get("sender_name") or ""),
        "sender_role": str(row.get("sender_role") or ""),
        "primary_msg_id": primary_msg_id,
        "source": source,
        "source_msg_ids": _parse_json_value(row.get("source_msg_ids"), []),
        "attachment_name": str(row.get("attachment_name") or ""),
        "original_excerpt": str(row.get("original_excerpt") or ""),
        "telegram_link": str(row.get("telegram_link") or ""),
        "status": status,
        "is_demo": is_demo,
        "is_personal": is_personal,
        "manual_order": int(row["manual_order"]) if row.get("manual_order") is not None else None,
        "dismissed_at": _parse_legacy_dt_utc(row.get("dismissed_at"), legacy_tz),
        "edited_by_user": bool(row.get("edited_by_user")),
        "acknowledged_at": _parse_legacy_dt_utc(row.get("acknowledged_at"), legacy_tz),
        "first_seen_at": _parse_legacy_dt_utc(row.get("first_seen_at"), legacy_tz),
        "last_seen_at": _parse_legacy_dt_utc(row.get("last_seen_at"), legacy_tz),
        "snoozed_until": _parse_legacy_dt_utc(row.get("snoozed_until"), legacy_tz),
        "history": _parse_json_value(row.get("history"), []),
        "suggested_change": _parse_json_value(row.get("suggested_change"), None),
        "legacy_id": legacy_id,
        "msg_timestamp": _parse_legacy_dt_utc(row.get("msg_timestamp"), legacy_tz) or datetime.now(timezone.utc),
        "created_at": _parse_legacy_dt_utc(row.get("created_at"), legacy_tz) or datetime.now(timezone.utc),
    }


def run_migration(options: MigrationOptions) -> dict[str, Any]:
    """Run SQLite -> Supabase migration in dry-run (default) or --apply mode and return report."""
    sqlite_hash_before = _file_sha256(options.sqlite_path)
    sqlite_stat_before = options.sqlite_path.stat()

    mapping = load_identifier_mapping(options.mapping_path)
    snapshot = _sqlite_read_snapshot(options.sqlite_path)

    groups_by_uid: dict[int, list[dict[str, Any]]] = {}
    for g in snapshot["monitored_groups"]:
        groups_by_uid.setdefault(int(g["user_id"]), []).append(g)

    updates_by_uid: dict[int, list[dict[str, Any]]] = {}
    for u in snapshot["updates"]:
        updates_by_uid.setdefault(int(u["user_id"]), []).append(u)

    state_by_uid: dict[int, list[dict[str, Any]]] = {}
    for s in snapshot["user_state"]:
        state_by_uid.setdefault(int(s["user_id"]), []).append(s)

    usage_by_uid: dict[int, list[dict[str, Any]]] = {}
    for a in snapshot["user_api_usage"]:
        usage_by_uid.setdefault(int(a["user_id"]), []).append(a)

    matched_identifiers: set[str] = set()
    skipped_users: list[dict[str, Any]] = []
    migrated_users_report: list[dict[str, Any]] = []
    constraint_violations: list[dict[str, Any]] = []

    migrator: SupabaseAdminMigrator | None = None
    if options.apply:
        if not options.target_db_url:
            raise RuntimeError("Target Postgres URL (--target-db-url or DATABASE_URL) is required for --apply.")
        migrator = options.admin_migrator or SupabaseAdminMigrator(
            supabase_url=options.supabase_url,
            service_role_key=options.service_role_key,
            redirect_to=options.redirect_to,
            http_client=options.http_client,
        )

    pg_conn: psycopg.Connection[dict[str, Any]] | None = None
    if options.apply:
        pg_conn = psycopg.connect(
            options.target_db_url,
            autocommit=True,
            row_factory=dict_row,
            prepare_threshold=None,
        )

    try:
        for legacy_user in snapshot["users"]:
            legacy_uid = int(legacy_user["id"])
            identifier = str(legacy_user["identifier"]).strip()
            target_email = mapping.get(identifier.lower())
            if not target_email:
                skipped_users.append(
                    {
                        "legacy_user_id": legacy_uid,
                        "identifier": identifier,
                        "display_name": str(legacy_user.get("display_name") or ""),
                        "reason": "unmapped_identifier",
                        "updates_count": len(updates_by_uid.get(legacy_uid, [])),
                        "groups_count": len(groups_by_uid.get(legacy_uid, [])),
                    }
                )
                continue

            matched_identifiers.add(identifier.lower())
            legacy_tz = str(legacy_user.get("timezone") or "Asia/Kolkata")
            try:
                ZoneInfo(legacy_tz)
            except Exception:
                legacy_tz = "Asia/Kolkata"

            user_groups = groups_by_uid.get(legacy_uid, [])
            user_updates = updates_by_uid.get(legacy_uid, [])
            user_states = state_by_uid.get(legacy_uid, [])
            user_usage = usage_by_uid.get(legacy_uid, [])

            # Check secrets re-encryption upfront so dry-run validates keys too
            has_gemini_secret = bool(legacy_user.get("gemini_api_key_enc"))
            has_tg_hash = bool(legacy_user.get("telegram_api_hash_enc"))
            has_tg_sess = bool(legacy_user.get("telegram_session_string_enc"))
            reencrypted_gemini = (
                _reencrypt_secret(legacy_user["gemini_api_key_enc"], options.old_encryption_key, options.new_encryption_key)
                if has_gemini_secret
                else ""
            )
            reencrypted_tg_hash = (
                _reencrypt_secret(legacy_user["telegram_api_hash_enc"], options.old_encryption_key, options.new_encryption_key)
                if has_tg_hash
                else ""
            )
            reencrypted_tg_sess = (
                _reencrypt_secret(legacy_user["telegram_session_string_enc"], options.old_encryption_key, options.new_encryption_key)
                if has_tg_sess
                else ""
            )

            # Dry-run duplicate detection + checksum computation from SQLite source
            src_checksum_rows: list[tuple[int, str, str | None]] = []
            for r in user_updates:
                coerced = _coerce_date(r.get("due_date") or r.get("event_date"))
                src_checksum_rows.append((int(r["id"]), str(r.get("title") or ""), coerced.isoformat() if coerced else None))
            src_checksum = _compute_updates_checksum(src_checksum_rows)
            src_dismissed_ids = sorted(int(r["id"]) for r in user_updates if r.get("dismissed_at"))
            src_edited_ids = sorted(int(r["id"]) for r in user_updates if r.get("edited_by_user"))
            src_personal_ids = sorted(
                int(r["id"])
                for r in user_updates
                if bool(r.get("is_personal")) or (r.get("primary_msg_id") is not None and int(r["primary_msg_id"]) < 0)
            )

            seen_keys: dict[tuple[int | None, int], int] = {}
            dry_conflicts: list[dict[str, Any]] = []
            for r in user_updates:
                raw_msg = int(r["primary_msg_id"]) if r.get("primary_msg_id") is not None else None
                is_pers = bool(r.get("is_personal")) or (raw_msg is not None and raw_msg < 0)
                if not is_pers and raw_msg is not None:
                    key = (int(r["group_id"]) if r.get("group_id") is not None else None, raw_msg)
                    if key in seen_keys:
                        dry_conflicts.append(
                            {
                                "legacy_user_id": legacy_uid,
                                "table": "updates",
                                "existing_legacy_id": seen_keys[key],
                                "conflicting_legacy_id": int(r["id"]),
                                "group_id": key[0],
                                "primary_msg_id": key[1],
                            }
                        )
                    else:
                        seen_keys[key] = int(r["id"])

            if not options.apply:
                constraint_violations.extend(dry_conflicts)
                migrated_users_report.append(
                    {
                        "legacy_user_id": legacy_uid,
                        "identifier": identifier,
                        "email": target_email,
                        "dry_run": True,
                        "counts": {
                            "monitored_groups": len(user_groups),
                            "updates": len(user_updates),
                            "personal_todos_converted": len(src_personal_ids),
                            "dismissed": len(src_dismissed_ids),
                            "edited": len(src_edited_ids),
                            "user_state": len(user_states),
                            "user_api_usage": len(user_usage),
                        },
                        "secrets_validated": {
                            "gemini": has_gemini_secret,
                            "telegram": bool(has_tg_hash and has_tg_sess),
                        },
                        "checksum": src_checksum,
                        "verified": len(dry_conflicts) == 0,
                    }
                )
                continue

            assert pg_conn is not None and migrator is not None

            existing_prof = pg_conn.execute(
                "SELECT id FROM public.profiles WHERE legacy_id = %s OR lower(email) = lower(%s) LIMIT 1",
                (legacy_uid, target_email),
            ).fetchone()
            known_uuid = str(existing_prof["id"]) if existing_prof else None
            target_uid, auth_created = migrator.ensure_user(
                email=target_email,
                display_name=str(legacy_user.get("display_name") or target_email.split("@")[0]),
                legacy_id=legacy_uid,
                known_existing_uuid=known_uuid,
            )

            user_conflicts: list[dict[str, Any]] = []
            try:
                with pg_conn.transaction():
                    pg_conn.execute("SELECT set_config('app.user_id', %s, true)", (target_uid,))

                    created_dt = _parse_legacy_dt_utc(legacy_user.get("created_at"), legacy_tz) or datetime.now(
                        timezone.utc
                    )
                    pg_conn.execute(
                        """
                        INSERT INTO public.profiles (
                            id, email, display_name, timezone, info_archive_days,
                            gemini_daily_limit, group_title, settings, legacy_id, created_at, updated_at
                        ) VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, '{}'::jsonb, %s, %s, now())
                        ON CONFLICT (id) DO UPDATE SET
                            email = EXCLUDED.email,
                            display_name = EXCLUDED.display_name,
                            timezone = EXCLUDED.timezone,
                            info_archive_days = EXCLUDED.info_archive_days,
                            gemini_daily_limit = EXCLUDED.gemini_daily_limit,
                            group_title = EXCLUDED.group_title,
                            legacy_id = EXCLUDED.legacy_id,
                            updated_at = now()
                        """,
                        (
                            target_uid,
                            target_email,
                            str(legacy_user.get("display_name") or ""),
                            legacy_tz,
                            max(1, int(legacy_user.get("info_archive_days") or 7)),
                            max(1, int(legacy_user.get("gemini_daily_limit") or 250)),
                            str(legacy_user.get("group_title") or "Workspace"),
                            legacy_uid,
                            created_dt,
                        ),
                    )

                    if has_gemini_secret or legacy_user.get("gemini_key_hint"):
                        pg_conn.execute(
                            """
                            INSERT INTO public.user_secrets (
                                user_id, gemini_api_key_enc, gemini_key_hint, gemini_key_status, updated_at
                            ) VALUES (%s::uuid, %s, %s, %s, now())
                            ON CONFLICT (user_id) DO UPDATE SET
                                gemini_api_key_enc = EXCLUDED.gemini_api_key_enc,
                                gemini_key_hint = EXCLUDED.gemini_key_hint,
                                gemini_key_status = EXCLUDED.gemini_key_status,
                                updated_at = now()
                            """,
                            (
                                target_uid,
                                reencrypted_gemini,
                                str(legacy_user.get("gemini_key_hint") or ""),
                                "active" if reencrypted_gemini else "unset",
                            ),
                        )

                    if legacy_user.get("telegram_api_id") or has_tg_sess or legacy_user.get("telegram_phone_hint"):
                        tg_status = (
                            "active"
                            if (legacy_user.get("telegram_api_id") and reencrypted_tg_hash and reencrypted_tg_sess)
                            else "disconnected"
                        )
                        pg_conn.execute(
                            """
                            INSERT INTO public.telegram_connections (
                                user_id, telegram_api_id, telegram_api_hash_enc, telegram_session_string_enc,
                                telegram_phone_hint, telegram_display_name, status, updated_at
                            ) VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, now())
                            ON CONFLICT (user_id) DO UPDATE SET
                                telegram_api_id = EXCLUDED.telegram_api_id,
                                telegram_api_hash_enc = EXCLUDED.telegram_api_hash_enc,
                                telegram_session_string_enc = EXCLUDED.telegram_session_string_enc,
                                telegram_phone_hint = EXCLUDED.telegram_phone_hint,
                                telegram_display_name = EXCLUDED.telegram_display_name,
                                status = EXCLUDED.status,
                                updated_at = now()
                            """,
                            (
                                target_uid,
                                int(legacy_user["telegram_api_id"]) if legacy_user.get("telegram_api_id") else None,
                                reencrypted_tg_hash,
                                reencrypted_tg_sess,
                                str(legacy_user.get("telegram_phone_hint") or ""),
                                str(legacy_user.get("telegram_display_name") or ""),
                                tg_status,
                            ),
                        )

                    group_map: dict[int, str] = {}
                    for g in user_groups:
                        gid = _deterministic_uuid(target_uid, "monitored_groups", int(g["id"]))
                        res = pg_conn.execute(
                            """
                            INSERT INTO public.monitored_groups (
                                id, user_id, chat_id, title, enabled, last_msg_id,
                                last_batch_tail, last_synced_at, legacy_id, created_at
                            ) VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (user_id, chat_id) DO UPDATE SET
                                title = EXCLUDED.title,
                                enabled = EXCLUDED.enabled,
                                last_msg_id = EXCLUDED.last_msg_id,
                                last_batch_tail = EXCLUDED.last_batch_tail,
                                last_synced_at = EXCLUDED.last_synced_at,
                                legacy_id = EXCLUDED.legacy_id
                            RETURNING id::text
                            """,
                            (
                                gid,
                                target_uid,
                                str(g["chat_id"]),
                                str(g.get("title") or g["chat_id"]),
                                bool(g.get("enabled", 1)),
                                int(g.get("last_msg_id") or 0),
                                Jsonb(_parse_json_value(g.get("last_batch_tail"), [])),
                                _parse_legacy_dt_utc(g.get("last_synced_at"), legacy_tz),
                                int(g["id"]),
                                _parse_legacy_dt_utc(g.get("created_at"), legacy_tz) or created_dt,
                            ),
                        ).fetchone()
                        assert res is not None
                        group_map[int(g["id"])] = str(res["id"])

                    for raw_u in user_updates:
                        conv = _convert_update_row(
                            raw_u,
                            new_user_id=target_uid,
                            group_map=group_map,
                            legacy_tz=legacy_tz,
                        )
                        try:
                            with pg_conn.transaction():
                                pg_conn.execute(
                                    """
                                    INSERT INTO public.updates (
                                        id, user_id, group_id, group_title, section, tag, kind, subject,
                                        title, summary, urgency, due_date, due_time, confidence, supersedes_id,
                                        sender_name, sender_role, primary_msg_id, source, source_msg_ids,
                                        attachment_name, original_excerpt, telegram_link, status, is_demo,
                                        is_personal, manual_order, dismissed_at, edited_by_user, acknowledged_at,
                                        first_seen_at, last_seen_at, snoozed_until, history, suggested_change,
                                        legacy_id, msg_timestamp, created_at
                                    ) VALUES (
                                        %s::uuid, %s::uuid, %s::uuid, %s, %s, %s, %s, %s,
                                        %s, %s, %s, %s, %s, %s, %s,
                                        %s, %s, %s, %s, %s,
                                        %s, %s, %s, %s, %s,
                                        %s, %s, %s, %s, %s,
                                        %s, %s, %s, %s, %s,
                                        %s, %s, %s
                                    )
                                    ON CONFLICT (id) DO UPDATE SET
                                        group_id = EXCLUDED.group_id,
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
                                        supersedes_id = EXCLUDED.supersedes_id,
                                        sender_name = EXCLUDED.sender_name,
                                        sender_role = EXCLUDED.sender_role,
                                        primary_msg_id = EXCLUDED.primary_msg_id,
                                        source = EXCLUDED.source,
                                        source_msg_ids = EXCLUDED.source_msg_ids,
                                        attachment_name = EXCLUDED.attachment_name,
                                        original_excerpt = EXCLUDED.original_excerpt,
                                        telegram_link = EXCLUDED.telegram_link,
                                        status = EXCLUDED.status,
                                        is_demo = EXCLUDED.is_demo,
                                        is_personal = EXCLUDED.is_personal,
                                        manual_order = EXCLUDED.manual_order,
                                        dismissed_at = EXCLUDED.dismissed_at,
                                        edited_by_user = EXCLUDED.edited_by_user,
                                        acknowledged_at = EXCLUDED.acknowledged_at,
                                        first_seen_at = EXCLUDED.first_seen_at,
                                        last_seen_at = EXCLUDED.last_seen_at,
                                        snoozed_until = EXCLUDED.snoozed_until,
                                        history = EXCLUDED.history,
                                        suggested_change = EXCLUDED.suggested_change,
                                        legacy_id = EXCLUDED.legacy_id,
                                        msg_timestamp = EXCLUDED.msg_timestamp
                                    """,
                                    (
                                        conv["id"],
                                        conv["user_id"],
                                        conv["group_id"],
                                        conv["group_title"],
                                        conv["section"],
                                        conv["tag"],
                                        conv["kind"],
                                        conv["subject"],
                                        conv["title"],
                                        conv["summary"],
                                        conv["urgency"],
                                        conv["due_date"],
                                        conv["due_time"],
                                        conv["confidence"],
                                        conv["supersedes_id"],
                                        conv["sender_name"],
                                        conv["sender_role"],
                                        conv["primary_msg_id"],
                                        conv["source"],
                                        Jsonb(conv["source_msg_ids"]),
                                        conv["attachment_name"],
                                        conv["original_excerpt"],
                                        conv["telegram_link"],
                                        conv["status"],
                                        conv["is_demo"],
                                        conv["is_personal"],
                                        conv["manual_order"],
                                        conv["dismissed_at"],
                                        conv["edited_by_user"],
                                        conv["acknowledged_at"],
                                        conv["first_seen_at"],
                                        conv["last_seen_at"],
                                        conv["snoozed_until"],
                                        Jsonb(conv["history"]),
                                        Jsonb(conv["suggested_change"]) if conv["suggested_change"] is not None else None,
                                        conv["legacy_id"],
                                        conv["msg_timestamp"],
                                        conv["created_at"],
                                    ),
                                )
                        except psycopg.errors.UniqueViolation as exc:
                            user_conflicts.append(
                                {
                                    "legacy_user_id": legacy_uid,
                                    "table": "updates",
                                    "legacy_id": conv["legacy_id"],
                                    "group_id": raw_u.get("group_id"),
                                    "primary_msg_id": conv["primary_msg_id"],
                                    "constraint": getattr(exc.diag, "constraint_name", "") or "unique_violation",
                                }
                            )

                    for s in user_states:
                        pg_conn.execute(
                            """
                            INSERT INTO public.user_state (user_id, key, value, updated_at)
                            VALUES (%s::uuid, %s, %s, now())
                            ON CONFLICT (user_id, key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
                            """,
                            (target_uid, str(s["key"]), str(s["value"])),
                        )

                    for a in user_usage:
                        usage_d = _coerce_date(a.get("date_utc"))
                        if usage_d is None:
                            continue
                        pg_conn.execute(
                            """
                            INSERT INTO public.user_api_usage (user_id, usage_date, requests_count, messages_processed)
                            VALUES (%s::uuid, %s, %s, %s)
                            ON CONFLICT (user_id, usage_date) DO UPDATE SET
                                requests_count = EXCLUDED.requests_count,
                                messages_processed = EXCLUDED.messages_processed
                            """,
                            (
                                target_uid,
                                usage_d,
                                max(0, int(a.get("requests_count") or 0)),
                                max(0, int(a.get("messages_processed") or 0)),
                            ),
                        )

                # Verify committed Postgres state against SQLite source
                with pg_conn.transaction():
                    pg_conn.execute("SELECT set_config('app.user_id', %s, true)", (target_uid,))
                    grp_row = pg_conn.execute(
                        "SELECT count(*) AS c FROM public.monitored_groups WHERE user_id = %s::uuid",
                        (target_uid,),
                    ).fetchone()
                    dst_groups_cnt = int(grp_row["c"]) if grp_row else 0
                    dst_updates = pg_conn.execute(
                        """
                        SELECT legacy_id, title, due_date, dismissed_at, edited_by_user,
                               is_personal, source, primary_msg_id
                        FROM public.updates
                        WHERE user_id = %s::uuid
                        ORDER BY legacy_id ASC NULLS LAST
                        """,
                        (target_uid,),
                    ).fetchall()
                    state_row = pg_conn.execute(
                        "SELECT count(*) AS c FROM public.user_state WHERE user_id = %s::uuid",
                        (target_uid,),
                    ).fetchone()
                    dst_state_cnt = int(state_row["c"]) if state_row else 0
                    usage_row = pg_conn.execute(
                        "SELECT count(*) AS c FROM public.user_api_usage WHERE user_id = %s::uuid",
                        (target_uid,),
                    ).fetchone()
                    dst_usage_cnt = int(usage_row["c"]) if usage_row else 0

                dst_checksum = _compute_updates_checksum(
                    [
                        (
                            int(r["legacy_id"] or 0),
                            str(r["title"]),
                            r["due_date"].isoformat() if r["due_date"] else None,
                        )
                        for r in dst_updates
                    ]
                )
                dst_dismissed_ids = sorted(int(r["legacy_id"]) for r in dst_updates if r["dismissed_at"] is not None)
                dst_edited_ids = sorted(int(r["legacy_id"]) for r in dst_updates if r["edited_by_user"])
                dst_personal_rows = [
                    r for r in dst_updates if r["is_personal"] or (int(r["legacy_id"] or 0) in src_personal_ids)
                ]
                personal_ok = all(
                    r["source"] == "personal" and r["is_personal"] is True and r["primary_msg_id"] is None
                    for r in dst_personal_rows
                ) and len(dst_personal_rows) == len(src_personal_ids)

                verified = (
                    dst_groups_cnt == len(user_groups)
                    and len(dst_updates) == len(user_updates)
                    and dst_state_cnt == len(user_states)
                    and dst_usage_cnt == len(user_usage)
                    and dst_checksum == src_checksum
                    and dst_dismissed_ids == src_dismissed_ids
                    and dst_edited_ids == src_edited_ids
                    and personal_ok
                    and len(user_conflicts) == 0
                )

                constraint_violations.extend(user_conflicts)
                migrated_users_report.append(
                    {
                        "legacy_user_id": legacy_uid,
                        "identifier": identifier,
                        "email": target_email,
                        "supabase_user_id": target_uid,
                        "auth_user_created": auth_created,
                        "recovery_email_sent": auth_created,
                        "dry_run": False,
                        "counts": {
                            "sqlite": {
                                "monitored_groups": len(user_groups),
                                "updates": len(user_updates),
                                "dismissed": len(src_dismissed_ids),
                                "edited": len(src_edited_ids),
                                "personal_todos": len(src_personal_ids),
                                "user_state": len(user_states),
                                "user_api_usage": len(user_usage),
                            },
                            "postgres": {
                                "monitored_groups": dst_groups_cnt,
                                "updates": len(dst_updates),
                                "dismissed": len(dst_dismissed_ids),
                                "edited": len(dst_edited_ids),
                                "personal_todos": len(dst_personal_rows),
                                "user_state": dst_state_cnt,
                                "user_api_usage": dst_usage_cnt,
                            },
                        },
                        "checksums": {"sqlite": src_checksum, "postgres": dst_checksum},
                        "flags_preserved": {
                            "dismissed": dst_dismissed_ids == src_dismissed_ids,
                            "edited": dst_edited_ids == src_edited_ids,
                            "personal_source": personal_ok,
                        },
                        "constraint_violations": user_conflicts,
                        "verified": verified,
                    }
                )
            except Exception as exc:
                constraint_violations.extend(user_conflicts)
                raise RuntimeError(
                    f"Migration aborted for user {identifier} (rolled back): {type(exc).__name__}"
                ) from exc
    finally:
        if pg_conn is not None:
            pg_conn.close()

    unmatched_mapping_keys = sorted(set(mapping.keys()) - matched_identifiers)
    sqlite_hash_after = _file_sha256(options.sqlite_path)
    sqlite_stat_after = options.sqlite_path.stat()

    return {
        "ok": all(u["verified"] for u in migrated_users_report) and len(constraint_violations) == 0,
        "mode": "apply" if options.apply else "dry-run",
        "sqlite_untouched": (
            sqlite_hash_before == sqlite_hash_after
            and sqlite_stat_before.st_mtime_ns == sqlite_stat_after.st_mtime_ns
        ),
        "migrated_users": migrated_users_report,
        "skipped_users": skipped_users,
        "unmatched_mapping_keys": unmatched_mapping_keys,
        "constraint_violations": constraint_violations,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migrate legacy Gist SQLite database to Supabase.")
    parser.add_argument("--sqlite-path", required=True, type=Path, help="Path to source SQLite DB file")
    parser.add_argument("--mapping", required=True, type=Path, help="JSON mapping file: legacy_identifier -> email")
    parser.add_argument("--apply", action="store_true", help="Write changes (default is dry-run)")
    parser.add_argument("--target-db-url", default="", help="Postgres URL (defaults to DATABASE_URL_WORKER/BACKEND)")
    parser.add_argument("--old-encryption-key", default="", help="Previous Fernet key used by SQLite")
    parser.add_argument("--new-encryption-key", default="", help="New APP_ENCRYPTION_KEY for Supabase")
    parser.add_argument(
        "--redirect-to",
        default="https://gist-steel.vercel.app/reset-password",
        help="Password setup redirect URL for new user recovery emails",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    opts = MigrationOptions(
        sqlite_path=args.sqlite_path,
        mapping_path=args.mapping,
        apply=bool(args.apply),
        target_db_url=(
            args.target_db_url
            or os.getenv("DATABASE_URL_ADMIN", "").strip()
            or settings.database_url_worker
            or settings.database_url_backend
        ),
        supabase_url=settings.supabase_url,
        service_role_key=settings.supabase_service_role_key,
        old_encryption_key=args.old_encryption_key or settings.app_encryption_key_old,
        new_encryption_key=args.new_encryption_key or settings.app_encryption_key,
        redirect_to=args.redirect_to,
    )
    report = run_migration(opts)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
