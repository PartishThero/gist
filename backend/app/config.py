"""Configuration loader for Gist backend."""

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


def _safe_timezone(raw: str) -> str:
    tz_name = (raw or "Asia/Kolkata").strip()
    try:
        ZoneInfo(tz_name)
        return tz_name
    except Exception:
        return "Asia/Kolkata"


@dataclass
class Settings:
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
    enable_background_loop: bool = False
    timezone: str = "Asia/Kolkata"
    info_archive_days: int = 7
    gemini_daily_limit: int = 250
    group_title: str = "Batch '26 · Main"
    database_path: Path = PROJECT_ROOT / "data" / "campus_pulse.db"
    session_file_path: Path = PROJECT_ROOT / "data" / "telegram_session"
    secret_sync_token: str = ""
    app_encryption_key: str = ""
    vip_senders: dict[str, str] = field(default_factory=dict)

    @property
    def telegram_configured(self) -> bool:
        return bool(self.telegram_api_id and self.telegram_api_hash and self.telegram_group_id)

    @property
    def gemini_configured(self) -> bool:
        return bool(self.gemini_api_key)


def get_settings() -> Settings:
    """Build runtime settings from environment variables."""
    api_id_raw = os.getenv("TELEGRAM_API_ID", "").strip()
    api_id = int(api_id_raw) if api_id_raw.isdigit() else None

    db_raw = os.getenv("DATABASE_PATH", "").strip()
    if db_raw:
        db_path = Path(db_raw)
        if not db_path.is_absolute():
            db_path = (PROJECT_ROOT / db_path).resolve()
    elif os.getenv("VERCEL"):
        db_path = Path("/tmp/gist.db")
    else:
        db_path = PROJECT_ROOT / "data" / "campus_pulse.db"

    is_vercel = bool(os.getenv("VERCEL"))
    return Settings(
        telegram_api_id=api_id,
        telegram_api_hash=os.getenv("TELEGRAM_API_HASH", "").strip(),
        telegram_session_string=os.getenv("TELEGRAM_SESSION_STRING", "").strip(),
        telegram_group_id=os.getenv("TELEGRAM_GROUP_ID", "").strip(),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash",
        gemini_fallback_model=os.getenv("GEMINI_FALLBACK_MODEL", "gemini-2.5-flash-lite").strip() or "gemini-2.5-flash-lite",
        batch_interval_minutes=max(1, int(os.getenv("BATCH_INTERVAL_MINUTES", "12"))),
        batch_max_messages=max(5, int(os.getenv("BATCH_MAX_MESSAGES", "30"))),
        backfill_limit=max(10, int(os.getenv("BACKFILL_LIMIT", "80"))),
        enable_background_loop=False if is_vercel else (os.getenv("ENABLE_BACKGROUND_LOOP", "false").lower() == "true"),
        timezone=_safe_timezone(os.getenv("TIMEZONE", "Asia/Kolkata")),
        info_archive_days=max(1, int(os.getenv("INFO_ARCHIVE_DAYS", "7"))),
        gemini_daily_limit=max(10, int(os.getenv("GEMINI_DAILY_LIMIT", "250"))),
        group_title=os.getenv("GROUP_TITLE", "Workspace").strip() or "Workspace",
        database_path=db_path,
        session_file_path=Path("/tmp/telegram_session") if is_vercel else (PROJECT_ROOT / "data" / "telegram_session"),
        secret_sync_token=os.getenv("SECRET_SYNC_TOKEN", "").strip(),
        app_encryption_key=os.getenv("APP_ENCRYPTION_KEY", "").strip(),
        vip_senders=_parse_vip_senders(os.getenv("VIP_SENDERS", "")),
    )
