"""FastAPI backend for Gist multi-user BYOK Telegram planner."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import PROJECT_ROOT, Settings, get_settings
from .database import Database
from .security import (
    SecretBox,
    generate_recovery_key,
    generate_reset_token,
    generate_session_token,
    hash_password,
    hash_token,
    mask_secret,
    normalize_recovery_key,
    verify_password,
)
from .telegram_sync import (
    list_telegram_dialogs,
    start_telegram_login,
    sync_user_groups,
    verify_telegram_login,
)

logger = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "cp_session"
SESSION_TTL_DAYS = 30
SESSION_TTL_SECONDS = SESSION_TTL_DAYS * 24 * 3600


class RegisterPayload(BaseModel):
    identifier: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=6, max_length=128)
    display_name: str = Field(default="", max_length=80)
    timezone: str = Field(default="Asia/Kolkata", max_length=64)


class ClaimAdminPayload(BaseModel):
    identifier: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=6, max_length=128)
    display_name: str = Field(default="", max_length=80)
    import_env: bool = True


class LoginPayload(BaseModel):
    identifier: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=1, max_length=128)


class ChangePasswordPayload(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


class ForgotPasswordPayload(BaseModel):
    identifier: str = Field(min_length=3, max_length=120)
    note: str = Field(default="", max_length=240)


class ResetPasswordPayload(BaseModel):
    identifier: str = Field(min_length=3, max_length=120)
    code: str = Field(min_length=4, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


class GeminiKeyPayload(BaseModel):
    api_key: str = Field(min_length=10, max_length=256)


class TelegramStartPayload(BaseModel):
    api_id: int = Field(ge=1)
    api_hash: str = Field(min_length=8, max_length=128)
    phone: str = Field(min_length=6, max_length=32)


class TelegramVerifyPayload(BaseModel):
    flow_id: str = Field(min_length=8, max_length=128)
    code: str = Field(default="", max_length=32)
    password: str = Field(default="", max_length=256)


class MonitoredGroupInput(BaseModel):
    chat_id: str = Field(min_length=1, max_length=128)
    title: str = Field(default="", max_length=120)
    enabled: bool = True


class SaveGroupsPayload(BaseModel):
    groups: list[MonitoredGroupInput] = Field(default_factory=list)


class ManualGroupPayload(BaseModel):
    chat_id: str = Field(min_length=1, max_length=128)
    title: str = Field(default="", max_length=120)


class UpdatePatchPayload(BaseModel):
    status: Literal["active", "done", "pinned"] | None = None
    title: str | None = None
    summary: str | None = None
    due_date: str | None = None
    due_time: str | None = None
    section: Literal["academic", "events", "lost_found"] | None = None
    kind: Literal["deadline", "event", "info"] | None = None
    subject: str | None = None


class RestoreManyPayload(BaseModel):
    ids: list[int] = Field(min_length=1)


class PersonalTodoPayload(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    due_date: str | None = None
    due_time: str | None = None
    section: Literal["academic", "events", "lost_found"] = "academic"
    subject: str | None = "Personal"


class ReorderPayload(BaseModel):
    ordered_ids: list[int] = Field(min_length=1)


def _public_user_profile(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(user["id"]),
        "identifier": user["identifier"],
        "display_name": user["display_name"],
        "is_admin": bool(user.get("is_admin", 0)),
        "timezone": user.get("timezone") or "Asia/Kolkata",
        "telegram_connected": bool(
            user.get("telegram_api_id")
            and user.get("telegram_api_hash_enc")
            and user.get("telegram_session_string_enc")
        ),
        "telegram_phone_hint": user.get("telegram_phone_hint") or "",
        "telegram_display_name": user.get("telegram_display_name") or "",
        "gemini_configured": bool(user.get("gemini_api_key_enc")),
        "gemini_key_hint": user.get("gemini_key_hint") or "",
        "has_recovery_key": bool(user.get("recovery_key_hash")),
    }


class _ResetRateLimiter:
    """In-memory sliding-window rate limiter for password reset attempts."""

    def __init__(self, max_per_target: int = 5, max_per_ip: int = 20, window_seconds: int = 900):
        self.max_per_target = max_per_target
        self.max_per_ip = max_per_ip
        self.window_seconds = window_seconds
        self._target_hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._ip_hits: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, dq: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while dq and dq[0] <= cutoff:
            dq.popleft()

    def is_limited(self, ip: str, identifier: str) -> bool:
        now = time.monotonic()
        t_dq = self._target_hits[(ip, identifier)]
        ip_dq = self._ip_hits[ip]
        self._prune(t_dq, now)
        self._prune(ip_dq, now)
        return len(t_dq) >= self.max_per_target or len(ip_dq) >= self.max_per_ip

    def record_failure(self, ip: str, identifier: str) -> None:
        now = time.monotonic()
        self._target_hits[(ip, identifier)].append(now)
        self._ip_hits[ip].append(now)

    def clear_target(self, ip: str, identifier: str) -> None:
        self._target_hits.pop((ip, identifier), None)


def _mask_phone(phone: str) -> str:
    cleaned = phone.strip()
    if len(cleaned) <= 5:
        return "••••"
    return f"{cleaned[:4]}••••{cleaned[-3:]}"


def create_app(settings_override: Settings | None = None) -> FastAPI:
    settings = settings_override or get_settings()
    db = Database(settings.database_path)
    secret_box = SecretBox(settings.database_path.parent, env_key=settings.app_encryption_key)
    reset_limiter = _ResetRateLimiter()

    def _set_session_cookie(response: Response, token: str, request: Request) -> None:
        forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        is_https = request.url.scheme == "https" or forwarded_proto == "https"
        expires_at = datetime.now(timezone.utc) + timedelta(days=SESSION_TTL_DAYS)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            secure=is_https,
            path="/",
            max_age=SESSION_TTL_SECONDS,
            expires=expires_at,
        )

    def _try_get_current_user(request: Request) -> dict[str, Any] | None:
        token = request.cookies.get(SESSION_COOKIE_NAME)
        if not token:
            return None
        return db.get_user_by_session_hash(hash_token(token))

    def get_current_user(request: Request) -> dict[str, Any]:
        user = _try_get_current_user(request)
        if not user:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return user

    def require_admin(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if not user.get("is_admin"):
            raise HTTPException(status_code=403, detail="Admin access required")
        return user

    async def _periodic_sync_loop() -> None:
        interval = settings.batch_interval_minutes * 60
        while True:
            await asyncio.sleep(interval)
            for uid in db.list_syncable_user_ids():
                user = db.get_user_by_id(uid)
                if not user:
                    continue
                try:
                    res = await sync_user_groups(db, secret_box, user, settings)
                    db.set_state("last_sync_at", datetime.now(timezone.utc).isoformat(), user_id=uid)
                    db.set_state("last_sync_error", "", user_id=uid)
                    db.set_state(
                        "last_sync_status",
                        f"Synced {res.get('updates_saved', 0)} new, {res.get('superseded_count', 0)} updated across {res.get('groups_synced', 0)} group(s)",
                        user_id=uid,
                    )
                except Exception as exc:
                    logger.exception("Background sync failed for user %s: %s", uid, exc)
                    db.set_state("last_sync_error", str(exc), user_id=uid)
                    db.set_state("last_sync_status", f"Error: {exc}", user_id=uid)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        task: asyncio.Task | None = None
        if settings.enable_background_loop:
            task = asyncio.create_task(_periodic_sync_loop())
        try:
            yield
        finally:
            if task:
                task.cancel()

    app = FastAPI(title="Gist API", version="3.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _build_status_payload(user: dict[str, Any]) -> dict:
        uid = int(user["id"])
        tz_name = user.get("timezone") or settings.timezone
        info_days = int(user.get("info_archive_days") or settings.info_archive_days)
        daily_limit = int(user.get("gemini_daily_limit") or settings.gemini_daily_limit)

        usage = db.get_today_usage(user_id=uid)
        counts = db.get_counts(user_id=uid, tz_name=tz_name, info_archive_days=info_days)
        groups = db.list_monitored_groups(user_id=uid)
        enabled_groups = [g for g in groups if g["enabled"]]

        telegram_connected = bool(
            user.get("telegram_api_id")
            and user.get("telegram_api_hash_enc")
            and user.get("telegram_session_string_enc")
        )
        gemini_configured = bool(user.get("gemini_api_key_enc"))
        quota_pct = min(100, round((usage["requests_today"] / max(1, daily_limit)) * 100))

        header_title = (
            enabled_groups[0]["title"]
            if len(enabled_groups) == 1
            else f"{len(enabled_groups)} groups"
            if len(enabled_groups) > 1
            else (user.get("group_title") or "Workspace")
        )

        return {
            "ok": True,
            "user": _public_user_profile(user),
            "group_title": header_title,
            "timezone": tz_name,
            "info_archive_days": info_days,
            "telegram_configured": telegram_connected,
            "telegram_phone_hint": user.get("telegram_phone_hint") or "",
            "telegram_display_name": user.get("telegram_display_name") or "",
            "gemini_configured": gemini_configured,
            "gemini_key_hint": user.get("gemini_key_hint") or "",
            "gemini_model": settings.gemini_model,
            "gemini_daily_limit": daily_limit,
            "gemini_quota_pct": quota_pct,
            "batch_interval_minutes": settings.batch_interval_minutes,
            "batch_max_messages": settings.batch_max_messages,
            "monitored_groups": groups,
            "monitored_groups_count": len(enabled_groups),
            "last_synced_at": db.get_state("last_sync_at", "", user_id=uid),
            "last_sync_at": db.get_state("last_sync_at", "", user_id=uid),
            "last_error": db.get_state("last_sync_error", "", user_id=uid),
            "last_sync_status": db.get_state(
                "last_sync_status",
                "Ready to sync" if (telegram_connected and gemini_configured and enabled_groups) else "Setup needed",
                user_id=uid,
            ),
            "new_since_last_visit": counts["new_since_last_visit"],
            "has_real_data": db.has_real_updates(user_id=uid),
            "requests_today": usage["requests_today"],
            "messages_today": usage["messages_today"],
        }

    # ------------------------------------------------------------------
    # Public Health & Auth Routes
    # ------------------------------------------------------------------

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True, "multi_user": True}

    @app.get("/api/auth/me")
    def auth_me(request: Request, response: Response) -> dict:
        claim_info = db.get_unclaimed_admin_summary()
        env_import_available = bool(
            claim_info.get("has_unclaimed_admin")
            and (settings.gemini_configured or settings.telegram_configured)
        )
        token = request.cookies.get(SESSION_COOKIE_NAME)
        user = db.get_user_by_session_hash(hash_token(token)) if token else None
        if not user:
            return {
                "authenticated": False,
                "env_import_available": env_import_available,
                **claim_info,
            }
        if token and db.refresh_session_if_needed(hash_token(token), days=SESSION_TTL_DAYS):
            _set_session_cookie(response, token, request)
        return {
            "authenticated": True,
            "user": _public_user_profile(user),
            "env_import_available": False,
            **claim_info,
        }

    @app.post("/api/auth/register")
    def register(payload: RegisterPayload, request: Request, response: Response) -> dict:
        ident = payload.identifier.strip().lower()
        if db.get_user_by_identifier(ident):
            raise HTTPException(status_code=409, detail="An account with that email or username already exists.")
        user = db.create_user(
            identifier=ident,
            password_hash=hash_password(payload.password),
            display_name=payload.display_name,
            timezone_name=payload.timezone or settings.timezone,
        )
        token = generate_session_token()
        db.create_session(int(user["id"]), hash_token(token), days=SESSION_TTL_DAYS)
        _set_session_cookie(response, token, request)
        return {"ok": True, "user": _public_user_profile(user)}

    @app.post("/api/auth/claim-admin")
    def claim_admin(payload: ClaimAdminPayload, request: Request, response: Response) -> dict:
        if not db.has_unclaimed_admin():
            raise HTTPException(status_code=409, detail="Admin workspace has already been claimed.")
        ident = payload.identifier.strip().lower()
        if db.get_user_by_identifier(ident):
            raise HTTPException(status_code=409, detail="Identifier already in use.")

        user = db.claim_admin_user(
            identifier=ident,
            password_hash=hash_password(payload.password),
            display_name=payload.display_name,
        )
        if not user:
            raise HTTPException(status_code=409, detail="Could not claim admin workspace.")

        uid = int(user["id"])
        if payload.import_env:
            if settings.gemini_api_key:
                db.update_user_gemini_key(
                    uid,
                    secret_box.encrypt(settings.gemini_api_key),
                    mask_secret(settings.gemini_api_key),
                )
            if settings.telegram_api_id and settings.telegram_api_hash:
                session_str = settings.telegram_session_string
                if not session_str:
                    session_file = settings.session_file_path.with_suffix(".session")
                    if session_file.exists():
                        try:
                            from telethon import TelegramClient
                            from telethon.sessions import StringSession

                            tmp_client = TelegramClient(
                                str(settings.session_file_path),
                                settings.telegram_api_id,
                                settings.telegram_api_hash,
                            )
                            session_str = StringSession.save(tmp_client.session)
                        except Exception:
                            session_str = ""
                if session_str:
                    db.update_user_telegram(
                        uid,
                        api_id=settings.telegram_api_id,
                        api_hash_enc=secret_box.encrypt(settings.telegram_api_hash),
                        session_enc=secret_box.encrypt(session_str),
                        phone_hint="Imported",
                        display_name="Imported Telegram",
                    )
            if settings.telegram_group_id:
                db.migrate_legacy_group_chat_id(
                    uid,
                    settings.telegram_group_id,
                    settings.group_title or "FOD Batch 2026",
                )
            user = db.get_user_by_id(uid) or user

        token = generate_session_token()
        db.create_session(uid, hash_token(token), days=SESSION_TTL_DAYS)
        _set_session_cookie(response, token, request)
        return {"ok": True, "user": _public_user_profile(user)}

    @app.post("/api/auth/login")
    def login(payload: LoginPayload, request: Request, response: Response) -> dict:
        user = db.get_user_by_identifier(payload.identifier)
        if not user or not verify_password(payload.password, user["password_hash"]):
            raise HTTPException(status_code=401, detail="Invalid email/username or password.")
        token = generate_session_token()
        db.create_session(int(user["id"]), hash_token(token), days=SESSION_TTL_DAYS)
        _set_session_cookie(response, token, request)
        return {"ok": True, "user": _public_user_profile(user)}

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response) -> dict:
        token = request.cookies.get(SESSION_COOKIE_NAME)
        if token:
            db.delete_session_by_hash(hash_token(token))
        response.delete_cookie(SESSION_COOKIE_NAME, path="/")
        return {"ok": True}

    @app.post("/api/auth/change-password")
    def change_password(
        payload: ChangePasswordPayload,
        request: Request,
        response: Response,
        user: dict = Depends(get_current_user),
    ) -> dict:
        if not verify_password(payload.current_password, user["password_hash"]):
            raise HTTPException(status_code=400, detail="Current password is incorrect.")
        uid = int(user["id"])
        db.update_user_password(uid, hash_password(payload.new_password))
        db.delete_user_sessions(uid)
        token = generate_session_token()
        db.create_session(uid, hash_token(token), days=SESSION_TTL_DAYS)
        _set_session_cookie(response, token, request)
        return {"ok": True}

    @app.post("/api/auth/recovery-key")
    def rotate_recovery_key(user: dict = Depends(get_current_user)) -> dict:
        raw_key = generate_recovery_key()
        key_hash = hash_token(normalize_recovery_key(raw_key))
        db.set_user_recovery_key_hash(int(user["id"]), key_hash)
        return {"ok": True, "recovery_key": raw_key, "has_recovery_key": True}

    @app.post("/api/auth/forgot-password")
    def forgot_password(payload: ForgotPasswordPayload) -> dict:
        ident = payload.identifier.strip().lower()
        user = db.get_user_by_identifier(ident)
        if user:
            db.create_password_reset_request(int(user["id"]), note=payload.note)
        return {
            "ok": True,
            "message": (
                "If an account exists for that identifier, a reset request has been "
                "recorded for the workspace administrator."
            ),
        }

    @app.post("/api/auth/reset-password")
    def reset_password(payload: ResetPasswordPayload, request: Request) -> dict:
        ident = payload.identifier.strip().lower()
        client_ip = request.client.host if request.client else "unknown"
        if reset_limiter.is_limited(client_ip, ident):
            raise HTTPException(
                status_code=429,
                detail="Too many reset attempts. Please wait 15 minutes and try again.",
            )

        raw_code = payload.code.strip()
        token_candidate = hash_token(raw_code)
        recovery_norm = normalize_recovery_key(raw_code)
        recovery_candidate = hash_token(recovery_norm) if len(recovery_norm) >= 16 else ""

        user = db.get_user_by_identifier(ident)
        verified = False
        if user:
            uid = int(user["id"])
            if db.consume_password_reset_token(uid, token_candidate):
                verified = True
            elif recovery_candidate and db.consume_recovery_key(uid, recovery_candidate):
                verified = True

        if not user or not verified:
            reset_limiter.record_failure(client_ip, ident)
            raise HTTPException(status_code=400, detail="Invalid identifier or reset code.")

        reset_limiter.clear_target(client_ip, ident)
        db.update_user_password(int(user["id"]), hash_password(payload.new_password))
        db.delete_user_sessions(int(user["id"]))
        return {
            "ok": True,
            "message": "Password updated. You can now sign in with your new password.",
        }

    # ------------------------------------------------------------------
    # Admin Password & User Management Routes
    # ------------------------------------------------------------------

    @app.get("/api/admin/password-resets", dependencies=[Depends(require_admin)])
    def list_admin_password_resets() -> dict:
        return {
            "ok": True,
            "users": db.list_users_admin_summary(),
            "requests": db.list_password_reset_requests(include_resolved=False),
        }

    @app.post("/api/admin/users/{user_id}/reset-token")
    def issue_admin_reset_token(
        user_id: int,
        admin_user: dict = Depends(require_admin),
    ) -> dict:
        target = db.get_user_by_id(user_id)
        if not target or target.get("needs_claim"):
            raise HTTPException(status_code=404, detail="User not found")
        raw_token = generate_reset_token()
        created = db.create_password_reset_token(
            user_id=user_id,
            token_hash=hash_token(raw_token),
            issued_by_user_id=int(admin_user["id"]),
            ttl_minutes=30,
        )
        return {
            "ok": True,
            "user_id": user_id,
            "identifier": target["identifier"],
            "reset_token": raw_token,
            "expires_at": created["expires_at"],
            "ttl_minutes": 30,
        }

    @app.post("/api/admin/password-resets/{request_id}/dismiss", dependencies=[Depends(require_admin)])
    def dismiss_admin_password_reset(request_id: int) -> dict:
        if not db.update_password_reset_request_status(request_id, "dismissed"):
            raise HTTPException(status_code=404, detail="Reset request not found")
        return {"ok": True}

    @app.post("/api/admin/users/{user_id}/revoke-sessions", dependencies=[Depends(require_admin)])
    def revoke_user_sessions(user_id: int) -> dict:
        target = db.get_user_by_id(user_id)
        if not target or target.get("needs_claim"):
            raise HTTPException(status_code=404, detail="User not found")
        db.delete_user_sessions(user_id)
        return {"ok": True, "user_id": user_id}

    # ------------------------------------------------------------------
    # BYOK Connections & Monitored Groups Routes
    # ------------------------------------------------------------------

    @app.put("/api/connections/gemini")
    def save_gemini_key(payload: GeminiKeyPayload, user: dict = Depends(get_current_user)) -> dict:
        cleaned = payload.api_key.strip()
        uid = int(user["id"])
        hint = mask_secret(cleaned)
        db.update_user_gemini_key(uid, secret_box.encrypt(cleaned), hint)
        return {"ok": True, "gemini_configured": True, "gemini_key_hint": hint}

    @app.delete("/api/connections/gemini")
    def remove_gemini_key(user: dict = Depends(get_current_user)) -> dict:
        db.update_user_gemini_key(int(user["id"]), "", "")
        return {"ok": True, "gemini_configured": False, "gemini_key_hint": ""}

    @app.post("/api/connections/telegram/start")
    async def telegram_connect_start(
        payload: TelegramStartPayload,
        user: dict = Depends(get_current_user),
    ) -> dict:
        try:
            phone_code_hash, temp_session = await start_telegram_login(
                api_id=payload.api_id,
                api_hash=payload.api_hash.strip(),
                phone=payload.phone.strip(),
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Telegram error: {exc}") from exc

        flow_id = db.create_telegram_flow(
            user_id=int(user["id"]),
            phone=payload.phone.strip(),
            api_id=payload.api_id,
            api_hash_enc=secret_box.encrypt(payload.api_hash.strip()),
            phone_code_hash=phone_code_hash,
            temp_session_enc=secret_box.encrypt(temp_session),
        )
        return {"ok": True, "flow_id": flow_id, "step": "awaiting_code"}

    @app.post("/api/connections/telegram/verify")
    async def telegram_connect_verify(
        payload: TelegramVerifyPayload,
        user: dict = Depends(get_current_user),
    ) -> dict:
        uid = int(user["id"])
        flow = db.get_telegram_flow(payload.flow_id, user_id=uid)
        if not flow:
            raise HTTPException(status_code=404, detail="Login session expired. Start Telegram connect again.")

        api_hash = secret_box.decrypt(flow["api_hash_enc"])
        temp_session = secret_box.decrypt(flow["temp_session_enc"])

        try:
            res = await verify_telegram_login(
                api_id=int(flow["api_id"]),
                api_hash=api_hash,
                phone=flow["phone"],
                phone_code_hash=flow["phone_code_hash"],
                temp_session=temp_session,
                code=payload.code,
                password=payload.password,
                step=flow["step"],
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Telegram verification failed: {exc}") from exc

        if res["status"] == "password_required":
            db.update_telegram_flow_step(
                flow["flow_id"],
                step="awaiting_password",
                temp_session_enc=secret_box.encrypt(res["temp_session"]),
            )
            return {"ok": True, "status": "password_required", "flow_id": flow["flow_id"]}

        db.update_user_telegram(
            user_id=uid,
            api_id=int(flow["api_id"]),
            api_hash_enc=flow["api_hash_enc"],
            session_enc=secret_box.encrypt(res["session_string"]),
            phone_hint=_mask_phone(flow["phone"]),
            display_name=res["display_name"],
        )
        db.delete_telegram_flow(flow["flow_id"])
        return {
            "ok": True,
            "status": "connected",
            "telegram_phone_hint": _mask_phone(flow["phone"]),
            "telegram_display_name": res["display_name"],
        }

    @app.post("/api/connections/telegram/disconnect")
    def telegram_disconnect(user: dict = Depends(get_current_user)) -> dict:
        db.update_user_telegram(int(user["id"]), None, "", "", "", "")
        return {"ok": True}

    @app.get("/api/connections/telegram/dialogs")
    async def get_telegram_dialogs(user: dict = Depends(get_current_user)) -> dict:
        uid = int(user["id"])
        api_id = user.get("telegram_api_id")
        api_hash = secret_box.decrypt(user.get("telegram_api_hash_enc", ""))
        session_str = secret_box.decrypt(user.get("telegram_session_string_enc", ""))
        if not api_id or not api_hash or not session_str:
            raise HTTPException(status_code=400, detail="Connect your Telegram account first.")

        try:
            dialogs = await list_telegram_dialogs(int(api_id), api_hash, session_str)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Could not fetch groups: {exc}") from exc

        monitored_enabled = {
            g["chat_id"]: g["enabled"] for g in db.list_monitored_groups(user_id=uid)
        }
        for d in dialogs:
            d["is_monitored"] = bool(monitored_enabled.get(d["chat_id"], False))
        return {"dialogs": dialogs}

    @app.get("/api/groups")
    def list_groups(user: dict = Depends(get_current_user)) -> dict:
        return {"groups": db.list_monitored_groups(user_id=int(user["id"]))}

    @app.put("/api/groups")
    def save_groups(payload: SaveGroupsPayload, user: dict = Depends(get_current_user)) -> dict:
        groups = db.save_monitored_groups(
            user_id=int(user["id"]),
            groups=[g.model_dump() for g in payload.groups],
        )
        return {"ok": True, "groups": groups}

    @app.post("/api/groups/manual")
    def add_manual_group(payload: ManualGroupPayload, user: dict = Depends(get_current_user)) -> dict:
        grp = db.add_manual_group(
            user_id=int(user["id"]),
            chat_id=payload.chat_id,
            title=payload.title,
        )
        return {"ok": True, "group": grp}

    # ------------------------------------------------------------------
    # User-Isolated Planner API Routes
    # ------------------------------------------------------------------

    @app.get("/api/status")
    def status(user: dict = Depends(get_current_user)) -> dict:
        return _build_status_payload(user)

    @app.get("/api/counts")
    def counts(
        section: str | None = Query(default=None),
        group_id: int | None = Query(default=None),
        user: dict = Depends(get_current_user),
    ) -> dict:
        tz_name = user.get("timezone") or settings.timezone
        info_days = int(user.get("info_archive_days") or settings.info_archive_days)
        return db.get_counts(
            user_id=int(user["id"]),
            section=section,
            group_id=group_id,
            tz_name=tz_name,
            info_archive_days=info_days,
        )

    @app.get("/api/updates")
    def list_updates(
        section: str | None = Query(default=None),
        status: str | None = Query(default=None),
        kind: str | None = Query(default=None),
        subject: list[str] | None = Query(default=None),
        tag: str | None = Query(default=None),
        date: str | None = Query(default=None),
        q: str | None = Query(default=None),
        search: str | None = Query(default=None),
        urgency_min: int | None = Query(default=None),
        min_urgency: int | None = Query(default=None),
        has_attachment: bool | None = Query(default=None),
        sender: str | None = Query(default=None),
        group_id: int | None = Query(default=None),
        include_past: bool = Query(default=False),
        user: dict = Depends(get_current_user),
    ) -> dict:
        tz_name = user.get("timezone") or settings.timezone
        info_days = int(user.get("info_archive_days") or settings.info_archive_days)
        items = db.list_updates(
            user_id=int(user["id"]),
            section=section,
            status=status,
            kind=kind,
            subject=subject,
            tag=tag,
            event_date=date,
            search=q if q is not None else search,
            min_urgency=urgency_min if urgency_min is not None else min_urgency,
            has_attachment=has_attachment,
            sender=sender,
            group_id=group_id,
            include_past=include_past,
            tz_name=tz_name,
            info_archive_days=info_days,
        )
        return {"items": items, "total": len(items)}

    @app.patch("/api/updates/{update_id}")
    def patch_update(
        update_id: int,
        payload: UpdatePatchPayload,
        user: dict = Depends(get_current_user),
    ) -> dict:
        uid = int(user["id"])
        data = payload.model_dump(exclude_unset=True)
        status_val = data.pop("status", None)

        updated = None
        if data:
            updated = db.edit_update(update_id, data, user_id=uid)
        if status_val is not None:
            if status_val == "active":
                db.unacknowledge_update(update_id, user_id=uid)
            updated = db.update_status(update_id, status_val, user_id=uid)

        if updated is None:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/{update_id}/acknowledge")
    def acknowledge_update(update_id: int, user: dict = Depends(get_current_user)) -> dict:
        updated = db.acknowledge_update(update_id, user_id=int(user["id"]))
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/{update_id}/restore")
    def restore_update(update_id: int, user: dict = Depends(get_current_user)) -> dict:
        restored = db.restore_update(update_id, user_id=int(user["id"]))
        if not restored:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": restored}

    @app.post("/api/updates/{update_id}/accept-suggestion")
    def accept_suggestion(update_id: int, user: dict = Depends(get_current_user)) -> dict:
        updated = db.accept_suggested_change(update_id, user_id=int(user["id"]))
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/{update_id}/ignore-suggestion")
    def ignore_suggestion(update_id: int, user: dict = Depends(get_current_user)) -> dict:
        updated = db.ignore_suggested_change(update_id, user_id=int(user["id"]))
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/{update_id}/keep-pinned")
    def keep_pinned(update_id: int, user: dict = Depends(get_current_user)) -> dict:
        updated = db.snooze_archive_prompt(update_id, days=30, user_id=int(user["id"]))
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/clear-past")
    def clear_past_updates(
        section: str | None = Query(default=None),
        group_id: int | None = Query(default=None),
        user: dict = Depends(get_current_user),
    ) -> dict:
        uid = int(user["id"])
        tz_name = user.get("timezone") or settings.timezone
        info_days = int(user.get("info_archive_days") or settings.info_archive_days)
        cleared_ids = db.clear_past(
            user_id=uid,
            section=section,
            group_id=group_id,
            tz_name=tz_name,
            info_archive_days=info_days,
        )
        return {"ok": True, "cleared_ids": cleared_ids, "count": len(cleared_ids)}

    @app.post("/api/updates/dismiss-old-overdue")
    def dismiss_old_overdue_updates(
        section: str | None = Query(default=None),
        group_id: int | None = Query(default=None),
        days: int = Query(default=14, ge=1, le=365),
        user: dict = Depends(get_current_user),
    ) -> dict:
        uid = int(user["id"])
        tz_name = user.get("timezone") or settings.timezone
        info_days = int(user.get("info_archive_days") or settings.info_archive_days)
        cleared_ids = db.dismiss_old_overdue(
            user_id=uid,
            section=section,
            group_id=group_id,
            min_days=days,
            tz_name=tz_name,
            info_archive_days=info_days,
        )
        return {"ok": True, "cleared_ids": cleared_ids, "count": len(cleared_ids)}

    @app.post("/api/updates/personal")
    def create_personal_todo(
        payload: PersonalTodoPayload,
        user: dict = Depends(get_current_user),
    ) -> dict:
        uid = int(user["id"])
        tz_name = user.get("timezone") or settings.timezone
        info_days = int(user.get("info_archive_days") or settings.info_archive_days)
        item = db.create_personal_todo(
            title=payload.title,
            due_date=payload.due_date,
            due_time=payload.due_time,
            section=payload.section,
            subject=payload.subject,
            user_id=uid,
        )
        enriched = [
            it
            for it in db.list_updates(
                user_id=uid,
                include_past=True,
                tz_name=tz_name,
                info_archive_days=info_days,
            )
            if it["id"] == item["id"]
        ]
        return {"ok": True, "item": enriched[0] if enriched else item}

    @app.post("/api/updates/reorder")
    def reorder_updates(payload: ReorderPayload, user: dict = Depends(get_current_user)) -> dict:
        updated = db.reorder_bucket(payload.ordered_ids, user_id=int(user["id"]))
        return {"ok": True, "updated": updated}

    @app.post("/api/updates/restore-many")
    def restore_many_updates(payload: RestoreManyPayload, user: dict = Depends(get_current_user)) -> dict:
        restored = db.restore_many(payload.ids, user_id=int(user["id"]))
        return {"ok": True, "restored": restored}

    @app.post("/api/seen")
    def mark_seen(user: dict = Depends(get_current_user)) -> dict:
        ts = db.mark_seen(user_id=int(user["id"]))
        return {"ok": True, "last_visit_at": ts}

    @app.delete("/api/updates/{update_id}")
    def dismiss_single_update(update_id: int, user: dict = Depends(get_current_user)) -> dict:
        if not db.dismiss_update(update_id, user_id=int(user["id"])):
            raise HTTPException(status_code=404, detail="Update not found")
        return {"ok": True, "dismissed_id": update_id}

    @app.post("/api/sync")
    async def trigger_sync(
        x_sync_token: str | None = Header(default=None),
        user: dict = Depends(get_current_user),
    ) -> dict:
        if settings.secret_sync_token and x_sync_token != settings.secret_sync_token:
            raise HTTPException(status_code=401, detail="Invalid sync token")
        uid = int(user["id"])
        try:
            res = await sync_user_groups(db, secret_box, user, settings)
            now_iso = datetime.now(timezone.utc).isoformat()
            db.set_state("last_sync_at", now_iso, user_id=uid)
            db.set_state("last_sync_error", "", user_id=uid)
            db.set_state(
                "last_sync_status",
                f"Synced {res.get('updates_saved', 0)} new, {res.get('superseded_count', 0)} updated across {res.get('groups_synced', 0)} group(s)",
                user_id=uid,
            )
            return {"ok": True, **res, "last_sync_at": now_iso}
        except RuntimeError as exc:
            db.set_state("last_sync_error", str(exc), user_id=uid)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Manual sync failed for user %s", uid)
            db.set_state("last_sync_error", str(exc), user_id=uid)
            raise HTTPException(status_code=500, detail=f"Sync failed: {exc}") from exc

    dist_dir = PROJECT_ROOT / "frontend" / "dist"
    if not os.getenv("VERCEL") and dist_dir.exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            candidate = dist_dir / full_path
            if full_path and candidate.exists() and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(str(dist_dir / "index.html"))

    return app


app = create_app()
