"""Phase 1 tests: verify Supabase Postgres schema, constraints, idempotency, roles, and RLS isolation."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import uuid
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MIGRATION_PATH = PROJECT_ROOT / "supabase" / "migrations" / "20261202064000_init_schema.sql"
MIGRATIONS = sorted((PROJECT_ROOT / "supabase" / "migrations").glob("*.sql"))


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


@pytest.fixture()
def pg_url(tmp_path: Path):
    """Spin up an isolated local PostgreSQL cluster (or use TEST_ADMIN_DATABASE_URL in CI)."""
    env_url = os.getenv("TEST_ADMIN_DATABASE_URL", "").strip()
    if env_url:
        _run_psql(
            env_url,
            "DO $$ BEGIN IF to_regclass('public.sync_leases') IS NOT NULL THEN "
            "TRUNCATE TABLE auth.users, public.sync_leases, public.rate_limits CASCADE; END IF; END $$;",
        )
        yield env_url
        return

    initdb_bin = _find_pg_bin("initdb")
    pg_ctl_bin = _find_pg_bin("pg_ctl")
    psql_bin = _find_pg_bin("psql")
    if not (initdb_bin and pg_ctl_bin and psql_bin):
        pytest.skip("PostgreSQL binaries (initdb, pg_ctl, psql) not available")

    data_dir = tmp_path / "pgdata"
    port = _free_port()

    subprocess.run(
        [initdb_bin, "-D", str(data_dir), "-U", "postgres", "--auth=trust", "--encoding=UTF8"],
        check=True,
        capture_output=True,
        text=True,
    )
    opts = f"-p {port} -h 127.0.0.1 -k ''"
    start_res = subprocess.run(
        [pg_ctl_bin, "-D", str(data_dir), "-l", str(tmp_path / "pg.log"), "-o", opts, "start"],
        capture_output=True,
        text=True,
        check=False,
    )
    if start_res.returncode != 0:
        log_text = (tmp_path / "pg.log").read_text() if (tmp_path / "pg.log").exists() else ""
        raise RuntimeError(f"pg_ctl start failed: {start_res.stderr}\n{log_text}")
    url = f"postgresql://postgres@127.0.0.1:{port}/postgres"
    try:
        # Simulate Supabase's auth schema, auth.users table, and Data API roles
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
        res = _run_psql(url, bootstrap_sql)
        assert res.returncode == 0, res.stderr
        yield url
    finally:
        subprocess.run(
            [pg_ctl_bin, "-D", str(data_dir), "stop", "-m", "immediate"],
            check=False,
            capture_output=True,
        )


def _apply_all_migrations(pg_url: str) -> None:
    for mig in MIGRATIONS:
        res = _run_psql_file(pg_url, mig)
        assert res.returncode == 0, f"{mig.name}: {res.stderr}"


def test_phase1_migration_idempotent_roles_rls_and_constraints(pg_url: str):
    # 1. Run all migrations twice to prove idempotency
    _apply_all_migrations(pg_url)
    _apply_all_migrations(pg_url)

    # 2. Verify app_backend and app_worker are non-superuser, NOBYPASSRLS, non-owners
    roles_res = _run_psql(
        pg_url,
        "SELECT rolname || ':' || rolsuper || ':' || rolbypassrls FROM pg_roles WHERE rolname IN ('app_backend', 'app_worker') ORDER BY rolname;",
    )
    assert roles_res.returncode == 0, roles_res.stderr
    assert roles_res.stdout.strip().splitlines() == [
        "app_backend:false:false",
        "app_worker:false:false",
    ]

    owners_res = _run_psql(
        pg_url,
        "SELECT COUNT(*) FROM pg_tables WHERE schemaname = 'public' AND tableowner IN ('app_backend', 'app_worker');",
    )
    assert owners_res.returncode == 0
    assert owners_res.stdout.strip() == "0"

    # 3. Seed two auth.users rows and two distinct user datasets as superuser
    user_a = str(uuid.uuid4())
    user_b = str(uuid.uuid4())
    seed_sql = f"""
    INSERT INTO auth.users (id, email) VALUES ('{user_a}', 'alice@campus.edu'), ('{user_b}', 'bob@campus.edu');
    INSERT INTO public.profiles (id, email, display_name) VALUES ('{user_a}', 'alice@campus.edu', 'Alice'), ('{user_b}', 'bob@campus.edu', 'Bob');
    INSERT INTO public.user_secrets (user_id, gemini_api_key_enc, gemini_key_hint, gemini_key_status)
        VALUES ('{user_a}', 'enc-a', 'AIza••••a', 'active'), ('{user_b}', 'enc-b', 'AIza••••b', 'active');
    INSERT INTO public.telegram_connections (user_id, status) VALUES ('{user_a}', 'active'), ('{user_b}', 'disconnected');
    INSERT INTO public.monitored_groups (id, user_id, chat_id, title)
        VALUES ('11111111-1111-1111-1111-111111111111', '{user_a}', '-1001', 'Alice Group'),
               ('22222222-2222-2222-2222-222222222222', '{user_b}', '-1002', 'Bob Group');
    INSERT INTO public.updates (user_id, group_id, section, kind, title, primary_msg_id, source)
        VALUES ('{user_a}', '11111111-1111-1111-1111-111111111111', 'academic', 'deadline', 'Alice Jury', 101, 'telegram'),
               ('{user_b}', '22222222-2222-2222-2222-222222222222', 'events', 'event', 'Bob Fest', 101, 'telegram');
    -- Multiple personal todos with NULL group_id and NULL primary_msg_id must succeed per user
    INSERT INTO public.updates (user_id, group_id, section, kind, title, primary_msg_id, source, is_personal)
        VALUES ('{user_a}', NULL, 'academic', 'deadline', 'Personal 1', NULL, 'personal', true),
               ('{user_a}', NULL, 'academic', 'deadline', 'Personal 2', NULL, 'personal', true);
    """
    seed_res = _run_psql(pg_url, seed_sql)
    assert seed_res.returncode == 0, seed_res.stderr

    # 4. anon and authenticated must have ZERO privileges on all public tables
    for role in ("anon", "authenticated"):
        for tbl in (
            "profiles",
            "user_secrets",
            "telegram_connections",
            "telegram_login_flows",
            "monitored_groups",
            "updates",
            "user_state",
            "user_api_usage",
            "sync_jobs",
            "sync_leases",
            "rate_limits",
        ):
            r = _run_psql(pg_url, f"SET ROLE {role}; SELECT COUNT(*) FROM public.{tbl};")
            assert r.returncode != 0, f"{role} unexpectedly accessed public.{tbl}"
            assert "permission denied" in r.stderr.lower()

    # 5. app_backend must NOT be able to touch sync_leases
    lease_denied = _run_psql(pg_url, "SET ROLE app_backend; SELECT COUNT(*) FROM public.sync_leases;")
    assert lease_denied.returncode != 0
    assert "permission denied" in lease_denied.stderr.lower()

    # 6. Defense in depth: app_backend with unset app.user_id sees ZERO rows (even without WHERE clause!)
    no_ctx = _run_psql(
        pg_url,
        "BEGIN; SET LOCAL ROLE app_backend; SELECT COUNT(*) FROM public.updates; COMMIT;",
    )
    assert no_ctx.returncode == 0, no_ctx.stderr
    assert no_ctx.stdout.strip() == "0"

    # 7. app_backend scoped to Alice sees ONLY Alice's rows without WHERE user_id = ...
    alice_only = _run_psql(
        pg_url,
        f"""
        BEGIN;
        SET LOCAL ROLE app_backend;
        SELECT set_config('app.user_id', '{user_a}', true);
        SELECT COUNT(*) FROM public.updates;
        COMMIT;
        """,
    )
    assert alice_only.returncode == 0, alice_only.stderr
    # 1 group update + 2 personal todos = 3 (never Bob's row)
    assert alice_only.stdout.strip().splitlines()[-1] == "3"

    # Cross-user INSERT or UPDATE by Alice targeting Bob must fail RLS WITH CHECK / affect 0 rows
    cross_insert = _run_psql(
        pg_url,
        f"""
        BEGIN;
        SET LOCAL ROLE app_backend;
        SELECT set_config('app.user_id', '{user_a}', true);
        INSERT INTO public.updates (user_id, section, kind, title, source)
        VALUES ('{user_b}', 'academic', 'info', 'Injected', 'personal');
        COMMIT;
        """,
    )
    assert cross_insert.returncode != 0
    assert "row-level security" in cross_insert.stderr.lower()

    # 8. app_worker can query sync_jobs and sync_leases across users
    worker_ok = _run_psql(
        pg_url,
        f"""
        INSERT INTO public.sync_jobs (user_id, status) VALUES ('{user_a}', 'queued');
        BEGIN;
        SET LOCAL ROLE app_worker;
        SELECT COUNT(*) FROM public.sync_jobs;
        COMMIT;
        """,
    )
    assert worker_ok.returncode == 0, worker_ok.stderr
    assert worker_ok.stdout.strip().splitlines()[-1] == "1"

    # 9. Constraints: duplicate active sync_job per user fails; invalid enum fails; duplicate (user, group, msg) fails
    dup_job = _run_psql(
        pg_url,
        f"INSERT INTO public.sync_jobs (user_id, status) VALUES ('{user_a}', 'running');",
    )
    assert dup_job.returncode != 0

    bad_enum = _run_psql(
        pg_url,
        f"INSERT INTO public.updates (user_id, section, kind, title) VALUES ('{user_a}', 'academic', 'bogus', 'Bad');",
    )
    assert bad_enum.returncode != 0

    dup_msg = _run_psql(
        pg_url,
        f"""
        INSERT INTO public.updates (user_id, group_id, section, kind, title, primary_msg_id)
        VALUES ('{user_a}', '11111111-1111-1111-1111-111111111111', 'academic', 'deadline', 'Dup', 101);
        """,
    )
    assert dup_msg.returncode != 0

    # 10. ON DELETE CASCADE removes all user rows when auth.users row is deleted
    cascade_res = _run_psql(
        pg_url,
        f"""
        DELETE FROM auth.users WHERE id = '{user_a}';
        SELECT (SELECT COUNT(*) FROM public.updates WHERE user_id = '{user_a}')
             + (SELECT COUNT(*) FROM public.monitored_groups WHERE user_id = '{user_a}')
             + (SELECT COUNT(*) FROM public.profiles WHERE id = '{user_a}')
             + (SELECT COUNT(*) FROM public.user_secrets WHERE user_id = '{user_a}')
             + (SELECT COUNT(*) FROM public.sync_jobs WHERE user_id = '{user_a}');
        """,
    )
    assert cascade_res.returncode == 0, cascade_res.stderr
    assert cascade_res.stdout.strip() == "0"


def test_phase1_security_and_performance_advisor_invariants(pg_url: str):
    """Verify RLS enabled/forced, zero public/anon/auth grants, initplan RLS leaf, and all FKs indexed."""
    _apply_all_migrations(pg_url)

    # Every backend_*_isolation RLS policy must wrap current_setting(...) directly in (SELECT current_setting(...))
    initplan_check = _run_psql(
        pg_url,
        """
        SELECT policyname || ':' || COALESCE(qual, '')
        FROM pg_policies
        WHERE schemaname = 'public'
          AND policyname LIKE 'backend_%_isolation'
          AND position('SELECT current_setting(' in COALESCE(qual, '')) = 0;
        """,
    )
    assert initplan_check.returncode == 0, initplan_check.stderr
    assert initplan_check.stdout.strip() == ""

    # Every public table must have RLS enabled AND forced
    rls_check = _run_psql(
        pg_url,
        """
        SELECT c.relname
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relkind = 'r'
          AND (NOT c.relrowsecurity OR NOT c.relforcerowsecurity);
        """,
    )
    assert rls_check.returncode == 0, rls_check.stderr
    assert rls_check.stdout.strip() == ""

    # No table in public schema may grant any privilege to anon, authenticated, or PUBLIC
    priv_check = _run_psql(
        pg_url,
        """
        SELECT table_name || ':' || grantee || ':' || privilege_type
        FROM information_schema.table_privileges
        WHERE table_schema = 'public'
          AND grantee IN ('PUBLIC', 'anon', 'authenticated');
        """,
    )
    assert priv_check.returncode == 0, priv_check.stderr
    assert priv_check.stdout.strip() == ""

    # Every foreign key in public schema must have a matching non-partial leading index
    unindexed_fk = _run_psql(
        pg_url,
        """
        SELECT conrelid::regclass::text || '.' || conname
        FROM pg_constraint c
        WHERE c.contype = 'f'
          AND c.connamespace = 'public'::regnamespace
          AND NOT EXISTS (
              SELECT 1
              FROM pg_index i
              WHERE i.indrelid = c.conrelid
                AND i.indisvalid
                AND i.indpred IS NULL
                AND (i.indkey::smallint[])[0:array_length(c.conkey, 1) - 1] = c.conkey
          );
        """,
    )
    assert unindexed_fk.returncode == 0, unindexed_fk.stderr
    assert unindexed_fk.stdout.strip() == ""


def test_phase1_supabase_db_lint_passes(pg_url: str):
    supabase_bin = shutil.which("supabase")
    if not supabase_bin:
        pytest.skip("supabase CLI not installed")

    _apply_all_migrations(pg_url)

    ext_check = _run_psql(
        pg_url,
        "SELECT COUNT(*) FROM pg_available_extensions WHERE name = 'plpgsql_check';",
    )
    assert ext_check.returncode == 0
    if ext_check.stdout.strip() != "1":
        pytest.skip("plpgsql_check extension unavailable on local Homebrew Postgres; run against remote Supabase DB")

    lint_url = pg_url
    if "sslmode=" not in lint_url and ("127.0.0.1" in lint_url or "localhost" in lint_url):
        lint_url += ("&" if "?" in lint_url else "?") + "sslmode=disable"

    lint = subprocess.run(
        [supabase_bin, "db", "lint", "--db-url", lint_url, "--schema", "public", "--fail-on", "warning"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert lint.returncode == 0, f"supabase db lint failed:\n{lint.stdout}\n{lint.stderr}"
