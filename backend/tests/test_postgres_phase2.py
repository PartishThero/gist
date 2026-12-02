"""Phase 2 tests: psycopg v3 pool, Supavisor safety, SQL/Python parity, RLS, concurrency, and /api/bootstrap."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import psycopg
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.database import (
    Database,
    compute_archive_prompt,
    compute_lifecycle,
    compute_urgency_metrics,
)
from backend.app.main import create_app, require_authenticated_user
from backend.app.security import SecretBox

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MIGRATION_PATH = PROJECT_ROOT / "supabase" / "migrations" / "20261202064000_init_schema.sql"
TEST_FERNET_KEY = Fernet.generate_key().decode("ascii")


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


def _run_psql(conn_url: str, sql: str) -> subprocess.CompletedProcess[str]:
    psql_bin = _find_pg_bin("psql")
    assert psql_bin is not None
    return subprocess.run(
        [psql_bin, conn_url, "-v", "ON_ERROR_STOP=1", "-q", "-X", "-t", "-A", "-c", sql],
        capture_output=True,
        text=True,
        check=False,
    )


def _run_psql_file(conn_url: str, file_path: Path) -> subprocess.CompletedProcess[str]:
    psql_bin = _find_pg_bin("psql")
    assert psql_bin is not None
    return subprocess.run(
        [psql_bin, conn_url, "-v", "ON_ERROR_STOP=1", "-X", "-f", str(file_path)],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture(scope="module")
def pg_urls(tmp_path_factory: pytest.TempPathFactory):
    """Start one local PostgreSQL cluster for Phase 2 tests and apply Phase 1 migration."""
    env_admin = os.getenv("TEST_ADMIN_DATABASE_URL", "").strip()
    env_backend = os.getenv("TEST_BACKEND_DATABASE_URL", "").strip()
    if env_admin and env_backend:
        mig_res = _run_psql_file(env_admin, MIGRATION_PATH)
        assert mig_res.returncode == 0, mig_res.stderr
        yield {"admin": env_admin, "backend": env_backend}
        return

    initdb_bin = _find_pg_bin("initdb")
    pg_ctl_bin = _find_pg_bin("pg_ctl")
    psql_bin = _find_pg_bin("psql")
    if not (initdb_bin and pg_ctl_bin and psql_bin):
        pytest.skip("PostgreSQL binaries (initdb, pg_ctl, psql) not available")

    tmp_dir = tmp_path_factory.mktemp("pg_phase2")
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
        log_text = (tmp_dir / "pg.log").read_text() if (tmp_dir / "pg.log").exists() else ""
        raise RuntimeError(f"pg_ctl start failed: {start_res.stderr}\n{log_text}")

    admin_url = f"postgresql://postgres@127.0.0.1:{port}/postgres"
    parsed = urlparse(admin_url)
    backend_url = f"postgresql://app_backend@{parsed.hostname}:{parsed.port}/postgres"

    try:
        bootstrap_sql = """
        CREATE SCHEMA IF NOT EXISTS auth;
        CREATE TABLE IF NOT EXISTS auth.users (
            id uuid PRIMARY KEY,
            email text UNIQUE NOT NULL
        );
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                CREATE ROLE anon NOLOGIN NOINHERIT;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                CREATE ROLE authenticated NOLOGIN NOINHERIT;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
                CREATE ROLE service_role NOLOGIN BYPASSRLS NOINHERIT;
            END IF;
        END
        $$;
        """
        boot_res = _run_psql(admin_url, bootstrap_sql)
        assert boot_res.returncode == 0, boot_res.stderr
        mig_res = _run_psql_file(admin_url, MIGRATION_PATH)
        assert mig_res.returncode == 0, mig_res.stderr
        yield {"admin": admin_url, "backend": backend_url}
    finally:
        subprocess.run(
            [pg_ctl_bin, "-D", str(data_dir), "stop", "-m", "immediate"],
            check=False,
            capture_output=True,
        )


@pytest.fixture()
def clean_pg(pg_urls: dict[str, str]):
    """Reset all application tables between tests while reusing the module Postgres cluster."""
    with psycopg.connect(pg_urls["admin"]) as conn:
        with conn.transaction():
            conn.execute("TRUNCATE TABLE auth.users, public.sync_leases, public.rate_limits CASCADE")
    return pg_urls


def _seed_user(admin_url: str, email: str, *, timezone_name: str = "Asia/Kolkata") -> str:
    uid = str(uuid.uuid4())
    with psycopg.connect(admin_url) as conn:
        with conn.transaction():
            conn.execute(
                "INSERT INTO auth.users (id, email) VALUES (%s::uuid, %s)",
                (uid, email),
            )
            conn.execute(
                """
                INSERT INTO public.profiles (id, email, display_name, timezone)
                VALUES (%s::uuid, %s, %s, %s)
                """,
                (uid, email, email.split("@")[0].title(), timezone_name),
            )
    return uid


def _make_settings(backend_dsn: str, **overrides: Any) -> Settings:
    params: dict[str, Any] = {
        "database_url_backend": backend_dsn,
        "app_encryption_key": TEST_FERNET_KEY,
        "timezone": "Asia/Kolkata",
        "group_title": "Test Workspace",
        "db_pool_min": 1,
        "db_pool_max": 6,
    }
    params.update(overrides)
    return Settings(**params)


def test_app_factory_has_zero_import_side_effects_and_health_checks(
    clean_pg: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Importing backend.app.main & instantiating create_app opens zero pools and writes zero files
    monkeypatch.chdir(tmp_path)
    app = create_app(_make_settings(clean_pg["backend"]))
    assert app.state.db._pool is None
    assert not (tmp_path / ".secret.key").exists()
    assert not list(tmp_path.glob("*.db"))

    # Inside TestClient lifespan, pool opens with prepare_threshold=None and /api/health returns 200
    with TestClient(app) as client:
        assert app.state.db._pool is not None
        with app.state.db._pool.connection() as conn:
            assert conn.prepare_threshold is None
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json() == {"ok": True, "db": "ok"}

    # Leaving lifespan closes pool cleanly
    assert app.state.db._pool is None

    # Unconfigured database returns 503
    unconfigured = create_app(_make_settings(""))
    with TestClient(unconfigured) as client:
        res = client.get("/api/health")
        assert res.status_code == 503
        assert res.json() == {"ok": False, "db": "unconfigured"}

    # Unreachable database returns 503 and never leaks DSN/secrets
    secret_dsn = "postgresql://app_backend:supersecretpw123@127.0.0.1:1/postgres"
    bad_app = create_app(_make_settings(secret_dsn))
    with TestClient(bad_app) as client:
        res = client.get("/api/health")
        assert res.status_code == 503
        assert res.json()["ok"] is False
        assert "supersecretpw123" not in res.text


def test_secret_box_env_only_and_key_rotation(tmp_path: Path):
    # Empty key raises RuntimeError and never falls back to creating .secret.key
    empty_box = SecretBox("")
    with pytest.raises(RuntimeError, match="APP_ENCRYPTION_KEY"):
        empty_box.encrypt("gemini-secret")
    assert not (tmp_path / ".secret.key").exists()

    old_key = Fernet.generate_key().decode("ascii")
    new_key = Fernet.generate_key().decode("ascii")
    old_box = SecretBox(old_key)
    legacy_token = old_box.encrypt("tg-session-value")

    rotating_box = SecretBox(new_key, old_env_key=old_key)
    assert rotating_box.decrypt(legacy_token) == "tg-session-value"
    rotated_token = rotating_box.rotate(legacy_token)

    new_only_box = SecretBox(new_key)
    assert new_only_box.decrypt(rotated_token) == "tg-session-value"


def test_postgres_sort_order_and_pinned_within_bucket(clean_pg: dict[str, str]):
    uid = _seed_user(clean_pg["admin"], "sort@campus.edu")
    now_utc = datetime(2026, 12, 1, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(timezone.utc)

    with Database(clean_pg["backend"]) as db:
        db.upsert_update(
            {
                "section": "academic",
                "kind": "deadline",
                "subject": "DBMS",
                "title": "Overdue deadline",
                "summary": "Late",
                "urgency": 3,
                "due_date": "2026-11-30",
                "sender_name": "Prof",
                "primary_msg_id": 1,
                "status": "active",
                "msg_timestamp": now_utc,
            },
            user_id=uid,
        )
        db.upsert_update(
            {
                "section": "academic",
                "kind": "deadline",
                "subject": "Forms",
                "title": "Today normal",
                "summary": "Due today",
                "urgency": 3,
                "due_date": "2026-12-01",
                "due_time": "18:00",
                "sender_name": "CR",
                "primary_msg_id": 2,
                "status": "active",
                "msg_timestamp": now_utc,
            },
            user_id=uid,
        )
        today_pinned_id = db.upsert_update(
            {
                "section": "academic",
                "kind": "deadline",
                "subject": "Jury",
                "title": "Today pinned",
                "summary": "Pinned due today",
                "urgency": 4,
                "due_date": "2026-12-01",
                "due_time": "20:00",
                "sender_name": "Prof",
                "primary_msg_id": 3,
                "status": "pinned",
                "msg_timestamp": now_utc,
            },
            user_id=uid,
        )
        db.upsert_update(
            {
                "section": "academic",
                "kind": "deadline",
                "subject": "Studio",
                "title": "Later deadline",
                "summary": "Next month",
                "urgency": 4,
                "due_date": "2026-12-20",
                "sender_name": "Prof",
                "primary_msg_id": 4,
                "status": "active",
                "msg_timestamp": now_utc,
            },
            user_id=uid,
        )
        undated_pinned_id = db.upsert_update(
            {
                "section": "academic",
                "kind": "info",
                "subject": "Notes",
                "title": "Undated pinned note",
                "summary": "Always handy",
                "urgency": 2,
                "sender_name": "CR",
                "primary_msg_id": 5,
                "status": "pinned",
                "msg_timestamp": now_utc,
            },
            user_id=uid,
        )
        db.upsert_update(
            {
                "section": "academic",
                "kind": "info",
                "subject": "Notes",
                "title": "Undated normal note",
                "summary": "Reference link",
                "urgency": 2,
                "sender_name": "CR",
                "primary_msg_id": 6,
                "status": "active",
                "msg_timestamp": now_utc,
            },
            user_id=uid,
        )

        rows = db.list_updates(section="academic", include_past=True, tz_name="Asia/Kolkata", now_utc=now_utc, user_id=uid)
        titles = [r["title"] for r in rows]
        assert titles.index("Overdue deadline") < titles.index("Today pinned")
        assert titles.index("Today pinned") < titles.index("Today normal")
        assert titles.index("Today normal") < titles.index("Later deadline")
        assert titles.index("Later deadline") < titles.index("Undated pinned note")
        assert titles.index("Undated pinned note") < titles.index("Undated normal note")
        assert today_pinned_id is not None and undated_pinned_id is not None


def test_postgres_supersede_soft_delete_and_user_edit_protection(clean_pg: dict[str, str]):
    uid = _seed_user(clean_pg["admin"], "supersede@campus.edu")
    with Database(clean_pg["backend"]) as db:
        group = db.add_manual_group(uid, "-100444", "Design Studio")
        gid = group["id"]
        target_id = db.upsert_update(
            {
                "section": "academic",
                "kind": "deadline",
                "subject": "Jury",
                "title": "Submit A3 Sheets",
                "summary": "Due Dec 3",
                "urgency": 4,
                "due_date": "2026-12-03",
                "sender_name": "CR",
                "primary_msg_id": 500,
                "msg_timestamp": "2026-12-01T06:00:00Z",
            },
            user_id=uid,
            group_id=gid,
            group_title="Design Studio",
        )
        assert target_id is not None

        # Auto-supersede on unedited item appends history
        sup1 = db.apply_supersede(
            target_id,
            {"due_date": "2026-12-05", "summary": "Extended to Dec 5"},
            source_msg_id=505,
            change_note="Extended to Dec 5",
            user_id=uid,
        )
        assert sup1 is not None
        assert sup1["due_date"] == "2026-12-05"
        assert len(sup1["history"]) == 1
        assert sup1["suggested_change"] is None

        # Mark edited_by_user=True via edit_update -> future supersede becomes suggested_change
        edited = db.edit_update(target_id, {"due_date": "2026-12-06"}, user_id=uid)
        assert edited is not None and edited["edited_by_user"] is True

        # Re-upserting same message NEVER overwrites user edit
        assert (
            db.upsert_update(
                {
                    "section": "academic",
                    "kind": "deadline",
                    "subject": "Jury",
                    "title": "Overwritten by sync",
                    "summary": "Should not apply",
                    "urgency": 2,
                    "due_date": "2026-12-03",
                    "sender_name": "CR",
                    "primary_msg_id": 500,
                    "msg_timestamp": "2026-12-01T06:00:00Z",
                },
                user_id=uid,
                group_id=gid,
                group_title="Design Studio",
            )
            is None
        )

        sup2 = db.apply_supersede(
            target_id,
            {"due_date": "2026-12-08", "summary": "Actually Dec 8"},
            source_msg_id=510,
            change_note="CR moved again to Dec 8",
            user_id=uid,
        )
        assert sup2 is not None
        assert sup2["due_date"] == "2026-12-06"
        assert sup2["suggested_change"] is not None
        assert sup2["suggested_change"]["due_date"] == "2026-12-08"

        accepted = db.accept_suggested_change(target_id, user_id=uid)
        assert accepted is not None
        assert accepted["due_date"] == "2026-12-08"
        assert accepted["suggested_change"] is None
        assert len(accepted["history"]) == 2

        # Dismissed item cannot be resurrected by upsert_update until explicitly restored
        assert db.dismiss_update(target_id, user_id=uid) is True
        assert db.list_updates(include_past=True, user_id=uid) == []
        assert (
            db.upsert_update(
                {
                    "section": "academic",
                    "kind": "deadline",
                    "subject": "Jury",
                    "title": "Zombie",
                    "summary": "Resurrect?",
                    "urgency": 4,
                    "due_date": "2026-12-03",
                    "sender_name": "CR",
                    "primary_msg_id": 500,
                    "msg_timestamp": "2026-12-01T06:00:00Z",
                },
                user_id=uid,
                group_id=gid,
                group_title="Design Studio",
            )
            is None
        )
        assert db.list_updates(include_past=True, user_id=uid) == []
        restored = db.restore_update(target_id, user_id=uid)
        assert restored is not None and restored["title"] == "Submit A3 Sheets"


def test_concurrent_upsert_update_never_overwrites_edited_or_dismissed(clean_pg: dict[str, str]):
    uid = _seed_user(clean_pg["admin"], "concurrency@campus.edu")
    with Database(clean_pg["backend"], min_size=2, max_size=8) as db:
        gid = db.add_manual_group(uid, "-100555", "Concurrent Group")["id"]

        id_fresh = db.upsert_update(
            {
                "section": "academic",
                "kind": "deadline",
                "subject": "Studio",
                "title": "Initial Title",
                "summary": "v1",
                "urgency": 3,
                "due_date": "2026-12-10",
                "sender_name": "CR",
                "primary_msg_id": 501,
                "msg_timestamp": "2026-12-01T06:00:00Z",
            },
            user_id=uid,
            group_id=gid,
            group_title="Concurrent Group",
        )
        id_edited = db.upsert_update(
            {
                "section": "academic",
                "kind": "deadline",
                "subject": "Studio",
                "title": "Original Edited",
                "summary": "v1",
                "urgency": 3,
                "due_date": "2026-12-10",
                "sender_name": "CR",
                "primary_msg_id": 502,
                "msg_timestamp": "2026-12-01T06:00:00Z",
            },
            user_id=uid,
            group_id=gid,
            group_title="Concurrent Group",
        )
        id_dismissed = db.upsert_update(
            {
                "section": "academic",
                "kind": "deadline",
                "subject": "Studio",
                "title": "Will Be Dismissed",
                "summary": "v1",
                "urgency": 3,
                "due_date": "2026-12-10",
                "sender_name": "CR",
                "primary_msg_id": 503,
                "msg_timestamp": "2026-12-01T06:00:00Z",
            },
            user_id=uid,
            group_id=gid,
            group_title="Concurrent Group",
        )
        assert id_fresh and id_edited and id_dismissed

        db.edit_update(id_edited, {"title": "User Custom Title", "due_date": "2026-12-12"}, user_id=uid)
        db.dismiss_update(id_dismissed, user_id=uid)

        barrier = Barrier(6)

        def _worker(msg_id: int, suffix: str) -> str | None:
            barrier.wait(timeout=5)
            return db.upsert_update(
                {
                    "section": "academic",
                    "kind": "deadline",
                    "subject": "Studio",
                    "title": f"Concurrent {msg_id} {suffix}",
                    "summary": "Synced concurrently",
                    "urgency": 4,
                    "due_date": "2026-12-20",
                    "sender_name": "Sync",
                    "primary_msg_id": msg_id,
                    "msg_timestamp": "2026-12-01T06:00:00Z",
                },
                user_id=uid,
                group_id=gid,
                group_title="Concurrent Group",
            )

        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [
                pool.submit(_worker, 502, "A"),
                pool.submit(_worker, 502, "B"),
                pool.submit(_worker, 503, "A"),
                pool.submit(_worker, 503, "B"),
                pool.submit(_worker, 504, "A"),
                pool.submit(_worker, 504, "B"),
            ]
            results = [f.result(timeout=10) for f in futures]

        # Edited (502) and dismissed (503) never updated or resurrected
        assert results[0] is None and results[1] is None
        assert results[2] is None and results[3] is None
        # Brand new item (504) raced concurrently -> one row exists cleanly, zero duplicates
        rows = db.list_updates(include_past=True, user_id=uid)
        by_msg = {r["primary_msg_id"]: r for r in rows}
        assert set(by_msg.keys()) == {501, 502, 504}
        assert by_msg[502]["title"] == "User Custom Title"
        assert by_msg[502]["due_date"] == "2026-12-12"
        assert len([r for r in rows if r["primary_msg_id"] == 504]) == 1


def test_postgres_personal_todo_manual_reorder_and_bulk_dismiss_undo(clean_pg: dict[str, str]):
    uid = _seed_user(clean_pg["admin"], "planner@campus.edu")
    app = create_app(_make_settings(clean_pg["backend"]))
    app.dependency_overrides[require_authenticated_user] = lambda: {
        "id": uid,
        "email": "planner@campus.edu",
        "display_name": "Planner",
    }

    now_ist = datetime.now(ZoneInfo("Asia/Kolkata"))
    d_old = (now_ist - timedelta(days=20)).date().isoformat()
    d_recent = (now_ist - timedelta(days=2)).date().isoformat()

    with TestClient(app) as client:
        # Personal todo uses source='personal' and primary_msg_id=None
        p1 = client.post(
            "/api/updates/personal",
            json={"title": "Buy foam board", "due_date": now_ist.date().isoformat(), "section": "academic"},
        )
        assert p1.status_code == 200
        item1 = p1.json()["item"]
        assert item1["is_personal"] is True
        assert item1["primary_msg_id"] is None

        with psycopg.connect(clean_pg["admin"]) as conn:
            src_row = conn.execute(
                "SELECT source, primary_msg_id FROM public.updates WHERE id = %s::uuid",
                (item1["id"],),
            ).fetchone()
            assert src_row == ("personal", None)

        p2 = client.post(
            "/api/updates/personal",
            json={"title": "Print studio portfolio", "due_date": now_ist.date().isoformat(), "section": "academic"},
        )
        assert p2.status_code == 200
        item2 = p2.json()["item"]

        # Manual reorder
        reord = client.post("/api/updates/reorder", json={"ordered_ids": [item2["id"], item1["id"]]})
        assert reord.status_code == 200 and reord.json()["updated"] == 2
        listed = client.get("/api/updates", params={"section": "academic"}).json()["items"]
        pos = {r["id"]: i for i, r in enumerate(listed)}
        assert pos[item2["id"]] < pos[item1["id"]]

        # Overdue ordering: freshest overdue first + bulk dismiss >14d + restore-many
        db: Database = app.state.db
        old_id = db.upsert_update(
            {
                "section": "academic",
                "kind": "deadline",
                "subject": "Lab",
                "title": "Very Old Overdue",
                "summary": "20d ago",
                "urgency": 5,
                "due_date": d_old,
                "sender_name": "Prof",
                "primary_msg_id": 601,
                "msg_timestamp": (now_ist - timedelta(days=21)).astimezone(timezone.utc),
            },
            user_id=uid,
        )
        recent_id = db.upsert_update(
            {
                "section": "academic",
                "kind": "deadline",
                "subject": "Lab",
                "title": "Recent Overdue",
                "summary": "2d ago",
                "urgency": 4,
                "due_date": d_recent,
                "sender_name": "Prof",
                "primary_msg_id": 602,
                "msg_timestamp": (now_ist - timedelta(days=3)).astimezone(timezone.utc),
            },
            user_id=uid,
        )
        overdue = [
            r
            for r in client.get("/api/updates", params={"section": "academic"}).json()["items"]
            if r["lifecycle"] == "overdue"
        ]
        assert [r["id"] for r in overdue[:2]] == [recent_id, old_id]

        dismissed = client.post("/api/updates/dismiss-old-overdue", params={"section": "academic", "days": 14})
        assert dismissed.status_code == 200
        assert dismissed.json()["cleared_ids"] == [old_id]

        restored = client.post("/api/updates/restore-many", json={"ids": [old_id]})
        assert restored.status_code == 200 and restored.json()["restored"] == 1
        after_ids = {r["id"] for r in client.get("/api/updates", params={"section": "academic"}).json()["items"]}
        assert old_id in after_ids

        # Single delete + restore + clear-past
        assert client.delete(f"/api/updates/{item1['id']}").status_code == 200
        assert client.post(f"/api/updates/{item1['id']}/restore").status_code == 200


def test_postgres_calendar_dots_match_active_section_rows(clean_pg: dict[str, str]):
    uid = _seed_user(clean_pg["admin"], "cal@campus.edu")
    app = create_app(_make_settings(clean_pg["backend"]))
    app.dependency_overrides[require_authenticated_user] = lambda: {"id": uid, "email": "cal@campus.edu"}
    now_utc = datetime.now(timezone.utc)
    d1 = (now_utc + timedelta(days=2)).astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()
    d2 = (now_utc + timedelta(days=5)).astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()

    with TestClient(app) as client:
        db: Database = app.state.db
        db.upsert_update(
            {
                "section": "academic",
                "kind": "deadline",
                "subject": "Jury",
                "title": "Academic Jury",
                "summary": "Jury",
                "urgency": 5,
                "due_date": d1,
                "sender_name": "CR",
                "primary_msg_id": 11,
                "msg_timestamp": now_utc,
            },
            user_id=uid,
        )
        db.upsert_update(
            {
                "section": "events",
                "kind": "event",
                "subject": "Events",
                "title": "Sports League",
                "summary": "Sports",
                "urgency": 3,
                "due_date": d2,
                "sender_name": "Club",
                "primary_msg_id": 12,
                "msg_timestamp": now_utc,
            },
            user_id=uid,
        )

        for sec in ["academic", "events", "lost_found", "all"]:
            cnt = client.get("/api/counts", params={"section": sec}).json()
            for date_key in cnt["date_meta"]:
                rows = client.get("/api/updates", params={"section": sec, "date": date_key, "include_past": "true"}).json()
                assert rows["total"] >= 1
        assert d2 not in client.get("/api/counts", params={"section": "academic"}).json()["date_meta"]
        assert d1 not in client.get("/api/counts", params={"section": "events"}).json()["date_meta"]


def test_multi_user_rls_isolation_even_without_where_user_id(clean_pg: dict[str, str]):
    alice_id = _seed_user(clean_pg["admin"], "alice@campus.edu")
    bob_id = _seed_user(clean_pg["admin"], "bob@campus.edu")

    with Database(clean_pg["backend"]) as db:
        alice_group = db.add_manual_group(alice_id, "-100111", "Alice Group")
        bob_group = db.add_manual_group(bob_id, "-100222", "Bob Group")
        box = SecretBox(TEST_FERNET_KEY)
        db.update_user_gemini_key(alice_id, box.encrypt("AIza-ALICE-SECRET-1234"), "AIza••••1234")
        db.update_user_gemini_key(bob_id, box.encrypt("AIza-BOB-SECRET-5678"), "AIza••••5678")

        alice_update_id = db.upsert_update(
            {
                "section": "academic",
                "kind": "deadline",
                "subject": "Design",
                "title": "Alice Jury",
                "summary": "Only Alice",
                "urgency": 4,
                "due_date": "2026-12-10",
                "sender_name": "CR",
                "primary_msg_id": 1001,
                "msg_timestamp": "2026-12-01T06:00:00Z",
            },
            user_id=alice_id,
            group_id=alice_group["id"],
            group_title="Alice Group",
        )
        bob_update_id = db.upsert_update(
            {
                "section": "academic",
                "kind": "deadline",
                "subject": "CS",
                "title": "Bob Exam",
                "summary": "Only Bob",
                "urgency": 5,
                "due_date": "2026-12-10",
                "sender_name": "Prof",
                "primary_msg_id": 2001,
                "msg_timestamp": "2026-12-01T06:00:00Z",
            },
            user_id=bob_id,
            group_id=bob_group["id"],
            group_title="Bob Group",
        )
        assert alice_update_id and bob_update_id

        # RLS defense-in-depth: forgotten WHERE clause under app.user_id = alice_id NEVER returns Bob rows
        with db.user_transaction(alice_id) as conn:
            all_visible_updates = conn.execute("SELECT user_id::text, title FROM public.updates").fetchall()
            all_visible_groups = conn.execute("SELECT user_id::text, title FROM public.monitored_groups").fetchall()
            all_visible_secrets = conn.execute("SELECT user_id::text, gemini_key_hint FROM public.user_secrets").fetchall()

        assert [r["title"] for r in all_visible_updates] == ["Alice Jury"]
        assert [r["title"] for r in all_visible_groups] == ["Alice Group"]
        assert [r["gemini_key_hint"] for r in all_visible_secrets] == ["AIza••••1234"]

        # Unset app.user_id returns 0 rows cleanly without type errors
        with db._require_pool().connection() as conn:
            with conn.transaction():
                assert conn.execute("SELECT id FROM public.updates").fetchall() == []
                assert conn.execute("SELECT user_id FROM public.user_secrets").fetchall() == []

    # API routes enforce user isolation too
    current_user: dict[str, Any] = {"id": alice_id, "email": "alice@campus.edu"}
    app = create_app(_make_settings(clean_pg["backend"]))
    app.dependency_overrides[require_authenticated_user] = lambda: current_user
    with TestClient(app) as client:
        alice_items = client.get("/api/updates", params={"include_past": "true"}).json()["items"]
        assert [r["title"] for r in alice_items] == ["Alice Jury"]
        assert client.patch(f"/api/updates/{bob_update_id}", json={"status": "done"}).status_code == 404
        assert client.delete(f"/api/updates/{bob_update_id}").status_code == 404

        current_user["id"] = bob_id
        current_user["email"] = "bob@campus.edu"
        bob_items = client.get("/api/updates", params={"include_past": "true"}).json()["items"]
        assert [r["title"] for r in bob_items] == ["Bob Exam"]


@pytest.mark.parametrize(
    ("tz_name", "now_utc"),
    [
        # IST exact HH:MM (14:00:00) vs HH:MM+1 (14:01:00) boundary
        ("Asia/Kolkata", datetime(2026, 6, 15, 14, 0, tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(timezone.utc)),
        ("Asia/Kolkata", datetime(2026, 6, 15, 14, 1, tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(timezone.utc)),
        # UTC midnight rollover: 2026-06-15T01:30Z is 2026-06-14 21:30 EDT in New York vs 2026-06-15 07:00 in IST
        ("Asia/Kolkata", datetime(2026, 6, 15, 1, 30, tzinfo=timezone.utc)),
        ("America/New_York", datetime(2026, 6, 15, 1, 30, tzinfo=timezone.utc)),
        # America/New_York DST spring-forward day (2026-03-08) across 14:00 / 14:01 EDT
        ("America/New_York", datetime(2026, 3, 8, 14, 0, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)),
        ("America/New_York", datetime(2026, 3, 8, 14, 1, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)),
        # America/New_York EST winter midnight rollover + HH:MM+1
        ("America/New_York", datetime(2026, 12, 1, 2, 0, tzinfo=timezone.utc)),
    ],
)
def test_sql_python_lifecycle_and_urgency_parity_across_timezones(
    clean_pg: dict[str, str], tz_name: str, now_utc: datetime
):
    uid = _seed_user(clean_pg["admin"], f"parity-{tz_name.replace('/', '-')}@campus.edu", timezone_name=tz_name)
    now_local = now_utc.astimezone(ZoneInfo(tz_name))
    today_d = now_local.date()

    fixtures = [
        # Boundary item right at 14:00 local today (flips from today -> overdue at 14:01 local)
        {
            "section": "academic",
            "kind": "deadline",
            "subject": "Studio",
            "title": "Exact 14:00 cutoff",
            "summary": "Boundary test",
            "urgency": 4,
            "due_date": today_d.isoformat(),
            "due_time": "14:00",
            "status": "active",
            "primary_msg_id": 1,
            "msg_timestamp": now_utc - timedelta(hours=4),
        },
        # Event right at 14:00 local today (flips from today -> past at 14:01 local)
        {
            "section": "events",
            "kind": "event",
            "subject": "Talk",
            "title": "Design Talk 14:00",
            "summary": "Event boundary",
            "urgency": 3,
            "due_date": today_d.isoformat(),
            "due_time": "14:00",
            "status": "active",
            "primary_msg_id": 2,
            "msg_timestamp": now_utc - timedelta(hours=5),
        },
        # Tomorrow deadline
        {
            "section": "academic",
            "kind": "deadline",
            "subject": "Maths",
            "title": "Tomorrow Homework",
            "summary": "Tomorrow",
            "urgency": 3,
            "due_date": (today_d + timedelta(days=1)).isoformat(),
            "due_time": "16:00",
            "status": "active",
            "primary_msg_id": 3,
            "msg_timestamp": now_utc - timedelta(hours=6),
        },
        # This week (day +4) and later (day +12)
        {
            "section": "academic",
            "kind": "deadline",
            "subject": "Physics",
            "title": "Week Deadline",
            "summary": "+4d",
            "urgency": 5,
            "due_date": (today_d + timedelta(days=4)).isoformat(),
            "status": "active",
            "primary_msg_id": 4,
            "msg_timestamp": now_utc - timedelta(days=1),
        },
        {
            "section": "academic",
            "kind": "deadline",
            "subject": "History",
            "title": "Far Deadline",
            "summary": "+12d",
            "urgency": 5,
            "due_date": (today_d + timedelta(days=12)).isoformat(),
            "status": "active",
            "primary_msg_id": 5,
            "msg_timestamp": now_utc - timedelta(days=1),
        },
        # Recent overdue (-2d) vs old overdue (-10d)
        {
            "section": "academic",
            "kind": "deadline",
            "subject": "Lab",
            "title": "Recent Overdue",
            "summary": "-2d",
            "urgency": 3,
            "due_date": (today_d - timedelta(days=2)).isoformat(),
            "status": "active",
            "primary_msg_id": 6,
            "msg_timestamp": now_utc - timedelta(days=4),
        },
        {
            "section": "academic",
            "kind": "deadline",
            "subject": "Lab",
            "title": "Old Overdue Decay",
            "summary": "-10d",
            "urgency": 5,
            "due_date": (today_d - timedelta(days=10)).isoformat(),
            "status": "active",
            "primary_msg_id": 7,
            "msg_timestamp": now_utc - timedelta(days=12),
        },
        # Undated info: aged >=7d active -> past; pinned aged >=31d -> undated + archive_prompt=True
        {
            "section": "academic",
            "kind": "info",
            "subject": "Notes",
            "title": "Aged Info Past",
            "summary": "Old FYI",
            "urgency": 4,
            "status": "active",
            "primary_msg_id": 8,
            "msg_timestamp": now_utc - timedelta(days=8),
        },
        {
            "section": "academic",
            "kind": "info",
            "subject": "Notes",
            "title": "Old Pinned Info",
            "summary": "Pinned >30d",
            "urgency": 5,
            "status": "pinned",
            "primary_msg_id": 9,
            "msg_timestamp": now_utc - timedelta(days=32),
        },
        # Done deadline
        {
            "section": "lost_found",
            "kind": "info",
            "subject": "General",
            "title": "Found Water Bottle",
            "summary": "Claimed",
            "urgency": 4,
            "status": "done",
            "primary_msg_id": 10,
            "msg_timestamp": now_utc - timedelta(hours=2),
        },
    ]

    with Database(clean_pg["backend"]) as db:
        for f in fixtures:
            payload = dict(f)
            payload["msg_timestamp"] = payload["msg_timestamp"].isoformat()
            db.upsert_update(payload, user_id=uid)

        sql_rows = db.list_updates(
            include_past=True,
            tz_name=tz_name,
            now_utc=now_utc,
            info_archive_days=7,
            user_id=uid,
        )
        assert len(sql_rows) == len(fixtures)

        py_urgent = 0
        py_overdue = 0
        py_due_today = 0
        py_undated = 0
        for row in sql_rows:
            py_lc = compute_lifecycle(row, tz_name=tz_name, now_utc=now_utc, info_archive_days=7)
            py_eff, py_is_urg = compute_urgency_metrics(row, py_lc, tz_name=tz_name, now_utc=now_utc)
            py_arch = compute_archive_prompt(row, py_lc, tz_name=tz_name, now_utc=now_utc)
            assert row["lifecycle"] == py_lc, f"lifecycle mismatch on {row['title']} ({tz_name} @ {now_utc})"
            assert row["effective_urgency"] == py_eff, f"eff_urg mismatch on {row['title']}"
            assert row["is_urgent"] == py_is_urg, f"is_urgent mismatch on {row['title']}"
            assert row["archive_prompt"] == py_arch, f"archive_prompt mismatch on {row['title']}"

            if row["status"] != "done" and not row["acknowledged_at"] and py_lc != "past":
                if py_is_urg:
                    py_urgent += 1
                if py_lc == "overdue":
                    py_overdue += 1
                if py_lc == "today":
                    py_due_today += 1
                if py_lc == "undated":
                    py_undated += 1

        sql_counts = db.get_counts(section="all", tz_name=tz_name, now_utc=now_utc, info_archive_days=7, user_id=uid)
        assert sql_counts["urgent"] == py_urgent
        assert sql_counts["overdue"] == py_overdue
        assert sql_counts["due_today"] == py_due_today
        assert sql_counts["undated"] == py_undated


def test_bootstrap_endpoint_parity_and_constant_query_count(clean_pg: dict[str, str]):
    uid = _seed_user(clean_pg["admin"], "bootstrap@campus.edu")
    app = create_app(_make_settings(clean_pg["backend"]))
    app.dependency_overrides[require_authenticated_user] = lambda: {
        "id": uid,
        "email": "bootstrap@campus.edu",
        "display_name": "Boot",
    }

    now_utc = datetime.now(timezone.utc)
    due_d = (now_utc + timedelta(days=1)).astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()

    class _CountingConnProxy:
        def __init__(self, conn: Any, log: list[str]):
            self._conn = conn
            self._log = log

        def execute(self, query: Any, *args: Any, **kwargs: Any):
            self._log.append(" ".join(str(query).split()))
            return self._conn.execute(query, *args, **kwargs)

        def __getattr__(self, name: str) -> Any:
            return getattr(self._conn, name)

    with TestClient(app) as client:
        db: Database = app.state.db
        query_log: list[str] = []
        orig_user_tx = db.user_transaction

        @contextmanager
        def _instrumented_user_tx(user_id: str):
            with orig_user_tx(user_id) as conn:
                yield _CountingConnProxy(conn, query_log)

        db.user_transaction = _instrumented_user_tx  # type: ignore[method-assign]

        def _seed_groups_and_updates(start_idx: int, count_groups: int, updates_per_group: int) -> None:
            for g_i in range(start_idx, start_idx + count_groups):
                grp = db.add_manual_group(uid, f"-1009{g_i:02d}", f"Group {g_i}")
                for u_i in range(updates_per_group):
                    db.upsert_update(
                        {
                            "section": "academic" if (g_i + u_i) % 2 == 0 else "events",
                            "kind": "deadline",
                            "subject": f"Sub{g_i}",
                            "title": f"Task {g_i}-{u_i}",
                            "summary": "Seeded",
                            "urgency": 4,
                            "due_date": due_d,
                            "sender_name": "CR",
                            "primary_msg_id": (g_i + 1) * 100 + u_i,
                            "msg_timestamp": now_utc.isoformat(),
                        },
                        user_id=uid,
                        group_id=grp["id"],
                        group_title=grp["title"],
                    )

        # 2 groups, 4 updates
        _seed_groups_and_updates(0, 2, 2)

        boot_res = client.get("/api/bootstrap", params={"section": "academic", "include_past": "true"})
        assert boot_res.status_code == 200
        boot = boot_res.json()

        upd = client.get("/api/updates", params={"section": "academic", "include_past": "true"}).json()
        cnt = client.get("/api/counts", params={"section": "academic"}).json()
        st = client.get("/api/status").json()

        assert boot["ok"] is True
        assert boot["items"] == upd["items"]
        assert boot["total"] == upd["total"]
        assert boot["counts"] == cnt
        assert boot["status"] == st

        query_log.clear()
        assert client.get("/api/bootstrap", params={"section": "all"}).status_code == 200
        small_boot_queries = len(query_log)

        query_log.clear()
        small_groups = db.list_monitored_groups(uid)
        assert len(small_groups) == 2
        assert len(query_log) == 1  # single GROUP BY query (no N+1)

        # Scale up to 10 groups, 30 updates
        _seed_groups_and_updates(2, 8, 3)

        query_log.clear()
        assert client.get("/api/bootstrap", params={"section": "all"}).status_code == 200
        large_boot_queries = len(query_log)

        query_log.clear()
        large_groups = db.list_monitored_groups(uid)
        assert len(large_groups) == 10
        assert all(g["item_count"] >= 2 for g in large_groups)
        assert len(query_log) == 1  # still 1 query!

        assert small_boot_queries == large_boot_queries
        assert large_boot_queries <= 8
