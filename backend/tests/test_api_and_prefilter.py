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
