"""Stateless & scheduled multi-user, multi-group Telethon syncer & BYOK auth helpers."""

from __future__ import annotations

import asyncio
import json
import logging
import time as monotonic_time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from telethon import TelegramClient
from telethon.errors import (
    AuthKeyInvalidError,
    AuthKeyUnregisteredError,
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
    SessionPasswordNeededError,
    UnauthorizedError,
)
from telethon.sessions import StringSession
from telethon.tl.types import MessageService

from .config import Settings
from .database import Database
from .gemini_extractor import InvalidGeminiKeyError, extract_updates_from_batch
from .prefilter import RawMessage, is_noise_message
from .security import SecretBox

logger = logging.getLogger(__name__)


class TelegramNeedsReauthError(RuntimeError):
    """Raised when the user's Telegram session has been revoked or deauthorized."""


class TelegramFloodWaitError(RuntimeError):
    """Raised when Telegram FloodWait exceeds the worker's inline wait budget."""

    def __init__(self, seconds: int, message: str = ""):
        self.seconds = max(1, int(seconds))
        super().__init__(message or f"Telegram FloodWait for {self.seconds}s")


@asynccontextmanager
async def _telegram_client(
    session_string: str,
    api_id: int,
    api_hash: str,
) -> AsyncIterator[TelegramClient]:
    """Connect a Telethon client and always disconnect cleanly in finally."""
    client = TelegramClient(StringSession(session_string), int(api_id), api_hash)
    await client.connect()
    try:
        yield client
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


def _resolve_target_entity(group_id: str) -> int | str:
    cleaned = group_id.strip()
    if cleaned.lstrip("-").isdigit():
        return int(cleaned)
    return cleaned


def _extract_attachment_info(msg: Any) -> tuple[str | None, str | None]:
    if msg.document:
        name = None
        for attr in getattr(msg.document, "attributes", []) or []:
            file_name = getattr(attr, "file_name", None)
            if file_name:
                name = file_name
                break
        mime = getattr(msg.document, "mime_type", None)
        if mime in {"application/x-tgsticker", "image/webp"}:
            return None, "sticker"
        return name or "Attached Document", mime or "document"
    if msg.photo:
        return "Attached Image", "image/jpeg"
    return None, None


def _count_reactions(msg: Any) -> int:
    reactions = getattr(msg, "reactions", None)
    if not reactions or not getattr(reactions, "results", None):
        return 0
    return sum(int(getattr(r, "count", 0)) for r in reactions.results)


def _resolve_sender_info(sender: Any, vip_map: dict[str, str]) -> tuple[str, str, str]:
    if sender is None:
        return "Group Member", "", ""
    first = getattr(sender, "first_name", "") or ""
    last = getattr(sender, "last_name", "") or ""
    title = getattr(sender, "title", "") or ""
    username = getattr(sender, "username", "") or ""
    display_name = (
        " ".join(p for p in [first, last] if p).strip()
        or title
        or (f"@{username}" if username else "Group Member")
    )

    role = ""
    for candidate in [username.lower(), display_name.lower(), first.lower()]:
        if candidate and candidate in vip_map:
            role = vip_map[candidate]
            break
    return display_name, username, role


def _parse_overlap_tail(raw_json: Any) -> list[RawMessage]:
    if not raw_json:
        return []
    try:
        items = json.loads(raw_json) if isinstance(raw_json, str) else list(raw_json)
        return [
            RawMessage(
                msg_id=int(it["msg_id"]),
                sender_name=it["sender_name"],
                sender_username=it.get("sender_username", ""),
                sender_role=it.get("sender_role", ""),
                text=it.get("text", ""),
                timestamp_iso=it.get("timestamp_iso", ""),
                reply_to_msg_id=it.get("reply_to_msg_id"),
                attachment_name=it.get("attachment_name"),
                attachment_type=it.get("attachment_type"),
                reaction_count=int(it.get("reaction_count", 0)),
                is_context_only=True,
            )
            for it in items[-5:]
        ]
    except Exception:
        return []


