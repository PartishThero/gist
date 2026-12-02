"""Phase 3 tests: Supabase JWKS/JWT verification, CORS, data export, disconnect, and DELETE /api/me."""

from __future__ import annotations

import json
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

from backend.app.auth import CONSTANT_AUTH_ERROR, SupabaseJWTVerifier
from backend.app.config import Settings
from backend.app.database import Database
from backend.app.main import create_app
from backend.app.security import SecretBox

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MIGRATION_PATH = PROJECT_ROOT / "supabase" / "migrations" / "20261202064000_init_schema.sql"
TEST_FERNET_KEY = Fernet.generate_key().decode("ascii")
TEST_SUPABASE_URL = "https://example-project.supabase.co"
TEST_ISSUER = f"{TEST_SUPABASE_URL}/auth/v1"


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


def _ec_keypair_and_jwk(kid: str) -> tuple[ec.EllipticCurvePrivateKey, dict[str, Any]]:
    priv = ec.generate_private_key(ec.SECP256R1())
    jwk_json = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(priv.public_key()))
    jwk_json["kid"] = kid
    jwk_json["use"] = "sig"
    jwk_json["alg"] = "ES256"
    return priv, jwk_json


def _sign_es256(
    priv: ec.EllipticCurvePrivateKey,
    kid: str,
    claims: dict[str, Any],
) -> str:
    return jwt.encode(claims, priv, algorithm="ES256", headers={"kid": kid})


def _base_claims(
    uid: str,
    *,
    role: str = "authenticated",
    aud: str = "authenticated",
    iss: str = TEST_ISSUER,
    exp_delta: timedelta = timedelta(minutes=15),
    is_anonymous: bool = False,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": uid,
        "email": "student@college.edu",
        "role": role,
        "aud": aud,
        "iss": iss,
        "iat": int(now.timestamp()),
        "exp": int((now + exp_delta).timestamp()),
        "user_metadata": {"full_name": "Pri Sharma"},
    }
    if is_anonymous:
        payload["is_anonymous"] = True
    return payload


@pytest.fixture(scope="module")
def pg_urls(tmp_path_factory: pytest.TempPathFactory):
    env_admin = os.getenv("TEST_ADMIN_DATABASE_URL", "").strip()
    env_backend = os.getenv("TEST_BACKEND_DATABASE_URL", "").strip()
    if env_admin and env_backend:
        yield {"admin": env_admin, "backend": env_backend}
        return

    initdb_bin = _find_pg_bin("initdb")
    pg_ctl_bin = _find_pg_bin("pg_ctl")
    psql_bin = _find_pg_bin("psql")
    if not (initdb_bin and pg_ctl_bin and psql_bin):
        pytest.skip("PostgreSQL binaries not available")

    tmp_dir = tmp_path_factory.mktemp("pg_phase3")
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
        yield {"admin": admin_url, "backend": backend_url}
    finally:
        subprocess.run([pg_ctl_bin, "-D", str(data_dir), "stop", "-m", "immediate"], check=False, capture_output=True)


@pytest.fixture()
def clean_pg(pg_urls: dict[str, str]):
    with psycopg.connect(pg_urls["admin"]) as conn:
        with conn.transaction():
            conn.execute("TRUNCATE TABLE auth.users, public.sync_leases, public.rate_limits CASCADE")
    return pg_urls


def _seed_auth_user(admin_url: str, uid: str | None = None, email: str = "student@college.edu") -> str:
    resolved = uid or str(uuid.uuid4())
    with psycopg.connect(admin_url) as conn:
        with conn.transaction():
            conn.execute("INSERT INTO auth.users (id, email) VALUES (%s::uuid, %s)", (resolved, email))
    return resolved


def test_legacy_auth_routes_and_scripts_are_removed(clean_pg: dict[str, str]):
    app = create_app(
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            app_encryption_key=TEST_FERNET_KEY,
        )
    )
    paths = {getattr(r, "path", "") for r in app.routes}
    for dead_path in [
        "/api/auth/register",
        "/api/auth/login",
        "/api/auth/logout",
        "/api/auth/change-password",
        "/api/auth/recovery-key",
        "/api/auth/forgot-password",
        "/api/auth/reset-password",
        "/api/admin/password-resets",
    ]:
        assert dead_path not in paths
    assert not (PROJECT_ROOT / "backend" / "scripts" / "reset_password.py").exists()


