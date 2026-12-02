"""FastAPI backend for Gist multi-user BYOK Telegram planner (PostgreSQL + Supabase)."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .auth import SupabaseJWTVerifier, delete_supabase_auth_user, get_current_user
from .config import PROJECT_ROOT, Settings, get_settings
from .database import Database
from .security import SecretBox, mask_secret
from .telegram_sync import (
    list_telegram_dialogs,
    revoke_telegram_session,
    start_telegram_login,
    verify_telegram_login,
)

logger = logging.getLogger(__name__)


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
    ids: list[str] = Field(min_length=1)


class PersonalTodoPayload(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    due_date: str | None = None
    due_time: str | None = None
    section: Literal["academic", "events", "lost_found"] = "academic"
    subject: str | None = "Personal"


class ReorderPayload(BaseModel):
    ordered_ids: list[str] = Field(min_length=1)


def _mask_phone(phone: str) -> str:
    cleaned = phone.strip()
    if len(cleaned) <= 5:
        return "••••"
    return f"{cleaned[:4]}••••{cleaned[-3:]}"


def _parse_uuid_or_404(raw: str, detail: str = "Not found") -> str:
    try:
        return str(uuid.UUID(str(raw)))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=detail) from exc


def _parse_optional_uuid(raw: str | None) -> str | None:
    if raw is None or not str(raw).strip():
        return None
    try:
        return str(uuid.UUID(str(raw)))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid UUID parameter") from exc


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Create the FastAPI application with zero DB/network side effects at import time."""
    settings = settings_override or get_settings()
    db = Database(
        settings.database_url_backend,
        min_size=settings.db_pool_min,
        max_size=settings.db_pool_max,
    )
    secret_box = SecretBox(
        env_key=settings.app_encryption_key,
        old_env_key=settings.app_encryption_key_old,
    )
    jwt_verifier = SupabaseJWTVerifier(
        supabase_url=settings.supabase_url,
        jwt_secret=settings.supabase_jwt_secret,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if settings.database_url_backend:
            db.open()
        try:
            yield
        finally:
            db.close()

    app = FastAPI(title="Gist API", version="4.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.db = db
    app.state.secret_box = secret_box
    app.state.jwt_verifier = jwt_verifier

    explicit_origins = [o for o in settings.allowed_origins if o and o != "*"]
    if explicit_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=explicit_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type"],
        )

    def _get_or_create_profile(user: dict[str, Any]) -> dict[str, Any]:
        uid = str(uuid.UUID(str(user["id"])))
        return db.ensure_profile(
            uid,
            email=str(user.get("email") or ""),
            display_name=str(user.get("display_name") or ""),
            timezone_name=settings.timezone,
            group_title=settings.group_title,
        )

    # ------------------------------------------------------------------
    # Health Route
    # ------------------------------------------------------------------

    @app.get("/api/health")
    async def health() -> JSONResponse:
        if not settings.database_url_backend:
            return JSONResponse({"ok": False, "db": "unconfigured"}, status_code=503)
        try:
            ok = await asyncio.to_thread(db.ping, 2000)
        except Exception:
            logger.warning("Health check DB ping failed")
            return JSONResponse({"ok": False, "db": "unavailable"}, status_code=503)
        if not ok:
            return JSONResponse({"ok": False, "db": "unavailable"}, status_code=503)
        return JSONResponse({"ok": True, "db": "ok"}, status_code=200)

    # ------------------------------------------------------------------
    # BYOK Connections & Monitored Groups Routes
    # ------------------------------------------------------------------

    @app.put("/api/connections/gemini")
    def save_gemini_key(
        payload: GeminiKeyPayload,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        cleaned = payload.api_key.strip()
        hint = mask_secret(cleaned)
        db.update_user_gemini_key(
            profile["id"],
            secret_box.encrypt(cleaned),
            hint,
            status="active",
        )
        return {"ok": True, "gemini_configured": True, "gemini_key_hint": hint}

    @app.delete("/api/connections/gemini")
    def remove_gemini_key(user: dict[str, Any] = Depends(get_current_user)) -> dict:
        profile = _get_or_create_profile(user)
        db.update_user_gemini_key(profile["id"], "", "", status="unset")
        return {"ok": True, "gemini_configured": False, "gemini_key_hint": ""}

    @app.post("/api/connections/telegram/start")
    async def telegram_connect_start(
        payload: TelegramStartPayload,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = await asyncio.to_thread(_get_or_create_profile, user)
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

        flow_id = await asyncio.to_thread(
            db.create_telegram_flow,
            profile["id"],
            payload.phone.strip(),
            payload.api_id,
            secret_box.encrypt(payload.api_hash.strip()),
            phone_code_hash,
            secret_box.encrypt(temp_session),
        )
        return {"ok": True, "flow_id": flow_id, "step": "awaiting_code"}

    @app.post("/api/connections/telegram/verify")
    async def telegram_connect_verify(
        payload: TelegramVerifyPayload,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = await asyncio.to_thread(_get_or_create_profile, user)
        uid = profile["id"]
        flow = await asyncio.to_thread(db.get_telegram_flow, payload.flow_id, uid)
        if not flow:
            raise HTTPException(
                status_code=404,
                detail="Login session expired. Start Telegram connect again.",
            )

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
            await asyncio.to_thread(db.delete_telegram_flow, flow["flow_id"], uid)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            await asyncio.to_thread(db.delete_telegram_flow, flow["flow_id"], uid)
            raise HTTPException(status_code=502, detail=f"Telegram verification failed: {type(exc).__name__}") from exc

        if res["status"] == "password_required":
            await asyncio.to_thread(
                db.update_telegram_flow_step,
                flow["flow_id"],
                uid,
                "awaiting_password",
                secret_box.encrypt(res["temp_session"]),
            )
            return {"ok": True, "status": "password_required", "flow_id": flow["flow_id"]}

        await asyncio.to_thread(
            db.update_user_telegram,
            uid,
            int(flow["api_id"]),
            flow["api_hash_enc"],
            secret_box.encrypt(res["session_string"]),
            _mask_phone(flow["phone"]),
            res["display_name"],
            status="active",
        )
        await asyncio.to_thread(db.delete_telegram_flow, flow["flow_id"], uid)
        return {
            "ok": True,
            "status": "connected",
            "telegram_phone_hint": _mask_phone(flow["phone"]),
            "telegram_display_name": res["display_name"],
        }

    async def _revoke_user_telegram(uid: str) -> None:
        if not secret_box.is_configured:
            return
        try:
            tg_conn = await asyncio.to_thread(db.get_telegram_connection, uid)
        except Exception:
            return
        api_id = tg_conn.get("telegram_api_id")
        api_hash = secret_box.decrypt(tg_conn.get("telegram_api_hash_enc", ""))
        session_str = secret_box.decrypt(tg_conn.get("telegram_session_string_enc", ""))
        if api_id and api_hash and session_str:
            await revoke_telegram_session(int(api_id), api_hash, session_str)

    @app.get("/api/me/export")
    def export_my_data(user: dict[str, Any] = Depends(get_current_user)) -> dict:
        profile = _get_or_create_profile(user)
        return db.get_user_export(profile["id"])

    @app.delete("/api/me")
    async def delete_my_account(user: dict[str, Any] = Depends(get_current_user)) -> dict:
        if not settings.supabase_url or not settings.supabase_service_role_key:
            raise HTTPException(status_code=503, detail="Account deletion is not configured")
        uid = str(uuid.UUID(str(user["id"])))
        await _revoke_user_telegram(uid)
        await asyncio.to_thread(db.delete_user_data, uid)
        try:
            await delete_supabase_auth_user(
                supabase_url=settings.supabase_url,
                service_role_key=settings.supabase_service_role_key,
                user_id=uid,
                async_http_client=getattr(app.state, "auth_admin_http_client", None),
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"ok": True, "deleted": True}

    @app.post("/api/connections/telegram/disconnect")
    async def telegram_disconnect(user: dict[str, Any] = Depends(get_current_user)) -> dict:
        profile = await asyncio.to_thread(_get_or_create_profile, user)
        uid = profile["id"]
        await _revoke_user_telegram(uid)
        await asyncio.to_thread(db.update_user_telegram, uid, None, "", "", "", "", status="disconnected")
        return {"ok": True}

    @app.get("/api/connections/telegram/dialogs")
    async def get_telegram_dialogs(user: dict[str, Any] = Depends(get_current_user)) -> dict:
        profile = await asyncio.to_thread(_get_or_create_profile, user)
        uid = profile["id"]
        tg_conn = await asyncio.to_thread(db.get_telegram_connection, uid)
        api_id = tg_conn.get("telegram_api_id")
        api_hash = secret_box.decrypt(tg_conn.get("telegram_api_hash_enc", ""))
        session_str = secret_box.decrypt(tg_conn.get("telegram_session_string_enc", ""))
        if not api_id or not api_hash or not session_str:
            raise HTTPException(status_code=400, detail="Connect your Telegram account first.")

        try:
            dialogs = await list_telegram_dialogs(int(api_id), api_hash, session_str)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Could not fetch groups: {exc}") from exc

        groups = await asyncio.to_thread(db.list_monitored_groups, uid)
        monitored_enabled = {g["chat_id"]: g["enabled"] for g in groups}
        for d in dialogs:
            d["is_monitored"] = bool(monitored_enabled.get(d["chat_id"], False))
        return {"dialogs": dialogs}

    @app.get("/api/groups")
    def list_groups(user: dict[str, Any] = Depends(get_current_user)) -> dict:
        profile = _get_or_create_profile(user)
        return {"groups": db.list_monitored_groups(user_id=profile["id"])}

    @app.put("/api/groups")
    def save_groups(
        payload: SaveGroupsPayload,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        groups = db.save_monitored_groups(
            user_id=profile["id"],
            groups=[g.model_dump() for g in payload.groups],
        )
        return {"ok": True, "groups": groups}

    @app.post("/api/groups/manual")
    def add_manual_group(
        payload: ManualGroupPayload,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        grp = db.add_manual_group(
            user_id=profile["id"],
            chat_id=payload.chat_id,
            title=payload.title,
        )
        return {"ok": True, "group": grp}

    # ------------------------------------------------------------------
    # User-Isolated Planner API Routes & Bootstrap
    # ------------------------------------------------------------------

    @app.get("/api/bootstrap")
    def bootstrap(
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
        group_id: str | None = Query(default=None),
        include_past: bool = Query(default=True),
        limit: int = Query(default=500, ge=1, le=1000),
        offset: int = Query(default=0, ge=0),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        gid = _parse_optional_uuid(group_id)
        return db.get_bootstrap_payload(
            user_id=profile["id"],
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
            group_id=gid,
            include_past=include_past,
            default_timezone=settings.timezone,
            default_info_archive_days=settings.info_archive_days,
            default_gemini_daily_limit=settings.gemini_daily_limit,
            gemini_model=settings.gemini_model,
            batch_interval_minutes=settings.batch_interval_minutes,
            batch_max_messages=settings.batch_max_messages,
            limit=limit,
            offset=offset,
        )

    @app.get("/api/status")
    def status_route(user: dict[str, Any] = Depends(get_current_user)) -> dict:
        profile = _get_or_create_profile(user)
        return db.get_status_payload(
            user_id=profile["id"],
            default_timezone=settings.timezone,
            default_info_archive_days=settings.info_archive_days,
            default_gemini_daily_limit=settings.gemini_daily_limit,
            gemini_model=settings.gemini_model,
            batch_interval_minutes=settings.batch_interval_minutes,
            batch_max_messages=settings.batch_max_messages,
        )

    @app.get("/api/counts")
    def counts(
        section: str | None = Query(default=None),
        group_id: str | None = Query(default=None),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        gid = _parse_optional_uuid(group_id)
        tz_name = profile.get("timezone") or settings.timezone
        info_days = int(profile.get("info_archive_days") or settings.info_archive_days)
        return db.get_counts(
            user_id=profile["id"],
            section=section,
            group_id=gid,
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
        group_id: str | None = Query(default=None),
        include_past: bool = Query(default=False),
        limit: int = Query(default=500, ge=1, le=1000),
        offset: int = Query(default=0, ge=0),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        gid = _parse_optional_uuid(group_id)
        tz_name = profile.get("timezone") or settings.timezone
        info_days = int(profile.get("info_archive_days") or settings.info_archive_days)
        items = db.list_updates(
            user_id=profile["id"],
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
            group_id=gid,
            include_past=include_past,
            tz_name=tz_name,
            info_archive_days=info_days,
            limit=limit,
            offset=offset,
        )
        return {"items": items, "total": len(items)}

    @app.patch("/api/updates/{update_id}")
    def patch_update(
        update_id: str,
        payload: UpdatePatchPayload,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        uid = profile["id"]
        target_id = _parse_uuid_or_404(update_id, "Update not found")
        data = payload.model_dump(exclude_unset=True)
        status_val = data.pop("status", None)

        updated = None
        if data:
            updated = db.edit_update(target_id, data, user_id=uid)
        if status_val is not None:
            if status_val == "active":
                db.unacknowledge_update(target_id, user_id=uid)
            updated = db.update_status(target_id, status_val, user_id=uid)

        if updated is None:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/{update_id}/acknowledge")
    def acknowledge_update(
        update_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        target_id = _parse_uuid_or_404(update_id, "Update not found")
        updated = db.acknowledge_update(target_id, user_id=profile["id"])
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/{update_id}/restore")
    def restore_update(
        update_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        target_id = _parse_uuid_or_404(update_id, "Update not found")
        restored = db.restore_update(target_id, user_id=profile["id"])
        if not restored:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": restored}

    @app.post("/api/updates/{update_id}/accept-suggestion")
    def accept_suggestion(
        update_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        target_id = _parse_uuid_or_404(update_id, "Update not found")
        updated = db.accept_suggested_change(target_id, user_id=profile["id"])
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/{update_id}/ignore-suggestion")
    def ignore_suggestion(
        update_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        target_id = _parse_uuid_or_404(update_id, "Update not found")
        updated = db.ignore_suggested_change(target_id, user_id=profile["id"])
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/{update_id}/keep-pinned")
    def keep_pinned(
        update_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        target_id = _parse_uuid_or_404(update_id, "Update not found")
        updated = db.snooze_archive_prompt(target_id, days=30, user_id=profile["id"])
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/clear-past")
    def clear_past_updates(
        section: str | None = Query(default=None),
        group_id: str | None = Query(default=None),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        gid = _parse_optional_uuid(group_id)
        tz_name = profile.get("timezone") or settings.timezone
        info_days = int(profile.get("info_archive_days") or settings.info_archive_days)
        cleared_ids = db.clear_past(
            user_id=profile["id"],
            section=section,
            group_id=gid,
            tz_name=tz_name,
            info_archive_days=info_days,
        )
        return {"ok": True, "cleared_ids": cleared_ids, "count": len(cleared_ids)}

    @app.post("/api/updates/dismiss-old-overdue")
    def dismiss_old_overdue_updates(
        section: str | None = Query(default=None),
        group_id: str | None = Query(default=None),
        days: int = Query(default=14, ge=1, le=365),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        gid = _parse_optional_uuid(group_id)
        tz_name = profile.get("timezone") or settings.timezone
        info_days = int(profile.get("info_archive_days") or settings.info_archive_days)
        cleared_ids = db.dismiss_old_overdue(
            user_id=profile["id"],
            section=section,
            group_id=gid,
            min_days=days,
            tz_name=tz_name,
            info_archive_days=info_days,
        )
        return {"ok": True, "cleared_ids": cleared_ids, "count": len(cleared_ids)}

    @app.post("/api/updates/personal")
    def create_personal_todo(
        payload: PersonalTodoPayload,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        uid = profile["id"]
        tz_name = profile.get("timezone") or settings.timezone
        info_days = int(profile.get("info_archive_days") or settings.info_archive_days)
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
    def reorder_updates(
        payload: ReorderPayload,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        valid_ids = [_parse_uuid_or_404(item_id, "Update not found") for item_id in payload.ordered_ids]
        updated = db.reorder_bucket(valid_ids, user_id=profile["id"])
        return {"ok": True, "updated": updated}

    @app.post("/api/updates/restore-many")
    def restore_many_updates(
        payload: RestoreManyPayload,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        valid_ids = [_parse_uuid_or_404(item_id, "Update not found") for item_id in payload.ids]
        restored = db.restore_many(valid_ids, user_id=profile["id"])
        return {"ok": True, "restored": restored}

    @app.post("/api/seen")
    def mark_seen(user: dict[str, Any] = Depends(get_current_user)) -> dict:
        profile = _get_or_create_profile(user)
        ts = db.mark_seen(user_id=profile["id"])
        return {"ok": True, "last_visit_at": ts}

    @app.delete("/api/updates/{update_id}")
    def dismiss_single_update(
        update_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        target_id = _parse_uuid_or_404(update_id, "Update not found")
        if not db.dismiss_update(target_id, user_id=profile["id"]):
            raise HTTPException(status_code=404, detail="Update not found")
        return {"ok": True, "dismissed_id": target_id}

    async def _dispatch_github_sync_workflow() -> bool:
        if not settings.github_dispatch_token or not settings.github_repo:
            return False
        endpoint = (
            f"https://api.github.com/repos/{settings.github_repo.strip('/')}"
            "/actions/workflows/sync.yml/dispatches"
        )
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {settings.github_dispatch_token}",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        try:
            inject_client = getattr(app.state, "github_dispatch_http_client", None)
            if inject_client is not None:
                resp = await inject_client.post(endpoint, headers=headers, json={"ref": "main"}, timeout=4.0)
            else:
                async with httpx.AsyncClient(timeout=4.0) as client:
                    resp = await client.post(endpoint, headers=headers, json={"ref": "main"})
            if resp.status_code in (200, 201, 204):
                return True
            logger.warning("GitHub workflow_dispatch returned HTTP %s", resp.status_code)
            return False
        except Exception as exc:
            logger.warning("GitHub workflow_dispatch failed: %s", type(exc).__name__)
            return False

    @app.post("/api/sync")
    async def trigger_sync(user: dict[str, Any] = Depends(get_current_user)) -> dict:
        profile = await asyncio.to_thread(_get_or_create_profile, user)
        uid = profile["id"]
        job, created = await asyncio.to_thread(db.enqueue_sync_job, uid)
        dispatched = False
        if job.get("status") == "queued":
            dispatched = await _dispatch_github_sync_workflow()
        return {
            "ok": True,
            "job": job,
            "status": job.get("status", "queued"),
            "created": created,
            "dispatched": dispatched,
        }

    dist_dir = PROJECT_ROOT / "frontend" / "dist"
    if not os.getenv("VERCEL") and dist_dir.exists():
        resolved_dist = dist_dir.resolve()
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API route not found")
            candidate = (dist_dir / full_path).resolve()
            if full_path and candidate.is_relative_to(resolved_dist) and candidate.exists() and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(str(dist_dir / "index.html"))

    return app


app = create_app()
