"""Configuration loader for Gist backend and worker."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[1]

load_dotenv(PROJECT_ROOT / ".env")
load_dotenv(BACKEND_DIR / ".env")


def _parse_vip_senders(raw: str) -> dict[str, str]:
    """Parse VIP_SENDERS env string into a lowercase lookup of name/username -> role."""
    mapping: dict[str, str] = {}
    for entry in raw.split(","):
        parts = [p.strip() for p in entry.split(":") if p.strip()]
        if len(parts) >= 2:
            role = parts[-1]
            for identifier in parts[:-1]:
                mapping[identifier.lstrip("@").lower()] = role
    return mapping


def _parse_origins(raw: str) -> list[str]:
    origins: list[str] = []
    for item in raw.split(","):
        cleaned = item.strip().rstrip("/")
        if cleaned and cleaned != "*":
            origins.append(cleaned)
    return origins


def _safe_timezone(raw: str) -> str:
    tz_name = (raw or "Asia/Kolkata").strip()
    try:
        ZoneInfo(tz_name)
        return tz_name
    except Exception:
        return "Asia/Kolkata"


@dataclass
class Settings:
    database_url_backend: str = ""
    database_url_worker: str = ""
    supabase_url: str = ""
    supabase_service_role_key: str = ""
    supabase_jwt_secret: str = ""
    allowed_origins: list[str] = field(default_factory=list)
    app_env: str = "development"
    app_encryption_key: str = ""
    app_encryption_key_old: str = ""
    github_dispatch_token: str = ""
    github_repo: str = ""
    db_pool_min: int = 1
    db_pool_max: int = 10

    telegram_api_id: int | None = None
    telegram_api_hash: str = ""
    telegram_session_string: str = ""
    telegram_group_id: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_fallback_model: str = "gemini-2.5-flash-lite"
    batch_interval_minutes: int = 12
    batch_max_messages: int = 30
    backfill_limit: int = 80
    timezone: str = "Asia/Kolkata"
    info_archive_days: int = 7
    gemini_daily_limit: int = 250
    group_title: str = "Workspace"
    vip_senders: dict[str, str] = field(default_factory=dict)

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() == "production"

    @property
    def telegram_configured(self) -> bool:
        return bool(self.telegram_api_id and self.telegram_api_hash and self.telegram_group_id)

    @property
    def gemini_configured(self) -> bool:
        return bool(self.gemini_api_key)


def get_settings() -> Settings:
    """Build runtime settings from environment variables without DB or network side effects."""
    api_id_raw = os.getenv("TELEGRAM_API_ID", "").strip()
    api_id = int(api_id_raw) if api_id_raw.isdigit() else None

    is_prod_env = (
        os.getenv("APP_ENV", "").strip().lower() == "production"
        or os.getenv("VERCEL_ENV", "").strip().lower() == "production"
        or bool(os.getenv("VERCEL"))
    )
    app_env = "production" if is_prod_env else (os.getenv("APP_ENV", "development").strip() or "development")

    backend_dsn = (os.getenv("DATABASE_URL_BACKEND", "") or os.getenv("DATABASE_URL", "")).strip()
    worker_dsn = (os.getenv("DATABASE_URL_WORKER", "") or os.getenv("DATABASE_URL", "")).strip()
    service_key = (
        os.getenv("SUPABASE_SERVICE_ROLE_KEY", "") or os.getenv("SUPABASE_SECRET_KEY", "")
    ).strip()

    return Settings(
        database_url_backend=backend_dsn,
        database_url_worker=worker_dsn,
        supabase_url=os.getenv("SUPABASE_URL", "").strip().rstrip("/"),
        supabase_service_role_key=service_key,
        supabase_jwt_secret=os.getenv("SUPABASE_JWT_SECRET", "").strip(),
        allowed_origins=_parse_origins(os.getenv("ALLOWED_ORIGINS", "")),
        app_env=app_env,
        app_encryption_key=os.getenv("APP_ENCRYPTION_KEY", "").strip(),
        app_encryption_key_old=os.getenv("APP_ENCRYPTION_KEY_OLD", "").strip(),
        github_dispatch_token=os.getenv("GITHUB_DISPATCH_TOKEN", "").strip(),
        github_repo=os.getenv("GITHUB_REPO", "").strip(),
        db_pool_min=max(1, int(os.getenv("DB_POOL_MIN", "1"))),
        db_pool_max=max(2, int(os.getenv("DB_POOL_MAX", "10"))),
        telegram_api_id=api_id,
        telegram_api_hash=os.getenv("TELEGRAM_API_HASH", "").strip(),
        telegram_session_string=os.getenv("TELEGRAM_SESSION_STRING", "").strip(),
        telegram_group_id=os.getenv("TELEGRAM_GROUP_ID", "").strip(),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash",
        gemini_fallback_model=os.getenv("GEMINI_FALLBACK_MODEL", "gemini-2.5-flash-lite").strip()
        or "gemini-2.5-flash-lite",
        batch_interval_minutes=max(1, int(os.getenv("BATCH_INTERVAL_MINUTES", "12"))),
        batch_max_messages=max(5, int(os.getenv("BATCH_MAX_MESSAGES", "30"))),
        backfill_limit=max(10, int(os.getenv("BACKFILL_LIMIT", "80"))),
        timezone=_safe_timezone(os.getenv("TIMEZONE", "Asia/Kolkata")),
        info_archive_days=max(1, int(os.getenv("INFO_ARCHIVE_DAYS", "7"))),
        gemini_daily_limit=max(10, int(os.getenv("GEMINI_DAILY_LIMIT", "250"))),
        group_title=os.getenv("GROUP_TITLE", "Workspace").strip() or "Workspace",
        vip_senders=_parse_vip_senders(os.getenv("VIP_SENDERS", "")),
    )
