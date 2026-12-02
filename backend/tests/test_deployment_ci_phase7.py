"""Phase 7 tests: frontend bundle secret scan, role setup script, and encrypted pg_dump/pg_restore verification."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from cryptography.fernet import Fernet
from psycopg import sql

from backend.app.database import Database
from backend.app.security import SecretBox, is_valid_fernet_key
from scripts.backup_restore import run_encrypted_backup, run_encrypted_restore
from scripts.check_frontend_bundle import scan_bundle_directory
from scripts.setup_supabase_roles import configure_runtime_roles, generate_encryption_key

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MIGRATION_PATH = PROJECT_ROOT / "supabase" / "migrations" / "20261202064000_init_schema.sql"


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

    data_dir = tmp_path_factory.mktemp("pg_phase7_data")
    log_file = data_dir.parent / "pg_phase7.log"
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
    backend_url = f"postgresql://app_backend:backend_pass_p7_strong@127.0.0.1:{port}/postgres"
    worker_url = f"postgresql://app_worker:worker_pass_p7_strong@127.0.0.1:{port}/postgres"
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
            [
                psql_bin,
                admin_url,
                "-v",
                "ON_ERROR_STOP=1",
                "-c",
                "ALTER ROLE app_backend WITH LOGIN PASSWORD 'backend_pass_p7_strong'; "
                "ALTER ROLE app_worker WITH LOGIN PASSWORD 'worker_pass_p7_strong';",
            ],
            check=True,
            capture_output=True,
        )
        yield {"admin": admin_url, "backend": backend_url, "worker": worker_url}
    finally:
        subprocess.run([pg_ctl_bin, "-D", str(data_dir), "stop", "-m", "immediate"], check=False, capture_output=True)


def test_frontend_bundle_secret_scanner_detects_leaks_and_passes_clean_dist(tmp_path: Path):
    # Real built frontend dist (if present locally) must contain zero secret or DB URL leaks
    real_dist = PROJECT_ROOT / "frontend" / "dist"
    if real_dist.exists():
        assert scan_bundle_directory(real_dist) == []

    clean_dist = tmp_path / "clean_dist"
    clean_dist.mkdir()
    (clean_dist / "index.html").write_text("<html><script src='/assets/index.js'></script></html>", encoding="utf-8")
    assets = clean_dist / "assets"
    assets.mkdir()
    (assets / "index.js").write_text("const key = 'sb_publishable_safe_key';", encoding="utf-8")
    assert scan_bundle_directory(clean_dist) == []

    # Any leaked service_role, sb_secret_, or postgres URL triggers non-empty findings
    leaky_js = assets / "index.js"
    leaky_js.write_text(
        "const s='service_role'; const pw='postgresql://app_backend:pw@db.host:6543/postgres'; const k='sb_secret_abc123456';",
        encoding="utf-8",
    )
    findings = scan_bundle_directory(clean_dist)
    patterns = {f["pattern"] for f in findings}
    assert {"service_role_literal", "db_url_scheme", "supabase_secret_key"} <= patterns


def test_setup_supabase_roles_and_key_generation(pg_urls: dict[str, str]):
    generated_key = generate_encryption_key()
    assert is_valid_fernet_key(generated_key)

    with pytest.raises(RuntimeError, match="16"):
        configure_runtime_roles(
            admin_db_url=pg_urls["admin"],
            backend_password="short",
            worker_password="short",
        )

    # Preserve configured login passwords while verifying role and RLS invariants
    parsed_b = pg_urls["backend"].split("://", 1)[1].split("@", 1)[0].split(":", 1)[1]
    parsed_w = pg_urls["worker"].split("://", 1)[1].split("@", 1)[0].split(":", 1)[1]
    back_pw = parsed_b if len(parsed_b) >= 16 else "backend_pass_p7_strong_pw"
    work_pw = parsed_w if len(parsed_w) >= 16 else "worker_pass_p7_strong_pw"
    try:
        res = configure_runtime_roles(
            admin_db_url=pg_urls["admin"],
            backend_password=back_pw,
            worker_password=work_pw,
        )
        assert res["anon_or_auth_table_grants"] == 0
        assert res["tables_missing_forced_rls"] == 0
        role_map = {r["rolname"]: r for r in res["roles"]}
        assert role_map["app_backend"]["rolbypassrls"] is False
        assert role_map["app_backend"]["rolsuper"] is False
        assert role_map["app_worker"]["rolbypassrls"] is False
        assert role_map["app_worker"]["rolsuper"] is False
    finally:
        # Restore original test password if CI password was shorter than 16 chars
        if parsed_b != back_pw or parsed_w != work_pw:
            with psycopg.connect(pg_urls["admin"]) as conn, conn.transaction():
                conn.execute(
                    sql.SQL("ALTER ROLE app_backend WITH PASSWORD {}").format(
                        sql.Literal(parsed_b)
                    )
                )
                conn.execute(
                    sql.SQL("ALTER ROLE app_worker WITH PASSWORD {}").format(
                        sql.Literal(parsed_w)
                    )
                )


def test_encrypted_pg_dump_and_verified_restore_into_fresh_database(pg_urls: dict[str, str], tmp_path: Path):
    if not (shutil.which("pg_dump") and shutil.which("pg_restore")):
        pytest.skip("pg_dump / pg_restore not installed")

    with psycopg.connect(pg_urls["admin"]) as conn, conn.transaction():
        conn.execute("TRUNCATE TABLE auth.users, public.sync_leases, public.rate_limits CASCADE")

    uid = str(uuid4())
    app_key = Fernet.generate_key().decode("ascii")
    backup_key = Fernet.generate_key().decode("ascii")
    app_box = SecretBox(app_key)

    with psycopg.connect(pg_urls["admin"]) as conn, conn.transaction():
        conn.execute("INSERT INTO auth.users (id, email) VALUES (%s::uuid, %s)", (uid, "dr-user@campus.edu"))
        conn.execute(
            "INSERT INTO public.profiles (id, email, display_name, timezone) VALUES (%s::uuid, %s, %s, 'America/New_York')",
            (uid, "dr-user@campus.edu", "Disaster Recovery User"),
        )

    with Database(pg_urls["backend"]) as db:
        db.update_user_gemini_key(uid, app_box.encrypt("AIza-dr-gemini-secret"), "AIza••••ret")
        db.update_user_telegram(
            uid,
            123456,
            app_box.encrypt("tg-dr-api-hash"),
            app_box.encrypt("tg-dr-session-string"),
            "+1415••••999",
            "DR TG",
        )
        grp = db.add_manual_group(uid, "-100777888", "DR Group")
        db.upsert_update(
            {
                "section": "academic",
                "kind": "deadline",
                "subject": "OS",
                "title": "Survives Backup & Restore",
                "summary": "Critical project deadline",
                "urgency": 5,
                "primary_msg_id": 901,
            },
            user_id=uid,
            group_id=grp["id"],
            group_title="DR Group",
        )

    enc_dump = tmp_path / "gist-dr.dump.enc"
    bk_info = run_encrypted_backup(
        db_url=pg_urls["admin"],
        output_path=enc_dump,
        encryption_key=backup_key,
        schemas=("public",),
    )
    assert bk_info["plaintext_bytes"] > 0
    assert bk_info["encrypted_bytes"] > 0

    # Ciphertext file on disk must never contain plaintext markers or unencrypted strings
    raw_enc_bytes = enc_dump.read_bytes()
    assert b"Survives Backup & Restore" not in raw_enc_bytes
    assert b"dr-user@campus.edu" not in raw_enc_bytes

    # Spin up a clean second database ("dr_restore_target") on the same Postgres instance,
    # apply migrations + auth user ID, and verify restore end-to-end
    base_admin, _, _orig_db = pg_urls["admin"].rpartition("/")
    restore_db_name = f"dr_target_{uuid4().hex[:8]}"
    restore_url = f"{base_admin}/{restore_db_name}"

    with psycopg.connect(pg_urls["admin"], autocommit=True) as admin_conn:
        admin_conn.execute(f"CREATE DATABASE {restore_db_name}")

    try:
        psql_bin = _find_pg_bin("psql")
        assert psql_bin is not None
        bootstrap_target = """
        CREATE SCHEMA IF NOT EXISTS auth;
        CREATE TABLE IF NOT EXISTS auth.users (id uuid PRIMARY KEY, email text UNIQUE NOT NULL);
        """
        subprocess.run([psql_bin, restore_url, "-v", "ON_ERROR_STOP=1", "-c", bootstrap_target], check=True, capture_output=True)
        subprocess.run([psql_bin, restore_url, "-v", "ON_ERROR_STOP=1", "-f", str(MIGRATION_PATH)], check=True, capture_output=True)

        with psycopg.connect(restore_url) as rconn, rconn.transaction():
            rconn.execute("INSERT INTO auth.users (id, email) VALUES (%s::uuid, %s)", (uid, "dr-user@campus.edu"))

        run_encrypted_restore(
            db_url=restore_url,
            input_path=enc_dump,
            encryption_key=backup_key,
            data_only=True,
        )

        # Verify every restored row and Fernet decryption cleanly
        with psycopg.connect(restore_url) as rconn:
            prof = rconn.execute("SELECT email, timezone FROM public.profiles WHERE id = %s::uuid", (uid,)).fetchone()
            assert prof == ("dr-user@campus.edu", "America/New_York")

            upd = rconn.execute("SELECT title, subject FROM public.updates WHERE user_id = %s::uuid", (uid,)).fetchone()
            assert upd == ("Survives Backup & Restore", "OS")

            sec = rconn.execute("SELECT gemini_api_key_enc FROM public.user_secrets WHERE user_id = %s::uuid", (uid,)).fetchone()
            assert sec is not None and app_box.decrypt(sec[0]) == "AIza-dr-gemini-secret"

            tg = rconn.execute(
                "SELECT telegram_api_hash_enc, telegram_session_string_enc FROM public.telegram_connections WHERE user_id = %s::uuid",
                (uid,),
            ).fetchone()
            assert tg is not None
            assert app_box.decrypt(tg[0]) == "tg-dr-api-hash"
            assert app_box.decrypt(tg[1]) == "tg-dr-session-string"
    finally:
        with psycopg.connect(pg_urls["admin"], autocommit=True) as admin_conn:
            admin_conn.execute(f"DROP DATABASE IF EXISTS {restore_db_name} WITH (FORCE)")