def _serialize_overlap_tail(messages: list[RawMessage]) -> list[dict[str, Any]]:
    return [
        {
            "msg_id": m.msg_id,
            "sender_name": m.sender_name,
            "sender_username": m.sender_username,
            "sender_role": m.sender_role,
            "text": m.text[:400],
            "timestamp_iso": m.timestamp_iso,
            "reply_to_msg_id": m.reply_to_msg_id,
            "attachment_name": m.attachment_name,
            "attachment_type": m.attachment_type,
            "reaction_count": m.reaction_count,
        }
        for m in messages[-5:]
    ]


def _as_context_copy(msgs: list[RawMessage]) -> list[RawMessage]:
    return [
        RawMessage(
            msg_id=m.msg_id,
            sender_name=m.sender_name,
            sender_username=m.sender_username,
            sender_role=m.sender_role,
            text=m.text,
            timestamp_iso=m.timestamp_iso,
            reply_to_msg_id=m.reply_to_msg_id,
            attachment_name=m.attachment_name,
            attachment_type=m.attachment_type,
            reaction_count=m.reaction_count,
            is_service=m.is_service,
            is_context_only=True,
        )
        for m in msgs
    ]


# ------------------------------------------------------------------
# Browser-Based BYOK Telegram Auth & Dialog Discovery
# ------------------------------------------------------------------


async def start_telegram_login(api_id: int, api_hash: str, phone: str) -> tuple[str, str]:
    """Initiate a Telethon verification code request cleanly and return (phone_code_hash, temp_session)."""
    async with _telegram_client("", api_id, api_hash) as client:
        try:
            sent = await client.send_code_request(phone.strip())
            temp_session = client.session.save()
            return sent.phone_code_hash, temp_session
        except PhoneNumberInvalidError as exc:
            raise RuntimeError("Invalid phone number. Include country code, e.g. +919876543210.") from exc
        except FloodWaitError as exc:
            raise RuntimeError(f"Telegram rate limit hit. Try again in {exc.seconds} seconds.") from exc


async def verify_telegram_login(
    api_id: int,
    api_hash: str,
    phone: str,
    phone_code_hash: str,
    temp_session: str,
    code: str = "",
    password: str = "",
    step: str = "awaiting_code",
) -> dict[str, Any]:
    """Complete Telethon code verification or 2FA password verification cleanly."""
    async with _telegram_client(temp_session, api_id, api_hash) as client:
        try:
            if step == "awaiting_password":
                if not password:
                    raise RuntimeError("Two-step verification password is required.")
                await client.sign_in(password=password)
            else:
                cleaned_code = code.strip().replace(" ", "").replace("-", "")
                if not cleaned_code:
                    raise RuntimeError("Verification code is required.")
                try:
                    await client.sign_in(
                        phone=phone.strip(),
                        code=cleaned_code,
                        phone_code_hash=phone_code_hash,
                    )
                except SessionPasswordNeededError:
                    updated_temp = client.session.save()
                    return {
                        "status": "password_required",
                        "temp_session": updated_temp,
                    }

            me = await client.get_me()
            display_name = (
                " ".join(p for p in [getattr(me, "first_name", "") or "", getattr(me, "last_name", "") or ""] if p).strip()
                or (f"@{getattr(me, 'username', '')}" if getattr(me, "username", "") else "Telegram User")
            )
            session_str = client.session.save()
            return {
                "status": "connected",
                "session_string": session_str,
                "display_name": display_name,
            }
        except PhoneCodeInvalidError as exc:
            raise RuntimeError("Incorrect Telegram verification code.") from exc
        except PhoneCodeExpiredError as exc:
            raise RuntimeError("Verification code expired. Start Telegram connect again.") from exc
        except PasswordHashInvalidError as exc:
            raise RuntimeError("Incorrect 2FA cloud password.") from exc
        except FloodWaitError as exc:
            raise RuntimeError(f"Telegram rate limit hit. Wait {exc.seconds} seconds.") from exc


