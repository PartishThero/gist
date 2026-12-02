"""Tests for prefilter, timezone lifecycle, sorting, migration backup, supersede, soft-delete, and overlap guards."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.database import (
    Database,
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
from backend.app.main import create_app
from backend.app.prefilter import RawMessage, format_batch_for_llm, is_noise_message, strip_pii


def test_prefilter_drops_chatter_but_keeps_short_keyword_exceptions():
    assert is_noise_message(RawMessage(1, "Aarav", "", "", "ok thanks", "2026-12-01T10:00:00Z")) is True
    assert is_noise_message(RawMessage(2, "Riya", "", "", "bhai lol", "2026-12-01T10:01:00Z")) is True
    assert is_noise_message(RawMessage(3, "Ananya", "", "CR", "exam tmrw", "2026-12-01T10:02:00Z")) is False
    assert is_noise_message(RawMessage(4, "Kabir", "", "", "kal lab", "2026-12-01T10:03:00Z")) is False
    assert is_noise_message(RawMessage(5, "Dev", "", "", "parso submit", "2026-12-01T10:04:00Z")) is False
    assert is_noise_message(RawMessage(6, "Tanya", "", "", "aaj cancel", "2026-12-01T10:05:00Z")) is False
    assert is_noise_message(
        RawMessage(7, "Ananya", "", "CR", "check", "2026-12-01T10:06:00Z", attachment_name="Jury.pdf")
    ) is False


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
        RawMessage(42, "Ananya", "", "CR", "jury ka pdf", "2026-12-01 10:02 IST", reply_to_msg_id=40, attachment_name="Jury.pdf"),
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
    assert compute_lifecycle({"kind": "deadline", "status": "active", "due_date": "2026-12-01", "due_time": "14:00"}, "Asia/Kolkata", now_utc) == "overdue"
    # Deadline due today at 16:00 -> today
    assert compute_lifecycle({"kind": "deadline", "status": "active", "due_date": "2026-12-01", "due_time": "16:00"}, "Asia/Kolkata", now_utc) == "today"
    # Tomorrow, next 7 days (days 2..7), later (>7 days)
    assert compute_lifecycle({"kind": "deadline", "status": "active", "due_date": "2026-12-02"}, "Asia/Kolkata", now_utc) == "tomorrow"
    assert compute_lifecycle({"kind": "deadline", "status": "active", "due_date": "2026-12-08"}, "Asia/Kolkata", now_utc) == "this_week"
    assert compute_lifecycle({"kind": "deadline", "status": "active", "due_date": "2026-12-10"}, "Asia/Kolkata", now_utc) == "later"
    assert compute_lifecycle({"kind": "deadline", "status": "active", "due_date": None}, "Asia/Kolkata", now_utc) == "undated"

    # Auto-archive rules: past event -> past; old info (>7d) -> past;
    # dated past info (even pinned!) -> past; undated pinned info -> undated until 30d then archive_prompt
    assert compute_lifecycle({"kind": "event", "status": "active", "due_date": "2026-11-30"}, "Asia/Kolkata", now_utc) == "past"
    assert compute_lifecycle({"kind": "info", "status": "pinned", "due_date": "2026-11-30"}, "Asia/Kolkata", now_utc) == "past"
    old_ts = (now_ist - timedelta(days=8)).astimezone(timezone.utc).isoformat()
    very_old_ts = (now_ist - timedelta(days=31)).astimezone(timezone.utc).isoformat()
    assert compute_lifecycle({"kind": "info", "status": "active", "due_date": None, "msg_timestamp": old_ts}, "Asia/Kolkata", now_utc, info_archive_days=7) == "past"
    pinned_lc = compute_lifecycle({"kind": "info", "status": "pinned", "due_date": None, "msg_timestamp": very_old_ts}, "Asia/Kolkata", now_utc, info_archive_days=7)
    assert pinned_lc == "undated"
    assert compute_archive_prompt({"kind": "info", "status": "pinned", "due_date": None, "msg_timestamp": old_ts}, pinned_lc, "Asia/Kolkata", now_utc) is False
    assert compute_archive_prompt({"kind": "info", "status": "pinned", "due_date": None, "msg_timestamp": very_old_ts}, pinned_lc, "Asia/Kolkata", now_utc) is True


def test_sort_order_and_pinned_within_bucket(tmp_path: Path):
    db = Database(tmp_path / "sort.db")
    ist = ZoneInfo("Asia/Kolkata")
    now_ist = datetime(2026, 12, 1, 10, 0, tzinfo=ist)
    now_utc = now_ist.astimezone(timezone.utc)

    db.upsert_update({
        "section": "academic", "kind": "deadline", "subject": "DBMS",
        "title": "Overdue deadline", "summary": "Late", "urgency": 3,
        "due_date": "2026-11-30", "sender_name": "Prof", "primary_msg_id": 1,
        "status": "active", "msg_timestamp": now_utc.isoformat(),
    })
    db.upsert_update({
        "section": "academic", "kind": "deadline", "subject": "Forms",
        "title": "Today normal", "summary": "Due today", "urgency": 3,
        "due_date": "2026-12-01", "due_time": "18:00", "sender_name": "CR", "primary_msg_id": 2,
        "status": "active", "msg_timestamp": now_utc.isoformat(),
    })
    db.upsert_update({
        "section": "academic", "kind": "deadline", "subject": "Jury",
        "title": "Today pinned", "summary": "Pinned in today", "urgency": 4,
        "due_date": "2026-12-01", "due_time": "20:00", "sender_name": "CR", "primary_msg_id": 3,
        "status": "pinned", "msg_timestamp": now_utc.isoformat(),
    })
    db.upsert_update({
        "section": "academic", "kind": "deadline", "subject": "Signals",
        "title": "Tomorrow pinned", "summary": "Pinned in tomorrow", "urgency": 5,
        "due_date": "2026-12-02", "sender_name": "Prof", "primary_msg_id": 4,
        "status": "pinned", "msg_timestamp": now_utc.isoformat(),
    })

    items = db.list_updates(tz_name="Asia/Kolkata", now_utc=now_utc)
    assert [it["title"] for it in items] == [
        "Overdue deadline",
        "Today pinned",
        "Today normal",
        "Tomorrow pinned",
    ]


def test_supersede_soft_delete_and_user_edit_protection(tmp_path: Path):
    db = Database(tmp_path / "supersede.db")
    ist = ZoneInfo("Asia/Kolkata")
    now_utc = datetime(2026, 12, 1, 10, 0, tzinfo=ist).astimezone(timezone.utc)

    row_id = db.upsert_update({
        "section": "academic", "kind": "deadline", "subject": "Jury",
        "title": "Jury on Wednesday", "summary": "Bring boards", "urgency": 4,
        "due_date": "2026-12-02", "due_time": "10:00",
        "sender_name": "Ananya", "primary_msg_id": 500,
        "msg_timestamp": now_utc.isoformat(),
    })

    # Supersede updates existing card and logs history
    updated = db.apply_supersede(
        row_id,
        patch={"title": "Jury moved to Friday 3 PM", "due_date": "2026-12-04", "due_time": "15:00", "urgency": 5},
        source_msg_id=505,
        change_note="Moved from Dec 2 to Friday 3:00 PM",
    )
    assert updated is not None
    assert updated["due_date"] == "2026-12-04"
    assert updated["due_time"] == "15:00"
    assert len(updated["history"]) == 1
    assert 505 in updated["source_msg_ids"]

    # User edits item -> future supersede attaches suggested_change instead of overwriting
    db.edit_update(row_id, {"due_date": "2026-12-05", "title": "My verified Jury date"})
    after_edit = db.apply_supersede(
        row_id,
        patch={"title": "Jury moved again", "due_date": "2026-12-06", "due_time": "11:00"},
        source_msg_id=510,
        change_note="Suggested change to Dec 6",
    )
    assert after_edit["title"] == "My verified Jury date"
    assert after_edit["due_date"] == "2026-12-05"
    assert after_edit["suggested_change"]["due_date"] == "2026-12-06"

    accepted = db.accept_suggested_change(row_id)
    assert accepted["due_date"] == "2026-12-06"
    assert accepted["suggested_change"] is None

    # Soft-delete does not resurrect on re-sync
    assert db.dismiss_update(row_id) is True
    assert db.upsert_update({
        "section": "academic", "kind": "deadline", "subject": "Jury",
        "title": "Jury on Wednesday", "summary": "Bring boards", "urgency": 4,
        "sender_name": "Ananya", "primary_msg_id": 500,
        "msg_timestamp": now_utc.isoformat(),
    }) == 0
    assert len(db.list_updates(include_past=True)) == 0

    # Restore brings it back
    db.restore_update(row_id)
    assert len(db.list_updates(include_past=True)) == 1


def test_v1_database_migration_creates_backup_and_preserves_rows(tmp_path: Path):
    v1_path = tmp_path / "campus_pulse.db"
    conn = sqlite3.connect(str(v1_path))
    conn.executescript(
        """
        CREATE TABLE updates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            section TEXT NOT NULL,
            tag TEXT NOT NULL,
            title TEXT NOT NULL,
            summary TEXT NOT NULL,
            urgency INTEGER NOT NULL DEFAULT 3,
            event_date TEXT,
            sender_name TEXT NOT NULL,
            sender_role TEXT DEFAULT '',
            primary_msg_id INTEGER NOT NULL UNIQUE,
            source_msg_ids TEXT NOT NULL DEFAULT '[]',
            attachment_name TEXT DEFAULT '',
            original_excerpt TEXT NOT NULL DEFAULT '',
            telegram_link TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            is_demo INTEGER NOT NULL DEFAULT 0,
            msg_timestamp TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        INSERT INTO updates (section, tag, title, summary, urgency, event_date, sender_name, primary_msg_id, msg_timestamp, created_at)
        VALUES ('academic', 'JURY', 'Legacy Jury Notice', 'Bring A3 boards', 5, '2026-12-04', 'Ananya', 777, '2026-12-01T10:00:00Z', '2026-12-01T10:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    # Initialize Database -> should back up v1 file and migrate cleanly
    app = create_app(Settings(database_path=v1_path, group_title="Migrated Batch"))
    backups = list(tmp_path.glob("campus_pulse.db.bak-*"))
    assert len(backups) == 1

    client = TestClient(app)
    assert client.get("/api/updates").status_code == 401
    auth_info = client.get("/api/auth/me").json()
    assert auth_info["has_unclaimed_admin"] is True

    claim_res = client.post(
        "/api/auth/claim-admin",
        json={"identifier": "admin@college.edu", "password": "secret123", "display_name": "Pri", "import_env": False},
    )
    assert claim_res.status_code == 200

    res = client.get("/api/updates").json()
    assert res["total"] == 1
    item = res["items"][0]
    assert item["title"] == "Legacy Jury Notice"
    assert item["due_date"] == "2026-12-04"
    assert item["kind"] == "deadline"
    assert item["subject"] == "Jury"

    status_res = client.get("/api/status").json()
    assert status_res["ok"] is True
    assert status_res["timezone"] == "Asia/Kolkata"


def test_round2_kind_verb_migration_and_classification_fixtures(tmp_path: Path):
    # Test prompt contains action-verb rule & 5 few-shot examples + no auto-pin at urgency 5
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
    assert norm[0]["status"] == "active"  # no auto-pin at urgency 5

    # Test one-time migration with dry-run log on existing DB
    db_path = tmp_path / "verb_mig.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE updates (
            id INTEGER PRIMARY KEY AUTOINCREMENT, section TEXT NOT NULL, tag TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'info', subject TEXT, title TEXT NOT NULL,
            summary TEXT NOT NULL, urgency INTEGER NOT NULL DEFAULT 3, event_date TEXT,
            due_date TEXT, due_time TEXT, confidence REAL NOT NULL DEFAULT 1.0,
            supersedes_id INTEGER, sender_name TEXT NOT NULL, sender_role TEXT DEFAULT '',
            primary_msg_id INTEGER NOT NULL UNIQUE, source_msg_ids TEXT NOT NULL DEFAULT '[]',
            attachment_name TEXT DEFAULT '', original_excerpt TEXT NOT NULL DEFAULT '',
            telegram_link TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'active',
            is_demo INTEGER NOT NULL DEFAULT 0, dismissed_at TEXT, edited_by_user INTEGER NOT NULL DEFAULT 0,
            acknowledged_at TEXT, first_seen_at TEXT, last_seen_at TEXT, snoozed_until TEXT,
            history TEXT NOT NULL DEFAULT '[]', suggested_change TEXT,
            msg_timestamp TEXT NOT NULL, created_at TEXT NOT NULL
        );
        INSERT INTO updates (section, tag, kind, title, summary, sender_name, primary_msg_id, msg_timestamp, created_at)
        VALUES
          ('academic', 'JURY', 'info', 'Collect assignments for Jury', 'Bring folders', 'CR', 1, '2026-12-01T05:00:00Z', '2026-12-01T05:00:00Z'),
          ('academic', 'CLASS', 'info', 'Room changed to 204', 'Info only', 'CR', 2, '2026-12-01T05:00:00Z', '2026-12-01T05:00:00Z'),
          ('lost_found', 'FOUND', 'info', 'Collect tiffin box from desk', 'Lost item', 'Student', 3, '2026-12-01T05:00:00Z', '2026-12-01T05:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    db = Database(db_path)
    assert db.get_state("migration_kind_v2_done") == "1"
    dry_log = db.get_state("migration_kind_v2_dry_run_log")
    assert "Collect assignments for Jury" in dry_log

    rows = {r["primary_msg_id"]: r for r in db.list_updates(include_past=True)}
    assert rows[1]["kind"] == "deadline"
    assert rows[2]["kind"] == "info"
    assert rows[3]["kind"] == "info"  # lost_found stays info


def test_round2_urgency_calibration_and_decay():
    ist = ZoneInfo("Asia/Kolkata")
    now_utc = datetime(2026, 12, 1, 10, 0, tzinfo=ist).astimezone(timezone.utc)

    # Undated info capped at 3, never urgent
    eff_info, urg_info = compute_urgency_metrics(
        {"kind": "info", "urgency": 5, "due_date": None}, "undated", "Asia/Kolkata", now_utc
    )
    assert eff_info == 3 and urg_info is False

    # Deadline due within 24h -> urgent
    eff_24h, urg_24h = compute_urgency_metrics(
        {"kind": "deadline", "urgency": 4, "due_date": "2026-12-01", "due_time": "18:00"},
        "today",
        "Asia/Kolkata",
        now_utc,
    )
    assert eff_24h == 5 and urg_24h is True

    # Deadline due > 7 days away -> capped at 3, NOT urgent
    eff_far, urg_far = compute_urgency_metrics(
        {"kind": "deadline", "urgency": 5, "due_date": "2026-12-15", "due_time": "12:00"},
        "later",
        "Asia/Kolkata",
        now_utc,
    )
    assert eff_far == 3 and urg_far is False

    # Overdue by 10 days -> decays (-2) so urgency 5 drops to 3, NOT screaming urgent
    eff_old_od, urg_old_od = compute_urgency_metrics(
        {"kind": "deadline", "urgency": 5, "due_date": "2026-11-20"},
        "overdue",
        "Asia/Kolkata",
        now_utc,
    )
    assert eff_old_od == 3 and urg_old_od is False


def test_round2_calendar_dots_match_active_section_rows(tmp_path: Path):
    db_path = tmp_path / "cal_dots.db"
    app = create_app(Settings(database_path=db_path, group_title="Cal Test"))
    db = Database(db_path)
    ist = ZoneInfo("Asia/Kolkata")
    now_utc = datetime(2026, 12, 1, 10, 0, tzinfo=ist).astimezone(timezone.utc)

    client = TestClient(app)
    reg = client.post(
        "/api/auth/register",
        json={"identifier": "caluser", "password": "secret123", "seed_demo": False},
    )
    assert reg.status_code == 200
    uid = reg.json()["user"]["id"]
    db.upsert_update({
        "section": "academic", "kind": "deadline", "subject": "Jury",
        "title": "Academic Jury", "summary": "Jury", "urgency": 5,
        "due_date": "2026-12-03", "sender_name": "CR", "primary_msg_id": 11,
        "msg_timestamp": now_utc.isoformat(),
    }, user_id=uid)
    db.upsert_update({
        "section": "events", "kind": "event", "subject": "Events",
        "title": "Sports League", "summary": "Sports", "urgency": 3,
        "due_date": "2026-12-08", "sender_name": "Club", "primary_msg_id": 12,
        "msg_timestamp": now_utc.isoformat(),
    }, user_id=uid)

    for sec in ["academic", "events", "lost_found", "all"]:
        cnt = client.get("/api/counts", params={"section": sec}).json()
        for d in cnt["date_meta"].keys():
            rows = client.get("/api/updates", params={"section": sec, "date": d}).json()
            assert rows["total"] >= 1
    assert "2026-12-08" not in client.get("/api/counts", params={"section": "academic"}).json()["date_meta"]
    assert "2026-12-03" not in client.get("/api/counts", params={"section": "events"}).json()["date_meta"]


def test_part_b_freshest_overdue_first_and_bulk_dismiss_undo(tmp_path: Path):
    db_path = tmp_path / "partb_overdue.db"
    app = create_app(Settings(database_path=db_path, group_title="Part B Test"))
    db = Database(db_path)
    ist = ZoneInfo("Asia/Kolkata")
    now_utc = datetime(2026, 12, 1, 10, 0, tzinfo=ist).astimezone(timezone.utc)

    client = TestClient(app)
    uid = client.post(
        "/api/auth/register",
        json={"identifier": "partb", "password": "secret123", "seed_demo": False},
    ).json()["user"]["id"]

    db.upsert_update({
        "section": "academic", "kind": "deadline", "subject": "Old",
        "title": "Very old overdue", "summary": "Old", "urgency": 5,
        "due_date": "2026-11-10", "sender_name": "Prof", "primary_msg_id": 601,
        "msg_timestamp": now_utc.isoformat(),
    }, user_id=uid)
    db.upsert_update({
        "section": "academic", "kind": "deadline", "subject": "Mid",
        "title": "Mid overdue", "summary": "Mid", "urgency": 4,
        "due_date": "2026-11-28", "sender_name": "CR", "primary_msg_id": 602,
        "msg_timestamp": now_utc.isoformat(),
    }, user_id=uid)
    db.upsert_update({
        "section": "academic", "kind": "deadline", "subject": "Fresh",
        "title": "Freshest overdue", "summary": "Fresh", "urgency": 5,
        "due_date": "2026-11-30", "sender_name": "CR", "primary_msg_id": 603,
        "msg_timestamp": now_utc.isoformat(),
    }, user_id=uid)

    items = db.list_updates(tz_name="Asia/Kolkata", now_utc=now_utc, user_id=uid)
    assert [it["title"] for it in items] == [
        "Freshest overdue",
        "Mid overdue",
        "Very old overdue",
    ]

    # Bulk dismiss 14d+ overdue via API + Undo via restore-many
    res = client.post("/api/updates/dismiss-old-overdue", params={"section": "academic", "days": 14}).json()
    assert res["count"] == 1
    assert len(res["cleared_ids"]) == 1

    remaining = client.get("/api/updates", params={"section": "academic"}).json()["items"]
    assert [r["title"] for r in remaining] == ["Freshest overdue", "Mid overdue"]

    client.post("/api/updates/restore-many", json={"ids": res["cleared_ids"]})
    restored = client.get("/api/updates", params={"section": "academic"}).json()["items"]
    assert len(restored) == 3


def test_part_b_personal_todo_and_manual_reorder(tmp_path: Path):
    db_path = tmp_path / "partb_personal.db"
    app = create_app(Settings(database_path=db_path, group_title="Personal Test"))
    client = TestClient(app)
    client.post(
        "/api/auth/register",
        json={"identifier": "personaluser", "password": "secret123", "seed_demo": False},
    )

    r1 = client.post("/api/updates/personal", json={"title": "Print Jury boards", "due_date": "2026-12-03", "due_time": "18:00"}).json()
    r2 = client.post("/api/updates/personal", json={"title": "Buy foam board", "due_date": "2026-12-03", "due_time": "17:00"}).json()
    assert r1["item"]["is_personal"] is True
    assert r1["item"]["edited_by_user"] is True
    assert r1["item"]["primary_msg_id"] < 0

    # Reorder r1 before r2 within the same bucket
    client.post("/api/updates/reorder", json={"ordered_ids": [r1["item"]["id"], r2["item"]["id"]]})
    items = client.get("/api/updates", params={"section": "academic"}).json()["items"]
    personal_titles = [it["title"] for it in items if it.get("is_personal")]
    assert personal_titles == ["Print Jury boards", "Buy foam board"]


def test_multi_user_isolation_and_multi_group_byok(tmp_path: Path):
    db_path = tmp_path / "multiuser.db"
    app = create_app(Settings(database_path=db_path, app_encryption_key="test-secret-passphrase"))
    db = Database(db_path)

    alice_client = TestClient(app)
    bob_client = TestClient(app)

    alice_reg = alice_client.post(
        "/api/auth/register",
        json={"identifier": "alice", "password": "alice-pass-1", "display_name": "Alice", "seed_demo": False},
    )
    bob_reg = bob_client.post(
        "/api/auth/register",
        json={"identifier": "bob", "password": "bob-pass-1", "display_name": "Bob", "seed_demo": False},
    )
    assert alice_reg.status_code == 200 and bob_reg.status_code == 200
    alice_id = alice_reg.json()["user"]["id"]
    bob_id = bob_reg.json()["user"]["id"]

    # BYOK Gemini key stays encrypted and masked in API responses
    g_res = alice_client.put("/api/connections/gemini", json={"api_key": "AIzaSyTestSecretKey9876"})
    assert g_res.status_code == 200
    assert g_res.json()["gemini_key_hint"] == "AIza••••876"
    status_alice = alice_client.get("/api/status").json()
    assert status_alice["gemini_configured"] is True
    assert "AIzaSyTestSecretKey9876" not in str(status_alice)
    assert bob_client.get("/api/status").json()["gemini_configured"] is False

    # Alice monitors 2 separate groups; both can use primary_msg_id=10 without collision
    saved_groups = alice_client.put(
        "/api/groups",
        json={
            "groups": [
                {"chat_id": "-100111", "title": "Studio A", "enabled": True},
                {"chat_id": "-100222", "title": "Robotics Club", "enabled": True},
            ]
        },
    ).json()["groups"]
    assert len(saved_groups) == 2
    g1_id, g2_id = saved_groups[0]["id"], saved_groups[1]["id"]

    now_iso = datetime.now(timezone.utc).isoformat()
    db.upsert_update({
        "section": "academic", "kind": "deadline", "subject": "Studio",
        "title": "Studio A Board Crit", "summary": "Studio", "urgency": 4,
        "due_date": "2026-12-03", "sender_name": "CR", "primary_msg_id": 10,
        "msg_timestamp": now_iso,
    }, user_id=alice_id, group_id=g1_id, group_title="Studio A")
    db.upsert_update({
        "section": "events", "kind": "event", "subject": "Robotics",
        "title": "Robotics Meetup", "summary": "Bot", "urgency": 3,
        "due_date": "2026-12-04", "sender_name": "Lead", "primary_msg_id": 10,
        "msg_timestamp": now_iso,
    }, user_id=alice_id, group_id=g2_id, group_title="Robotics Club")

    bob_todo = bob_client.post(
        "/api/updates/personal",
        json={"title": "Bob private task", "due_date": "2026-12-03"},
    ).json()["item"]

    # Unified feed + group filter
    all_alice = alice_client.get("/api/updates").json()["items"]
    assert {it["title"] for it in all_alice} == {"Studio A Board Crit", "Robotics Meetup"}
    only_g2 = alice_client.get("/api/updates", params={"group_id": g2_id}).json()["items"]
    assert [it["title"] for it in only_g2] == ["Robotics Meetup"]

    # Strict cross-user isolation: Alice cannot see or mutate Bob's task
    assert alice_client.patch(f"/api/updates/{bob_todo['id']}", json={"status": "done"}).status_code == 404
    assert alice_client.delete(f"/api/updates/{bob_todo['id']}").status_code == 404
    assert len(bob_client.get("/api/updates").json()["items"]) == 1


def test_password_management_forgot_reset_recovery_and_admin_controls(tmp_path: Path):
    from backend.app.security import hash_token
    from backend.scripts.reset_password import (
        issue_reset_token_for_identifier,
        set_password_for_identifier,
    )

    db_path = tmp_path / "pwd_mgmt.db"
    app = create_app(Settings(database_path=db_path, app_encryption_key="test-key"))
    db = Database(db_path)

    admin_client = TestClient(app)
    bob_client = TestClient(app)
    bob_second_session = TestClient(app)
    anon_client = TestClient(app)

    # First user on fresh DB becomes admin; second user is standard non-admin
    reg_admin = admin_client.post(
        "/api/auth/register",
        json={"identifier": "admin@campus.edu", "password": "admin-pass-1", "display_name": "Admin"},
    )
    assert reg_admin.status_code == 200
    assert reg_admin.json()["user"]["is_admin"] is True

    reg_bob = bob_client.post(
        "/api/auth/register",
        json={"identifier": "bob@campus.edu", "password": "bob-pass-1", "display_name": "Bob"},
    )
    assert reg_bob.status_code == 200
    assert reg_bob.json()["user"]["is_admin"] is False
    bob_id = reg_bob.json()["user"]["id"]

    # Bob signs in on a second device/session
    assert bob_second_session.post(
        "/api/auth/login",
        json={"identifier": "bob@campus.edu", "password": "bob-pass-1"},
    ).status_code == 200

    # Non-admin & unauthenticated are blocked from admin password management
    assert anon_client.get("/api/admin/password-resets").status_code == 401
    assert bob_client.get("/api/admin/password-resets").status_code == 403
    assert bob_client.post(f"/api/admin/users/{bob_id}/reset-token").status_code == 403

    # Authenticated change-password validates current password and revokes other sessions
    bad_change = bob_client.post(
        "/api/auth/change-password",
        json={"current_password": "wrong-password", "new_password": "bob-pass-2"},
    )
    assert bad_change.status_code == 400

    good_change = bob_client.post(
        "/api/auth/change-password",
        json={"current_password": "bob-pass-1", "new_password": "bob-pass-2"},
    )
    assert good_change.status_code == 200
    assert bob_client.get("/api/auth/me").json()["authenticated"] is True
    assert bob_second_session.get("/api/status").status_code == 401

    # Bob generates a personal recovery key, then resets via recovery key (case/dash insensitive)
    rk_res = bob_client.post("/api/auth/recovery-key")
    assert rk_res.status_code == 200
    recovery_key = rk_res.json()["recovery_key"]
    assert bob_client.get("/api/auth/me").json()["user"]["has_recovery_key"] is True

    reset_with_rk = anon_client.post(
        "/api/auth/reset-password",
        json={
            "identifier": "bob@campus.edu",
            "code": recovery_key.lower().replace("-", " "),
            "new_password": "bob-pass-3",
        },
    )
    assert reset_with_rk.status_code == 200
    # Existing session invalidated & recovery key is single-use
    assert bob_client.get("/api/status").status_code == 401
    replay_rk = anon_client.post(
        "/api/auth/reset-password",
        json={"identifier": "bob@campus.edu", "code": recovery_key, "new_password": "bob-pass-4"},
    )
    assert replay_rk.status_code == 400

    # Anti-enumeration on forgot-password for unknown vs existing identifiers
    fp_unknown = anon_client.post("/api/auth/forgot-password", json={"identifier": "nobody@campus.edu"})
    fp_bob = anon_client.post(
        "/api/auth/forgot-password",
        json={"identifier": "bob@campus.edu", "note": "Locked out after browser reset"},
    )
    assert fp_unknown.status_code == 200 and fp_bob.status_code == 200
    assert fp_unknown.json() == fp_bob.json()
    assert "reset_token" not in fp_bob.text

    # Admin sees pending request and non-sensitive user summaries
    admin_list = admin_client.get("/api/admin/password-resets").json()
    assert len(admin_list["requests"]) == 1
    assert admin_list["requests"][0]["identifier"] == "bob@campus.edu"
    assert "password_hash" not in str(admin_list)

    # Admin issues a single-use reset token -> status moves to 'issued'
    tok_res = admin_client.post(f"/api/admin/users/{bob_id}/reset-token")
    assert tok_res.status_code == 200
    issued_token = tok_res.json()["reset_token"]
    assert admin_client.get("/api/admin/password-resets").json()["requests"][0]["status"] == "issued"

    # Expired token cannot be consumed
    expired_hash = hash_token("expired-test-token")
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO password_reset_tokens (user_id, token_hash, issued_by_user_id, created_at, expires_at)
            VALUES (?, ?, 1, '2020-01-01T00:00:00+00:00', '2020-01-01T00:30:00+00:00')
            """,
            (bob_id, expired_hash),
        )
    assert anon_client.post(
        "/api/auth/reset-password",
        json={"identifier": "bob@campus.edu", "code": "expired-test-token", "new_password": "bob-pass-x"},
    ).status_code == 400

    # Valid admin-issued token works once, completes request, and logs Bob in with new password
    reset_ok = anon_client.post(
        "/api/auth/reset-password",
        json={"identifier": "bob@campus.edu", "code": issued_token, "new_password": "bob-pass-5"},
    )
    assert reset_ok.status_code == 200
    assert admin_client.get("/api/admin/password-resets").json()["requests"] == []
    assert bob_client.post(
        "/api/auth/login",
        json={"identifier": "bob@campus.edu", "password": "bob-pass-5"},
    ).status_code == 200

    # Excess failed guesses burn active token and trigger rate limiting (429)
    tok2 = admin_client.post(f"/api/admin/users/{bob_id}/reset-token").json()["reset_token"]
    for i in range(5):
        r = anon_client.post(
            "/api/auth/reset-password",
            json={"identifier": "bob@campus.edu", "code": f"wrong-code-{i}", "new_password": "bob-pass-6"},
        )
        assert r.status_code == 400
    # 6th attempt from same client/target is rate-limited AND token was burned after 5 failed attempts
    assert anon_client.post(
        "/api/auth/reset-password",
        json={"identifier": "bob@campus.edu", "code": tok2, "new_password": "bob-pass-6"},
    ).status_code == 429
    assert db.consume_password_reset_token(bob_id, hash_token(tok2)) is False

    # Dismissing a pending request clears it from open list
    anon_client.post("/api/auth/forgot-password", json={"identifier": "bob@campus.edu"})
    open_reqs = admin_client.get("/api/admin/password-resets").json()["requests"]
    assert len(open_reqs) == 1
    assert admin_client.post(f"/api/admin/password-resets/{open_reqs[0]['id']}/dismiss").status_code == 200
    assert admin_client.get("/api/admin/password-resets").json()["requests"] == []

    # CLI recovery helpers work for local server admin recovery
    cli_tok = issue_reset_token_for_identifier(db, "admin@campus.edu")
    assert cli_tok is not None
    assert db.consume_password_reset_token(1, hash_token(cli_tok)) is True
    assert set_password_for_identifier(db, "admin@campus.edu", "admin-pass-2") is True
    assert admin_client.get("/api/status").status_code == 401
    assert admin_client.post(
        "/api/auth/login",
        json={"identifier": "admin@campus.edu", "password": "admin-pass-2"},
    ).status_code == 200


def test_v2_users_table_migrates_recovery_columns_without_data_loss(tmp_path: Path):
    from backend.app.security import hash_password

    v2_path = tmp_path / "v2_users.db"
    conn = sqlite3.connect(str(v2_path))
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            identifier TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            password_hash TEXT NOT NULL DEFAULT '',
            is_admin INTEGER NOT NULL DEFAULT 0,
            needs_claim INTEGER NOT NULL DEFAULT 0,
            timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
            info_archive_days INTEGER NOT NULL DEFAULT 7,
            gemini_daily_limit INTEGER NOT NULL DEFAULT 250,
            telegram_api_id INTEGER,
            telegram_api_hash_enc TEXT NOT NULL DEFAULT '',
            telegram_session_string_enc TEXT NOT NULL DEFAULT '',
            telegram_phone_hint TEXT NOT NULL DEFAULT '',
            telegram_display_name TEXT NOT NULL DEFAULT '',
            gemini_api_key_enc TEXT NOT NULL DEFAULT '',
            gemini_key_hint TEXT NOT NULL DEFAULT '',
            group_title TEXT NOT NULL DEFAULT 'Workspace',
            created_at TEXT NOT NULL
        );
        CREATE TABLE updates (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL DEFAULT 1,
            group_id INTEGER, group_title TEXT NOT NULL DEFAULT '',
            section TEXT NOT NULL, tag TEXT NOT NULL DEFAULT 'INFO',
            kind TEXT NOT NULL DEFAULT 'info', subject TEXT, title TEXT NOT NULL,
            summary TEXT NOT NULL, urgency INTEGER NOT NULL DEFAULT 3, event_date TEXT,
            due_date TEXT, due_time TEXT, confidence REAL NOT NULL DEFAULT 1.0,
            supersedes_id INTEGER, sender_name TEXT NOT NULL, sender_role TEXT DEFAULT '',
            primary_msg_id INTEGER NOT NULL, source_msg_ids TEXT NOT NULL DEFAULT '[]',
            attachment_name TEXT DEFAULT '', original_excerpt TEXT NOT NULL DEFAULT '',
            telegram_link TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'active',
            is_demo INTEGER NOT NULL DEFAULT 0, is_personal INTEGER NOT NULL DEFAULT 0,
            manual_order INTEGER, dismissed_at TEXT, edited_by_user INTEGER NOT NULL DEFAULT 0,
            acknowledged_at TEXT, first_seen_at TEXT, last_seen_at TEXT, snoozed_until TEXT,
            history TEXT NOT NULL DEFAULT '[]', suggested_change TEXT,
            msg_timestamp TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX idx_updates_user_group_msg ON updates(user_id, COALESCE(group_id, 0), primary_msg_id);
        """
    )
    conn.execute(
        """
        INSERT INTO users (id, identifier, display_name, password_hash, is_admin, needs_claim, created_at)
        VALUES (1, 'existing@campus.edu', 'Existing Admin', ?, 1, 0, '2026-12-01T00:00:00Z')
        """,
        (hash_password("oldpass123"),),
    )
    conn.commit()
    conn.close()

    migrated = Database(v2_path)
    user = migrated.get_user_by_identifier("existing@campus.edu")
    assert user is not None
    assert user["recovery_key_hash"] == ""
    assert migrated.list_password_reset_requests() == []


