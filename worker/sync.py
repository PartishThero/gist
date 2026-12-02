"""Background sync worker reading sync_jobs from Supabase Postgres (`python -m worker.sync`)."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import socket
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.config import Settings, get_settings
from backend.app.database import Database
from backend.app.gemini_extractor import InvalidGeminiKeyError
from backend.app.security import SecretBox
from backend.app.telegram_sync import (
    TelegramFloodWaitError,
    TelegramNeedsReauthError,
    sync_user_groups,
)

logger = logging.getLogger("worker.sync")


def _default_holder_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


def _sanitize_error(exc: Exception) -> str:
    """Return a concise error string without risking secret/URL leaks."""
    msg = str(exc) or type(exc).__name__
    for marker in ("postgres://", "postgresql://", "AIza", "sb_secret_", "Bearer "):
        if marker in msg:
            return f"Sync worker error ({type(exc).__name__})"
    return msg[:300]


async def run_worker_once(
    db: Database,
    secret_box: SecretBox,
    settings: Settings,
    *,
    holder_id: str | None = None,
    time_budget_seconds: float = 240.0,
    lease_ttl_seconds: int = 120,
    stale_running_seconds: int = 360,
    enqueue_scheduled: bool = True,
    max_jobs: int | None = None,
    run_purge: bool = False,
) -> dict[str, Any]:
    """Reap expired leases, optionally enqueue/purge, and process queued sync jobs within budget."""
    resolved_holder = holder_id or _default_holder_id()
    deadline = time.monotonic() + max(1.0, float(time_budget_seconds))

    purge_res: dict[str, int] | None = None
    if run_purge:
        purge_res = await asyncio.to_thread(
            db.purge_expired_rows,
            sync_job_retention_days=settings.sync_job_retention_days,
        )
        logger.info(
            "Purged expired rows: flows=%d rate_limits=%d sync_jobs=%d sync_leases=%d",
            purge_res["telegram_login_flows"],
            purge_res["rate_limits"],
            purge_res["sync_jobs"],
            purge_res["sync_leases"],
        )

    # Keepalive query & expired lease cleanup
    reap_res = await asyncio.to_thread(
        db.reap_stuck_jobs_and_leases,
        stale_running_seconds=stale_running_seconds,
    )
    enqueued_count = 0
    if enqueue_scheduled:
        enqueued_count = await asyncio.to_thread(db.enqueue_scheduled_sync_jobs)

    processed: list[dict[str, Any]] = []

    while time.monotonic() < deadline:
        if max_jobs is not None and len(processed) >= max_jobs:
            break

        job = await asyncio.to_thread(
            db.claim_next_sync_job,
            resolved_holder,
            lease_ttl_seconds=lease_ttl_seconds,
        )
        if job is None:
            break

        job_id = str(job["id"])
        user_id = str(job["user_id"])
        lease_key = str(job["lease_key"])

        async def _heartbeat(
            _lease_key: str = lease_key,
            _holder: str = resolved_holder,
        ) -> None:
            await asyncio.to_thread(
                db.heartbeat_sync_lease,
                _lease_key,
                _holder,
                lease_ttl_seconds=lease_ttl_seconds,
            )

        try:
            profile = await asyncio.to_thread(db.get_worker_profile, user_id)
            if not profile:
                await asyncio.to_thread(
                    db.finish_sync_job,
                    job_id,
                    status="failed",
                    last_error="User profile not found",
                )
                processed.append({"job_id": job_id, "user_id": user_id, "status": "failed"})
                continue

            res = await sync_user_groups(
                db,
                secret_box,
                profile,
                settings,
                cursor_group_id=job.get("cursor_group_id"),
                deadline_monotonic=deadline,
                on_heartbeat=_heartbeat,
            )

            now_iso = datetime.now(timezone.utc).isoformat()
            if res.get("quota_reached"):
                msg = "Daily Gemini quota limit reached. Sync will resume tomorrow."
                await asyncio.to_thread(db.set_state, "last_sync_status", "Quota reached", user_id=user_id)
                await asyncio.to_thread(db.set_state, "last_sync_error", msg, user_id=user_id)
                await asyncio.to_thread(
                    db.finish_sync_job,
                    job_id,
                    status="quota_reached",
                    last_error=msg,
                    result_summary=res,
                )
                processed.append({"job_id": job_id, "user_id": user_id, "status": "quota_reached"})
            elif res.get("budget_exhausted"):
                await asyncio.to_thread(
                    db.requeue_sync_job_at_cursor,
                    job_id,
                    cursor_group_id=res.get("next_cursor_group_id"),
                    last_error="Time budget reached; resuming next run",
                    result_summary=res,
                )
                processed.append(
                    {
                        "job_id": job_id,
                        "user_id": user_id,
                        "status": "requeued",
                        "cursor_group_id": res.get("next_cursor_group_id"),
                    }
                )
                break
            else:
                status_text = (
                    f"Synced {res.get('updates_saved', 0)} new, "
                    f"{res.get('superseded_count', 0)} updated across {res.get('groups_synced', 0)} group(s)"
                )
                await asyncio.to_thread(db.set_state, "last_sync_at", now_iso, user_id=user_id)
                await asyncio.to_thread(db.set_state, "last_sync_error", "", user_id=user_id)
                await asyncio.to_thread(db.set_state, "last_sync_status", status_text, user_id=user_id)
                await asyncio.to_thread(
                    db.finish_sync_job,
                    job_id,
                    status="succeeded",
                    result_summary=res,
                )
                processed.append({"job_id": job_id, "user_id": user_id, "status": "succeeded", **res})
        except TelegramNeedsReauthError as exc:
            err = _sanitize_error(exc)
            await asyncio.to_thread(db.set_state, "last_sync_error", err, user_id=user_id)
            await asyncio.to_thread(db.set_state, "last_sync_status", "Needs Telegram reauth", user_id=user_id)
            await asyncio.to_thread(db.finish_sync_job, job_id, status="needs_reauth", last_error=err)
            processed.append({"job_id": job_id, "user_id": user_id, "status": "needs_reauth"})
        except InvalidGeminiKeyError as exc:
            err = _sanitize_error(exc)
            await asyncio.to_thread(db.set_state, "last_sync_error", err, user_id=user_id)
            await asyncio.to_thread(db.set_state, "last_sync_status", "Invalid Gemini API key", user_id=user_id)
            await asyncio.to_thread(db.finish_sync_job, job_id, status="failed", last_error=err)
            processed.append({"job_id": job_id, "user_id": user_id, "status": "failed"})
        except TelegramFloodWaitError as exc:
            await asyncio.to_thread(
                db.requeue_sync_job_at_cursor,
                job_id,
                cursor_group_id=job.get("cursor_group_id"),
                last_error=f"Telegram FloodWait ({exc.seconds}s); deferred to next run",
            )
            processed.append({"job_id": job_id, "user_id": user_id, "status": "requeued"})
        except Exception as exc:
            err = _sanitize_error(exc)
            logger.exception("Sync job %s failed for user %s", job_id, user_id)
            try:
                await asyncio.to_thread(db.set_state, "last_sync_error", err, user_id=user_id)
                await asyncio.to_thread(db.set_state, "last_sync_status", "Failed", user_id=user_id)
                await asyncio.to_thread(db.finish_sync_job, job_id, status="failed", last_error=err)
            except Exception:
                logger.warning("Could not record failure state for job %s", job_id)
            processed.append({"job_id": job_id, "user_id": user_id, "status": "failed", "error": err})
        finally:
            try:
                await asyncio.to_thread(db.release_sync_lease, lease_key, resolved_holder)
            except Exception:
                logger.warning("Could not release lease %s", lease_key)

    return {
        "ok": True,
        "holder_id": resolved_holder,
        "purge": purge_res,
        "reap": reap_res,
        "enqueued": enqueued_count,
        "processed_count": len(processed),
        "processed": processed,
    }


def _in_daily_purge_window(now_utc: datetime | None = None) -> bool:
    dt = now_utc or datetime.now(timezone.utc)
    return dt.hour == 0 and dt.minute < 15


async def _run_cli(args: argparse.Namespace) -> int:
    settings = get_settings()
    dsn = (args.db_url or settings.database_url_worker or settings.database_url_backend).strip()
    if not dsn:
        logger.error("DATABASE_URL_WORKER (or DATABASE_URL) is not configured.")
        return 1
    if not settings.app_encryption_key:
        logger.error("APP_ENCRYPTION_KEY is required.")
        return 1

    secret_box = SecretBox(
        env_key=settings.app_encryption_key,
        old_env_key=settings.app_encryption_key_old,
        require_key=True,
        strict_fernet=settings.is_production,
    )
    stop_event = asyncio.Event()

    if args.loop:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except NotImplementedError:
                pass

    with Database(dsn, min_size=1, max_size=4) as db:
        if args.purge_only:
            purge_res = await asyncio.to_thread(
                db.purge_expired_rows,
                sync_job_retention_days=settings.sync_job_retention_days,
            )
            logger.info(
                "Purged expired rows: flows=%d rate_limits=%d sync_jobs=%d sync_leases=%d",
                purge_res["telegram_login_flows"],
                purge_res["rate_limits"],
                purge_res["sync_jobs"],
                purge_res["sync_leases"],
            )
            return 0

        if not args.loop:
            should_purge = bool(args.purge or _in_daily_purge_window())
            summary = await run_worker_once(
                db,
                secret_box,
                settings,
                time_budget_seconds=args.time_budget_seconds,
                lease_ttl_seconds=args.lease_ttl_seconds,
                stale_running_seconds=args.stale_running_seconds,
                enqueue_scheduled=not args.no_enqueue,
                run_purge=should_purge,
            )
            logger.info(
                "Worker run complete: enqueued=%d processed=%d",
                summary["enqueued"],
                summary["processed_count"],
            )
            return 0

        next_schedule_at = 0.0
        next_purge_at = 0.0
        while not stop_event.is_set():
            now_m = time.monotonic()
            should_enqueue = (not args.no_enqueue) and (now_m >= next_schedule_at)
            should_purge = bool(args.purge) or (now_m >= next_purge_at)
            summary = await run_worker_once(
                db,
                secret_box,
                settings,
                time_budget_seconds=args.time_budget_seconds,
                lease_ttl_seconds=args.lease_ttl_seconds,
                stale_running_seconds=args.stale_running_seconds,
                enqueue_scheduled=should_enqueue,
                run_purge=should_purge,
            )
            if should_enqueue:
                next_schedule_at = now_m + max(60, args.schedule_interval_seconds)
            if should_purge:
                next_purge_at = now_m + 86400.0
            if stop_event.is_set():
                break
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=max(2, args.poll_interval_seconds))
            except asyncio.TimeoutError:
                continue
        return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    parser = argparse.ArgumentParser(description="Gist async Telegram/Gemini sync worker")
    parser.add_argument("--db-url", default="", help="Override Postgres URL (defaults to DATABASE_URL_WORKER)")
    parser.add_argument("--time-budget-seconds", type=float, default=240.0, help="Max run duration per invocation")
    parser.add_argument("--lease-ttl-seconds", type=int, default=120, help="Distributed lease TTL seconds")
    parser.add_argument("--stale-running-seconds", type=int, default=360, help="Age before running jobs are reset")
    parser.add_argument("--no-enqueue", action="store_true", help="Only process existing queued jobs")
    parser.add_argument("--purge", action="store_true", help="Run daily cleanup purge before processing queue")
    parser.add_argument("--purge-only", action="store_true", help="Only purge expired rows and exit")
    parser.add_argument("--loop", action="store_true", help="Run continuously on an always-on host")
    parser.add_argument("--poll-interval-seconds", type=int, default=15, help="Queue poll interval in --loop mode")
    parser.add_argument("--schedule-interval-seconds", type=int, default=600, help="Scheduled enqueue cadence in --loop mode")
    args = parser.parse_args(argv)
    return asyncio.run(_run_cli(args))


if __name__ == "__main__":
    raise SystemExit(main())
