"""Verify that built frontend bundle files contain no server-only secrets or Postgres URLs.

Usage:
    python scripts/check_frontend_bundle.py --dist frontend/dist
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

FORBIDDEN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("service_role_literal", re.compile(r"service_role", re.IGNORECASE)),
    ("supabase_secret_key", re.compile(r"sb_secret_[A-Za-z0-9_-]{8,}")),
    ("service_role_env_name", re.compile(r"SUPABASE_SERVICE_ROLE_KEY")),
    ("db_url_scheme", re.compile(r"postgres(?:ql)?://[^\s\"'`]+", re.IGNORECASE)),
    ("backend_db_env_name", re.compile(r"DATABASE_URL_BACKEND")),
    ("worker_db_env_name", re.compile(r"DATABASE_URL_WORKER")),
    ("encryption_key_env_name", re.compile(r"APP_ENCRYPTION_KEY")),
    ("github_dispatch_env_name", re.compile(r"GITHUB_DISPATCH_TOKEN")),
]

SCANNABLE_EXTENSIONS = {".js", ".mjs", ".css", ".html", ".json", ".map", ".txt"}


def scan_bundle_directory(dist_dir: Path) -> list[dict[str, str]]:
    """Scan built frontend assets for accidental secret patterns and return findings."""
    if not dist_dir.exists() or not dist_dir.is_dir():
        raise FileNotFoundError(f"Frontend build directory not found: {dist_dir}")

    findings: list[dict[str, str]] = []
    for path in sorted(dist_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in SCANNABLE_EXTENSIONS:
            continue
        content = path.read_text(encoding="utf-8", errors="ignore")
        rel = str(path.relative_to(dist_dir))
        for pattern_name, regex in FORBIDDEN_PATTERNS:
            if regex.search(content):
                findings.append({"file": rel, "pattern": pattern_name})
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check built frontend bundle for secret/DB URL leaks.")
    parser.add_argument("--dist", default="frontend/dist", help="Path to built frontend dist directory")
    args = parser.parse_args(argv)

    dist_dir = Path(args.dist)
    try:
        findings = scan_bundle_directory(dist_dir)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if findings:
        print("FAILED: forbidden secret/DB patterns detected in frontend bundle:", file=sys.stderr)
        for f in findings:
            print(f"  - {f['file']}: matched {f['pattern']}", file=sys.stderr)
        return 1

    print(f"OK: scanned {dist_dir} cleanly; zero secret or DB URL patterns found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
