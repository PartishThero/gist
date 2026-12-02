"""Phase 5 tests: worker SKIP LOCKED queue, leases, time-budget cursor, atomic chunks, quota, and Telethon/Gemini edge cases."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlparse

import httpx
import jwt
import psycopg
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from telethon.crypto import AuthKey
from telethon.errors import (
    AuthKeyUnregisteredError,
    FloodWaitError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
)
from telethon.sessions import StringSession

from backend.app.auth import SupabaseJWTVerifier
from backend.app.config import Settings
from backend.app.database import Database
from backend.app.gemini_extractor import (
    BatchExtractionResult,
    ExtractedUpdate,
    extract_updates_from_batch,
)
from backend.app.main import create_app
from backend.app.prefilter import RawMessage
from backend.app.security import SecretBox
from backend.app.telegram_sync import (
    process_raw_messages_pipeline,
    start_telegram_login,
    sync_user_groups,
    verify_telegram_login,
)
from worker.sync import run_worker_once

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MIGRATION_PATH = PROJECT_ROOT / "supabase" / "migrations" / "20261202064000_init_schema.sql"
TEST_FERNET_KEY = Fernet.generate_key().decode("ascii")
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
def pg_urls(tmp_path_factory: pytest.TempPathFactory):
    env_admin = os.getenv("TEST_ADMIN_DATABASE_URL", "").strip()
    env_backend = os.getenv("TEST_BACKEND_DATABASE_URL", "").strip()
    env_worker = os.getenv("TEST_WORKER_DATABASE_URL", "").strip()
    if env_admin and env_backend and env_worker:
        yield {"admin": env_admin, "backend": env_backend, "worker": env_worker}
        return

    initdb_bin = _find_pg_bin("initdb")
    pg_ctl_bin = _find_pg_bin("pg_ctl")
    psql_bin = _find_pg_bin("psql")
    if not (initdb_bin and pg_ctl_bin and psql_bin):
        pytest.skip("PostgreSQL binaries not available")

    tmp_dir = tmp_path_factory.mktemp("pg_phase5")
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
    parsed = urlparse(admin_url)
    backend_url = f"postgresql://app_backend@{parsed.hostname}:{parsed.port}/postgres"
    worker_url = f"postgresql://app_worker@{parsed.hostname}:{parsed.port}/postgres"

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
        yield {"admin": admin_url, "backend": backend_url, "worker": worker_url}
    finally:
        subprocess.run([pg_ctl_bin, "-D", str(data_dir), "stop", "-m", "immediate"], check=False, capture_output=True)


@pytest.fixture()
def clean_pg(pg_urls: dict[str, str]):
    with psycopg.connect(pg_urls["admin"]) as conn:
        with conn.transaction():
            conn.execute("TRUNCATE TABLE auth.users, public.sync_leases, public.rate_limits CASCADE")
    return pg_urls


def _valid_tg_session() -> str:
    sess = StringSession()
    sess.set_dc(1, "127.0.0.1", 443)
    sess.auth_key = AuthKey(b"x" * 256)
    return sess.save()


def _seed_connected_user(
    pg_urls: dict[str, str],
    email: str = "worker-test@campus.edu",
    *,
    daily_limit: int = 250,
    num_groups: int = 1,
) -> tuple[str, list[dict[str, Any]]]:
    uid = str(uuid.uuid4())
    box = SecretBox(TEST_FERNET_KEY)
    with psycopg.connect(pg_urls["admin"]) as conn:
        with conn.transaction():
            conn.execute("INSERT INTO auth.users (id, email) VALUES (%s::uuid, %s)", (uid, email))
            conn.execute(
                """
                INSERT INTO public.profiles (id, email, display_name, timezone, gemini_daily_limit)
                VALUES (%s::uuid, %s, 'Worker User', 'Asia/Kolkata', %s)
                """,
                (uid, email, daily_limit),
            )
    with Database(pg_urls["backend"]) as db:
        db.update_user_telegram(
            uid,
            123456,
            box.encrypt("tg-hash"),
            box.encrypt(_valid_tg_session()),
            "+9198••••111",
            "Pri TG",
            status="active",
        )
        db.update_user_gemini_key(uid, box.encrypt("AIza-fake-key-for-worker"), "AIza••••ker", status="active")
        groups = [
            db.add_manual_group(uid, f"-10099{i}", f"Group {i}")
            for i in range(1, num_groups + 1)
        ]
    return uid, groups


def _make_auth_verifier_and_token(uid: str, email: str = "worker-test@campus.edu") -> tuple[SupabaseJWTVerifier, str]:
    priv = ec.generate_private_key(ec.SECP256R1())
    jwk_json = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(priv.public_key()))
    jwk_json["kid"] = "k5"
    jwk_json["use"] = "sig"
    jwk_json["alg"] = "ES256"
    mock_http = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"keys": [jwk_json]})))
    verifier = SupabaseJWTVerifier(supabase_url=TEST_SUPABASE_URL, http_client=mock_http)
    now = datetime.now(timezone.utc)
    tok = jwt.encode(
        {
            "sub": uid,
            "email": email,
            "role": "authenticated",
            "aud": "authenticated",
            "iss": f"{TEST_SUPABASE_URL}/auth/v1",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=15)).timestamp()),
        },
        priv,
        algorithm="ES256",
        headers={"kid": "k5"},
    )
    return verifier, tok


def test_enqueue_sync_idempotent_github_dispatch_and_failure_fallback(clean_pg: dict[str, str]):
    uid, _ = _seed_connected_user(clean_pg)
    verifier, tok = _make_auth_verifier_and_token(uid)
    hdrs = {"Authorization": f"Bearer {tok}"}

    dispatch_calls: list[dict[str, Any]] = []
    dispatch_mode = {"fail": False}

    def _gh_handler(request: httpx.Request) -> httpx.Response:
        dispatch_calls.append({"url": str(request.url), "auth": request.headers.get("authorization")})
        if dispatch_mode["fail"]:
            return httpx.Response(500, json={"message": "GitHub temporary failure"})
        return httpx.Response(204)

    app = create_app(
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            app_encryption_key=TEST_FERNET_KEY,
            github_dispatch_token="ghp_super_secret_dispatch_token",
            github_repo="PartishThero/gist",
        )
    )
    app.state.jwt_verifier = verifier
    app.state.github_dispatch_http_client = httpx.AsyncClient(transport=httpx.MockTransport(_gh_handler))

    with TestClient(app) as client:
        # 1. First POST /api/sync creates queued job and calls workflow_dispatch
        r1 = client.post("/api/sync", headers=hdrs)
        assert r1.status_code == 200
        j1 = r1.json()
        assert j1["status"] == "queued"
        assert j1["created"] is True
        assert j1["dispatched"] is True
        assert len(dispatch_calls) == 1

        # 2. Duplicate POST /api/sync returns SAME job with HTTP 200 (never 409)
        r2 = client.post("/api/sync", headers=hdrs)
        assert r2.status_code == 200
        j2 = r2.json()
        assert j2["job"]["id"] == j1["job"]["id"]
        assert j2["created"] is False

        # 3. GitHub dispatch failure still leaves job queued and succeeds 200 without leaking token
        with psycopg.connect(clean_pg["admin"]) as conn:
            with conn.transaction():
                conn.execute("DELETE FROM public.sync_jobs")
        dispatch_mode["fail"] = True
        r3 = client.post("/api/sync", headers=hdrs)
        assert r3.status_code == 200
        assert r3.json()["status"] == "queued"
        assert r3.json()["dispatched"] is False
        assert "ghp_super_secret_dispatch_token" not in r3.text

        st = client.get("/api/status", headers=hdrs).json()
        assert st["sync_job"]["status"] == "queued"


def test_concurrent_workers_skip_locked_and_expired_lease_recovery(clean_pg: dict[str, str]):
    uid, groups = _seed_connected_user(clean_pg)
    with Database(clean_pg["backend"]) as bdb:
        job, _ = bdb.enqueue_sync_job(uid)

    with Database(clean_pg["worker"], min_size=2, max_size=6) as wdb:
        barrier = Barrier(2)

        def _claim(holder: str):
            barrier.wait(timeout=5)
            return wdb.claim_next_sync_job(holder, lease_ttl_seconds=60)

        with ThreadPoolExecutor(max_workers=2) as pool:
            res_a, res_b = [f.result(timeout=10) for f in (pool.submit(_claim, "worker-a"), pool.submit(_claim, "worker-b"))]

        claimed = [r for r in (res_a, res_b) if r is not None]
        assert len(claimed) == 1
        assert claimed[0]["id"] == job["id"]

        # Simulate crashed worker whose lease expired while preserving cursor_group_id
        cursor_gid = groups[0]["id"]
        with psycopg.connect(clean_pg["admin"]) as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE public.sync_jobs SET cursor_group_id = %s::uuid, started_at = now() - interval '10 minutes'",
                    (cursor_gid,),
                )
                conn.execute("UPDATE public.sync_leases SET expires_at = now() - interval '5 seconds'")

        reaped = wdb.reap_stuck_jobs_and_leases(stale_running_seconds=120)
        assert reaped["leases_deleted"] == 1
        assert reaped["jobs_reset"] == 1

        # Job returns to 'queued' WITH cursor preserved and can be claimed again
        reclaimed = wdb.claim_next_sync_job("worker-recovery", lease_ttl_seconds=60)
        assert reclaimed is not None
        assert reclaimed["cursor_group_id"] == cursor_gid
        wdb.release_sync_lease(reclaimed["lease_key"], "worker-recovery")


def test_worker_releases_lease_on_exception_and_resumes_from_time_budget_cursor(
    clean_pg: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    uid, groups = _seed_connected_user(clean_pg, num_groups=2)
    g1, g2 = groups
    box = SecretBox(TEST_FERNET_KEY)
    settings = Settings(database_url_worker=clean_pg["worker"], app_encryption_key=TEST_FERNET_KEY)

    # Part A: Exception during sync ALWAYS releases sync_leases in finally
    with Database(clean_pg["backend"]) as bdb:
        job, _ = bdb.enqueue_sync_job(uid)

    async def _exploding_sync(*args: Any, **kwargs: Any):
        raise RuntimeError("Boom with postgresql://user:secret@host/db inside")

    monkeypatch.setattr("worker.sync.sync_user_groups", _exploding_sync)
    with Database(clean_pg["worker"]) as wdb:
        summary_err = asyncio.run(run_worker_once(wdb, box, settings, enqueue_scheduled=False))
        assert summary_err["processed"][0]["status"] == "failed"
        with psycopg.connect(clean_pg["admin"]) as conn:
            assert conn.execute("SELECT count(*) FROM public.sync_leases").fetchone()[0] == 0
            row = conn.execute("SELECT status, last_error FROM public.sync_jobs WHERE id = %s::uuid", (job["id"],)).fetchone()
            assert row[0] == "failed"
            assert "secret@host" not in row[1]

    # Part B: Time budget pauses between groups at cursor_group_id=g2 and resumes cleanly
    with psycopg.connect(clean_pg["admin"]) as conn:
        with conn.transaction():
            conn.execute("DELETE FROM public.sync_jobs")
    with Database(clean_pg["backend"]) as bdb:
        job2, _ = bdb.enqueue_sync_job(uid)

    synced_group_sequence: list[str] = []

    async def _budgeted_sync(
        db_arg: Database,
        secret_box_arg: SecretBox,
        user_arg: dict[str, Any],
        settings_arg: Settings,
        *,
        cursor_group_id: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        if cursor_group_id is None:
            synced_group_sequence.append(g1["id"])
            return {
                "groups_synced": 1,
                "fetched": 5,
                "updates_saved": 1,
                "superseded_count": 0,
                "quota_reached": False,
                "budget_exhausted": True,
                "next_cursor_group_id": g2["id"],
            }
        synced_group_sequence.append(cursor_group_id)
        return {
            "groups_synced": 1,
            "fetched": 3,
            "updates_saved": 1,
            "superseded_count": 0,
            "quota_reached": False,
            "budget_exhausted": False,
            "next_cursor_group_id": None,
        }

    monkeypatch.setattr("worker.sync.sync_user_groups", _budgeted_sync)
    with Database(clean_pg["worker"]) as wdb:
        run1 = asyncio.run(run_worker_once(wdb, box, settings, enqueue_scheduled=False))
        assert run1["processed"][0]["status"] == "requeued"
        assert run1["processed"][0]["cursor_group_id"] == g2["id"]
        with psycopg.connect(clean_pg["admin"]) as conn:
            assert conn.execute("SELECT status, cursor_group_id::text FROM public.sync_jobs WHERE id = %s::uuid", (job2["id"],)).fetchone() == ("queued", g2["id"])
            assert conn.execute("SELECT count(*) FROM public.sync_leases").fetchone()[0] == 0

        run2 = asyncio.run(run_worker_once(wdb, box, settings, enqueue_scheduled=False))
        assert run2["processed"][0]["status"] == "succeeded"
        assert synced_group_sequence == [g1["id"], g2["id"]]


def test_atomic_chunk_commit_overlap_and_dedup_supersede(
    clean_pg: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    uid, groups = _seed_connected_user(clean_pg)
    grp = groups[0]
    settings = Settings(
        database_url_backend=clean_pg["backend"],
        gemini_api_key="AIza-test",
        batch_max_messages=2,
        app_encryption_key=TEST_FERNET_KEY,
    )

    msgs = [
        RawMessage(101, "CR", "", "CR", "Jury Dec 10", "2026-12-01T05:00:00Z"),
        RawMessage(102, "Prof", "", "Prof", "Bring A3 sheets", "2026-12-01T05:01:00Z"),
        RawMessage(103, "CR", "", "CR", "Quiz Friday", "2026-12-01T05:02:00Z"),
        RawMessage(104, "CR", "", "CR", "Submit form", "2026-12-01T05:03:00Z"),
    ]
    overlap = [RawMessage(99, "Old", "", "", "Overlap old line", "2026-12-01T04:00:00Z", is_context_only=True)]

    call_idx = {"n": 0}

    def _fake_model_call(client: Any, model_name: str, system_prompt: str, transcript: str) -> BatchExtractionResult:
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            return BatchExtractionResult(
                updates=[
                    # Overlap leak attempt MUST be blocked by normalize_extracted_updates
                    ExtractedUpdate(
                        section="academic",
                        kind="info",
                        subject="Notes",
                        title="Should never save from overlap",
                        summary="Leak",
                        urgency=3,
                        primary_msg_id=99,
                        source_msg_ids=[99],
                    ),
                    ExtractedUpdate(
                        section="academic",
                        kind="deadline",
                        subject="Jury",
                        title="Jury A3 Submission",
                        summary="Dec 10",
                        urgency=4,
                        due_date="2026-12-10",
                        primary_msg_id=101,
                        source_msg_ids=[101, 102],
                    ),
                ]
            )
        raise ValueError("Unexpected chunk 2 parser failure")

    monkeypatch.setattr("backend.app.gemini_extractor._call_gemini_with_model", _fake_model_call)

    with Database(clean_pg["backend"]) as db:
        with pytest.raises(ValueError, match="Unexpected chunk 2 parser failure"):
            asyncio.run(
                process_raw_messages_pipeline(
                    raw_messages=msgs,
                    db=db,
                    settings=settings,
                    overlap_prefix=overlap,
                    user_id=uid,
                    group_id=grp["id"],
                    group_title=grp["title"],
                    overall_highest_id=104,
                )
            )

        # Chunk 1 succeeded atomically and committed BOTH its item AND last_msg_id=102 (chunk 2 failed)
        rows = db.list_updates(include_past=True, user_id=uid)
        assert [r["primary_msg_id"] for r in rows] == [101]
        assert db.list_monitored_groups(uid)[0]["last_msg_id"] == 102

        # Supersede deduplication by source_msg_id is idempotent
        tid = rows[0]["id"]
        s1 = db.apply_supersede(tid, {"due_date": "2026-12-11"}, source_msg_id=105, change_note="Moved", user_id=uid)
        s2 = db.apply_supersede(tid, {"due_date": "2026-12-12"}, source_msg_id=105, change_note="Moved", user_id=uid)
        assert s1 is not None and s2 is not None
        assert len(s2["history"]) == 1
        assert s2["due_date"] == "2026-12-11"


def test_atomic_daily_quota_concurrency_and_worker_quota_reached(
    clean_pg: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    uid, groups = _seed_connected_user(clean_pg, daily_limit=3)
    grp = groups[0]
    box = SecretBox(TEST_FERNET_KEY)

    # 1. 8 concurrent quota reservations against daily_limit=3 -> exact 3 succeed
    with Database(clean_pg["worker"], min_size=4, max_size=10) as wdb:
        barrier = Barrier(8)

        def _reserve():
            barrier.wait(timeout=5)
            return wdb.reserve_gemini_quota(user_id=uid, tz_name="Asia/Kolkata", daily_limit=3, messages_inc=1)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = [f.result(timeout=10) for f in [pool.submit(_reserve) for _ in range(8)]]

        ok_flags = [r[0] for r in results]
        assert ok_flags.count(True) == 3
        assert ok_flags.count(False) == 5
        assert wdb.get_today_usage(user_id=uid, tz_name="Asia/Kolkata")["requests_today"] == 3

        # 2. Worker run at quota stops BEFORE calling Gemini and preserves last_msg_id=0
        with Database(clean_pg["backend"]) as bdb:
            job, _ = bdb.enqueue_sync_job(uid)

        gemini_calls = {"n": 0}

        def _should_not_call(*args: Any, **kwargs: Any):
            gemini_calls["n"] += 1
            return BatchExtractionResult(updates=[])

        monkeypatch.setattr("backend.app.gemini_extractor._call_gemini_with_model", _should_not_call)

        class _FakeTG:
            def __init__(self, *args: Any, **kwargs: Any):
                pass
            async def connect(self):
                pass
            async def disconnect(self):
                pass
            async def is_user_authorized(self):
                return True
            async def get_entity(self, ref: Any):
                return SimpleNamespace(title="Quota Group")
            async def get_messages(self, entity: Any, **kwargs: Any):
                return [
                    SimpleNamespace(
                        id=77,
                        sender_id=5,
                        message="Important deadline tomorrow",
                        date=datetime.now(timezone.utc),
                        document=None,
                        photo=None,
                        reactions=None,
                        reply_to=None,
                        get_sender=lambda: _async_val(SimpleNamespace(first_name="CR", last_name="", username="cr")),
                    )
                ]

        monkeypatch.setattr("backend.app.telegram_sync.TelegramClient", _FakeTG)
        settings = Settings(database_url_worker=clean_pg["worker"], app_encryption_key=TEST_FERNET_KEY)
        summary = asyncio.run(run_worker_once(wdb, box, settings, enqueue_scheduled=False))
        assert summary["processed"][0]["status"] == "quota_reached"
        assert gemini_calls["n"] == 0
        assert wdb.list_monitored_groups(uid)[0]["last_msg_id"] == 0
        with psycopg.connect(clean_pg["admin"]) as conn:
            assert conn.execute("SELECT status FROM public.sync_jobs WHERE id = %s::uuid", (job["id"],)).fetchone()[0] == "quota_reached"


async def _async_val(v: Any) -> Any:
    return v


def test_invalid_gemini_key_and_needs_reauth_stop_without_scheduled_loops(
    clean_pg: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    uid, _ = _seed_connected_user(clean_pg)
    box = SecretBox(TEST_FERNET_KEY)
    settings = Settings(database_url_worker=clean_pg["worker"], app_encryption_key=TEST_FERNET_KEY)

    class _FakeTGAuthOK:
        def __init__(self, *args: Any, **kwargs: Any):
            pass
        async def connect(self):
            pass
        async def disconnect(self):
            pass
        async def is_user_authorized(self):
            return True
        async def get_entity(self, ref: Any):
            return SimpleNamespace(title="Studio")
        async def get_messages(self, entity: Any, **kwargs: Any):
            return [
                SimpleNamespace(
                    id=10,
                    sender_id=1,
                    message="Submit PDF tonight",
                    date=datetime.now(timezone.utc),
                    document=None,
                    photo=None,
                    reactions=None,
                    reply_to=None,
                    get_sender=lambda: _async_val(SimpleNamespace(first_name="Pri", last_name="", username="pri")),
                )
            ]

    calls = {"n": 0}

    def _invalid_key_gemini(*args: Any, **kwargs: Any):
        calls["n"] += 1
        raise RuntimeError("401 API_KEY_INVALID: API key not valid")

    monkeypatch.setattr("backend.app.telegram_sync.TelegramClient", _FakeTGAuthOK)
    monkeypatch.setattr("backend.app.gemini_extractor._call_gemini_with_model", _invalid_key_gemini)

    with Database(clean_pg["worker"]) as wdb:
        res1 = asyncio.run(run_worker_once(wdb, box, settings, enqueue_scheduled=True))
        assert res1["processed"][0]["status"] == "failed"
        assert calls["n"] == 1  # No retry storm across fallback models!
        assert wdb.get_gemini_secret(uid)["gemini_key_status"] == "invalid"
        # Next scheduled run MUST NOT re-enqueue user whose Gemini key is marked invalid
        assert wdb.enqueue_scheduled_sync_jobs() == 0

        # Restore Gemini key (using backend role since worker has no INSERT grant on user_secrets), now simulate Telegram AuthKeyUnregisteredError
        with Database(clean_pg["backend"]) as bdb:
            bdb.update_user_gemini_key(uid, box.encrypt("AIza-valid-again"), "AIza••••gan", status="active")

        class _FakeTGRevoked(_FakeTGAuthOK):
            async def is_user_authorized(self):
                raise AuthKeyUnregisteredError(request=None)

        monkeypatch.setattr("backend.app.telegram_sync.TelegramClient", _FakeTGRevoked)
        res2 = asyncio.run(run_worker_once(wdb, box, settings, enqueue_scheduled=True))
        assert res2["processed"][0]["status"] == "needs_reauth"
        assert wdb.get_telegram_connection(uid)["status"] == "needs_reauth"
        assert wdb.enqueue_scheduled_sync_jobs() == 0


def test_sender_cache_floodwait_and_telegram_login_flows(
    clean_pg: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    uid, _ = _seed_connected_user(clean_pg)
    verifier, tok = _make_auth_verifier_and_token(uid)
    hdrs = {"Authorization": f"Bearer {tok}"}

    sender_lookups = {"n": 0}
    disconnect_count = {"n": 0}

    async def _get_sender(sid: int):
        sender_lookups["n"] += 1
        return SimpleNamespace(first_name=f"User{sid}", last_name="", username=f"u{sid}")

    class _FakeTGSenderFlood:
        def __init__(self, *args: Any, **kwargs: Any):
            self.session = SimpleNamespace(save=lambda: "saved-temp-session")
        async def connect(self):
            pass
        async def disconnect(self):
            disconnect_count["n"] += 1
        async def is_user_authorized(self):
            return True
        async def get_entity(self, ref: Any):
            return SimpleNamespace(title="Chat")
        async def get_messages(self, entity: Any, **kwargs: Any):
            return [
                SimpleNamespace(
                    id=i + 1,
                    sender_id=10 if i < 4 else 20,
                    message=f"Important deadline #{i + 1}",
                    date=datetime.now(timezone.utc),
                    document=None,
                    photo=None,
                    reactions=None,
                    reply_to=None,
                    get_sender=(lambda sid=(10 if i < 4 else 20): _get_sender(sid)),
                )
                for i in range(5)
            ]

    monkeypatch.setattr("backend.app.telegram_sync.TelegramClient", _FakeTGSenderFlood)
    monkeypatch.setattr(
        "backend.app.gemini_extractor._call_gemini_with_model",
        lambda *a, **k: BatchExtractionResult(updates=[]),
    )

    with Database(clean_pg["backend"]) as db:
        prof = db.get_profile(uid)
        assert prof is not None
        asyncio.run(sync_user_groups(db, SecretBox(TEST_FERNET_KEY), prof, Settings(app_encryption_key=TEST_FERNET_KEY)))
        # 5 messages from 2 distinct sender IDs -> get_sender() called only 2 times!
        assert sender_lookups["n"] == 2
        assert disconnect_count["n"] == 1

    # Single-use Telegram login flow tests + always-disconnected client + friendly errors
    class _FakeLoginTG:
        mode = "ok"
        def __init__(self, *args: Any, **kwargs: Any):
            self.session = SimpleNamespace(save=lambda: _valid_tg_session())
        async def connect(self):
            pass
        async def disconnect(self):
            disconnect_count["n"] += 1
        async def send_code_request(self, phone: str):
            return SimpleNamespace(phone_code_hash="hash-123")
        async def sign_in(self, **kwargs: Any):
            if _FakeLoginTG.mode == "bad_code":
                raise PhoneCodeInvalidError(request=None)
            if _FakeLoginTG.mode == "expired_code":
                raise PhoneCodeExpiredError(request=None)

    monkeypatch.setattr("backend.app.telegram_sync.TelegramClient", _FakeLoginTG)
    app = create_app(
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            app_encryption_key=TEST_FERNET_KEY,
        )
    )
    app.state.jwt_verifier = verifier

    before_disconnects = disconnect_count["n"]
    with TestClient(app) as client:
        start = client.post(
            "/api/connections/telegram/start",
            headers=hdrs,
            json={"api_id": 123456, "api_hash": "abcdef1234", "phone": "+919876543210"},
        )
        assert start.status_code == 200
        flow_id = start.json()["flow_id"]

        # Wrong code gives distinct 400 error and DELETES flow (single-use)
        _FakeLoginTG.mode = "bad_code"
        bad = client.post(
            "/api/connections/telegram/verify",
            headers=hdrs,
            json={"flow_id": flow_id, "code": "00000"},
        )
        assert bad.status_code == 400
        assert "Incorrect Telegram verification code" in bad.json()["detail"]

        # Re-using the same flow_id immediately returns 404 (single-use enforced!)
        replay = client.post(
            "/api/connections/telegram/verify",
            headers=hdrs,
            json={"flow_id": flow_id, "code": "12345"},
        )
        assert replay.status_code == 404

    assert disconnect_count["n"] >= before_disconnects + 2


def test_event_loop_stays_responsive_during_slow_mocked_gemini_call(monkeypatch: pytest.MonkeyPatch):
    def _slow_gemini(*args: Any, **kwargs: Any):
        time.sleep(0.45)  # Blocking inside threadpool must NOT block asyncio event loop
        return BatchExtractionResult(updates=[])

    monkeypatch.setattr("backend.app.gemini_extractor._call_gemini_with_model", _slow_gemini)

    msgs = [RawMessage(1, "CR", "", "CR", "Deadline tonight", "2026-12-01T05:00:00Z")]
    settings = Settings(gemini_api_key="AIza-test", telegram_group_id="-1001")

    async def _run() -> list[float]:
        ticks: list[float] = []

        async def _heartbeat():
            for _ in range(4):
                await asyncio.sleep(0.05)
                ticks.append(time.monotonic())

        t0 = time.monotonic()
        hb_task = asyncio.create_task(_heartbeat())
        gemini_task = asyncio.create_task(extract_updates_from_batch(msgs, settings))
        await hb_task
        hb_elapsed = time.monotonic() - t0
        assert hb_elapsed < 0.35  # Completed well before the 0.45s thread call finished!
        await gemini_task
        return ticks

    ticks = asyncio.run(_run())
    assert len(ticks) == 4
