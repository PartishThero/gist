"""Zero-cost pre-filtering and PII scrubbing before sending batches to Gemini."""

from __future__ import annotations

import re
from dataclasses import dataclass

LOW_SIGNAL_EXACT = {
    "ok", "okay", "k", "kk", "yes", "yeah", "yep", "no", "nah", "nope",
    "thanks", "thank you", "thx", "ty", "tysm", "welcome", "wc",
    "lol", "lmao", "rofl", "haha", "hahaha", "xd",
    "hm", "hmm", "hmmm", "same", "true", "fr", "real", "nice", "cool",
    "gm", "gn", "good morning", "good night", "bhai", "bro", "han", "haan",
    "achha", "acha", "thik", "theek", "done", "noted", "👍", "🙏", "❤️", "😂", "😭",
}

KEEP_SIGNAL_RE = re.compile(
    r"(https?://|t\.me/|forms\.gle|docs\.google|drive\.google|\.pdf\b|\.docx?\b|\.pptx?\b|\.xlsx?\b|"
    r"\b(kal|parso|aaj|subah|shaam|sham|raat|baje|today|tomorrow|tmrw|tomo|tonight|"
    r"mon|monday|tue|tuesday|wed|wednesday|thu|thursday|fri|friday|sat|saturday|sun|sunday|"
    r"jury|viva|exam|quiz|test|midsem|endsem|lab|class|lec|lecture|studio|room|hall|venue|auditorium|amphitheat(?:er|re)|"
    r"cancel|cancelled|canceled|postpone|postponed|reschedule|rescheduled|shift|shifted|prepone|preponed|changed?|confirmed?|"
    r"submit|submission|deadline|due|extended|extension|cutoff|mandatory|compulsory|"
    r"bring|collect|verify|correct|fill|sheet|admit|session|semester|sem|module|schedule|timetable|"
    r"materials?|notice|circular|update|important|meeting|field\s*visit|visit|trip|"
    r"form|link|pdf|notes|slides|syllabus|rubric|pyq|assignment|attendance|holiday|"
    r"lost|found|event|hackathon|workshop|audition|registration|register)\b|"
    r"\b(?:in|at|to|room|hall|class|sec|section)\s+\d{2,4}\b|"
    r"\d{1,2}(:\d{2})?\s*(am|pm)|\d{1,2}[/-]\d{1,2})",
    re.IGNORECASE,
)

PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d{1,3}[\s-]?)?\d{10}(?!\d)")
EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")


@dataclass
class RawMessage:
    msg_id: int
    sender_name: str
    sender_username: str
    sender_role: str
    text: str
    timestamp_iso: str
    reply_to_msg_id: int | None = None
    attachment_name: str | None = None
    attachment_type: str | None = None
    reaction_count: int = 0
    is_service: bool = False
    is_context_only: bool = False


def strip_pii(text: str) -> str:
    """Redact phone numbers and email addresses before calling free-tier cloud LLMs."""
    cleaned = PHONE_RE.sub("[phone-redacted]", text)
    cleaned = EMAIL_RE.sub("[email-redacted]", cleaned)
    return cleaned


def is_noise_message(msg: RawMessage) -> bool:
    """Return True if a message can be safely dropped without calling Gemini."""
    if msg.is_service:
        return True
    if msg.attachment_name:
        return False

    text = (msg.text or "").strip()
    if not text:
        return True

    # Never drop messages containing date/time/academic/Hinglish keywords regardless of length
    if KEEP_SIGNAL_RE.search(text):
        return False

    lowered = re.sub(r"[.!?\s]+$", "", text.lower())
    if lowered in LOW_SIGNAL_EXACT and msg.reaction_count < 3:
        return True

    return bool(len(text) <= 12 and msg.reply_to_msg_id is None and msg.reaction_count < 3)


def format_batch_for_llm(messages: list[RawMessage]) -> str:
    """Format a batch of messages into a compact contextual transcript for Gemini."""
    lines: list[str] = []
    for m in messages:
        role_tag = f" [{m.sender_role}]" if m.sender_role else ""
        ctx_tag = " [CONTEXT ONLY - DO NOT EXTRACT]" if m.is_context_only else ""
        reply_tag = f" (replying to #{m.reply_to_msg_id})" if m.reply_to_msg_id else ""
        react_tag = f" [reactions:{m.reaction_count}]" if m.reaction_count > 0 else ""
        att_tag = f" [ATTACHMENT: {m.attachment_name} ({m.attachment_type or 'file'})]" if m.attachment_name else ""
        body = strip_pii((m.text or "").strip()) or "(no caption)"
        lines.append(
            f"#{m.msg_id}{ctx_tag} | {m.timestamp_iso} | {m.sender_name}{role_tag}{reply_tag}{react_tag}{att_tag}: {body}"
        )
    return "\n".join(lines)
