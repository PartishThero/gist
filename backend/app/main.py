"""Minimal stateless FastAPI backend for Gist (zero database, zero auth)."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import PROJECT_ROOT, Settings, get_settings
from .gemini_extractor import GeminiRateLimitError, InvalidGeminiKeyError
from .telegram_sync import (
    list_telegram_dialogs,
    start_telegram_login,
    sync_stateless_groups,
    verify_telegram_login,
)

logger = logging.getLogger(__name__)


class TelegramStartPayload(BaseModel):
    api_id: int = Field(ge=1)
    api_hash: str = Field(min_length=4)
    phone: str = Field(min_length=4)


class TelegramVerifyPayload(BaseModel):
    api_id: int = Field(ge=1)
    api_hash: str = Field(min_length=4)
    phone: str = Field(min_length=4)
    phone_code_hash: str = Field(min_length=1)
    temp_session: str = Field(default="")
    code: str = Field(default="")
    password: str = Field(default="")
    step: str = Field(default="awaiting_code")


class TelegramDialogsPayload(BaseModel):
    api_id: int = Field(ge=1)
    api_hash: str = Field(min_length=4)
    session_string: str = Field(min_length=10)


class SyncGroupInput(BaseModel):
    chat_id: str = Field(min_length=1)
    title: str = Field(default="")
    enabled: bool = True
    last_msg_id: int = 0
    backfill_done: bool = False
    backfill_min_id: int = 0
    last_batch_tail: list[dict[str, Any]] = Field(default_factory=list)


class OpenItemInput(BaseModel):
    id: str
    group_id: str | None = None
    kind: str = "info"
    subject: str | None = None
    due_date: str | None = None
    due_time: str | None = None
    title: str = ""


class SyncPayload(BaseModel):
    api_id: int = Field(ge=1)
    api_hash: str = Field(min_length=4)
    session_string: str = Field(min_length=10)
    gemini_api_key: str = Field(min_length=5)
    groups: list[SyncGroupInput] = Field(default_factory=list)
    open_items: list[OpenItemInput] = Field(default_factory=list)
    timezone: str = "Asia/Kolkata"
    mode: Literal["auto", "manual"] = "manual"


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Create the stateless FastAPI app."""
    settings = settings_override or get_settings()
    app = FastAPI(title="Gist API", version="5.0.0")
    app.state.settings = settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/api/telegram/start")
    async def telegram_start(payload: TelegramStartPayload) -> dict[str, Any]:
        try:
            phone_code_hash, temp_session = await start_telegram_login(
                api_id=payload.api_id,
                api_hash=payload.api_hash.strip(),
                phone=payload.phone.strip(),
            )
            return {
                "ok": True,
                "phone_code_hash": phone_code_hash,
                "temp_session": temp_session,
                "step": "awaiting_code",
            }
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Telegram error: {exc}") from exc

    @app.post("/api/telegram/verify")
    async def telegram_verify(payload: TelegramVerifyPayload) -> dict[str, Any]:
        try:
            res = await verify_telegram_login(
                api_id=payload.api_id,
                api_hash=payload.api_hash.strip(),
                phone=payload.phone.strip(),
                phone_code_hash=payload.phone_code_hash,
                temp_session=payload.temp_session,
                code=payload.code,
                password=payload.password,
                step=payload.step,
            )
            return {"ok": True, **res}
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Telegram verification failed: {exc}") from exc

    @app.post("/api/telegram/dialogs")
    async def telegram_dialogs(payload: TelegramDialogsPayload) -> dict[str, Any]:
        try:
            dialogs = await list_telegram_dialogs(
                api_id=payload.api_id,
                api_hash=payload.api_hash.strip(),
                session_string=payload.session_string.strip(),
            )
            return {"ok": True, "dialogs": dialogs}
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Could not fetch groups: {exc}") from exc

    @app.post("/api/sync")
    async def run_sync(payload: SyncPayload) -> dict[str, Any]:
        try:
            return await sync_stateless_groups(
                api_id=payload.api_id,
                api_hash=payload.api_hash.strip(),
                session_string=payload.session_string.strip(),
                gemini_api_key=payload.gemini_api_key.strip(),
                groups=[g.model_dump() for g in payload.groups],
                open_items=[it.model_dump() for it in payload.open_items],
                base_settings=settings,
                timezone_name=payload.timezone,
                mode=payload.mode,
            )
        except GeminiRateLimitError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except InvalidGeminiKeyError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Sync error")
            raise HTTPException(status_code=502, detail=f"Sync failed: {exc}") from exc

    # Local dev SPA serving when built frontend/dist exists
    dist_dir = PROJECT_ROOT / "frontend" / "dist"
    if not os.getenv("VERCEL") and dist_dir.exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not found")
            candidate: Path = (dist_dir / full_path).resolve()
            if full_path and candidate.is_relative_to(dist_dir.resolve()) and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(str(dist_dir / "index.html"))

    return app


app = create_app()
