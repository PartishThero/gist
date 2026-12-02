"""Local server-administrator utility to reset a user's password or issue a one-time reset code."""

from __future__ import annotations

import argparse
import getpass
from pathlib import Path

from backend.app.config import get_settings
from backend.app.database import Database
from backend.app.security import generate_reset_token, hash_password, hash_token


def issue_reset_token_for_identifier(
    db: Database,
    identifier: str,
    ttl_minutes: int = 30,
) -> str | None:
    """Issue a single-use expiring reset token for an active user identifier."""
    user = db.get_user_by_identifier(identifier)
    if not user:
        return None
    raw_token = generate_reset_token()
    db.create_password_reset_token(
        user_id=int(user["id"]),
        token_hash=hash_token(raw_token),
        issued_by_user_id=None,
        ttl_minutes=ttl_minutes,
    )
    return raw_token


def set_password_for_identifier(
    db: Database,
    identifier: str,
    new_password: str,
) -> bool:
    """Set a new password hash for an active user and revoke existing sessions."""
    if len(new_password) < 6 or len(new_password) > 128:
        raise ValueError("Password must be between 6 and 128 characters.")
    user = db.get_user_by_identifier(identifier)
    if not user:
        return False
    uid = int(user["id"])
    db.update_user_password(uid, hash_password(new_password))
    db.delete_user_sessions(uid)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Reset a Gist user password or issue a one-time reset code."
    )
    parser.add_argument(
        "--identifier",
        required=True,
        help="Email or username of the account to recover.",
    )
    parser.add_argument(
        "--issue-token",
        action="store_true",
        help="Generate a 30-minute single-use reset code instead of setting a password directly.",
    )
    parser.add_argument(
        "--ttl-minutes",
        type=int,
        default=30,
        help="Token validity window in minutes when using --issue-token (default: 30).",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=None,
        help="Optional path to SQLite database (defaults to configured DATABASE_PATH).",
    )
    args = parser.parse_args()

    db_path = args.db_path or get_settings().database_path
    db = Database(db_path)

    if args.issue_token:
        token = issue_reset_token_for_identifier(
            db,
            args.identifier,
            ttl_minutes=max(1, args.ttl_minutes),
        )
        if not token:
            print(f"No active account found for identifier: {args.identifier}")
            return 1
        print(f"One-time reset code (expires in {max(1, args.ttl_minutes)} minutes):")
        print(token)
        return 0

    pwd1 = getpass.getpass("New password (min 6 chars): ")
    pwd2 = getpass.getpass("Confirm new password: ")
    if pwd1 != pwd2:
        print("Error: Passwords do not match.")
        return 1
    try:
        updated = set_password_for_identifier(db, args.identifier, pwd1)
    except ValueError as exc:
        print(f"Error: {exc}")
        return 1
    if not updated:
        print(f"No active account found for identifier: {args.identifier}")
        return 1
    print("Password updated and active sessions revoked.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
