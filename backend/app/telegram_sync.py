"""Stateless Telethon client helpers and Gemini batch sync (no database)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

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
from .gemini_extractor import extract_updates_from_batch
from .prefilter import RawMessage, is_noise_message

logger = logging.getLogger(__name__)

BACKFILL_DAYS = 183  # ~6 months
BACKFILL_CHUNK_LIMIT = 45
FORWARD_FETCH_LIMIT = 150
BURST_SETTLE_SECONDS = 45
MAX_GEMINI_CALLS_PER_FORWARD_SYNC = 1


def _parse_iso_dt(value: str) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except ValueError:
        return None


@asynccontextmanager
async def _telegram_client(
    session_string: str,
    api_id: int,
    api_hash: str,
) -> AsyncIterator[TelegramClient]:
    client = TelegramClient(StringSession(session_string), int(api_id), api_hash)
    await client.connect()
    try:
        yield client
    finally:
        try:
            await client.disconnect()
        except (OSError, TimeoutError, RuntimeError) as exc:
            logger.debug("Telegram disconnect cleanup skipped: %s", exc)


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


def _parse_overlap_tail(items: list[dict[str, Any]] | None) -> list[RawMessage]:
    out: list[RawMessage] = []
    for it in (items or [])[-5:]:
        try:
            out.append(
                RawMessage(
                    msg_id=int(it["msg_id"]),
                    sender_name=str(it.get("sender_name") or "Group Member"),
                    sender_username=str(it.get("sender_username") or ""),
                    sender_role=str(it.get("sender_role") or ""),
                    text=str(it.get("text") or ""),
                    timestamp_iso=str(it.get("timestamp_iso") or ""),
                    reply_to_msg_id=it.get("reply_to_msg_id"),
                    attachment_name=it.get("attachment_name"),
                    attachment_type=it.get("attachment_type"),
                    reaction_count=int(it.get("reaction_count") or 0),
                    is_context_only=True,
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            logger.debug("Ignoring malformed overlap tail entry: %s", exc)
            continue
    return out


async def start_telegram_login(api_id: int, api_hash: str, phone: str) -> tuple[str, str]:
    """Send Telegram verification OTP and return stateless (phone_code_hash, temp_session)."""
    async with _telegram_client("", api_id, api_hash) as client:
        try:
            sent = await client.send_code_request(phone.strip())
            return sent.phone_code_hash, client.session.save()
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
    """Verify OTP code (or 2FA password) and return final StringSession cleanly."""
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
                    return {
                        "status": "password_required",
                        "temp_session": client.session.save(),
                    }

            me = await client.get_me()
            display_name = (
                " ".join(
                    p for p in [getattr(me, "first_name", "") or "", getattr(me, "last_name", "") or ""] if p
                ).strip()
                or (f"@{getattr(me, 'username', '')}" if getattr(me, "username", "") else "Telegram User")
            )
            return {
                "status": "connected",
                "session_string": client.session.save(),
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
    """Fetch user's Telegram groups and broadcast channels read-only."""
    async with _telegram_client(session_string, api_id, api_hash) as client:
        if not await client.is_user_authorized():
            raise RuntimeError("Telegram session is no longer authorized. Reconnect your account.")

        dialogs: list[dict[str, Any]] = []
        async for d in client.iter_dialogs(limit=limit):
            if d.is_group or d.is_channel:
                entity = d.entity
                username = getattr(entity, "username", None) or ""
                dialogs.append(
                    {
                        "chat_id": str(d.id),
                        "title": d.name or f"Group {d.id}",
                        "username": f"@{username}" if username else "",
                        "kind": "channel" if (d.is_channel and not d.is_group) else "group",
                        "unread_count": int(getattr(d, "unread_count", 0) or 0),
                    }
                )
        return dialogs


