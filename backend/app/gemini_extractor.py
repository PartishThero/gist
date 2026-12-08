"""Gemini Flash contextual batch extractor with supersede & overlap safeguards."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from .config import Settings
from .prefilter import RawMessage, format_batch_for_llm


def _to_utc_iso(ts_str: str) -> str:
    try:
        dt = datetime.fromisoformat(str(ts_str))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC).isoformat()
    except (TypeError, ValueError):
        return datetime.now(UTC).isoformat()

logger = logging.getLogger(__name__)


class InvalidGeminiKeyError(RuntimeError):
    """Raised when Gemini rejects the caller's API key permanently."""


class GeminiRateLimitError(RuntimeError):
    """Raised when Gemini hits free-tier RPM/RPD quota limits."""


class ExtractedUpdate(BaseModel):
    section: Literal["academic", "events", "lost_found"] = Field(
        description="academic = classes, labs, juries/vivas, exams, deadlines, PDFs/notes, forms, prof notices. "
        "events = clubs, fests, workshops, hackathons. lost_found = lost/found items or campus misc."
    )
    kind: Literal["deadline", "event", "info"] = Field(
        description="deadline = submission, quiz/exam, jury/viva, mandatory sign-off, or form cutoff requiring action; "
        "event = optional/attendable fest, talk, audition, hackathon; "
        "info = FYI announcement, class shift notice, notes/PDF resource, or lost/found."
    )
    subject: str = Field(
        description="Short 1-2 word topic/subject label, e.g. 'Jury', 'DBMS', 'Signals', 'Forms', 'Notes', 'HackSprint', 'Lost'."
    )
    tag: Literal["JURY", "LAB", "CLASS", "EXAM", "DEADLINE", "PDF", "FORM", "PROF", "EVENT", "LOST", "FOUND"] = "DEADLINE"
    title: str = Field(description="Clear 6-12 word English headline summarizing the update.")
    summary: str = Field(description="Concise 1-2 sentence factual summary with time, room, or action required.")
    urgency: int = Field(
        ge=1,
        le=5,
        description="5=critical/immediate/prof cutoff, 4=important academic, 3=notes/resources, 2=events/found, 1=minor.",
    )
    due_date: str | None = Field(
        default=None,
        description="ISO date YYYY-MM-DD resolved relative to the message's own timestamp. Null if undated.",
    )
    due_time: str | None = Field(
        default=None,
        description="24h time HH:MM (e.g. '14:00', '23:59') if a specific time is mentioned. Null if none.",
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        default=0.9,
        description="0.0-1.0 confidence in extraction & date parsing. Use <0.7 if ambiguous.",
    )
    updates_item_id: int | None = Field(
        default=None,
        description="If this message cancels, moves, extends, or updates one of the OPEN ITEMS listed in the prompt, return its integer ID; otherwise null.",
    )
    change_note: str = Field(
        default="",
        description="If updates_item_id is set, brief note like 'Moved from Dec 3 to Friday 3:00 PM'.",
    )
    primary_msg_id: int = Field(description="The integer #id of the main NEW (non-CONTEXT-ONLY) message.")
    source_msg_ids: list[int] = Field(description="All #ids from the transcript that belong to this topic.")


class BatchExtractionResult(BaseModel):
    updates: list[ExtractedUpdate] = Field(default_factory=list)