async def list_telegram_dialogs(
    api_id: int,
    api_hash: str,
    session_string: str,
    limit: int = 120,
) -> list[dict[str, Any]]:
    """Fetch groups, supergroups, and announcement channels accessible to the user's Telegram session."""
    async with _telegram_client(session_string, api_id, api_hash) as client:
        if not await client.is_user_authorized():
            raise RuntimeError("Telegram session is no longer authorized. Please reconnect Telegram.")

        dialogs_out: list[dict[str, Any]] = []
        async for dialog in client.iter_dialogs(limit=limit):
            if not (dialog.is_group or dialog.is_channel):
                continue
            entity = dialog.entity
            title = (dialog.name or getattr(entity, "title", "") or str(dialog.id)).strip()
            username = getattr(entity, "username", "") or ""
            dialogs_out.append(
                {
                    "chat_id": str(dialog.id),
                    "title": title,
                    "username": username,
                    "kind": "group" if dialog.is_group else "channel",
                    "unread_count": int(dialog.unread_count or 0),
                }
            )
        return dialogs_out


async def revoke_telegram_session(
    api_id: int | None,
    api_hash: str,
    session_string: str,
) -> None:
    """Revoke a stored Telethon session cleanly (idempotent if already revoked)."""
    if not api_id or not api_hash or not session_string:
        return
    try:
        async with _telegram_client(session_string, int(api_id), api_hash) as client:
            if await client.is_user_authorized():
                await client.log_out()
    except (AuthKeyUnregisteredError, AuthKeyInvalidError, UnauthorizedError):
        return
    except Exception as exc:
        logger.warning("Telegram session revocation failed: %s", type(exc).__name__)


# ------------------------------------------------------------------
# Pipeline & Sync Execution
# ------------------------------------------------------------------


async def process_raw_messages_pipeline(
    raw_messages: list[RawMessage],
    db: Database,
    settings: Settings,
    overlap_prefix: list[RawMessage] | None = None,
    user_id: str = "",
    group_id: str | None = None,
    group_title: str = "",
    resolved_title: str | None = None,
    overall_highest_id: int | None = None,
    daily_limit: int = 250,
    deadline_monotonic: float | None = None,
    on_heartbeat: Callable[[], Awaitable[None] | None] | None = None,
) -> dict[str, Any]:
    """Run async chunked Gemini extraction with atomic chunk commits & quota/budget checks."""
    updates_saved = 0
    superseded_count = 0
    gemini_calls = 0
    messages_sent_to_gemini = 0
    model_used = ""
    quota_reached = False
    budget_exhausted = False

    chunk_size = settings.batch_max_messages
    prev_tail = overlap_prefix or []
    total_raw = len(raw_messages)

    for i in range(0, total_raw, chunk_size):
        if deadline_monotonic is not None and monotonic_time.monotonic() >= deadline_monotonic:
            budget_exhausted = True
            break

        if on_heartbeat is not None:
            hb_res = on_heartbeat()
            if asyncio.iscoroutine(hb_res):
                await hb_res

        chunk = raw_messages[i : i + chunk_size]
        reserved, _ = await asyncio.to_thread(
            db.reserve_gemini_quota,
            user_id=user_id,
            tz_name=settings.timezone,
            daily_limit=daily_limit,
            messages_inc=len(chunk),
        )
        if not reserved:
            quota_reached = True
            break

        chunk_with_context = prev_tail[-5:] + chunk
        batch_text = " ".join(f"{m.text} {m.attachment_name or ''}" for m in chunk)
        open_items = await asyncio.to_thread(
            db.get_open_items_context,
            batch_text=batch_text,
            tz_name=settings.timezone,
            info_archive_days=settings.info_archive_days,
            user_id=user_id,
            group_id=group_id,
        )

        try:
            extracted, model_used = await extract_updates_from_batch(
                chunk_with_context,
                settings,
                open_items=open_items,
            )
        except InvalidGeminiKeyError as exc:
            await asyncio.to_thread(db.mark_gemini_key_invalid, user_id, str(exc))
            raise

        gemini_calls += 1
        messages_sent_to_gemini += len(chunk)

        is_final_chunk = (i + chunk_size) >= total_raw
        chunk_max_id = chunk[-1].msg_id
        if is_final_chunk and overall_highest_id is not None:
            chunk_max_id = max(chunk_max_id, overall_highest_id)

        synced_dt = datetime.now(timezone.utc)
        tail_payload = _serialize_overlap_tail(chunk)

        chunk_saved, chunk_superseded = await asyncio.to_thread(
            db.commit_extracted_chunk,
            extracted,
            user_id=user_id,
            group_id=group_id,
            group_title=resolved_title or group_title,
            last_msg_id=chunk_max_id,
            tail_json=tail_payload,
            synced_at=synced_dt,
            resolved_title=resolved_title,
        )
        updates_saved += chunk_saved
        superseded_count += chunk_superseded
        prev_tail = _as_context_copy(chunk[-5:])

    return {
        "gemini_calls": gemini_calls,
        "messages_sent_to_gemini": messages_sent_to_gemini,
        "model_used": model_used,
        "updates_saved": updates_saved,
        "superseded_count": superseded_count,
        "quota_reached": quota_reached,
        "budget_exhausted": budget_exhausted,
    }


