"""Stateless & scheduled Telethon syncer + smart batcher with overlap & supersede."""

from __future__ import annotations

import json
import logging
from datetime import timezone
from typing import Any

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.types import MessageService

from .config import Settings
from .database import Database
from .gemini_extractor import extract_updates_from_batch
from .prefilter import RawMessage, is_noise_message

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
        raise RuntimeError("TELEGRAM_API_ID and TELEGRAM_API_HASH must be set.")
    if settings.telegram_session_string:
        session: Any = StringSession(settings.telegram_session_string)
    else:
        settings.session_file_path.parent.mkdir(parents=True, exist_ok=True)
        session = str(settings.session_file_path)
    return TelegramClient(session, settings.telegram_api_id, settings.telegram_api_hash)


def _load_overlap_tail(db: Database) -> list[RawMessage]:
    raw_json = db.get_state("last_batch_tail", "")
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


def _save_overlap_tail(db: Database, messages: list[RawMessage]) -> None:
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
    db.set_state("last_batch_tail", json.dumps(tail))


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


def process_raw_messages_pipeline(
    raw_messages: list[RawMessage],
    db: Database,
    settings: Settings,
    overlap_prefix: list[RawMessage] | None = None,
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
        )
        extracted, model_used = extract_updates_from_batch(
            chunk_with_context,
            settings,
            open_items=open_items,
        )
        gemini_calls += 1
        messages_sent_to_gemini += len(chunk)
        db.record_api_usage(requests_inc=1, messages_inc=len(chunk))

        for item in extracted:
            target_id = item.get("updates_item_id")
            if target_id:
                res = db.apply_supersede(
                    int(target_id),
                    patch=item,
                    source_msg_id=int(item["primary_msg_id"]),
                    change_note=item.get("change_note", ""),
                )
                if res is not None:
                    superseded_count += 1
                    continue
            if db.upsert_update(item) > 0:
                updates_saved += 1

        prev_tail = _as_context_copy(chunk[-5:])

    return {
        "gemini_calls": gemini_calls,
        "messages_sent_to_gemini": messages_sent_to_gemini,
        "model_used": model_used,
        "updates_saved": updates_saved,
        "superseded_count": superseded_count,
    }


async def sync_once(db: Database, settings: Settings) -> dict[str, Any]:
    """Fetch new messages from the configured Telegram group, batch into Gemini, and store updates."""
    if not settings.telegram_configured:
        raise RuntimeError("Telegram is not configured in .env (TELEGRAM_API_ID, TELEGRAM_API_HASH, TELEGRAM_GROUP_ID).")
    if not settings.gemini_configured:
        raise RuntimeError("GEMINI_API_KEY is not configured in .env.")

    last_msg_id_raw = db.get_state("last_msg_id", "0")
    last_msg_id = int(last_msg_id_raw) if last_msg_id_raw.isdigit() else 0

    client = _build_client(settings)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise RuntimeError(
                "Telegram session is not authorized yet. Run `python -m backend.scripts.auth_telegram` once first."
            )

        entity = await client.get_entity(_resolve_target_entity(settings.telegram_group_id))
        kwargs: dict[str, Any] = {"limit": settings.backfill_limit}
        if last_msg_id > 0:
            kwargs = {"min_id": last_msg_id, "limit": 200}

        fetched = await client.get_messages(entity, **kwargs)
        fetched = sorted(fetched, key=lambda m: m.id)

        if not fetched:
            logger.info("Sync complete: 0 new messages fetched.")
            return {
                "fetched": 0,
                "filtered": 0,
                "dropped_noise": 0,
                "gemini_calls": 0,
                "messages_sent_to_gemini": 0,
                "updates_saved": 0,
                "superseded_count": 0,
                "last_msg_id": last_msg_id,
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
        overlap_prefix = _load_overlap_tail(db)

        pipeline_res = process_raw_messages_pipeline(
            raw_messages=raw_messages,
            db=db,
            settings=settings,
            overlap_prefix=overlap_prefix,
        )

        if raw_messages:
            _save_overlap_tail(db, raw_messages)

        db.set_state("last_msg_id", str(highest_id))
        logger.info(
            "Sync stats: fetched=%d kept=%d dropped_noise=%d gemini_calls=%d sent_to_gemini=%d saved=%d superseded=%d",
            len(fetched),
            len(raw_messages),
            dropped_noise,
            pipeline_res["gemini_calls"],
            pipeline_res["messages_sent_to_gemini"],
            pipeline_res["updates_saved"],
            pipeline_res["superseded_count"],
        )
        return {
            "fetched": len(fetched),
            "filtered": len(raw_messages),
            "dropped_noise": dropped_noise,
            **pipeline_res,
            "last_msg_id": highest_id,
        }
    finally:
        await client.disconnect()