def test_jwks_jwt_verification_caching_rotation_and_constant_errors(clean_pg: dict[str, str]):
    uid = _seed_auth_user(clean_pg["admin"])
    priv1, jwk1 = _ec_keypair_and_jwk("kid-1")
    priv2, jwk2 = _ec_keypair_and_jwk("kid-2")

    state = {"keys": [jwk1], "fetches": 0}

    def _jwks_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == f"{TEST_SUPABASE_URL}/auth/v1/.well-known/jwks.json"
        state["fetches"] += 1
        return httpx.Response(200, json={"keys": state["keys"]})

    mock_http = httpx.Client(transport=httpx.MockTransport(_jwks_handler))
    verifier = SupabaseJWTVerifier(supabase_url=TEST_SUPABASE_URL, jwks_ttl_seconds=300.0, http_client=mock_http)
    assert state["fetches"] == 0  # zero network calls at construction time

    app = create_app(
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            app_encryption_key=TEST_FERNET_KEY,
        )
    )
    app.state.jwt_verifier = verifier

    with TestClient(app) as client:
        # 1. Valid ES256 token -> fetches JWKS once, lazily creates profile, caches JWKS
        tok1 = _sign_es256(priv1, "kid-1", _base_claims(uid))
        res1 = client.get("/api/bootstrap", headers={"Authorization": f"Bearer {tok1}"})
        assert res1.status_code == 200
        assert res1.json()["status"]["user"]["id"] == uid
        assert res1.json()["status"]["user"]["email"] == "student@college.edu"
        assert state["fetches"] == 1

        # Second request hits cached JWKS without network refetch
        res2 = client.get("/api/counts", headers={"Authorization": f"Bearer {tok1}"})
        assert res2.status_code == 200
        assert state["fetches"] == 1

        # 2. Key rotation (unknown kid) -> refetches JWKS once and succeeds
        state["keys"] = [jwk1, jwk2]
        tok2 = _sign_es256(priv2, "kid-2", _base_claims(uid))
        res3 = client.get("/api/status", headers={"Authorization": f"Bearer {tok2}"})
        assert res3.status_code == 200
        assert state["fetches"] == 2

        # Unknown kid not in refreshed JWKS -> refetches once and rejects with constant 401
        tok_missing_kid = _sign_es256(priv2, "kid-unknown", _base_claims(uid))
        bad_kid_res = client.get("/api/status", headers={"Authorization": f"Bearer {tok_missing_kid}"})
        assert bad_kid_res.status_code == 401
        assert state["fetches"] == 3

        # 3. Every invalid/rejected token variant produces identical 401 body + WWW-Authenticate
        other_priv, _ = _ec_keypair_and_jwk("kid-1")
        alg_none_tok = jwt.encode(_base_claims(uid), key=None, algorithm=None)  # type: ignore[arg-type]
        claims_missing_sub = _base_claims(uid)
        claims_missing_sub.pop("sub", None)
        bad_cases = [
            {},  # missing header
            {"Authorization": "Basic abc"},  # wrong scheme
            {"Authorization": f"Bearer {_sign_es256(priv1, 'kid-1', _base_claims(uid, exp_delta=timedelta(seconds=-10)))}"},
            {"Authorization": f"Bearer {_sign_es256(other_priv, 'kid-1', _base_claims(uid))}"},
            {"Authorization": f"Bearer {_sign_es256(priv1, 'kid-1', _base_claims(uid, iss='https://other.supabase.co/auth/v1'))}"},
            {"Authorization": f"Bearer {_sign_es256(priv1, 'kid-1', _base_claims(uid, aud='anon'))}"},
            {"Authorization": f"Bearer {_sign_es256(priv1, 'kid-1', _base_claims(uid, role='anon'))}"},
            {"Authorization": f"Bearer {_sign_es256(priv1, 'kid-1', _base_claims(uid, role='service_role'))}"},
            {"Authorization": f"Bearer {_sign_es256(priv1, 'kid-1', _base_claims(uid, is_anonymous=True))}"},
            {"Authorization": f"Bearer {_sign_es256(priv1, 'kid-1', claims_missing_sub)}"},
            {"Authorization": f"Bearer {_sign_es256(priv1, 'kid-1', _base_claims('not-a-uuid'))}"},
            {"Authorization": f"Bearer {alg_none_tok}"},
        ]
        for hdrs in bad_cases:
            r = client.get("/api/status", headers=hdrs)
            assert r.status_code == 401
            body = r.json()
            assert body["error"] == "unauthorized"
            assert body["message"] == CONSTANT_AUTH_ERROR
            assert body["detail"] == CONSTANT_AUTH_ERROR
            assert isinstance(body["request_id"], str) and body["request_id"]
            assert r.headers.get("x-request-id") == body["request_id"]
            assert r.headers.get("www-authenticate") == "Bearer"