async def _sync_single_group(
    client: TelegramClient,
    db: Database,
    group: dict[str, Any],
    settings: Settings,
    user_id: str,
    *,
    daily_limit: int = 250,
    sender_cache: dict[int, tuple[str, str, str]] | None = None,
    deadline_monotonic: float | None = None,
    max_inline_flood_sleep: int = 15,
    on_heartbeat: Callable[[], Awaitable[None] | None] | None = None,
) -> dict[str, Any]:
    chat_ref = group["chat_id"]
    if chat_ref == "legacy_primary":
        if settings.telegram_group_id:
            chat_ref = settings.telegram_group_id
        else:
            raise RuntimeError("Please re-select your group chat under Connections -> Monitored groups.")

    cache = sender_cache if sender_cache is not None else {}

    async def _with_flood_retry(coro_factory: Callable[[], Awaitable[Any]]) -> Any:
        try:
            return await coro_factory()
        except FloodWaitError as exc:
            remaining = (
                (deadline_monotonic - monotonic_time.monotonic()) if deadline_monotonic is not None else 60.0
            )
            if exc.seconds <= max_inline_flood_sleep and remaining > (exc.seconds + 2.0):
                await asyncio.sleep(float(exc.seconds) + 0.5)
                return await coro_factory()
            raise TelegramFloodWaitError(exc.seconds) from exc

    try:
        entity = await _with_flood_retry(lambda: client.get_entity(_resolve_target_entity(chat_ref)))
        resolved_title = getattr(entity, "title", None) or group["title"]

        last_msg_id = int(group.get("last_msg_id") or 0)
        kwargs: dict[str, Any] = {"limit": settings.backfill_limit}
        if last_msg_id > 0:
            kwargs = {"min_id": last_msg_id, "limit": 200}

        fetched = await _with_flood_retry(lambda: client.get_messages(entity, **kwargs))
    except (AuthKeyUnregisteredError, AuthKeyInvalidError, UnauthorizedError) as exc:
        await asyncio.to_thread(
            db.mark_telegram_needs_reauth,
            user_id,
            "Telegram session expired or was revoked. Reconnect Telegram.",
        )
        raise TelegramNeedsReauthError("Telegram session expired or was revoked.") from exc

    fetched = sorted(fetched, key=lambda m: m.id)
    synced_iso = datetime.now(timezone.utc).isoformat()

    if not fetched:
        await asyncio.to_thread(
            db.update_group_cursor,
            group_id=str(group["id"]),
            user_id=user_id,
            last_msg_id=last_msg_id,
            tail_json=group.get("last_batch_tail") or [],
            synced_at=synced_iso,
            resolved_title=resolved_title,
        )
        return {
            "fetched": 0,
            "filtered": 0,
            "dropped_noise": 0,
            "gemini_calls": 0,
            "messages_sent_to_gemini": 0,
            "updates_saved": 0,
            "superseded_count": 0,
            "quota_reached": False,
            "budget_exhausted": False,
        }

    highest_id = max(m.id for m in fetched)
    raw_messages: list[RawMessage] = []

    for msg in fetched:
        is_srv = isinstance(msg, MessageService)
        att_name, att_type = _extract_attachment_info(msg)
        if att_type == "sticker":
            continue

        sender_id = getattr(msg, "sender_id", None)
        cached_sender = cache.get(int(sender_id)) if sender_id is not None else None
        if cached_sender is not None:
            sender_name, sender_username, sender_role = cached_sender
        else:
            try:
                sender = await _with_flood_retry(msg.get_sender)
            except (AuthKeyUnregisteredError, AuthKeyInvalidError, UnauthorizedError) as exc:
                await asyncio.to_thread(
                    db.mark_telegram_needs_reauth,
                    user_id,
                    "Telegram session expired or was revoked. Reconnect Telegram.",
                )
                raise TelegramNeedsReauthError("Telegram session expired or was revoked.") from exc
            sender_name, sender_username, sender_role = _resolve_sender_info(sender, settings.vip_senders)
            if sender_id is not None:
                cache[int(sender_id)] = (sender_name, sender_username, sender_role)

        raw_msg = RawMessage(
            msg_id=msg.id,
            sender_name=sender_name,
            sender_username=sender_username,
            sender_role=sender_role,
            text=msg.message or "",
            timestamp_iso=msg.date.astimezone(timezone.utc).isoformat() if msg.date else "",
            reply_to_msg_id=msg.reply_to.reply_to_msg_id if msg.reply_to else None,
            attachment_name=att_name,
            attachment_type=att_type,
            reaction_count=_count_reactions(msg),
            is_service=is_srv,
        )
        if not is_noise_message(raw_msg):
            raw_messages.append(raw_msg)

    dropped_noise = len(fetched) - len(raw_messages)
    raw_tail = group.get("last_batch_tail")
    overlap_prefix = _parse_overlap_tail(raw_tail)
    group_settings = replace(settings, telegram_group_id=chat_ref)

    if not raw_messages:
        await asyncio.to_thread(
            db.update_group_cursor,
            group_id=str(group["id"]),
            user_id=user_id,
            last_msg_id=highest_id,
            tail_json=raw_tail or [],
            synced_at=synced_iso,
            resolved_title=resolved_title,
        )
        return {
            "fetched": len(fetched),
            "filtered": 0,
            "dropped_noise": dropped_noise,
            "gemini_calls": 0,
            "messages_sent_to_gemini": 0,
            "updates_saved": 0,
            "superseded_count": 0,
            "quota_reached": False,
            "budget_exhausted": False,
        }

    pipeline_res = await process_raw_messages_pipeline(
        raw_messages=raw_messages,
        db=db,
        settings=group_settings,
        overlap_prefix=overlap_prefix,
        user_id=user_id,
        group_id=str(group["id"]),
        group_title=resolved_title,
        resolved_title=resolved_title,
        overall_highest_id=highest_id,
        daily_limit=daily_limit,
        deadline_monotonic=deadline_monotonic,
        on_heartbeat=on_heartbeat,
    )

    return {
        "fetched": len(fetched),
        "filtered": len(raw_messages),
        "dropped_noise": dropped_noise,
        **pipeline_res,
    }


