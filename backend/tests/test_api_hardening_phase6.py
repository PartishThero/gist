"""Phase 6 tests: input validation, PATCH semantics, body/timeout limits, SPA security, shared rate limits, rotation, and purge."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import socket
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import jwt
import psycopg
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from backend.app.config import Settings, _parse_origins
from backend.app.database import Database
from backend.app.main import _request_id_ctx, create_app
from backend.app.security import SecretBox
from scripts.rotate_secrets import rotate_encrypted_secrets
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
        pytest.skip("PostgreSQL server binaries (initdb, pg_ctl, psql) not installed.")

    data_dir = tmp_path_factory.mktemp("pg_phase6_data")
    log_file = data_dir.parent / "pg_phase6.log"
    port = _free_port()

    subprocess.run(
        [initdb_bin, "-D", str(data_dir), "-U", "postgres", "-A", "trust", "--encoding=UTF8", "--locale=C"],
        check=True,
        capture_output=True,
        text=True,
    )
    opts = f"-p {port} -h 127.0.0.1 -k ''"
    subprocess.run(
        [
            pg_ctl_bin,
            "-D",
            str(data_dir),
            "-l",
            str(log_file),
            "-o",
            opts,
            "start",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    admin_url = f"postgresql://postgres@127.0.0.1:{port}/postgres"
    backend_url = f"postgresql://app_backend:backend_pass@127.0.0.1:{port}/postgres"
    worker_url = f"postgresql://app_worker:worker_pass@127.0.0.1:{port}/postgres"
    try:
        bootstrap_sql = """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF;
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated NOLOGIN; END IF;
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'service_role') THEN CREATE ROLE service_role NOLOGIN; END IF;
        END $$;
        CREATE SCHEMA IF NOT EXISTS auth;
        CREATE TABLE IF NOT EXISTS auth.users (id uuid PRIMARY KEY, email text);
        """
        subprocess.run([psql_bin, admin_url, "-v", "ON_ERROR_STOP=1", "-c", bootstrap_sql], check=True, capture_output=True)
        subprocess.run([psql_bin, admin_url, "-v", "ON_ERROR_STOP=1", "-f", str(MIGRATION_PATH)], check=True, capture_output=True)
        subprocess.run(
            [
                psql_bin,
                admin_url,
                "-v",
                "ON_ERROR_STOP=1",
                "-c",
                "ALTER ROLE app_backend WITH LOGIN PASSWORD 'backend_pass'; ALTER ROLE app_worker WITH LOGIN PASSWORD 'worker_pass';",
            ],
            check=True,
            capture_output=True,
        )
        yield {"admin": admin_url, "backend": backend_url, "worker": worker_url}
    finally:
        subprocess.run([pg_ctl_bin, "-D", str(data_dir), "stop", "-m", "immediate"], check=False, capture_output=True)


@pytest.fixture()
def clean_pg(pg_urls: dict[str, str]):
    with psycopg.connect(pg_urls["admin"]) as conn:
        with conn.transaction():
            conn.execute("TRUNCATE TABLE auth.users, public.sync_leases, public.rate_limits CASCADE")
    return pg_urls


def _seed_user(admin_url: str, email: str) -> str:
    uid = str(uuid.uuid4())
    with psycopg.connect(admin_url) as conn:
        with conn.transaction():
            conn.execute("INSERT INTO auth.users (id, email) VALUES (%s::uuid, %s)", (uid, email))
            conn.execute(
                "INSERT INTO public.profiles (id, email, display_name, timezone) VALUES (%s::uuid, %s, %s, 'Asia/Kolkata')",
                (uid, email, email.split("@")[0].title()),
            )
    return uid


def _make_keypair_and_token(uid: str, email: str) -> tuple[httpx.Client, str]:
    priv = ec.generate_private_key(ec.SECP256R1())
    jwk_dict = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(priv.public_key()))
    jwk_dict.update({"kid": "kid-p6", "alg": "ES256", "use": "sig"})

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"keys": [jwk_dict]})

    now = datetime.now(timezone.utc)
    claims = {
        "sub": uid,
        "email": email,
        "aud": "authenticated",
        "role": "authenticated",
        "iss": f"{TEST_SUPABASE_URL}/auth/v1",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=15)).timestamp()),
    }
    token = jwt.encode(claims, priv, algorithm="ES256", headers={"kid": "kid-p6"})
    return httpx.Client(transport=httpx.MockTransport(handler)), token


def test_whitespace_validation_patch_semantics_like_escaping_and_pagination(clean_pg: dict[str, str]):
    uid_a = _seed_user(clean_pg["admin"], "alice@campus.edu")
    uid_b = _seed_user(clean_pg["admin"], "bob@campus.edu")
    jwks_client, tok_a = _make_keypair_and_token(uid_a, "alice@campus.edu")

    with Database(clean_pg["backend"]) as db:
        it_literal = db.create_personal_todo(title="Exam 100% _final", section="academic", subject="CS101", user_id=uid_a)
        it_plain = db.create_personal_todo(title="Exam 1000 final", section="academic", subject="CS102", user_id=uid_a)
        it_other = db.create_personal_todo(title="Bob secret task", section="academic", subject="CS103", user_id=uid_b)
        grp_1 = db.add_manual_group(uid_a, "-100111", "Group One")
        db.add_manual_group(uid_a, "-100222", "Group Two")

    app = create_app(
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            app_encryption_key=TEST_FERNET_KEY,
        )
    )
    app.state.jwt_verifier._http_client = jwks_client

    hdrs = {"Authorization": f"Bearer {tok_a}"}
    with TestClient(app) as client:
        # 1. Whitespace-only payloads and query parameters -> 422
        assert client.post("/api/updates/personal", headers=hdrs, json={"title": "   "}).status_code == 422
        assert client.post("/api/updates/personal", headers=hdrs, json={"title": "Ok", "subject": "   "}).status_code == 422
        assert client.put("/api/connections/gemini", headers=hdrs, json={"api_key": "          "}).status_code == 422
        assert client.post("/api/groups/manual", headers=hdrs, json={"chat_id": "   "}).status_code == 422
        assert client.get("/api/updates", headers=hdrs, params={"q": "   "}).status_code == 422
        assert client.get("/api/bootstrap", headers=hdrs, params={"q": "   "}).status_code == 422
        assert client.get("/api/updates", headers=hdrs, params={"subject": "   "}).status_code == 422
        assert client.get("/api/updates", headers=hdrs, params={"q": "x" * 201}).status_code == 422

        # 2. LIKE wildcard sanitization: % and _ search literally
        like_res = client.get("/api/updates", headers=hdrs, params={"q": "100% _final"})
        assert like_res.status_code == 200
        like_titles = [row["title"] for row in like_res.json()["items"]]
        assert like_titles == ["Exam 100% _final"]

        # 3. Pagination limits and accurate total even past end offset
        page1 = client.get("/api/updates", headers=hdrs, params={"limit": 1, "offset": 0}).json()
        page2 = client.get("/api/updates", headers=hdrs, params={"limit": 1, "offset": 1}).json()
        page_end = client.get("/api/updates", headers=hdrs, params={"limit": 1, "offset": 10}).json()
        assert len(page1["items"]) == 1 and page1["total"] == 2
        assert len(page2["items"]) == 1 and page2["total"] == 2
        assert page1["items"][0]["id"] != page2["items"][0]["id"]
        assert page_end["items"] == [] and page_end["total"] == 2
        assert client.get("/api/updates", headers=hdrs, params={"limit": 501}).status_code == 422

        grp_page = client.get("/api/groups", headers=hdrs, params={"limit": 1, "offset": 0}).json()
        assert len(grp_page["groups"]) == 1
        assert grp_page["groups"][0]["id"] == grp_1["id"]

        # 4. PATCH /api/updates/{id} semantics
        # {} on owned existing item -> 400 No fields to update
        empty_owned = client.patch(f"/api/updates/{it_literal['id']}", headers=hdrs, json={})
        assert empty_owned.status_code == 400
        assert empty_owned.json()["error"] == "bad_request"
        assert empty_owned.json()["message"] == "No fields to update"
        assert empty_owned.json()["request_id"]

        # {} on missing or Bob's row -> 404
        assert client.patch(f"/api/updates/{uuid.uuid4()}", headers=hdrs, json={}).status_code == 404
        assert client.patch(f"/api/updates/{it_other['id']}", headers=hdrs, json={}).status_code == 404

        # Invalid enums, dates, HH:MM, blank title/summary, extra unknown fields -> 422
        bad_patches = [
            {"title": "   "},
            {"title": None},
            {"summary": "   "},
            {"status": "unknown"},
            {"status": None},
            {"section": "bogus"},
            {"kind": "bogus"},
            {"due_date": "2026-02-30"},
            {"due_time": "25:00"},
            {"due_time": "14:00:00"},
            {"title": "Ok", "unexpected_extra": True},
        ]
        for bad in bad_patches:
            resp = client.patch(f"/api/updates/{it_literal['id']}", headers=hdrs, json=bad)
            assert resp.status_code == 422, f"Expected 422 for {bad}, got {resp.status_code}"
            assert resp.json()["error"] == "validation_error"
            assert resp.json()["request_id"]

        # Valid PATCH trims whitespace and allows clearing nullable subject
        good = client.patch(
            f"/api/updates/{it_plain['id']}",
            headers=hdrs,
            json={"title": "  Final Revised  ", "due_date": "2026-12-20", "due_time": "09:45", "subject": None},
        )
        assert good.status_code == 200
        item = good.json()["item"]
        assert item["title"] == "Final Revised"
        assert item["due_date"] == "2026-12-20"
        assert item["due_time"] == "09:45"
        assert item["subject"] is None


def test_request_limits_timeouts_error_json_spa_traversal_and_pii_free_logs(
    clean_pg: dict[str, str], tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    uid = _seed_user(clean_pg["admin"], "pii-email@campus.edu")
    jwks_client, tok = _make_keypair_and_token(uid, "pii-email@campus.edu")

    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>GIST SPA</body></html>", encoding="utf-8")
    (assets_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("TOP SECRET", encoding="utf-8")

    # Slow Telegram mock to trigger 504 timeout cleanly
    async def slow_start(**_kwargs: Any) -> tuple[str, str]:
        await asyncio.sleep(0.4)
        return "hash", "sess"

    monkeypatch.setattr("backend.app.main.start_telegram_login", slow_start)

    dev_app = create_app(
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            app_encryption_key=TEST_FERNET_KEY,
            max_request_body_bytes=2048,
            request_timeout_seconds=0.15,
            frontend_dist_dir=str(dist_dir),
        )
    )
    dev_app.state.jwt_verifier._http_client = jwks_client

    hdrs = {"Authorization": f"Bearer {tok}"}
    caplog.set_level(logging.INFO, logger="backend.app.main")

    with TestClient(dev_app) as client:
        # 1. Unknown /api/* routes return JSON 404 (never SPA index.html)
        for method in ("GET", "POST", "DELETE"):
            res = client.request(method, "/api/unknown/endpoint")
            assert res.status_code == 404
            body = res.json()
            assert body["error"] == "not_found"
            assert body["request_id"] == res.headers.get("x-request-id")

        # 2. SPA serving + traversal defense
        assert client.get("/assets/app.js").status_code == 200
        assert client.get("/reset-password").status_code == 200
        assert "GIST SPA" in client.get("/reset-password").text
        for bad_path in (
            "/../../outside.txt",
            "/%2e%2e/outside.txt",
            "/assets/%2e%2e/%2e%2e/outside.txt",
            "/.env",
            "/missing.js",
        ):
            r_bad = client.get(bad_path)
            assert r_bad.status_code == 404, f"Expected 404 for traversal/missing {bad_path}, got {r_bad.status_code}"

        # 3. Body size limit via Content-Length -> 413 with request_id
        big_json = json.dumps({"title": "A" * 3000})
        r_big = client.post(
            "/api/updates/personal",
            headers={**hdrs, "Content-Type": "application/json"},
            content=big_json,
        )
        assert r_big.status_code == 413
        assert r_big.json()["error"] == "payload_too_large"
        assert r_big.json()["request_id"] == r_big.headers.get("x-request-id")

        # 4. Request timeout -> 504 with consistent error JSON
        r_to = client.post(
            "/api/connections/telegram/start",
            headers=hdrs,
            json={"api_id": 12345, "api_hash": "hashvalue123", "phone": "+919876543210"},
        )
        assert r_to.status_code == 504
        assert r_to.json()["error"] == "request_timeout"
        assert r_to.json()["request_id"] == r_to.headers.get("x-request-id")

    # Chunked transfer (without Content-Length) exceeding body limit -> 413
    async def run_chunked_test() -> httpx.Response:
        async def chunk_stream():
            yield b'{"title": "'
            yield b"B" * 3000
            yield b'"}'

        transport = httpx.ASGITransport(app=dev_app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            return await ac.post(
                "/api/updates/personal",
                headers={**hdrs, "Content-Type": "application/json"},
                content=chunk_stream(),
            )

    r_chunked = asyncio.run(run_chunked_test())
    assert r_chunked.status_code == 413
    assert r_chunked.json()["error"] == "payload_too_large"

    # PII-free structured logs check
    all_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "http_request" in all_logs
    assert "pii-email@campus.edu" not in all_logs
    assert "+919876543210" not in all_logs
    assert "hashvalue123" not in all_logs

    # Production mode disables local SPA catch-all
    prod_app = create_app(
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            supabase_service_role_key="sb_secret_test",
            allowed_origins=["https://gist-steel.vercel.app"],
            app_env="production",
            app_encryption_key=TEST_FERNET_KEY,
            frontend_dist_dir=str(dist_dir),
        )
    )
    with TestClient(prod_app) as prod_client:
        assert prod_client.get("/reset-password").status_code == 404


def test_shared_postgres_rate_limits_trusted_proxies_and_retry_after(clean_pg: dict[str, str]):
    uid_a = _seed_user(clean_pg["admin"], "rl-a@campus.edu")
    uid_b = _seed_user(clean_pg["admin"], "rl-b@campus.edu")
    jwks_a, tok_a = _make_keypair_and_token(uid_a, "rl-a@campus.edu")
    jwks_b, tok_b = _make_keypair_and_token(uid_b, "rl-b@campus.edu")

    app_1 = create_app(
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            app_encryption_key=TEST_FERNET_KEY,
            rate_limits={"sync": (2, 60), "sync_ip": (10, 60)},
        )
    )
    app_2 = create_app(
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            app_encryption_key=TEST_FERNET_KEY,
            rate_limits={"sync": (2, 60), "sync_ip": (10, 60)},
        )
    )
    app_1.state.jwt_verifier._http_client = jwks_a
    app_2.state.jwt_verifier._http_client = jwks_a

    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    with TestClient(app_1) as c1, TestClient(app_2) as c2:
        assert c1.post("/api/sync", headers=hdr_a).status_code == 200
        assert c2.post("/api/sync", headers=hdr_a).status_code == 200
        blocked = c1.post("/api/sync", headers=hdr_a)
        assert blocked.status_code == 429
        retry_after = int(blocked.headers["retry-after"])
        assert 1 <= retry_after <= 60
        assert blocked.json()["error"] == "rate_limited"
        assert blocked.json()["request_id"]

    # Trusted proxy X-Forwarded-For enforcement
    async def test_proxy_behavior():
        # 1) Untrusted proxy: X-Forwarded-For spoofed headers ignored; shared peer IP hits cap (2)
        untrusted_app = create_app(
            Settings(
                database_url_backend=clean_pg["backend"],
                supabase_url=TEST_SUPABASE_URL,
                app_encryption_key=TEST_FERNET_KEY,
                trusted_proxies=[],
                rate_limits={"write": (10, 60), "write_ip": (2, 60)},
            )
        )
        untrusted_app.state.jwt_verifier._http_client = jwks_b
        async with untrusted_app.router.lifespan_context(untrusted_app):
            tr = httpx.ASGITransport(app=untrusted_app, client=("198.51.100.1", 5000))
            async with httpx.AsyncClient(transport=tr, base_url="http://test") as ac:
                hdr_b = {"Authorization": f"Bearer {tok_b}"}
                assert (await ac.post("/api/seen", headers={**hdr_b, "X-Forwarded-For": "203.0.113.10"})).status_code == 200
                assert (await ac.post("/api/seen", headers={**hdr_b, "X-Forwarded-For": "203.0.113.11"})).status_code == 200
                res3 = await ac.post("/api/seen", headers={**hdr_b, "X-Forwarded-For": "203.0.113.12"})
                assert res3.status_code == 429

        # 2) Trusted proxy CIDR: rightmost non-proxy client IP respected; forged leftmost spoof ignored
        trusted_app = create_app(
            Settings(
                database_url_backend=clean_pg["backend"],
                supabase_url=TEST_SUPABASE_URL,
                app_encryption_key=TEST_FERNET_KEY,
                trusted_proxies=["127.0.0.1/32"],
                rate_limits={"write": (10, 60), "write_ip": (1, 60)},
            )
        )
        trusted_app.state.jwt_verifier._http_client = jwks_b
        async with trusted_app.router.lifespan_context(trusted_app):
            tr = httpx.ASGITransport(app=trusted_app, client=("127.0.0.1", 5000))
            async with httpx.AsyncClient(transport=tr, base_url="http://test") as ac:
                hdr_b = {"Authorization": f"Bearer {tok_b}"}
                # Same real client IP 203.0.113.77 with forged leftmost spoof changes -> still same IP bucket!
                assert (
                    await ac.post("/api/seen", headers={**hdr_b, "X-Forwarded-For": "1.1.1.1, 203.0.113.77, 127.0.0.1"})
                ).status_code == 200
                blocked = await ac.post("/api/seen", headers={**hdr_b, "X-Forwarded-For": "9.9.9.9, 203.0.113.77, 127.0.0.1"})
                assert blocked.status_code == 429
                # Different real client IP succeeds
                assert (await ac.post("/api/seen", headers={**hdr_b, "X-Forwarded-For": "203.0.113.88, 127.0.0.1"})).status_code == 200

    asyncio.run(test_proxy_behavior())


def test_production_startup_validation_and_secret_rotation_script(clean_pg: dict[str, str]):
    # Verify _parse_origins retains wildcard flag even while filtering runtime list
    origins, has_wild = _parse_origins("https://gist.example.com, *")
    assert origins == ["https://gist.example.com"]
    assert has_wild is True

    bad_prod_configs = [
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            supabase_service_role_key="sb_secret_test",
            allowed_origins=["https://gist.example.com"],
            app_env="production",
            app_encryption_key="",
        ),
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            supabase_service_role_key="sb_secret_test",
            allowed_origins=["https://gist.example.com"],
            app_env="production",
            app_encryption_key="not-a-valid-fernet-key",
        ),
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            supabase_service_role_key="sb_secret_test",
            allowed_origins=["*"],
            has_wildcard_origin=True,
            app_env="production",
            app_encryption_key=TEST_FERNET_KEY,
        ),
        Settings(
            database_url_backend="postgresql://app_backend:badpw@127.0.0.1:1/postgres",
            supabase_url=TEST_SUPABASE_URL,
            supabase_service_role_key="sb_secret_test",
            allowed_origins=["https://gist.example.com"],
            app_env="production",
            app_encryption_key=TEST_FERNET_KEY,
        ),
    ]
    for cfg in bad_prod_configs:
        app = create_app(cfg)
        with pytest.raises(RuntimeError):
            with TestClient(app):
                pass

    # Key rotation script: dry-run preserves OLD encryption, --apply rotates to NEW key
    old_key = Fernet.generate_key().decode("ascii")
    new_key = Fernet.generate_key().decode("ascii")
    old_box = SecretBox(old_key)
    uid = _seed_user(clean_pg["admin"], "rotate@campus.edu")

    with Database(clean_pg["backend"]) as db:
        db.update_user_gemini_key(uid, old_box.encrypt("AIza-rotate-me"), "AIza••••me")
        db.update_user_telegram(
            uid,
            12345,
            old_box.encrypt("old-api-hash"),
            old_box.encrypt("old-session-str"),
            "+9198••••210",
            "Alice",
        )
        db.create_telegram_flow(
            uid,
            "+919876543210",
            12345,
            old_box.encrypt("flow-hash"),
            "code-hash",
            old_box.encrypt("flow-temp-sess"),
        )

    dry = rotate_encrypted_secrets(db_url=clean_pg["admin"], new_key=new_key, old_key=old_key, apply=False)
    assert dry["apply"] is False
    assert dry["rotated"] == 3
    with Database(clean_pg["backend"]) as db:
        # Still encrypted under old_key during dry-run
        assert SecretBox(new_key).decrypt(db.get_gemini_secret(uid)["gemini_api_key_enc"]) == ""

    applied = rotate_encrypted_secrets(db_url=clean_pg["admin"], new_key=new_key, old_key=old_key, apply=True)
    assert applied["apply"] is True
    assert applied["rotated"] == 3

    new_only = SecretBox(new_key)
    with Database(clean_pg["backend"]) as db:
        assert new_only.decrypt(db.get_gemini_secret(uid)["gemini_api_key_enc"]) == "AIza-rotate-me"
        tg = db.get_telegram_connection(uid)
        assert new_only.decrypt(tg["telegram_api_hash_enc"]) == "old-api-hash"
        assert new_only.decrypt(tg["telegram_session_string_enc"]) == "old-session-str"
    with psycopg.connect(clean_pg["admin"]) as conn:
        flow_row = conn.execute("SELECT api_hash_enc, temp_session_enc FROM public.telegram_login_flows").fetchone()
        assert flow_row is not None
        assert new_only.decrypt(flow_row[0]) == "flow-hash"
        assert new_only.decrypt(flow_row[1]) == "flow-temp-sess"


def test_worker_daily_purge_cleans_expired_rows_and_keeps_active(clean_pg: dict[str, str], caplog: pytest.LogCaptureFixture):
    uid = _seed_user(clean_pg["admin"], "purge@campus.edu")
    now = datetime.now(timezone.utc)

    with psycopg.connect(clean_pg["admin"]) as conn:
        with conn.transaction():
            # 1 expired login flow, 1 valid login flow
            conn.execute(
                """
                INSERT INTO public.telegram_login_flows
                    (user_id, phone, api_id, api_hash_enc, phone_code_hash, temp_session_enc, step, expires_at)
                VALUES
                    (%s::uuid, '+9100', 1, 'a', 'h', 'b', 'awaiting_code', %s),
                    (%s::uuid, '+9100', 1, 'a', 'h', 'b', 'awaiting_code', %s)
                """,
                (uid, now - timedelta(minutes=5), uid, now + timedelta(minutes=10)),
            )
            # 1 expired rate_limits bucket, 1 active bucket
            conn.execute(
                """
                INSERT INTO public.rate_limits (bucket_key, hits, window_started_at, expires_at)
                VALUES ('old-rl', 4, %s, %s), ('active-rl', 1, %s, %s)
                """,
                (now - timedelta(hours=2), now - timedelta(hours=1), now, now + timedelta(minutes=5)),
            )
            # 1 old succeeded sync job (>30d), 1 recent succeeded (<1d), 1 queued job (old created_at but NOT terminal)
            conn.execute(
                """
                INSERT INTO public.sync_jobs (user_id, status, finished_at, created_at)
                VALUES
                    (%s::uuid, 'succeeded', %s, %s),
                    (%s::uuid, 'succeeded', %s, %s),
                    (%s::uuid, 'queued', NULL, %s)
                """,
                (
                    uid,
                    now - timedelta(days=35),
                    now - timedelta(days=35),
                    uid,
                    now - timedelta(days=1),
                    now - timedelta(days=1),
                    uid,
                    now - timedelta(days=40),
                ),
            )
            # 1 expired lease, 1 active lease
            conn.execute(
                """
                INSERT INTO public.sync_leases (lease_key, user_id, holder_id, acquired_at, heartbeat_at, expires_at)
                VALUES ('user:expired', %s::uuid, 'h1', %s, %s, %s), ('user:active', %s::uuid, 'h2', %s, %s, %s)
                """,
                (
                    uid,
                    now - timedelta(minutes=10),
                    now - timedelta(minutes=10),
                    now - timedelta(minutes=1),
                    uid,
                    now,
                    now,
                    now + timedelta(minutes=10),
                ),
            )

    caplog.set_level(logging.INFO, logger="worker.sync")
    settings = Settings(database_url_worker=clean_pg["worker"], app_encryption_key=TEST_FERNET_KEY, sync_job_retention_days=30)
    with Database(clean_pg["worker"]) as wdb:
        res = asyncio.run(
            run_worker_once(
                wdb,
                SecretBox(TEST_FERNET_KEY),
                settings,
                enqueue_scheduled=False,
                max_jobs=0,
                run_purge=True,
            )
        )

    assert res["purge"] == {
        "telegram_login_flows": 1,
        "rate_limits": 1,
        "sync_jobs": 1,
        "sync_leases": 1,
    }
    assert any("Purged expired rows: flows=1 rate_limits=1 sync_jobs=1 sync_leases=1" in r.getMessage() for r in caplog.records)

    with psycopg.connect(clean_pg["admin"]) as conn:
        assert conn.execute("SELECT COUNT(*) FROM public.telegram_login_flows").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM public.rate_limits").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM public.sync_jobs").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM public.sync_leases").fetchone()[0] == 1