def test_cors_explicit_origins_no_credentials_and_limited_headers(clean_pg: dict[str, str]):
    app = create_app(
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            allowed_origins=["https://gist-steel.vercel.app", "*"],
            app_encryption_key=TEST_FERNET_KEY,
        )
    )
    with TestClient(app) as client:
        allowed_preflight = client.options(
            "/api/bootstrap",
            headers={
                "Origin": "https://gist-steel.vercel.app",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization, Content-Type",
            },
        )
        assert allowed_preflight.status_code == 200
        assert allowed_preflight.headers.get("access-control-allow-origin") == "https://gist-steel.vercel.app"
        assert allowed_preflight.headers.get("access-control-allow-credentials") != "true"
        allowed_hdrs = {
            h.strip().lower()
            for h in allowed_preflight.headers.get("access-control-allow-headers", "").split(",")
            if h.strip()
        }
        assert {"authorization", "content-type"}.issubset(allowed_hdrs)
        assert "*" not in allowed_hdrs
        # Starlette adds only Fetch CORS-safelisted headers alongside configured allow_headers
        assert allowed_hdrs.issubset({"authorization", "content-type", "accept", "accept-language", "content-language"})

        disallowed_header_preflight = client.options(
            "/api/bootstrap",
            headers={
                "Origin": "https://gist-steel.vercel.app",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "X-Custom-Evil",
            },
        )
        assert disallowed_header_preflight.status_code == 400

        denied_preflight = client.options(
            "/api/bootstrap",
            headers={
                "Origin": "https://evil.example.com",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization",
            },
        )
        assert "access-control-allow-origin" not in denied_preflight.headers