async def sync_user_groups(
    db: Database,
    secret_box: SecretBox,
    user: dict[str, Any],
    base_settings: Settings,
    *,
    cursor_group_id: str | None = None,
    deadline_monotonic: float | None = None,
    max_inline_flood_sleep: int = 15,
    on_heartbeat: Callable[[], Awaitable[None] | None] | None = None,
) -> dict[str, Any]:
    """Sync all enabled Telegram groups belonging to a user using their BYOK credentials."""
    user_id = str(user["id"])
    tg_conn = await asyncio.to_thread(db.get_telegram_connection, user_id)
    gemini_secret = await asyncio.to_thread(db.get_gemini_secret, user_id)

    api_id = tg_conn.get("telegram_api_id")
    api_hash = secret_box.decrypt(tg_conn.get("telegram_api_hash_enc", ""))
    session_str = secret_box.decrypt(tg_conn.get("telegram_session_string_enc", ""))
    gemini_key = secret_box.decrypt(gemini_secret.get("gemini_api_key_enc", ""))

    if tg_conn.get("status") == "needs_reauth":
        raise TelegramNeedsReauthError("Telegram connection needs re-authentication.")
    if not api_id or not api_hash or not session_str:
        raise RuntimeError("Telegram is not connected yet. Open Connections to link your Telegram account.")
    if gemini_secret.get("gemini_key_status") == "invalid":
        raise InvalidGeminiKeyError("Gemini API key is marked invalid. Update it in Connections.")
    if not gemini_key:
        raise RuntimeError("Gemini API key is missing. Add your free Google AI Studio key in Connections.")

    groups = await asyncio.to_thread(db.list_monitored_groups, user_id, True)
    if not groups:
        raise RuntimeError("No Telegram group chats selected yet. Open Connections to choose groups to monitor.")

    start_idx = 0
    if cursor_group_id:
        for idx, g in enumerate(groups):
            if str(g["id"]) == str(cursor_group_id):
                start_idx = idx
                break
    ordered_groups = groups[start_idx:]

    daily_limit = int(user.get("gemini_daily_limit") or base_settings.gemini_daily_limit)
    user_settings = replace(
        base_settings,
        telegram_api_id=int(api_id),
        telegram_api_hash=api_hash,
        telegram_session_string=session_str,
        gemini_api_key=gemini_key,
        timezone=user.get("timezone") or base_settings.timezone,
        info_archive_days=int(user.get("info_archive_days") or base_settings.info_archive_days),
    )

    sender_cache: dict[int, tuple[str, str, str]] = {}

    async with _telegram_client(session_str, int(api_id), api_hash) as client:
        try:
            authorized = await client.is_user_authorized()
        except (AuthKeyUnregisteredError, AuthKeyInvalidError, UnauthorizedError) as exc:
            await asyncio.to_thread(
                db.mark_telegram_needs_reauth,
                user_id,
                "Telegram session expired or was revoked. Reconnect Telegram.",
            )
            raise TelegramNeedsReauthError("Telegram session expired or was revoked.") from exc

        if not authorized:
            await asyncio.to_thread(
                db.mark_telegram_needs_reauth,
                user_id,
                "Telegram session expired or was logged out. Reconnect Telegram in Connections.",
            )
            raise TelegramNeedsReauthError("Telegram session expired or was logged out.")

        totals: dict[str, Any] = {
            "groups_synced": 0,
            "fetched": 0,
            "filtered": 0,
            "dropped_noise": 0,
            "gemini_calls": 0,
            "messages_sent_to_gemini": 0,
            "updates_saved": 0,
            "superseded_count": 0,
            "model_used": "",
            "quota_reached": False,
            "budget_exhausted": False,
            "next_cursor_group_id": None,
        }

        for grp in ordered_groups:
            if deadline_monotonic is not None and monotonic_time.monotonic() >= deadline_monotonic:
                totals["budget_exhausted"] = True
                totals["next_cursor_group_id"] = str(grp["id"])
                break

            try:
                res = await _sync_single_group(
                    client,
                    db,
                    grp,
                    user_settings,
                    user_id,
                    daily_limit=daily_limit,
                    sender_cache=sender_cache,
                    deadline_monotonic=deadline_monotonic,
                    max_inline_flood_sleep=max_inline_flood_sleep,
                    on_heartbeat=on_heartbeat,
                )
            except TelegramFloodWaitError:
                totals["budget_exhausted"] = True
                totals["next_cursor_group_id"] = str(grp["id"])
                break

            totals["groups_synced"] += 1
            for k in (
                "fetched",
                "filtered",
                "dropped_noise",
                "gemini_calls",
                "messages_sent_to_gemini",
                "updates_saved",
                "superseded_count",
            ):
                totals[k] += int(res.get(k, 0))
            if res.get("model_used"):
                totals["model_used"] = res["model_used"]

            if res.get("quota_reached"):
                totals["quota_reached"] = True
                break
            if res.get("budget_exhausted"):
                totals["budget_exhausted"] = True
                totals["next_cursor_group_id"] = str(grp["id"])
                break

        logger.info(
            "User %s sync pass done: groups=%d fetched=%d saved=%d superseded=%d quota=%s budget=%s",
            user_id,
            totals["groups_synced"],
            totals["fetched"],
            totals["updates_saved"],
            totals["superseded_count"],
            totals["quota_reached"],
            totals["budget_exhausted"],
        )
        return totals