SYSTEM_PROMPT_TEMPLATE = """You extract ALL important updates from a noisy Indian college Telegram group chat.
Timezone for all dates/times is: {timezone_name} (current time: {now_iso}, {weekday}).

CRITICAL CONTEXT RULES:
1. Important messages rarely use ALL CAPS or bold text. They look like casual plain text, forwarded channel notices, or Hinglish (e.g., "kal 9 baje signals room 204 me hai", "this is jury ka pdf just check it out", "sir bole lab record kal sign karwana hai").
2. Extract EVERY distinct important academic update, deadline, class/semester schedule announcement, timetable/material notice, room change, field visit, shared PDF/resource, club event/sports meeting, or lost/found notice present in the batch. Do NOT pick only 1-2 highlights or skip schedule/class-start/material messages!
3. Read the WHOLE batch together! Follow reply chains (`replying to #id`) and attachments (`[ATTACHMENT: ...]`). Any PDF/document/schedule shared with instructions or dates MUST be extracted.
4. Messages marked `[CONTEXT ONLY - DO NOT EXTRACT]` are overlap from the previous batch for conversation continuity. NEVER emit a new item whose `primary_msg_id` is a `[CONTEXT ONLY]` message.
5. Professors or CRs sometimes send sassy, sarcastic, or passive-aggressive texts. Strip the attitude and extract the concrete rule/deadline neutrally.
6. Classify `kind` accurately:
   - `deadline`: Any message asking people to **submit, collect, verify, correct, bring, fill, or register** something MUST be `kind="deadline"` EVEN IF no date is mentioned! Also includes exams, quizzes, juries/vivas, and mandatory sign-offs/attendance cutoffs.
   - `event`: Field visits, club auditions, sports team meetings, workshops, fests, hackathons, photowalks, guest talks.
   - `info`: Class/semester start notices, room/time changes, shared timetables/PDFs/materials/notes, general FYI, lost & found (note: "Found ID card available for collection" in lost_found is `info`, not `deadline`).
7. Set a concise `subject` (1-2 words like `Jury`, `DBMS`, `HOAD`, `Signals`, `Schedule`, `Forms`, `Notes`, `Events`, `Lost`).
8. Resolve relative dates ("today/aaj", "tomorrow/kal", "parso", "Tuesday", "Friday") relative to **each message's own timestamp and weekday** (e.g. `2026-12-04 Fri`) in {timezone_name}, outputting `due_date` (`YYYY-MM-DD`) and `due_time` (`HH:MM` 24-hour, e.g., `15:00` for 3pm, or null).
9. SUPERSEDE MATCHING: Below is a list of currently OPEN ITEMS. ONLY when OPEN ITEMS is not `(none)` AND a new message explicitly confirms, cancels, postpones, extends, or changes one of those open items (e.g. "Jury moved to Friday 3pm", or "Confirmed for tomorrow at 10:30 AM"), set `updates_item_id` to that open item's ID and fill `change_note` instead of creating a duplicate item. Never supersede across unrelated subjects.
10. DROP pure chatter ("ok", "thanks", "hi", "done"), memes, stickers, 1-on-1 pings without broader notice ("come to 806"), or unanswered "anyone has notes?" requests.
11. Every `primary_msg_id` MUST match a non-context `#id` in the transcript.

FEW-SHOT EXAMPLES:
- Example 1 (action verb with NO date -> deadline):
  Input: `#101 | 2026-12-01 Tue 11:00 IST | Ananya [CR]: guys please verify and correct your Gmail IDs in the sheet asap`
  Output: `{{"section":"academic","kind":"deadline","subject":"Forms","tag":"FORM","title":"Verify and correct Gmail IDs in sheet","summary":"Verify and correct your Gmail ID entries in the shared sheet.","urgency":4,"due_date":null,"due_time":null,"confidence":0.94,"primary_msg_id":101,"source_msg_ids":[101]}}`
- Example 2 (Hinglish + attachment -> deadline):
  Input: `#102 | 2026-12-01 Tue 12:00 IST | Kabir [CR] [ATTACHMENT: Jury_Rubric.pdf]: jury ka pdf hai, bring 2 A3 boards on thursday`
  Output: `{{"section":"academic","kind":"deadline","subject":"Jury","tag":"JURY","title":"Bring 2 A3 boards and review Jury Rubric PDF","summary":"Review attached Jury_Rubric.pdf and bring 2 printed A3 boards on Thursday.","urgency":5,"due_date":"2026-12-03","due_time":null,"confidence":0.95,"primary_msg_id":102,"source_msg_ids":[102]}}`
- Example 3 (semester/class notice -> info):
  Input: `#103 | 2026-12-06 Sun 15:59 IST | FOD Batch 2026: Dear students, we are going to start our Semster 2 from tomorrow onwards. Class at Amphitheatre at 10 am. Bring notebooks and pens.`
  Output: `{{"section":"academic","kind":"info","subject":"Classes","tag":"CLASS","title":"Semester 2 starts in Amphitheatre at 10 AM","summary":"Semester 2 begins at 10:00 AM in the Amphitheatre. Bring notebooks and pens; weekly schedule follows.","urgency":4,"due_date":"2026-12-07","due_time":"10:00","confidence":0.96,"primary_msg_id":103,"source_msg_ids":[103]}}`
- Example 4 (shared schedule/material PDF -> info):
  Input: `#104 | 2026-12-06 Sun 16:02 IST | FOD Batch 2026 [ATTACHMENT: HOAD-2_Schedule.pdf]: Find the tentative schedule of upcoming courses and bring notebooks for first sessions.`
  Output: `{{"section":"academic","kind":"info","subject":"HOAD","tag":"PDF","title":"HOAD-2 tentative course schedule PDF shared","summary":"Tentative schedule for Semester 2 courses shared; bring notebooks and pens for initial sessions.","urgency":4,"due_date":null,"due_time":null,"confidence":0.94,"primary_msg_id":104,"source_msg_ids":[104]}}`
- Example 5 (club audition / event -> event):
  Input: `#105 | 2026-12-01 Tue 16:00 IST | Tanya: Robotics club audition aaj sham 5 baje Audi 1 me hai`
  Output: `{{"section":"events","kind":"event","subject":"Events","tag":"EVENT","title":"Robotics club auditions today at 5 PM","summary":"Robotics club auditions take place today at 5:00 PM in Auditorium 1.","urgency":2,"due_date":"2026-12-01","due_time":"17:00","confidence":0.93,"primary_msg_id":105,"source_msg_ids":[105]}}`

OPEN ITEMS FOR SUPERSEDE MATCHING:
{open_items_block}
"""


