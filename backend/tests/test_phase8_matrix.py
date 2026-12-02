"""Phase 8 verification matrix: exhaustive cross-user route isolation and Telegram 2FA/error/disconnect lifecycle."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import jwt
import psycopg
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from telethon.crypto import AuthKey
from telethon.errors import (
    FloodWaitError,
    PhoneCodeExpiredError,
    PhoneNumberInvalidError,
    SessionPasswordNeededError,
)
from telethon.sessions import StringSession

from backend.app.config import Settings
from backend.app.database import Database
from backend.app.main import create_app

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


def _valid_tg_session() -> str:
    sess = StringSession()
    sess.set_dc(1, "127.0.0.1", 443)
    sess.auth_key = AuthKey(b"y" * 256)
    return sess.save()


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

    data_dir = tmp_path_factory.mktemp("pg_phase8_data")
    log_file = data_dir.parent / "pg_phase8.log"
    port = _free_port()

    subprocess.run(
        [initdb_bin, "-D", str(data_dir), "-U", "postgres", "-A", "trust", "--encoding=UTF8", "--locale=C"],
        check=True,
        capture_output=True,
        text=True,
    )
    opts = f"-p {port} -h 127.0.0.1 -k ''"
    subprocess.run(
        [pg_ctl_bin, "-D", str(data_dir), "-l", str(log_file), "-o", opts, "start"],
        check=True,
        capture_output=True,
        text=True,
    )
    admin_url = f"postgresql://postgres@127.0.0.1:{port}/postgres"
    backend_url = f"postgresql://app_backend:backend_pass@127.0.0.1:{port}/postgres"
    try:
        bootstrap_sql = """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF;
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated NOLOGIN; END IF;
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'service_role') THEN CREATE ROLE service_role NOLOGIN BYPASSRLS; END IF;
        END $$;
        CREATE SCHEMA IF NOT EXISTS auth;
        CREATE TABLE IF NOT EXISTS auth.users (id uuid PRIMARY KEY, email text UNIQUE NOT NULL);
        """
        subprocess.run([psql_bin, admin_url, "-v", "ON_ERROR_STOP=1", "-c", bootstrap_sql], check=True, capture_output=True)
        subprocess.run([psql_bin, admin_url, "-v", "ON_ERROR_STOP=1", "-f", str(MIGRATION_PATH)], check=True, capture_output=True)
        subprocess.run(
            [psql_bin, admin_url, "-v", "ON_ERROR_STOP=1", "-c", "ALTER ROLE app_backend WITH LOGIN PASSWORD 'backend_pass';"],
            check=True,
            capture_output=True,
        )
        yield {"admin": admin_url, "backend": backend_url}
    finally:
        subprocess.run([pg_ctl_bin, "-D", str(data_dir), "stop", "-m", "immediate"], check=False, capture_output=True)


@pytest.fixture()
def clean_pg(pg_urls: dict[str, str]):
    with psycopg.connect(pg_urls["admin"]) as conn, conn.transaction():
        conn.execute("TRUNCATE TABLE auth.users, public.sync_leases, public.rate_limits CASCADE")
    return pg_urls


def _seed_user(admin_url: str, email: str) -> str:
    uid = str(uuid.uuid4())
    with psycopg.connect(admin_url) as conn, conn.transaction():
        conn.execute("INSERT INTO auth.users (id, email) VALUES (%s::uuid, %s)", (uid, email))
        conn.execute(
            "INSERT INTO public.profiles (id, email, display_name, timezone) VALUES (%s::uuid, %s, %s, 'Asia/Kolkata')",
            (uid, email, email.split("@")[0].title()),
        )
    return uid


def _auth_for_users(users: dict[str, str]) -> tuple[httpx.Client, dict[str, str]]:
    priv = ec.generate_private_key(ec.SECP256R1())
    jwk_dict = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(priv.public_key()))
    jwk_dict.update({"kid": "kid-p8", "alg": "ES256", "use": "sig"})

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"keys": [jwk_dict]})

    now = datetime.now(timezone.utc)
    tokens: dict[str, str] = {}
    for label, (uid, email) in users.items():
        tokens[label] = jwt.encode(
            {
                "sub": uid,
                "email": email,
                "aud": "authenticated",
                "role": "authenticated",
                "iss": f"{TEST_SUPABASE_URL}/auth/v1",
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(minutes=15)).timestamp()),
            },
            priv,
            algorithm="ES256",
            headers={"kid": "kid-p8"},
        )
    return httpx.Client(transport=httpx.MockTransport(handler)), tokens


def test_cross_user_isolation_across_every_planner_and_export_route(clean_pg: dict[str, str]):
    uid_a = _seed_user(clean_pg["admin"], "alice-p8@campus.edu")
    uid_b = _seed_user(clean_pg["admin"], "bob-p8@campus.edu")
    jwks_client, tokens = _auth_for_users(
        {
            "a": (uid_a, "alice-p8@campus.edu"),
            "b": (uid_b, "bob-p8@campus.edu"),
        }
    )

    with Database(clean_pg["backend"]) as db:
        grp_b = db.add_manual_group(uid_b, "-100999", "Bob Private Group")
        bob_id = db.upsert_update(
            {
                "section": "academic",
                "kind": "info",
                "subject": "Secret",
                "title": "Bob Confidential Note",
                "primary_msg_id": 500,
                "msg_timestamp": datetime.now(timezone.utc).isoformat(),
            },
            user_id=uid_b,
            group_id=grp_b["id"],
            group_title="Bob Private Group",
        )
        assert bob_id is not None

    app = create_app(
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            app_encryption_key=TEST_FERNET_KEY,
        )
    )
    app.state.jwt_verifier._http_client = jwks_client

    hdr_a = {"Authorization": f"Bearer {tokens['a']}"}
    hdr_b = {"Authorization": f"Bearer {tokens['b']}"}

    with TestClient(app) as client:
        # User A sees zero Bob rows across updates, bootstrap, groups, and export
        assert client.get("/api/updates", headers=hdr_a, params={"include_past": "true"}).json()["items"] == []
        boot_a = client.get("/api/bootstrap", headers=hdr_a, params={"include_past": "true"}).json()
        assert boot_a["items"] == []
        assert client.get("/api/groups", headers=hdr_a).json()["groups"] == []

        export_a = client.get("/api/me/export", headers=hdr_a).json()
        assert export_a["updates"] == []
        assert export_a["monitored_groups"] == []
        assert export_a["profile"]["id"] == uid_a

        # Every mutation endpoint targeting Bob's item returns 404 or affects 0 rows
        assert client.patch(f"/api/updates/{bob_id}", headers=hdr_a, json={"status": "done"}).status_code == 404
        assert client.delete(f"/api/updates/{bob_id}", headers=hdr_a).status_code == 404
        assert client.post(f"/api/updates/{bob_id}/acknowledge", headers=hdr_a).status_code == 404
        assert client.post(f"/api/updates/{bob_id}/restore", headers=hdr_a).status_code == 404
        assert client.post(f"/api/updates/{bob_id}/accept-suggestion", headers=hdr_a).status_code == 404
        assert client.post(f"/api/updates/{bob_id}/ignore-suggestion", headers=hdr_a).status_code == 404
        assert client.post(f"/api/updates/{bob_id}/keep-pinned", headers=hdr_a).status_code == 404

        reord = client.post("/api/updates/reorder", headers=hdr_a, json={"ordered_ids": [bob_id]})
        assert reord.status_code == 200 and reord.json()["updated"] == 0
        rest_many = client.post("/api/updates/restore-many", headers=hdr_a, json={"ids": [bob_id]})
        assert rest_many.status_code == 200 and rest_many.json()["restored"] == 0

        # Bob's item remains untouched
        bob_items = client.get("/api/updates", headers=hdr_b, params={"include_past": "true"}).json()["items"]
        assert len(bob_items) == 1
        assert bob_items[0]["title"] == "Bob Confidential Note"
        assert bob_items[0]["manual_order"] is None
        assert bob_items[0]["acknowledged_at"] is None


def test_telegram_2fa_expired_code_floodwait_phone_invalid_and_disconnect_guarantee(
    clean_pg: dict[str, str], monkeypatch: pytest.MonkeyPatch
):
    uid = _seed_user(clean_pg["admin"], "tg-p8@campus.edu")
    jwks_client, tokens = _auth_for_users({"u": (uid, "tg-p8@campus.edu")})
    hdrs = {"Authorization": f"Bearer {tokens['u']}"}

    counters = {"connects": 0, "disconnects": 0}
    valid_sess = _valid_tg_session()

    class _FakeTG:
        mode = "2fa_flow"

        def __init__(self, *args: Any, **kwargs: Any):
            self.session = SimpleNamespace(save=lambda: valid_sess)

        async def connect(self):
            counters["connects"] += 1

        async def disconnect(self):
            counters["disconnects"] += 1

        async def is_user_authorized(self):
            return False

        async def send_code_request(self, _phone: str):
            if _FakeTG.mode == "bad_phone":
                raise PhoneNumberInvalidError(request=None)
            if _FakeTG.mode == "flood_start":
                err = FloodWaitError(request=None, capture=45)
                err.seconds = 45
                raise err
            return SimpleNamespace(phone_code_hash="hash-2fa")

        async def sign_in(self, **kwargs: Any):
            if _FakeTG.mode == "expired_code":
                raise PhoneCodeExpiredError(request=None)
            if _FakeTG.mode == "flood_verify":
                err = FloodWaitError(request=None, capture=30)
                err.seconds = 30
                raise err
            if _FakeTG.mode == "2fa_flow" and "code" in kwargs:
                raise SessionPasswordNeededError(request=None)
            return SimpleNamespace(first_name="Pri", last_name="TwoFA", username="pri2fa")

        async def get_me(self):
            return SimpleNamespace(first_name="Pri", last_name="TwoFA", username="pri2fa")

    monkeypatch.setattr("backend.app.telegram_sync.TelegramClient", _FakeTG)
    app = create_app(
        Settings(
            database_url_backend=clean_pg["backend"],
            supabase_url=TEST_SUPABASE_URL,
            app_encryption_key=TEST_FERNET_KEY,
        )
    )
    app.state.jwt_verifier._http_client = jwks_client

    with TestClient(app) as client:
        # 1. Invalid phone number -> friendly 400 + disconnect called
        _FakeTG.mode = "bad_phone"
        r_phone = client.post(
            "/api/connections/telegram/start",
            headers=hdrs,
            json={"api_id": 12345, "api_hash": "hashvalue123", "phone": "+100000"},
        )
        assert r_phone.status_code == 400
        assert "Invalid phone number" in r_phone.json()["message"]

        # 2. FloodWait during start -> friendly 400 + disconnect called
        _FakeTG.mode = "flood_start"
        r_fl_start = client.post(
            "/api/connections/telegram/start",
            headers=hdrs,
            json={"api_id": 12345, "api_hash": "hashvalue123", "phone": "+919876543210"},
        )
        assert r_fl_start.status_code == 400
        assert "rate limit" in r_fl_start.json()["message"].lower()

        # 3. Expired OTP deletes flow (single-use)
        _FakeTG.mode = "2fa_flow"
        flow_exp = client.post(
            "/api/connections/telegram/start",
            headers=hdrs,
            json={"api_id": 12345, "api_hash": "hashvalue123", "phone": "+919876543210"},
        ).json()["flow_id"]
        _FakeTG.mode = "expired_code"
        r_exp = client.post("/api/connections/telegram/verify", headers=hdrs, json={"flow_id": flow_exp, "code": "11111"})
        assert r_exp.status_code == 400
        assert "expired" in r_exp.json()["message"].lower()
        assert client.post("/api/connections/telegram/verify", headers=hdrs, json={"flow_id": flow_exp, "code": "11111"}).status_code == 404

        # 4. FloodWait during verify deletes flow
        _FakeTG.mode = "2fa_flow"
        flow_fl = client.post(
            "/api/connections/telegram/start",
            headers=hdrs,
            json={"api_id": 12345, "api_hash": "hashvalue123", "phone": "+919876543210"},
        ).json()["flow_id"]
        _FakeTG.mode = "flood_verify"
        r_fl_v = client.post("/api/connections/telegram/verify", headers=hdrs, json={"flow_id": flow_fl, "code": "11111"})
        assert r_fl_v.status_code == 400
        assert "Wait 30" in r_fl_v.json()["message"]

        # 5. Full 2FA handshake: awaiting_code -> password_required -> awaiting_password -> connected -> single-use deleted
        _FakeTG.mode = "2fa_flow"
        flow_2fa = client.post(
            "/api/connections/telegram/start",
            headers=hdrs,
            json={"api_id": 12345, "api_hash": "hashvalue123", "phone": "+919876543210"},
        ).json()["flow_id"]

        step1 = client.post(
            "/api/connections/telegram/verify",
            headers=hdrs,
            json={"flow_id": flow_2fa, "code": "55555"},
        )
        assert step1.status_code == 200
        assert step1.json()["status"] == "password_required"

        step2 = client.post(
            "/api/connections/telegram/verify",
            headers=hdrs,
            json={"flow_id": flow_2fa, "password": "cloud-2fa-password"},
        )
        assert step2.status_code == 200
        assert step2.json()["status"] == "connected"

        # Single-use enforced even after successful completion
        replay = client.post(
            "/api/connections/telegram/verify",
            headers=hdrs,
            json={"flow_id": flow_2fa, "password": "cloud-2fa-password"},
        )
        assert replay.status_code == 404

    assert counters["connects"] > 0
    assert counters["disconnects"] == counters["connects"]
