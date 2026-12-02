"""Stateless & scheduled multi-user, multi-group Telethon syncer & BYOK auth helpers."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from telethon import TelegramClient
from telethon.errors import (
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
from .gemini_extractor import extract_updates_from_batch
from .prefilter import RawMessage, is_noise_message
from .security import SecretBox

logger = logging.getLogger(__name__)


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
    display_name = " ".join(p for p in [first, last] if p).strip() or title or (f"@{username}" if username else "Group Member")

    role = ""
    for candidate in [username.lower(), display_name.lower(), first.lower()]:
        if candidate and candidate in vip_map:
            role = vip_map[candidate]
            break
    return display_name, username, role


def _build_client(settings: Settings) -> TelegramClient:
    if not settings.telegram_api_id or not settings.telegram_api_hash:
        raise RuntimeError("Telegram API ID and API Hash must be configured.")
    if not settings.telegram_session_string:
        raise RuntimeError("Telegram session string must be configured.")
    return TelegramClient(
        StringSession(settings.telegram_session_string),
        settings.telegram_api_id,
        settings.telegram_api_hash,
    )


def _parse_overlap_tail(raw_json: str) -> list[RawMessage]:
    if not raw_json:
        return []
    try:
        items = json.loads(raw_json)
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


def _serialize_overlap_tail(messages: list[RawMessage]) -> str:
    tail = [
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
    return json.dumps(tail)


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
    """Initiate a Telethon SMS/Telegram code request cleanly and return (phone_code_hash, temp_session)."""
    client = TelegramClient(StringSession(), api_id, api_hash)
    await client.connect()
    try:
        sent = await client.send_code_request(phone.strip())
        temp_session = client.session.save()
        return sent.phone_code_hash, temp_session
    except PhoneNumberInvalidError as exc:
        raise RuntimeError("Invalid phone number. Include country code, e.g. +919876543210.") from exc
    except FloodWaitError as exc:
        raise RuntimeError(f"Telegram rate limit hit. Try again in {exc.seconds} seconds.") from exc
    finally:
        await client.disconnect()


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
    client = TelegramClient(StringSession(temp_session), api_id, api_hash)
    await client.connect()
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
        display_name = " ".join(
            p for p in [getattr(me, "first_name", "") or "", getattr(me, "last_name", "") or ""] if p
        ).strip() or (f"@{getattr(me, 'username', '')}" if getattr(me, "username", "") else "Telegram User")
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
    finally:
        await client.disconnect()


async def list_telegram_dialogs(
    api_id: int,
    api_hash: str,
    session_string: str,
    limit: int = 120,
) -> list[dict[str, Any]]:
    """Fetch groups, supergroups, and announcement channels accessible to the user's Telegram session."""
    client = TelegramClient(StringSession(session_string), api_id, api_hash)
    await client.connect()
    try:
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
    finally:
        await client.disconnect()


async def revoke_telegram_session(
    api_id: int | None,
    api_hash: str,
    session_string: str,
) -> None:
    """Revoke a stored Telethon session cleanly (idempotent if already revoked)."""
    if not api_id or not api_hash or not session_string:
        return
    client = TelegramClient(StringSession(session_string), int(api_id), api_hash)
    try:
        await client.connect()
        if await client.is_user_authorized():
            await client.log_out()
    except (AuthKeyUnregisteredError, UnauthorizedError):
        return
    except Exception as exc:
        logger.warning("Telegram session revocation failed: %s", type(exc).__name__)
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


# ------------------------------------------------------------------
# Pipeline & Sync Execution
# ------------------------------------------------------------------


def process_raw_messages_pipeline(
    raw_messages: list[RawMessage],
    db: Database,
    settings: Settings,
    overlap_prefix: list[RawMessage] | None = None,
    user_id: str = "",
    group_id: str | None = None,
    group_title: str = "",
) -> dict[str, Any]:
    """Run chunked Gemini extraction with overlap context and supersede persistence."""
    updates_saved = 0
    superseded_count = 0
    gemini_calls = 0
    messages_sent_to_gemini = 0
    model_used = ""

    chunk_size = settings.batch_max_messages
    prev_tail = overlap_prefix or []

    for i in range(0, len(raw_messages), chunk_size):
        chunk = raw_messages[i : i + chunk_size]
        chunk_with_context = prev_tail[-5:] + chunk
        batch_text = " ".join(f"{m.text} {m.attachment_name or ''}" for m in chunk)
        open_items = db.get_open_items_context(
            batch_text=batch_text,
            tz_name=settings.timezone,
            info_archive_days=settings.info_archive_days,
            user_id=user_id,
            group_id=group_id,
        )
        extracted, model_used = extract_updates_from_batch(
            chunk_with_context,
            settings,
            open_items=open_items,
        )
        gemini_calls += 1
        messages_sent_to_gemini += len(chunk)
        db.record_api_usage(
            requests_inc=1,
            messages_inc=len(chunk),
            user_id=user_id,
            tz_name=settings.timezone,
        )

        for item in extracted:
            target_id = item.get("updates_item_id")
            if target_id:
                res = db.apply_supersede(
                    str(target_id),
                    patch=item,
                    source_msg_id=int(item["primary_msg_id"]),
                    change_note=item.get("change_note", ""),
                    user_id=user_id,
                )
                if res is not None:
                    superseded_count += 1
                    continue
            if db.upsert_update(item, user_id=user_id, group_id=group_id, group_title=group_title) is not None:
                updates_saved += 1

        prev_tail = _as_context_copy(chunk[-5:])

    return {
        "gemini_calls": gemini_calls,
        "messages_sent_to_gemini": messages_sent_to_gemini,
        "model_used": model_used,
        "updates_saved": updates_saved,
        "superseded_count": superseded_count,
    }