def build_telegram_link(group_id: str, msg_id: int) -> str:
    """Construct a deep link to a Telegram message when possible."""
    raw = (group_id or "").strip()
    if not raw or msg_id <= 0:
        return ""
    if raw.startswith("@"):
        return f"https://t.me/{raw.lstrip('@')}/{msg_id}"
    if raw.startswith("-100"):
        internal = raw[4:]
        if internal.isdigit():
            return f"https://t.me/c/{internal}/{msg_id}"
    if raw.lstrip("-").isdigit():
        return f"https://t.me/c/{raw.lstrip('-')}/{msg_id}"
    return ""


def _format_open_items(open_items: list[dict[str, Any]] | None) -> str:
    if not open_items:
        return "(none)"
    lines = []
    for it in open_items:
        due = f"{it.get('due_date') or 'undated'}"
        if it.get("due_time"):
            due += f" {it['due_time']}"
        lines.append(
            f"- ID {it['id']} | {it.get('kind', 'info')} | {it.get('subject') or 'General'} | due={due} | {it['title']}"
        )
    return "\n".join(lines)


def _call_gemini_with_model(
    client: genai.Client,
    model_name: str,
    system_prompt: str,
    transcript: str,
) -> BatchExtractionResult:
    config_kwargs: dict[str, Any] = {
        "system_instruction": system_prompt,
        "temperature": 0.1,
        "response_mime_type": "application/json",
        "response_schema": BatchExtractionResult,
    }
    if "2.5" in model_name:
        config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=1024)

    response = client.models.generate_content(
        model=model_name,
        contents=f"Extract updates from this Telegram group batch:\n\n{transcript}",
        config=types.GenerateContentConfig(**config_kwargs),
    )
    raw_text = response.text or '{"updates": []}'
    data = json.loads(raw_text)
    return BatchExtractionResult.model_validate(data)