def test_session_token_30_day_expiry_and_sliding_renewal(tmp_path: Path):
    db_path = tmp_path / "sessions_30d.db"
    app = create_app(Settings(database_path=db_path, app_encryption_key="test-key"))
    db = Database(db_path)
    client = TestClient(app)

    reg = client.post(
        "/api/auth/register",
        json={"identifier": "student@campus.edu", "password": "password123"},
    )
    assert reg.status_code == 200
    cookie_header = reg.headers.get("set-cookie", "")
    assert "Max-Age=2592000" in cookie_header
    assert "expires=" in cookie_header.lower()
    assert "HttpOnly" in cookie_header

    with db.connect() as conn:
        row = conn.execute("SELECT id, expires_at FROM user_sessions LIMIT 1").fetchone()
    assert row is not None
    exp_dt = datetime.fromisoformat(row["expires_at"])
    remaining = exp_dt - datetime.now(timezone.utc)
    assert timedelta(days=29, hours=23) <= remaining <= timedelta(days=30, minutes=1)

    # Fresh session does not rewrite Set-Cookie unnecessarily
    me_fresh = client.get("/api/auth/me")
    assert me_fresh.status_code == 200 and me_fresh.json()["authenticated"] is True
    assert "set-cookie" not in me_fresh.headers

    # Simulate 5 days elapsed (25 days remaining) -> sliding renewal pushes back to ~30 days
    older_exp = (datetime.now(timezone.utc) + timedelta(days=25)).isoformat()
    with db.connect() as conn:
        conn.execute("UPDATE user_sessions SET expires_at = ? WHERE id = ?", (older_exp, row["id"]))

    me_renewed = client.get("/api/auth/me")
    assert me_renewed.status_code == 200 and me_renewed.json()["authenticated"] is True
    assert "Max-Age=2592000" in me_renewed.headers.get("set-cookie", "")
    with db.connect() as conn:
        refreshed_row = conn.execute("SELECT expires_at FROM user_sessions WHERE id = ?", (row["id"],)).fetchone()
    assert refreshed_row is not None
    assert datetime.fromisoformat(refreshed_row["expires_at"]) - datetime.now(timezone.utc) >= timedelta(days=29, hours=23)

    # Expired session (> 30 days) is rejected and cleaned up
    expired_iso = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    with db.connect() as conn:
        conn.execute("UPDATE user_sessions SET expires_at = ? WHERE id = ?", (expired_iso, row["id"]))

    assert client.get("/api/auth/me").json()["authenticated"] is False
    assert client.get("/api/status").status_code == 401
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM user_sessions WHERE id = ?", (row["id"],)).fetchone()[0] == 0
