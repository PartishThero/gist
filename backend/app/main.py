"""FastAPI backend for Campus Pulse Telegram College Dashboard."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import PROJECT_ROOT, Settings, get_settings
from .database import Database
from .gemini_extractor import extract_updates_from_batch
from .prefilter import RawMessage, is_noise_message
from .telegram_sync import sync_once

logger = logging.getLogger(__name__)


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


class TestBatchMessage(BaseModel):
    sender_name: str = "Class Member"
    sender_role: str = ""
    text: str
    attachment_name: str | None = None


class TestBatchPayload(BaseModel):
    messages: list[TestBatchMessage] = Field(min_length=1, max_length=30)
    save_to_db: bool = True


def create_app(settings_override: Settings | None = None) -> FastAPI:
    settings = settings_override or get_settings()
    db = Database(settings.database_path)

    if not db.has_any_updates() and not settings.telegram_configured:
        db.seed_demo_data(tz_name=settings.timezone)

    async def _periodic_sync_loop() -> None:
        interval = settings.batch_interval_minutes * 60
        while True:
            await asyncio.sleep(interval)
            try:
                if settings.telegram_configured and settings.gemini_configured:
                    res = await sync_once(db, settings)
                    db.set_state("last_sync_at", datetime.now(timezone.utc).isoformat())
                    db.set_state("last_sync_error", "")
                    db.set_state(
                        "last_sync_status",
                        f"Synced {res.get('updates_saved', 0)} new, {res.get('superseded_count', 0)} updated",
                    )
            except Exception as exc:
                logger.exception("Background sync failed: %s", exc)
                db.set_state("last_sync_error", str(exc))
                db.set_state("last_sync_status", f"Error: {exc}")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task: asyncio.Task | None = None
        if settings.enable_background_loop and settings.telegram_configured and settings.gemini_configured:
            task = asyncio.create_task(_periodic_sync_loop())
        try:
            yield
        finally:
            if task:
                task.cancel()

    app = FastAPI(title="Campus Pulse API", version="2.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _build_status_payload() -> dict:
        usage = db.get_today_usage()
        counts = db.get_counts(
            tz_name=settings.timezone,
            info_archive_days=settings.info_archive_days,
        )
        quota_pct = min(100, round((usage["requests_today"] / settings.gemini_daily_limit) * 100))
        return {
            "ok": True,
            "group_title": settings.group_title,
            "timezone": settings.timezone,
            "info_archive_days": settings.info_archive_days,
            "telegram_configured": settings.telegram_configured,
            "gemini_configured": settings.gemini_configured,
            "gemini_model": settings.gemini_model,
            "gemini_daily_limit": settings.gemini_daily_limit,
            "gemini_quota_pct": quota_pct,
            "batch_interval_minutes": settings.batch_interval_minutes,
            "batch_max_messages": settings.batch_max_messages,
            "last_synced_at": db.get_state("last_sync_at", ""),
            "last_sync_at": db.get_state("last_sync_at", ""),
            "last_error": db.get_state("last_sync_error", ""),
            "last_sync_status": db.get_state(
                "last_sync_status",
                "Demo preview" if not settings.telegram_configured else "Ready to sync",
            ),
            "new_since_last_visit": counts["new_since_last_visit"],
            "has_real_data": db.has_real_updates(),
            "requests_today": usage["requests_today"],
            "messages_today": usage["messages_today"],
        }

    @app.get("/api/health")
    def health() -> dict:
        return _build_status_payload()

    @app.get("/api/status")
    def status() -> dict:
        return _build_status_payload()

    @app.get("/api/counts")
    def counts(section: str | None = Query(default=None)) -> dict:
        return db.get_counts(
            section=section,
            tz_name=settings.timezone,
            info_archive_days=settings.info_archive_days,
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
        include_past: bool = Query(default=False),
    ) -> dict:
        items = db.list_updates(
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
            include_past=include_past,
            tz_name=settings.timezone,
            info_archive_days=settings.info_archive_days,
        )
        return {"items": items, "total": len(items)}

    @app.patch("/api/updates/{update_id}")
    def patch_update(update_id: int, payload: UpdatePatchPayload) -> dict:
        data = payload.model_dump(exclude_unset=True)
        status_val = data.pop("status", None)

        updated = None
        if data:
            updated = db.edit_update(update_id, data)
        if status_val is not None:
            if status_val == "active":
                db.unacknowledge_update(update_id)
            updated = db.update_status(update_id, status_val)

        if updated is None:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/{update_id}/acknowledge")
    def acknowledge_update(update_id: int) -> dict:
        updated = db.acknowledge_update(update_id)
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/{update_id}/restore")
    def restore_update(update_id: int) -> dict:
        restored = db.restore_update(update_id)
        if not restored:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": restored}

    @app.post("/api/updates/{update_id}/accept-suggestion")
    def accept_suggestion(update_id: int) -> dict:
        updated = db.accept_suggested_change(update_id)
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/{update_id}/ignore-suggestion")
    def ignore_suggestion(update_id: int) -> dict:
        updated = db.ignore_suggested_change(update_id)
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/{update_id}/keep-pinned")
    def keep_pinned(update_id: int) -> dict:
        updated = db.snooze_archive_prompt(update_id, days=30)
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/clear-past")
    def clear_past_updates(section: str | None = Query(default=None)) -> dict:
        cleared_ids = db.clear_past(
            section=section,
            tz_name=settings.timezone,
            info_archive_days=settings.info_archive_days,
        )
        return {"ok": True, "cleared_ids": cleared_ids, "count": len(cleared_ids)}

    @app.post("/api/updates/dismiss-old-overdue")
    def dismiss_old_overdue_updates(
        section: str | None = Query(default=None),
        days: int = Query(default=14, ge=1, le=365),
    ) -> dict:
        cleared_ids = db.dismiss_old_overdue(
            section=section,
            min_days=days,
            tz_name=settings.timezone,
            info_archive_days=settings.info_archive_days,
        )
        return {"ok": True, "cleared_ids": cleared_ids, "count": len(cleared_ids)}

    @app.post("/api/updates/personal")
    def create_personal_todo(payload: PersonalTodoPayload) -> dict:
        item = db.create_personal_todo(
            title=payload.title,
            due_date=payload.due_date,
            due_time=payload.due_time,
            section=payload.section,
            subject=payload.subject,
        )
        # Re-read via list_updates so lifecycle/urgency fields are populated consistently
        enriched = [it for it in db.list_updates(include_past=True, tz_name=settings.timezone, info_archive_days=settings.info_archive_days) if it["id"] == item["id"]]
        return {"ok": True, "item": enriched[0] if enriched else item}

    @app.post("/api/updates/reorder")
    def reorder_updates(payload: ReorderPayload) -> dict:
        updated = db.reorder_bucket(payload.ordered_ids)
        return {"ok": True, "updated": updated}

    @app.post("/api/updates/restore-many")
    def restore_many_updates(payload: RestoreManyPayload) -> dict:
        restored = db.restore_many(payload.ids)
        return {"ok": True, "restored": restored}

    @app.post("/api/seen")
    def mark_seen() -> dict:
        ts = db.mark_seen()
        return {"ok": True, "last_visit_at": ts}

    @app.delete("/api/updates/{update_id}")
    def dismiss_single_update(update_id: int) -> dict:
        if not db.dismiss_update(update_id):
            raise HTTPException(status_code=404, detail="Update not found")
        return {"ok": True, "dismissed_id": update_id}

    @app.post("/api/sync")
    async def trigger_sync(x_sync_token: str | None = Header(default=None)) -> dict:
        if settings.secret_sync_token and x_sync_token != settings.secret_sync_token:
            raise HTTPException(status_code=401, detail="Invalid sync token")
        try:
            res = await sync_once(db, settings)
            now_iso = datetime.now(timezone.utc).isoformat()
            db.set_state("last_sync_at", now_iso)
            db.set_state("last_sync_error", "")
            db.set_state(
                "last_sync_status",
                f"Synced {res.get('updates_saved', 0)} new, {res.get('superseded_count', 0)} updated",
            )
            return {"ok": True, **res, "last_sync_at": now_iso}
        except RuntimeError as exc:
            db.set_state("last_sync_error", str(exc))
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Manual sync failed")
            db.set_state("last_sync_error", str(exc))
            raise HTTPException(status_code=500, detail=f"Sync failed: {exc}") from exc

    @app.post("/api/test-batch")
    def test_batch(payload: TestBatchPayload) -> dict:
        if not settings.gemini_configured:
            raise HTTPException(
                status_code=400,
                detail="GEMINI_API_KEY is not set in .env yet. Add your free Google AI Studio key to test live extraction.",
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        base_id = int(datetime.now(timezone.utc).timestamp())
        raw_msgs: list[RawMessage] = []
        dropped = 0
        for idx, m in enumerate(payload.messages):
            rm = RawMessage(
                msg_id=base_id + idx,
                sender_name=m.sender_name.strip() or "Class Member",
                sender_username="",
                sender_role=m.sender_role.strip(),
                text=m.text,
                timestamp_iso=now_iso,
                attachment_name=m.attachment_name.strip() if m.attachment_name else None,
                attachment_type="application/pdf" if (m.attachment_name or "").lower().endswith(".pdf") else None,
            )
            if is_noise_message(rm):
                dropped += 1
            else:
                raw_msgs.append(rm)

        if not raw_msgs:
            return {"ok": True, "dropped_noise": dropped, "extracted": [], "model_used": "prefilter-only"}

        open_items = db.get_open_items_context(
            batch_text=" ".join(m.text for m in raw_msgs),
            tz_name=settings.timezone,
            info_archive_days=settings.info_archive_days,
        )
        try:
            extracted, model_used = extract_updates_from_batch(raw_msgs, settings, open_items=open_items)
        except Exception as exc:
            logger.exception("Test batch Gemini call failed")
            raise HTTPException(status_code=502, detail=f"Gemini error: {exc}") from exc

        db.record_api_usage(requests_inc=1, messages_inc=len(raw_msgs))
        if payload.save_to_db:
            for item in extracted:
                item["is_demo"] = 1
                db.upsert_update(item)

        return {
            "ok": True,
            "dropped_noise": dropped,
            "sent_to_gemini": len(raw_msgs),
            "model_used": model_used,
            "extracted": extracted,
        }

    @app.post("/api/demo/seed")
    def seed_demo() -> dict:
        inserted = db.seed_demo_data(tz_name=settings.timezone)
        return {"ok": True, "inserted": inserted}

    @app.delete("/api/demo/clear")
    def clear_demo() -> dict:
        deleted = db.clear_demo()
        return {"ok": True, "deleted": deleted}

    dist_dir = PROJECT_ROOT / "frontend" / "dist"
    if dist_dir.exists():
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
