"""Configure and verify Supabase least-privilege runtime roles (app_backend, app_worker).

Usage:
    python scripts/setup_supabase_roles.py --db-url postgresql://postgres.<ref>:<pw>@aws-1-...pooler.supabase.com:5432/postgres
    python scripts/setup_supabase_roles.py --generate-key
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import psycopg
from cryptography.fernet import Fernet
from psycopg import sql
from psycopg.rows import dict_row

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def generate_encryption_key() -> str:
    """Return a fresh URL-safe 32-byte Fernet encryption key."""
    return Fernet.generate_key().decode("ascii")


def configure_runtime_roles(
    *,
    admin_db_url: str,
    backend_password: str,
    worker_password: str,
) -> dict[str, Any]:
    """Enable LOGIN passwords on app_backend/app_worker and verify RLS/privilege invariants."""
    cleaned_url = (admin_db_url or "").strip()
    if not cleaned_url:
        raise RuntimeError("Admin Postgres connection URL is required (--db-url or ADMIN_DATABASE_URL).")
    if len((backend_password or "").strip()) < 16 or len((worker_password or "").strip()) < 16:
        raise RuntimeError("Role passwords must be at least 16 non-whitespace characters.")

    with psycopg.connect(cleaned_url, row_factory=dict_row, prepare_threshold=None) as conn:
        with conn.transaction():
            conn.execute(
                sql.SQL("ALTER ROLE app_backend WITH LOGIN NOBYPASSRLS NOSUPERUSER PASSWORD {}").format(
                    sql.Literal(backend_password)
                )
            )
            conn.execute(
                sql.SQL("ALTER ROLE app_worker WITH LOGIN NOBYPASSRLS NOSUPERUSER PASSWORD {}").format(
                    sql.Literal(worker_password)
                )
            )

        roles = conn.execute(
            """
            SELECT rolname, rolcanlogin, rolsuper, rolbypassrls
            FROM pg_roles
            WHERE rolname IN ('app_backend', 'app_worker')
            ORDER BY rolname
            """
        ).fetchall()
        anon_grants = conn.execute(
            """
            SELECT COUNT(*)::int AS cnt
            FROM information_schema.table_privileges
            WHERE table_schema = 'public'
              AND grantee IN ('anon', 'authenticated', 'PUBLIC')
            """
        ).fetchone()
        rls_missing = conn.execute(
            """
            SELECT COUNT(*)::int AS cnt
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relkind = 'r'
              AND (NOT c.relrowsecurity OR NOT c.relforcerowsecurity)
            """
        ).fetchone()

    parsed = urlparse(cleaned_url)
    host = parsed.hostname or "<pooler-host>"
    return {
        "roles": [dict(r) for r in roles],
        "anon_or_auth_table_grants": int(anon_grants["cnt"] if anon_grants else 0),
        "tables_missing_forced_rls": int(rls_missing["cnt"] if rls_missing else 0),
        "pooler_host": host,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Provision and verify Gist Supabase roles & keys.")
    parser.add_argument("--db-url", default="", help="Admin Postgres Session Pooler URL (port 5432)")
    parser.add_argument("--backend-password", default="", help="Password for app_backend (or APP_BACKEND_PASSWORD)")
    parser.add_argument("--worker-password", default="", help="Password for app_worker (or APP_WORKER_PASSWORD)")
    parser.add_argument("--generate-key", action="store_true", help="Print a fresh Fernet APP_ENCRYPTION_KEY and exit")
    args = parser.parse_args(argv)

    if args.generate_key:
        print(generate_encryption_key())
        print(
            "IMPORTANT: Store this APP_ENCRYPTION_KEY in your password manager before deploying; "
            "losing it makes stored Gemini keys and Telegram sessions unrecoverable.",
            file=sys.stderr,
        )
        return 0

    admin_url = (args.db_url or os.getenv("ADMIN_DATABASE_URL", "") or os.getenv("DATABASE_URL", "")).strip()
    backend_pw = args.backend_password or os.getenv("APP_BACKEND_PASSWORD", "")
    worker_pw = args.worker_password or os.getenv("APP_WORKER_PASSWORD", "")

    try:
        summary = configure_runtime_roles(
            admin_db_url=admin_url,
            backend_password=backend_pw,
            worker_password=worker_pw,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(
        f"Configured roles cleanly on {summary['pooler_host']}: "
        f"roles={len(summary['roles'])}, anon_grants={summary['anon_or_auth_table_grants']}, "
        f"tables_missing_rls={summary['tables_missing_forced_rls']}"
    )
    print("Set DATABASE_URL_BACKEND to port 6543 (Transaction Pooler) with user=app_backend.<project-ref>")
    print("Set DATABASE_URL_WORKER to port 5432 (Session Pooler) with user=app_worker.<project-ref>")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
