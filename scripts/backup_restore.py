"""Encrypted Postgres pg_dump / pg_restore utility for Gist disaster recovery.

Usage:
    python scripts/backup_restore.py backup --db-url postgresql://... --output backup.dump.enc
    python scripts/backup_restore.py restore --db-url postgresql://... --input backup.dump.enc
"""

from __future__ import annotations

import argparse
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, MultiFernet

MAGIC_HEADER = b"GISTPG1\n"
CHUNK_SIZE = 1024 * 1024  # 1 MiB plaintext chunks


def _build_fernet(encryption_key: str, old_key: str = "") -> MultiFernet:
    raw = (encryption_key or "").strip()
    if not raw:
        raise RuntimeError("BACKUP_ENCRYPTION_KEY or APP_ENCRYPTION_KEY is required.")
    keys = [Fernet(raw.encode("ascii"))]
    if old_key.strip():
        keys.append(Fernet(old_key.strip().encode("ascii")))
    return MultiFernet(keys)


def _encrypt_file(src: Path, dst: Path, cipher: MultiFernet) -> int:
    total_plain = 0
    with src.open("rb") as fin, dst.open("wb") as fout:
        fout.write(MAGIC_HEADER)
        while True:
            chunk = fin.read(CHUNK_SIZE)
            if not chunk:
                break
            total_plain += len(chunk)
            token = cipher.encrypt(chunk)
            fout.write(struct.pack(">I", len(token)))
            fout.write(token)
    os.chmod(dst, 0o600)
    return total_plain


def _decrypt_file(src: Path, dst: Path, cipher: MultiFernet) -> int:
    total_plain = 0
    with src.open("rb") as fin, dst.open("wb") as fout:
        header = fin.read(len(MAGIC_HEADER))
        if header != MAGIC_HEADER:
            raise RuntimeError("Invalid encrypted backup header.")
        while True:
            len_bytes = fin.read(4)
            if not len_bytes:
                break
            if len(len_bytes) != 4:
                raise RuntimeError("Truncated encrypted backup frame.")
            (frame_len,) = struct.unpack(">I", len_bytes)
            token = fin.read(frame_len)
            if len(token) != frame_len:
                raise RuntimeError("Corrupted encrypted backup chunk.")
            plain = cipher.decrypt(token)
            fout.write(plain)
            total_plain += len(plain)
    os.chmod(dst, 0o600)
    return total_plain


def run_encrypted_backup(
    *,
    db_url: str,
    output_path: Path,
    encryption_key: str,
    old_key: str = "",
    schemas: tuple[str, ...] = ("public",),
    data_only: bool = False,
) -> dict[str, Any]:
    """Create a custom-format pg_dump and write an encrypted .dump.enc file."""
    cleaned_url = (db_url or "").strip()
    if not cleaned_url:
        raise RuntimeError("Postgres URL is required for backup.")
    pg_dump_bin = shutil.which("pg_dump")
    if not pg_dump_bin:
        raise RuntimeError("pg_dump binary not found in PATH.")

    cipher = _build_fernet(encryption_key, old_key)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="gist_bk_") as tmp_dir:
        raw_dump = Path(tmp_dir) / "raw.dump"
        cmd = [
            pg_dump_bin,
            "--format=custom",
            "--no-owner",
            "--no-privileges",
        ]
        for s in schemas:
            cmd.extend(["--schema", s])
        if data_only:
            cmd.append("--data-only")
        cmd.extend(["--file", str(raw_dump), cleaned_url])

        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"pg_dump failed cleanly (exit {res.returncode}).")

        plaintext_bytes = _encrypt_file(raw_dump, output_path, cipher)

    return {
        "output": str(output_path),
        "plaintext_bytes": plaintext_bytes,
        "encrypted_bytes": output_path.stat().st_size,
        "schemas": list(schemas),
    }