async def _sync_single_group(
    client: TelegramClient,
    db: Database,
    group: dict[str, Any],
    settings: Settings,
    user_id: str,
) -> dict[str, Any]:
    chat_ref = group["chat_id"]
    if chat_ref == "legacy_primary":
        if settings.telegram_group_id:
            chat_ref = settings.telegram_group_id
        else:
            raise RuntimeError("Please re-select your group chat under Connections -> Monitored groups.")

    entity = await client.get_entity(_resolve_target_entity(chat_ref))
    resolved_title = getattr(entity, "title", None) or group["title"]

    last_msg_id = int(group.get("last_msg_id") or 0)
    kwargs: dict[str, Any] = {"limit": settings.backfill_limit}
    if last_msg_id > 0:
        kwargs = {"min_id": last_msg_id, "limit": 200}

    fetched = await client.get_messages(entity, **kwargs)
    fetched = sorted(fetched, key=lambda m: m.id)
    synced_iso = datetime.now(timezone.utc).isoformat()

    if not fetched:
        db.update_group_cursor(
            group_id=str(group["id"]),
            user_id=user_id,
            last_msg_id=last_msg_id,
            tail_json=group.get("last_batch_tail") or "[]",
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
        }

    highest_id = max(m.id for m in fetched)
    raw_messages: list[RawMessage] = []

    for msg in fetched:
        is_srv = isinstance(msg, MessageService)
        att_name, att_type = _extract_attachment_info(msg)
        if att_type == "sticker":
            continue

        sender = await msg.get_sender()
        sender_name, sender_username, sender_role = _resolve_sender_info(sender, settings.vip_senders)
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
    overlap_prefix = _parse_overlap_tail(raw_tail if isinstance(raw_tail, str) else json.dumps(raw_tail or []))
    group_settings = replace(settings, telegram_group_id=chat_ref)

    pipeline_res = process_raw_messages_pipeline(
        raw_messages=raw_messages,
        db=db,
        settings=group_settings,
        overlap_prefix=overlap_prefix,
        user_id=user_id,
        group_id=str(group["id"]),
        group_title=resolved_title,
    )

    new_tail_json = (
        _serialize_overlap_tail(raw_messages)
        if raw_messages
        else (raw_tail if isinstance(raw_tail, str) else json.dumps(raw_tail or []))
    )
    db.update_group_cursor(
        group_id=str(group["id"]),
        user_id=user_id,
        last_msg_id=highest_id,
        tail_json=new_tail_json,
        synced_at=synced_iso,
        resolved_title=resolved_title,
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
) -> dict[str, Any]:
    """Sync all enabled Telegram groups belonging to a user using their BYOK credentials."""
    user_id = str(user["id"])
    tg_conn = db.get_telegram_connection(user_id)
    gemini_secret = db.get_gemini_secret(user_id)

    api_id = tg_conn.get("telegram_api_id")
    api_hash = secret_box.decrypt(tg_conn.get("telegram_api_hash_enc", ""))
    session_str = secret_box.decrypt(tg_conn.get("telegram_session_string_enc", ""))
    gemini_key = secret_box.decrypt(gemini_secret.get("gemini_api_key_enc", ""))

    if not api_id or not api_hash or not session_str:
        raise RuntimeError("Telegram is not connected yet. Open Connections to link your Telegram account.")
    if not gemini_key:
        raise RuntimeError("Gemini API key is missing. Add your free Google AI Studio key in Connections.")

    groups = db.list_monitored_groups(user_id=user_id, enabled_only=True)
    if not groups:
        raise RuntimeError("No Telegram group chats selected yet. Open Connections to choose groups to monitor.")

    user_settings = replace(
        base_settings,
        telegram_api_id=int(api_id),
        telegram_api_hash=api_hash,
        telegram_session_string=session_str,
        gemini_api_key=gemini_key,
        timezone=user.get("timezone") or base_settings.timezone,
        info_archive_days=int(user.get("info_archive_days") or base_settings.info_archive_days),
    )

    client = TelegramClient(StringSession(session_str), int(api_id), api_hash)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise RuntimeError("Telegram session expired or logged out. Reconnect your Telegram account in Connections.")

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
        }
        for grp in groups:
            res = await _sync_single_group(client, db, grp, user_settings, user_id)
            totals["groups_synced"] += 1
            for k in ["fetched", "filtered", "dropped_noise", "gemini_calls", "messages_sent_to_gemini", "updates_saved", "superseded_count"]:
                totals[k] += int(res.get(k, 0))
            if res.get("model_used"):
                totals["model_used"] = res["model_used"]

        logger.info(
            "User %s multi-group sync complete: groups=%d fetched=%d saved=%d superseded=%d",
            user_id,
            totals["groups_synced"],
            totals["fetched"],
            totals["updates_saved"],
            totals["superseded_count"],
        )
        return totals
    finally:
        await client.disconnect()


async def sync_once(db: Database, settings: Settings, user_id: str) -> dict[str, Any]:
    """Single-user compatibility helper (wraps settings sync)."""
    if not settings.telegram_configured:
        raise RuntimeError("Telegram is not configured.")
    if not settings.gemini_configured:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    groups = db.list_monitored_groups(user_id=user_id, enabled_only=True)
    if not groups:
        grp = db.add_manual_group(user_id, settings.telegram_group_id, settings.group_title)
        groups = [grp]

    client = _build_client(settings)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise RuntimeError("Telegram session is not authorized yet.")
        return await _sync_single_group(client, db, groups[0], settings, user_id=user_id)
    finally:
        await client.disconnect()