def _localize_messages_for_prompt(messages: list[RawMessage], tz_name: str) -> list[RawMessage]:
    tz = ZoneInfo(tz_name)
    localized: list[RawMessage] = []
    for m in messages:
        ts_str = m.timestamp_iso
        try:
            dt = datetime.fromisoformat(ts_str)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=tz)
            ts_str = dt.astimezone(tz).strftime("%Y-%m-%d %a %H:%M %Z")
        except ValueError as exc:
            logger.debug("Skipping timestamp localization for %r: %s", ts_str, exc)
        localized.append(
            RawMessage(
                msg_id=m.msg_id,
                sender_name=m.sender_name,
                sender_username=m.sender_username,
                sender_role=m.sender_role,
                text=m.text,
                timestamp_iso=ts_str,
                reply_to_msg_id=m.reply_to_msg_id,
                attachment_name=m.attachment_name,
                attachment_type=m.attachment_type,
                reaction_count=m.reaction_count,
                is_service=m.is_service,
                is_context_only=m.is_context_only,
            )
        )
    return localized


def normalize_extracted_updates(
    result: BatchExtractionResult,
    messages: list[RawMessage],
    group_id: str = "",
) -> list[dict[str, Any]]:
    """Convert structured Gemini output into DB-ready dicts, enforcing overlap & ID guards."""
    msg_by_id = {m.msg_id: m for m in messages}
    context_only_ids = {m.msg_id for m in messages if m.is_context_only}
    non_context_ids = {m.msg_id for m in messages if not m.is_context_only}

    normalized: list[dict[str, Any]] = []
    for item in result.updates:
        # Strict guard: never emit items whose primary_msg_id belongs to a read-only overlap line
        if item.primary_msg_id in context_only_ids:
            logger.info("Skipping extracted item targeting context-only msg #%s", item.primary_msg_id)
            continue

        src_msg = msg_by_id.get(item.primary_msg_id)
        if not src_msg or src_msg.is_context_only:
            # Fallback only to a non-context source message
            src_msg = None
            for sid in item.source_msg_ids:
                if sid in non_context_ids:
                    src_msg = msg_by_id[sid]
                    break
        if not src_msg:
            continue

        valid_sources = [sid for sid in item.source_msg_ids if sid in msg_by_id] or [src_msg.msg_id]
        due_date = item.due_date.strip() if item.due_date else None
        due_time = item.due_time.strip() if item.due_time else None

        normalized.append(
            {
                "section": item.section,
                "kind": item.kind,
                "subject": item.subject.strip() or "General",
                "tag": item.tag,
                "title": item.title.strip(),
                "summary": item.summary.strip(),
                "urgency": item.urgency,
                "due_date": due_date,
                "event_date": due_date,
                "due_time": due_time,
                "confidence": float(item.confidence),
                "updates_item_id": item.updates_item_id,
                "change_note": item.change_note.strip(),
                "sender_name": src_msg.sender_name,
                "sender_role": src_msg.sender_role,
                "primary_msg_id": src_msg.msg_id,
                "source_msg_ids": valid_sources,
                "attachment_name": src_msg.attachment_name or "",
                "original_excerpt": (src_msg.text or "")[:280],
                "telegram_link": build_telegram_link(group_id, src_msg.msg_id),
                "status": "active",
                "msg_timestamp": _to_utc_iso(src_msg.timestamp_iso),
            }
        )

    return normalized


def _sanitize_error_message(exc: Exception, max_len: int = 240) -> str:
    msg = re.sub(r"([?&]key=)[^&\s\"']+", r"\1***", str(exc) or type(exc).__name__)
    msg = re.sub(r"\s+", " ", msg).strip()
    if len(msg) > max_len:
        msg = msg[: max_len - 3] + "..."
    return msg


def _is_service_disabled_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return (
        "service_disabled" in msg
        or "has not been used in project" in msg
        or "generativelanguage.googleapis.com" in msg and "disabled" in msg
    )


def _is_invalid_key_error(exc: Exception) -> bool:
    if _is_service_disabled_error(exc):
        return False
    msg = str(exc).lower()
    markers = (
        "api_key_invalid",
        "api key not valid",
        "invalid api key",
        "permission_denied",
        "unauthenticated",
        " 401",
        "401 ",
        " 403",
        "403 ",
    )
    return any(m in msg for m in markers)