def run_encrypted_restore(
    *,
    db_url: str,
    input_path: Path,
    encryption_key: str,
    old_key: str = "",
    data_only: bool = False,
    clean: bool = False,
) -> dict[str, Any]:
    """Decrypt a .dump.enc artifact into an ephemeral file and restore via pg_restore."""
    cleaned_url = (db_url or "").strip()
    if not cleaned_url:
        raise RuntimeError("Target Postgres URL is required for restore.")
    if not input_path.exists():
        raise FileNotFoundError(f"Encrypted backup not found: {input_path}")
    pg_restore_bin = shutil.which("pg_restore")
    if not pg_restore_bin:
        raise RuntimeError("pg_restore binary not found in PATH.")

    cipher = _build_fernet(encryption_key, old_key)
    with tempfile.TemporaryDirectory(prefix="gist_rs_") as tmp_dir:
        raw_dump = Path(tmp_dir) / "restore.dump"
        plaintext_bytes = _decrypt_file(input_path, raw_dump, cipher)

        cmd = [
            pg_restore_bin,
            "--no-owner",
            "--no-privileges",
            "--single-transaction",
            "--exit-on-error",
        ]
        if data_only:
            cmd.append("--data-only")
        if clean and not data_only:
            cmd.extend(["--clean", "--if-exists"])
        cmd.extend(["--dbname", cleaned_url, str(raw_dump)])

        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            stderr_preview = (res.stderr or "").strip().splitlines()[:3]
            raise RuntimeError(f"pg_restore failed (exit {res.returncode}): {' | '.join(stderr_preview)}")

    return {
        "input": str(input_path),
        "restored_bytes": plaintext_bytes,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Encrypted Postgres backup/restore utility for Gist.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_bk = sub.add_parser("backup", help="Run pg_dump and encrypt output")
    p_bk.add_argument("--db-url", default="", help="Postgres URL (defaults to DATABASE_BACKUP_URL)")
    p_bk.add_argument("--output", required=True, help="Output encrypted .dump.enc path")
    p_bk.add_argument("--include-auth", action="store_true", help="Also dump auth schema alongside public")
    p_bk.add_argument("--data-only", action="store_true", help="Dump data rows only (for post-migration restore)")

    p_rs = sub.add_parser("restore", help="Decrypt .dump.enc and run pg_restore")
    p_rs.add_argument("--db-url", default="", help="Target Postgres URL (defaults to DATABASE_RESTORE_URL)")
    p_rs.add_argument("--input", required=True, help="Input encrypted .dump.enc path")
    p_rs.add_argument("--data-only", action="store_true", help="Restore data rows only onto migrated schema")
    p_rs.add_argument("--clean", action="store_true", help="Drop existing objects before recreating schema")

    args = parser.parse_args(argv)
    enc_key = (os.getenv("BACKUP_ENCRYPTION_KEY", "") or os.getenv("APP_ENCRYPTION_KEY", "")).strip()
    old_key = os.getenv("APP_ENCRYPTION_KEY_OLD", "").strip()

    try:
        if args.command == "backup":
            db_url = (
                args.db_url
                or os.getenv("DATABASE_BACKUP_URL", "")
                or os.getenv("ADMIN_DATABASE_URL", "")
                or os.getenv("DATABASE_URL", "")
            ).strip()
            schemas = ("public", "auth") if args.include_auth else ("public",)
            info = run_encrypted_backup(
                db_url=db_url,
                output_path=Path(args.output),
                encryption_key=enc_key,
                old_key=old_key,
                schemas=schemas,
                data_only=args.data_only,
            )
            print(
                f"Backup encrypted cleanly: output={info['output']} "
                f"plaintext_bytes={info['plaintext_bytes']} encrypted_bytes={info['encrypted_bytes']}"
            )
        else:
            db_url = (
                args.db_url
                or os.getenv("DATABASE_RESTORE_URL", "")
                or os.getenv("ADMIN_DATABASE_URL", "")
                or os.getenv("DATABASE_URL", "")
            ).strip()
            info = run_encrypted_restore(
                db_url=db_url,
                input_path=Path(args.input),
                encryption_key=enc_key,
                old_key=old_key,
                data_only=args.data_only,
                clean=args.clean,
            )
            print(f"Restore complete: input={info['input']} restored_bytes={info['restored_bytes']}")
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
