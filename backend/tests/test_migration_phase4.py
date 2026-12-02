"""Phase 4 tests: SQLite -> Supabase migration dry-run, apply, idempotency, verification, and conflicts."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import psycopg
import pytest
from cryptography.fernet import Fernet

from backend.app.security import SecretBox
from scripts.migrate_sqlite_to_supabase import MigrationOptions, run_migration

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MIGRATION_PATH = PROJECT_ROOT / "supabase" / "migrations" / "20261202064000_init_schema.sql"
OLD_KEY = Fernet.generate_key().decode("ascii")
NEW_KEY = Fernet.generate_key().decode("ascii")
TEST_SUPABASE_URL = "https://example-project.supabase.co"


def _find_pg_bin(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for prefix in ["/opt/homebrew/bin", "/usr/local/bin", "/usr/lib/postgresql"]:
        candidate = Path(prefix) / name
        if candidate.exists():
            return str(candidate)
    return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def pg_admin_url(tmp_path_factory: pytest.TempPathFactory):
    env_admin = os.getenv("TEST_ADMIN_DATABASE_URL", "").strip()
    if env_admin:
        yield env_admin
        return

    initdb_bin = _find_pg_bin("initdb")
    pg_ctl_bin = _find_pg_bin("pg_ctl")
    psql_bin = _find_pg_bin("psql")
    if not (initdb_bin and pg_ctl_bin and psql_bin):
        pytest.skip("PostgreSQL binaries not available")

    tmp_dir = tmp_path_factory.mktemp("pg_phase4")
    data_dir = tmp_dir / "pgdata"
    port = _free_port()
    subprocess.run(
        [initdb_bin, "-D", str(data_dir), "-U", "postgres", "--auth=trust", "--encoding=UTF8"],
        check=True,
        capture_output=True,
        text=True,
    )
    opts = f"-p {port} -h 127.0.0.1 -k ''"
    start_res = subprocess.run(
        [pg_ctl_bin, "-D", str(data_dir), "-l", str(tmp_dir / "pg.log"), "-o", opts, "start"],
        capture_output=True,
        text=True,
        check=False,
    )
    if start_res.returncode != 0:
        raise RuntimeError(start_res.stderr)

    admin_url = f"postgresql://postgres@127.0.0.1:{port}/postgres"
    try:
        bootstrap = """
        CREATE SCHEMA IF NOT EXISTS auth;
        CREATE TABLE IF NOT EXISTS auth.users (id uuid PRIMARY KEY, email text UNIQUE NOT NULL);
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN NOINHERIT; END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated NOLOGIN NOINHERIT; END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN CREATE ROLE service_role NOLOGIN BYPASSRLS NOINHERIT; END IF;
        END $$;
        """
        subprocess.run([psql_bin, admin_url, "-v", "ON_ERROR_STOP=1", "-c", bootstrap], check=True, capture_output=True)
        subprocess.run([psql_bin, admin_url, "-v", "ON_ERROR_STOP=1", "-f", str(MIGRATION_PATH)], check=True, capture_output=True)
        yield admin_url
    finally:
        subprocess.run([pg_ctl_bin, "-D", str(data_dir), "stop", "-m", "immediate"], check=False, capture_output=True)


@pytest.fixture()
def clean_pg(pg_admin_url: str):
    with psycopg.connect(pg_admin_url) as conn:
        with conn.transaction():
            conn.execute("TRUNCATE TABLE auth.users, public.sync_leases, public.rate_limits CASCADE")
    return pg_admin_url


def _build_legacy_sqlite(db_path: Path, *, include_conflict: bool = False) -> None:
    old_box = SecretBox(OLD_KEY)
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE users (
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
        CREATE TABLE user_sessions (id INTEGER PRIMARY KEY, user_id INTEGER, token_hash TEXT, created_at TEXT, expires_at TEXT);
        CREATE TABLE monitored_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            chat_id TEXT NOT NULL, title TEXT NOT NULL,
            last_msg_id INTEGER NOT NULL DEFAULT 0, last_batch_tail TEXT NOT NULL DEFAULT '[]',
            enabled INTEGER NOT NULL DEFAULT 1, last_synced_at TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
        );
        CREATE TABLE updates (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, group_id INTEGER,
            group_title TEXT NOT NULL DEFAULT '', section TEXT NOT NULL, tag TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'info', subject TEXT, title TEXT NOT NULL, summary TEXT NOT NULL,
            urgency INTEGER NOT NULL DEFAULT 3, event_date TEXT, due_date TEXT, due_time TEXT,
            confidence REAL NOT NULL DEFAULT 1.0, supersedes_id INTEGER,
            sender_name TEXT NOT NULL, sender_role TEXT DEFAULT '',
            primary_msg_id INTEGER NOT NULL, source_msg_ids TEXT NOT NULL DEFAULT '[]',
            attachment_name TEXT DEFAULT '', original_excerpt TEXT NOT NULL DEFAULT '',
            telegram_link TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'active',
            is_demo INTEGER NOT NULL DEFAULT 0, is_personal INTEGER NOT NULL DEFAULT 0,
            manual_order INTEGER, dismissed_at TEXT, edited_by_user INTEGER NOT NULL DEFAULT 0,
            acknowledged_at TEXT, first_seen_at TEXT, last_seen_at TEXT, snoozed_until TEXT,
            history TEXT NOT NULL DEFAULT '[]', suggested_change TEXT,
            msg_timestamp TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE user_state (user_id INTEGER NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(user_id, key));
        CREATE TABLE user_api_usage (user_id INTEGER NOT NULL, date_utc TEXT NOT NULL, requests_count INTEGER NOT NULL, messages_processed INTEGER NOT NULL, PRIMARY KEY(user_id, date_utc));
        """
    )

    conn.execute(
        """
        INSERT INTO users (
            id, identifier, display_name, password_hash, is_admin, timezone,
            info_archive_days, gemini_daily_limit, telegram_api_id,
            telegram_api_hash_enc, telegram_session_string_enc, telegram_phone_hint,
            telegram_display_name, gemini_api_key_enc, gemini_key_hint,
            recovery_key_hash, group_title, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            1,
            "pri",
            "Pri",
            "scrypt$deadbeef$secret",
            1,
            "Asia/Kolkata",
            10,
            300,
            998877,
            old_box.encrypt("tg-hash-plaintext"),
            old_box.encrypt("tg-session-plaintext"),
            "+9198••••210",
            "Pri TG",
            old_box.encrypt("AIza-legacy-gemini-key"),
            "AIza••••key",
            "sha256-recovery",
            "FOD Batch",
            "2026-12-01 14:30:00",  # naive IST -> 09:00:00+00:00 UTC
        ),
    )
    conn.execute(
        """
        INSERT INTO users (id, identifier, display_name, password_hash, timezone, created_at)
        VALUES (2, 'unmapped_user', 'Ghost', 'scrypt$bad$hash', 'Asia/Kolkata', '2026-12-01T10:00:00Z')
        """
    )
    conn.execute("INSERT INTO user_sessions (id, user_id, token_hash, created_at, expires_at) VALUES (1, 1, 'tok', '2026-12-01', '2027-01-01')")
    conn.execute(
        """
        INSERT INTO monitored_groups (id, user_id, chat_id, title, last_msg_id, last_batch_tail, enabled, last_synced_at, created_at)
        VALUES (10, 1, '-100777', 'FOD Group', 50, '[{"msg_id": 50}]', 1, '2026-12-01 15:00:00', '2026-12-01 10:00:00')
        """
    )
    # 1. Group message with legacy event_date -> due_date, naive IST timestamps, history JSON, edited flag
    conn.execute(
        """
        INSERT INTO updates (
            id, user_id, group_id, group_title, section, tag, kind, subject, title, summary,
            urgency, event_date, due_date, due_time, sender_name, primary_msg_id, source_msg_ids,
            status, edited_by_user, history, msg_timestamp, created_at
        ) VALUES (
            101, 1, 10, 'FOD Group', 'academic', 'JURY', 'deadline', 'Jury', 'Legacy Event Date Jury', 'Bring A3',
            4, '2026-12-10', NULL, '14:30', 'Ananya', 501, '[501]',
            'active', 1, '[{"note":"shifted"}]', '2026-12-01 14:30:00', '2026-12-01 14:30:00'
        )
        """
    )
    # 2. Dismissed update
    conn.execute(
        """
        INSERT INTO updates (
            id, user_id, group_id, group_title, section, tag, kind, subject, title, summary,
            urgency, due_date, sender_name, primary_msg_id, status, dismissed_at, msg_timestamp, created_at
        ) VALUES (
            102, 1, 10, 'FOD Group', 'events', 'EVENT', 'event', 'Events', 'Dismissed Talk', 'Skip',
            2, '2026-12-12', 'Club', 502, 'active', '2026-12-01T12:00:00Z', '2026-12-01T10:00:00Z', '2026-12-01T10:00:00Z'
        )
        """
    )
    # 3. Negative-ID legacy personal todo (even when is_personal column is 0!)
    conn.execute(
        """
        INSERT INTO updates (
            id, user_id, group_id, group_title, section, tag, kind, subject, title, summary,
            urgency, due_date, sender_name, primary_msg_id, status, is_personal, msg_timestamp, created_at
        ) VALUES (
            103, 1, NULL, '', 'academic', 'TODO', 'deadline', 'Personal', 'Personal Negative ID Task', '',
            3, '2026-12-05', 'You', -9001, 'active', 0, '2026-12-01T10:00:00Z', '2026-12-01T10:00:00Z'
        )
        """
    )
    # Update belonging to unmapped user (must be skipped)
    conn.execute(
        """
        INSERT INTO updates (
            id, user_id, group_id, group_title, section, tag, kind, subject, title, summary,
            urgency, sender_name, primary_msg_id, msg_timestamp, created_at
        ) VALUES (
            201, 2, NULL, '', 'academic', 'INFO', 'info', 'General', 'Unmapped Row', 'Should skip',
            2, 'Ghost', 999, '2026-12-01T10:00:00Z', '2026-12-01T10:00:00Z'
        )
        """
    )
    if include_conflict:
        # Different legacy row id colliding on (user_id=1, group_id=10, primary_msg_id=501)
        conn.execute(
            """
            INSERT INTO updates (
                id, user_id, group_id, group_title, section, tag, kind, subject, title, summary,
                urgency, sender_name, primary_msg_id, msg_timestamp, created_at
            ) VALUES (
                104, 1, 10, 'FOD Group', 'academic', 'JURY', 'deadline', 'Jury', 'Duplicate Msg Conflict', 'Clash',
                3, 'Ananya', 501, '2026-12-01T10:00:00Z', '2026-12-01T10:00:00Z'
            )
            """
        )

    conn.execute("INSERT INTO user_state (user_id, key, value) VALUES (1, 'last_visit_at', '2026-12-01T08:00:00Z')")
    conn.execute("INSERT INTO user_api_usage (user_id, date_utc, requests_count, messages_processed) VALUES (1, '2026-12-01', 12, 44)")
    conn.commit()
    conn.close()


def _make_fake_supabase_transport(admin_url: str) -> tuple[httpx.MockTransport, dict[str, Any]]:
    state: dict[str, Any] = {"create_calls": [], "recover_calls": [], "users_by_email": {}}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path == "/auth/v1/admin/users":
            body = json.loads(request.content.decode("utf-8"))
            assert "password" not in body  # Never set or import passwords!
            state["create_calls"].append(body)
            email = body["email"].lower()
            if email in state["users_by_email"]:
                return httpx.Response(422, json={"msg": "User already registered"})
            uid = str(uuid.uuid4())
            with psycopg.connect(admin_url) as conn:
                with conn.transaction():
                    conn.execute("INSERT INTO auth.users (id, email) VALUES (%s::uuid, %s)", (uid, email))
            state["users_by_email"][email] = uid
            return httpx.Response(201, json={"id": uid, "email": email})

        if request.method == "GET" and path == "/auth/v1/admin/users":
            users = [{"id": uid, "email": em} for em, uid in state["users_by_email"].items()]
            return httpx.Response(200, json={"users": users})

        if request.method == "POST" and path == "/auth/v1/recover":
            body = json.loads(request.content.decode("utf-8"))
            state["recover_calls"].append({"email": body["email"], "query": request.url.query.decode("utf-8")})
            return httpx.Response(200, json={})

        return httpx.Response(404, json={"error": "unexpected"})

    return httpx.MockTransport(handler), state


def test_sqlite_migration_dry_run_apply_idempotent_and_verified(clean_pg: str, tmp_path: Path):
    sqlite_path = tmp_path / "legacy.db"
    mapping_path = tmp_path / "mapping.json"
    _build_legacy_sqlite(sqlite_path, include_conflict=False)
    mapping_path.write_text(json.dumps({"pri": "pri@campus.edu"}), encoding="utf-8")

    hash_before = hashlib.sha256(sqlite_path.read_bytes()).hexdigest()

    # 1. Default is dry-run: writes nothing to Postgres
    dry_report = run_migration(
        MigrationOptions(
            sqlite_path=sqlite_path,
            mapping_path=mapping_path,
            apply=False,
            old_encryption_key=OLD_KEY,
            new_encryption_key=NEW_KEY,
        )
    )
    assert dry_report["ok"] is True
    assert dry_report["mode"] == "dry-run"
    assert dry_report["sqlite_untouched"] is True
    assert len(dry_report["skipped_users"]) == 1
    assert dry_report["skipped_users"][0]["identifier"] == "unmapped_user"
    assert dry_report["migrated_users"][0]["counts"]["personal_todos_converted"] == 1

    with psycopg.connect(clean_pg) as conn:
        assert conn.execute("SELECT count(*) FROM public.profiles").fetchone()[0] == 0

    # 2. --apply writes cleanly, sends 1 recovery email, re-encrypts secrets, converts types
    transport, auth_state = _make_fake_supabase_transport(clean_pg)
    http_client = httpx.Client(transport=transport)
    apply_report = run_migration(
        MigrationOptions(
            sqlite_path=sqlite_path,
            mapping_path=mapping_path,
            apply=True,
            target_db_url=clean_pg,
            supabase_url=TEST_SUPABASE_URL,
            service_role_key="sb_secret_test",
            old_encryption_key=OLD_KEY,
            new_encryption_key=NEW_KEY,
            redirect_to="https://gist-steel.vercel.app/reset-password",
            http_client=http_client,
        )
    )
    assert apply_report["ok"] is True
    assert apply_report["sqlite_untouched"] is True
    assert hashlib.sha256(sqlite_path.read_bytes()).hexdigest() == hash_before
    assert len(auth_state["create_calls"]) == 1
    assert len(auth_state["recover_calls"]) == 1
    assert "redirect_to=https" in auth_state["recover_calls"][0]["query"]

    u_rep = apply_report["migrated_users"][0]
    assert u_rep["verified"] is True
    assert u_rep["checksums"]["sqlite"] == u_rep["checksums"]["postgres"]
    assert u_rep["flags_preserved"] == {"dismissed": True, "edited": True, "personal_source": True}

    uid = u_rep["supabase_user_id"]
    with psycopg.connect(clean_pg) as conn:
        # Unmapped user was NOT migrated
        assert conn.execute("SELECT count(*) FROM public.profiles").fetchone()[0] == 1
        # Profile has legacy_id and converted created_at UTC (14:30 IST -> 09:00 UTC)
        prof = conn.execute("SELECT legacy_id, created_at FROM public.profiles WHERE id = %s::uuid", (uid,)).fetchone()
        assert prof[0] == 1
        assert prof[1].astimezone(timezone.utc) == datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)

        # Secrets re-encrypted under NEW_KEY (NOT readable by OLD_KEY)
        gem_enc = conn.execute("SELECT gemini_api_key_enc FROM public.user_secrets WHERE user_id = %s::uuid", (uid,)).fetchone()[0]
        tg_hash_enc, tg_sess_enc = conn.execute(
            "SELECT telegram_api_hash_enc, telegram_session_string_enc FROM public.telegram_connections WHERE user_id = %s::uuid",
            (uid,),
        ).fetchone()
        assert SecretBox(NEW_KEY).decrypt(gem_enc) == "AIza-legacy-gemini-key"
        assert SecretBox(OLD_KEY).decrypt(gem_enc) == ""
        assert SecretBox(NEW_KEY).decrypt(tg_hash_enc) == "tg-hash-plaintext"
        assert SecretBox(NEW_KEY).decrypt(tg_sess_enc) == "tg-session-plaintext"

        # Personal todo converted to source='personal' with primary_msg_id=NULL
        pers = conn.execute(
            "SELECT source, is_personal, primary_msg_id, legacy_id FROM public.updates WHERE user_id = %s::uuid AND legacy_id = 103",
            (uid,),
        ).fetchone()
        assert pers == ("personal", True, None, 103)

        # Legacy event_date -> due_date + edited/history jsonb preserved
        jury = conn.execute(
            "SELECT due_date::text, edited_by_user, history, msg_timestamp FROM public.updates WHERE user_id = %s::uuid AND legacy_id = 101",
            (uid,),
        ).fetchone()
        assert jury[0] == "2026-12-10"
        assert jury[1] is True
        assert jury[2] == [{"note": "shifted"}]
        assert jury[3].astimezone(timezone.utc) == datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)

        # Dismissed flag preserved
        dism = conn.execute(
            "SELECT dismissed_at FROM public.updates WHERE user_id = %s::uuid AND legacy_id = 102",
            (uid,),
        ).fetchone()
        assert dism[0] is not None

        # Never imported scrypt password hash anywhere
        all_text = json.dumps(
            conn.execute("SELECT row_to_json(p) FROM public.profiles p").fetchall(),
            default=str,
        )
        assert "scrypt$" not in all_text

    # 3. Idempotent rerun: second --apply creates no duplicates and triggers no second recovery email
    rerun_report = run_migration(
        MigrationOptions(
            sqlite_path=sqlite_path,
            mapping_path=mapping_path,
            apply=True,
            target_db_url=clean_pg,
            supabase_url=TEST_SUPABASE_URL,
            service_role_key="sb_secret_test",
            old_encryption_key=OLD_KEY,
            new_encryption_key=NEW_KEY,
            http_client=http_client,
        )
    )
    assert rerun_report["ok"] is True
    assert len(auth_state["create_calls"]) == 1
    assert len(auth_state["recover_calls"]) == 1
    with psycopg.connect(clean_pg) as conn:
        assert conn.execute("SELECT count(*) FROM public.updates WHERE user_id = %s::uuid", (uid,)).fetchone()[0] == 3


def test_sqlite_migration_reports_unique_constraint_violations(clean_pg: str, tmp_path: Path):
    sqlite_path = tmp_path / "dirty.db"
    mapping_path = tmp_path / "mapping.json"
    _build_legacy_sqlite(sqlite_path, include_conflict=True)
    mapping_path.write_text(json.dumps({"pri": "conflict@campus.edu"}), encoding="utf-8")

    # Dry-run surfaces collision cleanly
    dry = run_migration(
        MigrationOptions(
            sqlite_path=sqlite_path,
            mapping_path=mapping_path,
            apply=False,
            old_encryption_key=OLD_KEY,
            new_encryption_key=NEW_KEY,
        )
    )
    assert dry["ok"] is False
    assert len(dry["constraint_violations"]) == 1
    assert dry["constraint_violations"][0]["primary_msg_id"] == 501

    # Apply ALSO catches & reports the unique violation instead of silently hiding it
    transport, _ = _make_fake_supabase_transport(clean_pg)
    apply_res = run_migration(
        MigrationOptions(
            sqlite_path=sqlite_path,
            mapping_path=mapping_path,
            apply=True,
            target_db_url=clean_pg,
            supabase_url=TEST_SUPABASE_URL,
            service_role_key="sb_secret_test",
            old_encryption_key=OLD_KEY,
            new_encryption_key=NEW_KEY,
            http_client=httpx.Client(transport=transport),
        )
    )
    assert apply_res["ok"] is False
    assert len(apply_res["constraint_violations"]) == 1
    assert apply_res["migrated_users"][0]["verified"] is False