async def sync_stateless_groups(
    *,
    api_id: int,
    api_hash: str,
    session_string: str,
    gemini_api_key: str,
    groups: list[dict[str, Any]],
    open_items: list[dict[str, Any]],
    base_settings: Settings,
    timezone_name: str | None = None,
    mode: Literal["auto", "manual"] = "manual",
) -> dict[str, Any]:
    """Fetch new Telegram messages for provided groups, extract updates via Gemini, return results."""
    enabled_groups = [g for g in groups if g.get("enabled", True) and str(g.get("chat_id", "")).strip()]
    if not enabled_groups:
        raise RuntimeError("Add or select at least one Telegram group first.")
    if not (gemini_api_key or "").strip():
        raise RuntimeError("Enter your Gemini API key first.")

    # Map string IDs from browser store to clean 1..N integer aliases per group for supersede matching
    def _build_group_open_items(chat_id: str) -> tuple[list[dict[str, Any]], dict[int, str]]:
        scoped = [
            it
            for it in open_items
            if not it.get("group_id") or str(it.get("group_id")) == str(chat_id)
        ]
        prompt_list: list[dict[str, Any]] = []
        aliases: dict[int, str] = {}
        for idx, item in enumerate(scoped[:25], start=1):
            aliases[idx] = str(item["id"])
            prompt_list.append(
                {
                    "id": idx,
                    "kind": item.get("kind", "info"),
                    "subject": item.get("subject") or "General",
                    "due_date": item.get("due_date"),
                    "due_time": item.get("due_time"),
                    "title": item.get("title", ""),
                }
            )
        return prompt_list, aliases

    tz = (timezone_name or base_settings.timezone or "Asia/Kolkata").strip()
    extracted_items: list[dict[str, Any]] = []
    group_cursors: dict[str, dict[str, Any]] = {}
    total_fetched = 0
    total_signals = 0
    gemini_calls = 0
    needs_more_backfill = False
    ran_backfill_chunk = False
    sender_cache: dict[int, tuple[str, str, str]] = {}
    cutoff_dt = datetime.now(UTC) - timedelta(days=BACKFILL_DAYS)

    async with _telegram_client(session_string, api_id, api_hash) as client:
        try:
            authorized = await client.is_user_authorized()
        except (AuthKeyUnregisteredError, AuthKeyInvalidError, UnauthorizedError) as exc:
            raise RuntimeError("Telegram session expired. Please reconnect Telegram.") from exc
        if not authorized:
            raise RuntimeError("Telegram session expired. Please reconnect Telegram.")

        for grp in enabled_groups:
            chat_id = str(grp["chat_id"]).strip()
            group_title = str(grp.get("title") or chat_id).strip()
            last_msg_id = int(grp.get("last_msg_id") or 0)
            backfill_done = bool(grp.get("backfill_done", False))
            backfill_min_id = int(grp.get("backfill_min_id") or 0)
            overlap_tail = _parse_overlap_tail(grp.get("last_batch_tail"))

            # Pace 6-month backfill strictly 1 group-chunk per request to avoid Vercel timeouts & 429 bursts
            if not backfill_done:
                if ran_backfill_chunk:
                    needs_more_backfill = True
                    continue
                ran_backfill_chunk = True
            elif gemini_calls >= MAX_GEMINI_CALLS_PER_FORWARD_SYNC:
                # Pace forward catch-ups (e.g. after 8-9h idle) across spaced HTTP requests to protect Gemini RPM
                needs_more_backfill = True
                continue

            target = _resolve_target_entity(chat_id)
            try:
                entity = await client.get_entity(target)
            except FloodWaitError as exc:
                raise RuntimeError(f"Telegram rate limit hit — retry after {exc.seconds}s.") from exc
            if not group_title or group_title == chat_id:
                group_title = getattr(entity, "title", None) or getattr(entity, "username", None) or chat_id

            raw_msgs: list[RawMessage] = []
            fetch_kwargs: dict[str, Any] = {}
            if backfill_done:
                if last_msg_id > 0:
                    fetch_kwargs["min_id"] = last_msg_id
                    fetch_kwargs["reverse"] = True
                fetch_kwargs["limit"] = FORWARD_FETCH_LIMIT
            else:
                fetch_kwargs["limit"] = BACKFILL_CHUNK_LIMIT
                if backfill_min_id > 0:
                    fetch_kwargs["offset_id"] = backfill_min_id

            iterated_count = 0
            reached_cutoff = False
            lowest_seen_id = 0
            highest_seen_id = last_msg_id

            try:
                async for msg in client.iter_messages(entity, **fetch_kwargs):
                    iterated_count += 1
                    msg_id_int = int(msg.id)
                    lowest_seen_id = msg_id_int if lowest_seen_id == 0 else min(lowest_seen_id, msg_id_int)
                    highest_seen_id = max(highest_seen_id, msg_id_int)

                    msg_dt = msg.date.astimezone(UTC) if msg.date else None
                    if not backfill_done and msg_dt and msg_dt < cutoff_dt:
                        reached_cutoff = True
                        break

                    if isinstance(msg, MessageService):
                        continue
                    if backfill_done and last_msg_id > 0 and msg_id_int <= last_msg_id:
                        continue

                    sid_key = getattr(msg, "sender_id", None)
                    if sid_key is not None and int(sid_key) in sender_cache:
                        s_name, s_user, s_role = sender_cache[int(sid_key)]
                    else:
                        sender = getattr(msg, "sender", None)
                        if sender is None:
                            try:
                                sender = await msg.get_sender()
                            except Exception:
                                sender = None
                        s_name, s_user, s_role = _resolve_sender_info(sender, base_settings.vip_senders)
                        fwd = getattr(msg, "fwd_from", None)
                        if s_name == "Group Member" and fwd and getattr(fwd, "post_author", None):
                            s_name = str(fwd.post_author)
                        if sid_key is not None:
                            sender_cache[int(sid_key)] = (s_name, s_user, s_role)

                    att_name, att_type = _extract_attachment_info(msg)
                    ts_iso = msg_dt.isoformat() if msg_dt else ""
                    reply_to = getattr(getattr(msg, "reply_to", None), "reply_to_msg_id", None)
                    raw_msgs.append(
                        RawMessage(
                            msg_id=msg_id_int,
                            sender_name=s_name,
                            sender_username=s_user,
                            sender_role=s_role,
                            text=msg.message or "",
                            timestamp_iso=ts_iso,
                            reply_to_msg_id=reply_to,
                            attachment_name=att_name,
                            attachment_type=att_type,
                            reaction_count=_count_reactions(msg),
                            is_service=False,
                        )
                    )
            except FloodWaitError as exc:
                raise RuntimeError(f"Telegram rate limit hit — retry after {exc.seconds}s.") from exc

            if not backfill_done and not reached_cutoff and iterated_count < BACKFILL_CHUNK_LIMIT:
                reached_cutoff = True

            raw_msgs.sort(key=lambda m: m.msg_id)
            total_fetched += len(raw_msgs)
            next_backfill_done = True if backfill_done else bool(reached_cutoff or iterated_count == 0)
            next_backfill_min_id = lowest_seen_id if (not backfill_done and lowest_seen_id > 0) else backfill_min_id
            if not next_backfill_done:
                needs_more_backfill = True
            if backfill_done and last_msg_id > 0 and iterated_count >= FORWARD_FETCH_LIMIT:
                needs_more_backfill = True

            if not raw_msgs:
                group_cursors[chat_id] = {
                    "last_msg_id": max(last_msg_id, highest_seen_id),
                    "backfill_done": next_backfill_done,
                    "backfill_min_id": next_backfill_min_id,
                    "title": group_title,
                    "last_batch_tail": _serialize_overlap_tail(overlap_tail),
                }
                continue

            signals = [m for m in raw_msgs if not is_noise_message(m)]
            total_signals += len(signals)
            if not signals:
                # Only non-signal chatter arrived: advance cursor with 0 Gemini calls
                max_id = max(m.msg_id for m in raw_msgs)
                group_cursors[chat_id] = {
                    "last_msg_id": max(last_msg_id, highest_seen_id, max_id),
                    "backfill_done": next_backfill_done,
                    "backfill_min_id": next_backfill_min_id,
                    "title": group_title,
                    "last_batch_tail": _serialize_overlap_tail(overlap_tail),
                }
                continue

            # In background auto-sync, wait one cycle if a tiny chat burst is still unfolding (<45s old)
            if (
                mode == "auto"
                and backfill_done
                and iterated_count < FORWARD_FETCH_LIMIT
                and len(signals) <= 5
            ):
                newest_dt = _parse_iso_dt(signals[-1].timestamp_iso)
                oldest_dt = _parse_iso_dt(signals[0].timestamp_iso)
                now_utc = datetime.now(UTC)
                if (
                    newest_dt is not None
                    and oldest_dt is not None
                    and (now_utc - newest_dt).total_seconds() < BURST_SETTLE_SECONDS
                    and (now_utc - oldest_dt).total_seconds() < 90
                ):
                    continue

            group_settings = replace(
                base_settings,
                gemini_api_key=gemini_api_key.strip(),
                telegram_group_id=chat_id,
                timezone=tz,
            )

            # Keep 1-2 Gemini calls per chunk (<= 22 signals) so each Vercel request finishes quickly
            batch_size = min(22, max(5, group_settings.batch_max_messages))
            prev_overlap = list(overlap_tail) if backfill_done else []
            # Never pass newer open_items into backward backfill chunks (prevents old msgs overwriting newer ones)
            if backfill_done:
                prompt_open_items, alias_to_id = _build_group_open_items(chat_id)
            else:
                prompt_open_items, alias_to_id = [], {}

            if backfill_done:
                # Process at most 1 forward batch per /api/sync call; leave any remaining signals for the next paced call
                batches = [signals[:batch_size]]
                has_more_forward_signals = len(signals) > batch_size
            else:
                batches = [signals[i : i + batch_size] for i in range(0, len(signals), batch_size)]
                has_more_forward_signals = False

            last_processed_msg_id = 0
            for chunk in batches:
                batch = prev_overlap + chunk
                extracted, _used_model = await extract_updates_from_batch(
                    batch,
                    group_settings,
                    open_items=prompt_open_items,
                )
                gemini_calls += 1
                last_processed_msg_id = max(last_processed_msg_id, chunk[-1].msg_id)
                for item in extracted:
                    item["group_chat_id"] = chat_id
                    item["group_title"] = group_title
                    alias_id = item.pop("updates_item_id", None)
                    item["supersedes_local_id"] = alias_to_id.get(int(alias_id)) if alias_id else None
                    extracted_items.append(item)

                prev_overlap = [replace(m, is_context_only=True) for m in chunk[-5:]]

            if has_more_forward_signals:
                needs_more_backfill = True
                cursor_last_msg_id = max(last_msg_id, last_processed_msg_id)
            else:
                max_id = max(m.msg_id for m in raw_msgs)
                cursor_last_msg_id = max(last_msg_id, highest_seen_id, max_id)

            tail_to_save = (
                _serialize_overlap_tail(prev_overlap)
                if (backfill_done or backfill_min_id == 0)
                else _serialize_overlap_tail(overlap_tail)
            )
            group_cursors[chat_id] = {
                "last_msg_id": cursor_last_msg_id,
                "backfill_done": next_backfill_done,
                "backfill_min_id": next_backfill_min_id,
                "title": group_title,
                "last_batch_tail": tail_to_save,
            }

    return {
        "ok": True,
        "items": extracted_items,
        "group_cursors": group_cursors,
        "groups_synced": len(enabled_groups),
        "messages_fetched": total_fetched,
        "signals_kept": total_signals,
        "gemini_calls": gemini_calls,
        "needs_more_backfill": needs_more_backfill,
        "items_extracted": len(extracted_items),
        "last_synced_at": datetime.now(UTC).isoformat(),
    }
