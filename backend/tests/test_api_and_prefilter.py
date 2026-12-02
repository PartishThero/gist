"""Pure unit tests for prefilter, PII redaction, overlap guards, extractor normalization, lifecycle, and urgency."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from backend.app.database import (
    compute_archive_prompt,
    compute_lifecycle,
    compute_urgency_metrics,
)
from backend.app.gemini_extractor import (
    SYSTEM_PROMPT_TEMPLATE,
    BatchExtractionResult,
    ExtractedUpdate,
    normalize_extracted_updates,
)
from backend.app.prefilter import RawMessage, format_batch_for_llm, is_noise_message, strip_pii


def test_prefilter_drops_chatter_but_keeps_short_keyword_exceptions():
    assert is_noise_message(RawMessage(1, "Aarav", "", "", "ok thanks", "2026-12-01T10:00:00Z")) is True
    assert is_noise_message(RawMessage(2, "Riya", "", "", "bhai lol", "2026-12-01T10:01:00Z")) is True
    assert is_noise_message(RawMessage(3, "Ananya", "", "CR", "exam tmrw", "2026-12-01T10:02:00Z")) is False
    assert is_noise_message(RawMessage(4, "Kabir", "", "", "kal lab", "2026-12-01T10:03:00Z")) is False
    assert is_noise_message(RawMessage(5, "Dev", "", "", "parso submit", "2026-12-01T10:04:00Z")) is False
    assert is_noise_message(RawMessage(6, "Tanya", "", "", "aaj cancel", "2026-12-01T10:05:00Z")) is False
    assert (
        is_noise_message(
            RawMessage(7, "Ananya", "", "CR", "check", "2026-12-01T10:06:00Z", attachment_name="Jury.pdf")
        )
        is False
    )


def test_strip_pii_redacts_phone_and_email():
    text = "Call me at +91 9876543210 or email prof.mehta@college.edu"
    cleaned = strip_pii(text)
    assert "9876543210" not in cleaned
    assert "prof.mehta@college.edu" not in cleaned
    assert "[phone-redacted]" in cleaned
    assert "[email-redacted]" in cleaned


def test_format_batch_marks_overlap_context_only():
    msgs = [
        RawMessage(40, "Prof", "", "Prof", "jury on wed", "2026-12-01 10:00 IST", is_context_only=True),
        RawMessage(
            42,
            "Ananya",
            "",
            "CR",
            "jury ka pdf",
            "2026-12-01 10:02 IST",
            reply_to_msg_id=40,
            attachment_name="Jury.pdf",
        ),
    ]
    formatted = format_batch_for_llm(msgs)
    assert "#40 [CONTEXT ONLY - DO NOT EXTRACT]" in formatted
    assert "#42 |" in formatted
    assert "[CONTEXT ONLY" not in formatted.splitlines()[1]


def test_overlap_extractor_never_emits_context_only_primary_msg_id():
    msgs = [
        RawMessage(100, "Prof", "", "Prof", "Old context msg", "2026-12-01T05:00:00Z", is_context_only=True),
        RawMessage(101, "CR", "", "CR", "New update today", "2026-12-01T06:00:00Z", is_context_only=False),
    ]
    result = BatchExtractionResult(
        updates=[
            ExtractedUpdate(
                section="academic",
                kind="info",
                subject="Notes",
                title="Should be skipped because primary_msg_id is overlap",
                summary="Overlap leak attempt",
                urgency=3,
                primary_msg_id=100,
                source_msg_ids=[100],
            ),
            ExtractedUpdate(
                section="academic",
                kind="deadline",
                subject="Jury",
                title="Valid new deadline",
                summary="Valid extraction",
                urgency=5,
                due_date="2026-12-03",
                primary_msg_id=101,
                source_msg_ids=[100, 101],
            ),
        ]
    )
    normalized = normalize_extracted_updates(result, msgs)
    assert len(normalized) == 1
    assert normalized[0]["primary_msg_id"] == 101


def test_lifecycle_bucketing_and_time_of_day_in_ist():
    ist = ZoneInfo("Asia/Kolkata")
    now_ist = datetime(2026, 12, 1, 14, 1, tzinfo=ist)
    now_utc = now_ist.astimezone(timezone.utc)

    # Deadline due today at 14:00 -> overdue at 14:01 IST
    assert (
        compute_lifecycle(
            {"kind": "deadline", "status": "active", "due_date": "2026-12-01", "due_time": "14:00"},
            "Asia/Kolkata",
            now_utc,
        )
        == "overdue"
    )
    # Deadline due today at 16:00 -> today
    assert (
        compute_lifecycle(
            {"kind": "deadline", "status": "active", "due_date": "2026-12-01", "due_time": "16:00"},
            "Asia/Kolkata",
            now_utc,
        )
        == "today"
    )
    # Tomorrow, next 7 days (days 2..7), later (>7 days)
    assert (
        compute_lifecycle({"kind": "deadline", "status": "active", "due_date": "2026-12-02"}, "Asia/Kolkata", now_utc)
        == "tomorrow"
    )
    assert (
        compute_lifecycle({"kind": "deadline", "status": "active", "due_date": "2026-12-08"}, "Asia/Kolkata", now_utc)
        == "this_week"
    )
    assert (
        compute_lifecycle({"kind": "deadline", "status": "active", "due_date": "2026-12-10"}, "Asia/Kolkata", now_utc)
        == "later"
    )
    assert (
        compute_lifecycle({"kind": "deadline", "status": "active", "due_date": None}, "Asia/Kolkata", now_utc)
        == "undated"
    )

    # Auto-archive rules: past event -> past; old info (>7d) -> past;
    # dated past info (even pinned!) -> past; undated pinned info -> undated until 30d then archive_prompt
    assert (
        compute_lifecycle({"kind": "event", "status": "active", "due_date": "2026-11-30"}, "Asia/Kolkata", now_utc)
        == "past"
    )
    assert (
        compute_lifecycle({"kind": "info", "status": "pinned", "due_date": "2026-11-30"}, "Asia/Kolkata", now_utc)
        == "past"
    )
    old_ts = (now_ist - timedelta(days=8)).astimezone(timezone.utc).isoformat()
    very_old_ts = (now_ist - timedelta(days=31)).astimezone(timezone.utc).isoformat()
    assert (
        compute_lifecycle(
            {"kind": "info", "status": "active", "due_date": None, "msg_timestamp": old_ts},
            "Asia/Kolkata",
            now_utc,
            info_archive_days=7,
        )
        == "past"
    )
    pinned_lc = compute_lifecycle(
        {"kind": "info", "status": "pinned", "due_date": None, "msg_timestamp": very_old_ts},
        "Asia/Kolkata",
        now_utc,
        info_archive_days=7,
    )
    assert pinned_lc == "undated"
    assert (
        compute_archive_prompt(
            {"kind": "info", "status": "pinned", "due_date": None, "msg_timestamp": old_ts},
            pinned_lc,
            "Asia/Kolkata",
            now_utc,
        )
        is False
    )
    assert (
        compute_archive_prompt(
            {"kind": "info", "status": "pinned", "due_date": None, "msg_timestamp": very_old_ts},
            pinned_lc,
            "Asia/Kolkata",
            now_utc,
        )
        is True
    )


def test_round2_kind_verb_prompt_and_no_auto_pin():
    assert "submit, collect, verify, correct, bring, fill, or register" in SYSTEM_PROMPT_TEMPLATE
    assert "Example 5" in SYSTEM_PROMPT_TEMPLATE

    msgs = [RawMessage(201, "Ananya", "", "CR", "verify your gmail", "2026-12-01T10:00:00Z")]
    norm = normalize_extracted_updates(
        BatchExtractionResult(
            updates=[
                ExtractedUpdate(
                    section="academic",
                    kind="deadline",
                    subject="Forms",
                    title="Verify Gmail IDs",
                    summary="Verify IDs",
                    urgency=5,
                    due_date=None,
                    primary_msg_id=201,
                    source_msg_ids=[201],
                )
            ]
        ),
        msgs,
    )
    assert norm[0]["status"] == "active"


def test_round2_urgency_calibration_and_decay():
    ist = ZoneInfo("Asia/Kolkata")
    now_utc = datetime(2026, 12, 1, 10, 0, tzinfo=ist).astimezone(timezone.utc)

    eff_info, urg_info = compute_urgency_metrics(
        {"kind": "info", "urgency": 5, "due_date": None}, "undated", "Asia/Kolkata", now_utc
    )
    assert eff_info == 3 and urg_info is False

    eff_24h, urg_24h = compute_urgency_metrics(
        {"kind": "deadline", "urgency": 4, "due_date": "2026-12-01", "due_time": "18:00"},
        "today",
        "Asia/Kolkata",
        now_utc,
    )
    assert eff_24h == 5 and urg_24h is True

    eff_far, urg_far = compute_urgency_metrics(
        {"kind": "deadline", "urgency": 5, "due_date": "2026-12-15", "due_time": "12:00"},
        "later",
        "Asia/Kolkata",
        now_utc,
    )
    assert eff_far == 3 and urg_far is False

    eff_old_od, urg_old_od = compute_urgency_metrics(
        {"kind": "deadline", "urgency": 5, "due_date": "2026-11-20"},
        "overdue",
        "Asia/Kolkata",
        now_utc,
    )
    assert eff_old_od == 3 and urg_old_od is False