async def extract_updates_from_batch(
    messages: list[RawMessage],
    settings: Settings,
    now: datetime | None = None,
    open_items: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Run batched Gemini extraction off the event loop and return normalized updates + model used."""
    new_messages = [m for m in messages if not m.is_context_only]
    if not new_messages:
        return [], "none"
    if not settings.gemini_configured:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    tz = ZoneInfo(settings.timezone)
    current_now = (now or datetime.now()).astimezone(tz)
    system_prompt = SYSTEM_PROMPT_TEMPLATE.format(
        timezone_name=settings.timezone,
        now_iso=current_now.strftime("%Y-%m-%d %H:%M %Z"),
        weekday=current_now.strftime("%A"),
        open_items_block=_format_open_items(open_items),
    )

    localized_msgs = _localize_messages_for_prompt(messages, settings.timezone)
    transcript = format_batch_for_llm(localized_msgs)

    client = genai.Client(
        api_key=settings.gemini_api_key,
        http_options=types.HttpOptions(api_version="v1beta"),
    )
    models_to_try: list[str] = []
    legacy_models = {"gemini-2.5-flash", "gemini-2.5-flash-lite"}
    preferred = (
        [settings.gemini_model]
        if settings.gemini_model and settings.gemini_model not in legacy_models
        else []
    )
    for candidate in [
        *preferred,
        "gemini-3.5-flash-lite",
        "gemini-3.8-flash",
        settings.gemini_fallback_model,
        settings.gemini_model,
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
    ]:
        if candidate and candidate not in models_to_try:
            models_to_try.append(candidate)

    last_error: Exception | None = None
    result: BatchExtractionResult | None = None
    used_model = settings.gemini_model
    saw_rate_limit = False

    for model_name in models_to_try:
        for attempt in range(2):
            try:
                result = await asyncio.to_thread(
                    _call_gemini_with_model,
                    client,
                    model_name,
                    system_prompt,
                    transcript,
                )
                used_model = model_name
                break
            except Exception as exc:
                if _is_service_disabled_error(exc):
                    raise RuntimeError(
                        "Generative Language API is disabled on this Google Cloud project. "
                        "Create your API key inside Google AI Studio or enable generativelanguage.googleapis.com."
                    ) from exc
                if _is_invalid_key_error(exc):
                    raise InvalidGeminiKeyError(
                        "Gemini API key was rejected or revoked. Update your API key in Connections."
                    ) from exc
                last_error = exc
                err_str = str(exc).lower()
                is_rate_limit = any(m in err_str for m in ("429", "quota", "resource_exhausted", "too many requests"))
                is_not_found = "404" in err_str or "not found" in err_str or "not_found" in err_str
                is_transient = any(
                    m in err_str for m in ("503", "502", "504", "500", "unavailable", "high demand", "overloaded", "try again later")
                )

                if is_rate_limit:
                    saw_rate_limit = True
                    logger.warning("Gemini 429 rate-limit on %s (attempt %d)", model_name, attempt + 1)
                    # Don't burn another call retrying the same rate-limited model; move cleanly to fallback
                    break
                if is_not_found:
                    logger.warning("Gemini model %s unavailable (404), trying next model", model_name)
                    break
                if is_transient:
                    logger.warning("Gemini transient error on %s (attempt %d): %s", model_name, attempt + 1, type(exc).__name__)
                    if attempt == 0:
                        await asyncio.sleep(2.0)
                        continue
                    break
                raise RuntimeError(
                    f"Gemini extraction failed ({type(exc).__name__}): {_sanitize_error_message(exc)}"
                ) from exc
        if result is not None:
            break

    if result is None:
        if saw_rate_limit:
            raise GeminiRateLimitError(
                "Gemini free-tier rate limit reached (429). Sync paused briefly — try again in a few minutes."
            )
        detail = _sanitize_error_message(last_error) if last_error else "UnknownError"
        err_type = type(last_error).__name__ if last_error else "UnknownError"
        raise RuntimeError(f"Gemini extraction failed ({err_type}): {detail}")

    normalized = normalize_extracted_updates(result, messages, group_id=settings.telegram_group_id)
    return normalized, used_model
