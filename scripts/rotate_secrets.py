"""Rotate Fernet-encrypted secrets in Postgres using MultiFernet (dry-run by default).

Usage:
    python scripts/rotate_secrets.py
    python scripts/rotate_secrets.py --apply --db-url postgresql://...
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.config import get_settings
from backend.app.security import SecretBox, is_valid_fernet_key


def rotate_encrypted_secrets(
    *,
    db_url: str,
    new_key: str,
    old_key: str = "",
    apply: bool = False,
) -> dict[str, Any]:
    """Verify and rotate all encrypted secret columns across Postgres inside one transaction.

    Dry-run by default: decrypts and validates every stored ciphertext without modifying rows.
    With ``apply=True``, re-encrypts any non-empty ciphertext under ``new_key``.
    """
    cleaned_url = (db_url or "").strip()
    if not cleaned_url:
        raise RuntimeError("A Postgres connection URL is required (--db-url or DATABASE_URL).")
    if not is_valid_fernet_key(new_key):
        raise RuntimeError("APP_ENCRYPTION_KEY must be a valid Fernet key.")
    if old_key and not is_valid_fernet_key(old_key):
        raise RuntimeError("APP_ENCRYPTION_KEY_OLD must be a valid Fernet key when provided.")

    box = SecretBox(env_key=new_key, old_env_key=old_key, require_key=True, strict_fernet=True)
    summary: dict[str, Any] = {
        "apply": bool(apply),
        "scanned": 0,
        "rotated": 0,
        "already_empty": 0,
        "tables": {
            "user_secrets": {"rows": 0, "rotated": 0},
            "telegram_connections": {"rows": 0, "rotated": 0},
            "telegram_login_flows": {"rows": 0, "rotated": 0},
        },
    }

    with psycopg.connect(cleaned_url, row_factory=dict_row, prepare_threshold=None) as conn:
        with conn.transaction():
            # 1. user_secrets.gemini_api_key_enc
            secret_rows = conn.execute(
                "SELECT user_id, gemini_api_key_enc FROM public.user_secrets FOR UPDATE"
            ).fetchall()
            for r in secret_rows:
                summary["tables"]["user_secrets"]["rows"] += 1
                summary["scanned"] += 1
                enc = str(r.get("gemini_api_key_enc") or "")
                if not enc:
                    summary["already_empty"] += 1
                    continue
                if not box.can_decrypt(enc):
                    raise RuntimeError(
                        f"Unable to decrypt user_secrets row for user {r['user_id']} with supplied keys."
                    )
                rotated_val = box.rotate(enc)
                summary["rotated"] += 1
                summary["tables"]["user_secrets"]["rotated"] += 1
                if apply:
                    conn.execute(
                        "UPDATE public.user_secrets SET gemini_api_key_enc = %s WHERE user_id = %s::uuid",
                        (rotated_val, r["user_id"]),
                    )

            # 2. telegram_connections.(telegram_api_hash_enc, telegram_session_string_enc)
            tg_rows = conn.execute(
                """
                SELECT user_id, telegram_api_hash_enc, telegram_session_string_enc
                FROM public.telegram_connections
                FOR UPDATE
                """
            ).fetchall()
            for r in tg_rows:
                summary["tables"]["telegram_connections"]["rows"] += 1
                summary["scanned"] += 1
                api_hash_enc = str(r.get("telegram_api_hash_enc") or "")
                sess_enc = str(r.get("telegram_session_string_enc") or "")
                if not api_hash_enc and not sess_enc:
                    summary["already_empty"] += 1
                    continue
                if not box.can_decrypt(api_hash_enc) or not box.can_decrypt(sess_enc):
                    raise RuntimeError(
                        f"Unable to decrypt telegram_connections row for user {r['user_id']}."
                    )
                new_api_hash = box.rotate(api_hash_enc) if api_hash_enc else ""
                new_sess = box.rotate(sess_enc) if sess_enc else ""
                summary["rotated"] += 1
                summary["tables"]["telegram_connections"]["rotated"] += 1
                if apply:
                    conn.execute(
                        """
                        UPDATE public.telegram_connections
                        SET telegram_api_hash_enc = %s,
                            telegram_session_string_enc = %s
                        WHERE user_id = %s::uuid
                        """,
                        (new_api_hash, new_sess, r["user_id"]),
                    )

            # 3. telegram_login_flows.(api_hash_enc, temp_session_enc)
            flow_rows = conn.execute(
                """
                SELECT flow_id, api_hash_enc, temp_session_enc
                FROM public.telegram_login_flows
                FOR UPDATE
                """
            ).fetchall()
            for r in flow_rows:
                summary["tables"]["telegram_login_flows"]["rows"] += 1
                summary["scanned"] += 1
                api_hash_enc = str(r.get("api_hash_enc") or "")
                temp_enc = str(r.get("temp_session_enc") or "")
                if not api_hash_enc and not temp_enc:
                    summary["already_empty"] += 1
                    continue
                if not box.can_decrypt(api_hash_enc) or not box.can_decrypt(temp_enc):
                    raise RuntimeError(
                        f"Unable to decrypt telegram_login_flows row {r['flow_id']}."
                    )
                new_api_hash = box.rotate(api_hash_enc) if api_hash_enc else ""
                new_temp = box.rotate(temp_enc) if temp_enc else ""
                summary["rotated"] += 1
                summary["tables"]["telegram_login_flows"]["rotated"] += 1
                if apply:
                    conn.execute(
                        """
                        UPDATE public.telegram_login_flows
                        SET api_hash_enc = %s,
                            temp_session_enc = %s
                        WHERE flow_id = %s::uuid
                        """,
                        (new_api_hash, new_temp, r["flow_id"]),
                    )

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rotate Fernet-encrypted database secrets cleanly.")
    parser.add_argument("--db-url", default="", help="Postgres owner/admin DSN (defaults to DATABASE_URL)")
    parser.add_argument("--apply", action="store_true", help="Write re-encrypted secrets (default is dry-run)")
    args = parser.parse_args(argv)

    settings = get_settings()
    dsn = (
        args.db_url
        or os.getenv("ADMIN_DATABASE_URL", "")
        or os.getenv("DATABASE_URL", "")
        or settings.database_url_backend
    ).strip()

    try:
        summary = rotate_encrypted_secrets(
            db_url=dsn,
            new_key=settings.app_encryption_key,
            old_key=settings.app_encryption_key_old,
            apply=args.apply,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    mode = "APPLIED" if summary["apply"] else "DRY-RUN"
    print(
        f"[{mode}] scanned={summary['scanned']} rotated={summary['rotated']} empty={summary['already_empty']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