def test_export_disconnect_and_idempotent_account_deletion(clean_pg: dict[str, str], monkeypatch: pytest.MonkeyPatch):
    uid = _seed_auth_user(clean_pg["admin"], email="delete-me@college.edu")
    priv, jwk = _ec_keypair_and_jwk("kid-export")
    mock_jwks = httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"keys": [jwk]}))
    )
    token = _sign_es256(priv, "kid-export", _base_claims(uid))
    auth_hdr = {"Authorization": f"Bearer {token}"}

    revoked_calls: list[tuple[int | None, str, str]] = []

    async def _fake_revoke(api_id: int | None, api_hash: str, session_string: str) -> None:
        revoked_calls.append((api_id, api_hash, session_string))

    monkeypatch.setattr("backend.app.main.revoke_telegram_session", _fake_revoke)

    admin_calls: list[dict[str, Any]] = []
    admin_state = {"deleted": False, "fail": False}

    def _admin_handler(request: httpx.Request) -> httpx.Response:
        admin_calls.append(
            {
                "method": request.method,
                "url": str(request.url),
                "apikey": request.headers.get("apikey"),
                "authorization": request.headers.get("authorization"),
            }
        )
        if admin_state["fail"]:
            return httpx.Response(500, json={"error": "upstream oops"})
        if admin_state["deleted"]:
            return httpx.Response(404, json={"msg": "User not found"})
        admin_state["deleted"] = True
        return httpx.Response(200, json={})

    app = create_app(
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            supabase_service_role_key="sb_secret_super_private_test_key",
            app_encryption_key=TEST_FERNET_KEY,
        )
    )
    app.state.jwt_verifier = SupabaseJWTVerifier(supabase_url=TEST_SUPABASE_URL, http_client=mock_jwks)
    app.state.auth_admin_http_client = httpx.AsyncClient(transport=httpx.MockTransport(_admin_handler))

    with TestClient(app) as client:
        db: Database = app.state.db
        box: SecretBox = app.state.secret_box

        # Seed profile, encrypted Telegram session + Gemini key, group, and update
        db.ensure_profile(uid, email="delete-me@college.edu", display_name="Pri")
        db.update_user_telegram(
            uid,
            123456,
            box.encrypt("tg-api-hash-secret"),
            box.encrypt("tg-session-string-secret"),
            "+9198••••210",
            "Pri Telegram",
        )
        db.update_user_gemini_key(uid, box.encrypt("AIza-raw-gemini-secret-999"), "AIza••••999", status="active")
        grp = db.add_manual_group(uid, "-100999", "Studio Group")
        db.upsert_update(
            {
                "section": "academic",
                "kind": "deadline",
                "subject": "Studio",
                "title": "Exported Item",
                "summary": "Check JSON",
                "urgency": 4,
                "due_date": "2026-12-10",
                "sender_name": "CR",
                "primary_msg_id": 11,
                "msg_timestamp": "2026-12-01T06:00:00Z",
            },
            user_id=uid,
            group_id=grp["id"],
            group_title="Studio Group",
        )

        # 1. GET /api/me/export excludes all secrets/ciphertexts
        exp_res = client.get("/api/me/export", headers=auth_hdr)
        assert exp_res.status_code == 200
        raw_export = json.dumps(exp_res.json(), ensure_ascii=False)
        assert "Exported Item" in raw_export
        assert "Studio Group" in raw_export
        assert exp_res.json()["connections"]["gemini"]["gemini_key_hint"] == "AIza••••999"
        for forbidden in [
            "tg-api-hash-secret",
            "tg-session-string-secret",
            "AIza-raw-gemini-secret-999",
            "gemini_api_key_enc",
            "telegram_session_string_enc",
            "telegram_api_hash_enc",
            "gAAAAA",
        ]:
            assert forbidden not in raw_export

        # 2. POST /api/connections/telegram/disconnect revokes Telethon session and clears DB credentials
        disc_res = client.post("/api/connections/telegram/disconnect", headers=auth_hdr)
        assert disc_res.status_code == 200
        assert revoked_calls == [(123456, "tg-api-hash-secret", "tg-session-string-secret")]
        assert db.get_telegram_connection(uid)["status"] == "disconnected"

        # Re-seed active Telegram creds before testing full account deletion
        db.update_user_telegram(
            uid,
            123456,
            box.encrypt("tg-api-hash-secret"),
            box.encrypt("tg-session-string-secret"),
            "+9198••••210",
            "Pri Telegram",
        )

        # 3. Admin API 5xx returns 502 and NEVER leaks service_role key
        admin_state["fail"] = True
        fail_res = client.delete("/api/me", headers=auth_hdr)
        assert fail_res.status_code == 502
        assert "sb_secret_super_private_test_key" not in fail_res.text

        # 4. Retry DELETE /api/me succeeds idempotently (Postgres already clean -> calls Admin delete)
        admin_state["fail"] = False
        del_res = client.delete("/api/me", headers=auth_hdr)
        assert del_res.status_code == 200
        assert del_res.json() == {"ok": True, "deleted": True}
        assert len(admin_calls) == 2
        assert admin_calls[-1]["url"] == f"{TEST_SUPABASE_URL}/auth/v1/admin/users/{uid}"
        assert admin_calls[-1]["apikey"] == "sb_secret_super_private_test_key"

        # Profile and user rows stay deleted (must not resurrect profile during DELETE retry)
        assert db.get_profile(uid) is None
        assert db.list_monitored_groups(uid) == []

        # 5. Third DELETE /api/me when Admin returns 404 is STILL idempotent 200
        retry_res = client.delete("/api/me", headers=auth_hdr)
        assert retry_res.status_code == 200
        assert retry_res.json() == {"ok": True, "deleted": True}
        assert db.get_profile(uid) is None
