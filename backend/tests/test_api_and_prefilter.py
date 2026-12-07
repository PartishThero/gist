from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.gemini_extractor import (
    BatchExtractionResult,
    ExtractedUpdate,
    extract_updates_from_batch,
    normalize_extracted_updates,
)
from backend.app.main import create_app
from backend.app.prefilter import RawMessage, format_batch_for_llm, is_noise_message, strip_pii


def test_prefilter_drops_noise_and_keeps_signals_and_redacts_pii() -> None:
    noise_msg = RawMessage(
        msg_id=1,
        sender_name="Rahul",
        sender_username="rahul",
        sender_role="",
        text="ok noted 👍",
        timestamp_iso="2026-12-01T08:00:00Z",
    )
    assert is_noise_message(noise_msg) is True

    service_msg = RawMessage(
        msg_id=2,
        sender_name="System",
        sender_username="",
        sender_role="",
        text="pinned a message",
        timestamp_iso="2026-12-01T08:00:00Z",
        is_service=True,
    )
    assert is_noise_message(service_msg) is True

    urgent_msg = RawMessage(
        msg_id=3,
        sender_name="CR",
        sender_username="cr_handle",
        sender_role="CR",
        text="Jury @3",
        timestamp_iso="2026-12-01T08:01:00Z",
    )
    assert is_noise_message(urgent_msg) is False

    attachment_msg = RawMessage(
        msg_id=4,
        sender_name="Student",
        sender_username="",
        sender_role="",
        text="",
        timestamp_iso="2026-12-01T08:02:00Z",
        attachment_name="Final_Jury_Schedule.pdf",
        attachment_type="application/pdf",
    )
    assert is_noise_message(attachment_msg) is False

    scrubbed = strip_pii("Mail me at prof@campus.edu or call 9876543210")
    assert "prof@campus.edu" not in scrubbed
    assert "[email-redacted]" in scrubbed

    batch = [
        RawMessage(
            msg_id=10,
            sender_name="CR",
            sender_username="",
            sender_role="CR",
            text="Previous batch message",
            timestamp_iso="2026-12-01T08:00:00Z",
            is_context_only=True,
        ),
        urgent_msg,
    ]
    prompt_text = format_batch_for_llm(batch)
    assert "[CONTEXT ONLY" in prompt_text
    assert "[#3" in prompt_text or "#3" in prompt_text


def test_normalize_extracted_updates_enforces_overlap_guard() -> None:
    msgs = [
        RawMessage(
            msg_id=10,
            sender_name="CR",
            sender_username="",
            sender_role="CR",
            text="Old overlap msg",
            timestamp_iso="2026-12-01T08:00:00Z",
            is_context_only=True,
        ),
        RawMessage(
            msg_id=11,
            sender_name="Prof",
            sender_username="",
            sender_role="Prof",
            text="Submit A3 jury sheets by 2pm tomorrow",
            timestamp_iso="2026-12-01T09:00:00Z",
            is_context_only=False,
        ),
    ]
    result = BatchExtractionResult(
        updates=[
            ExtractedUpdate(
                section="academic",
                kind="info",
                subject="Misc",
                tag="PROF",
                title="Should be dropped overlap item",
                summary="References context-only message",
                urgency=2,
                primary_msg_id=10,
                source_msg_ids=[10],
            ),
            ExtractedUpdate(
                section="academic",
                kind="deadline",
                subject="Jury",
                tag="JURY",
                title="Submit A3 jury sheets",
                summary="Bring sheets by 2pm tomorrow",
                urgency=5,
                due_date="2026-12-02",
                due_time="14:00",
                confidence=0.95,
                primary_msg_id=11,
                source_msg_ids=[10, 11],
            ),
        ]
    )

    normalized = normalize_extracted_updates(result, msgs, group_id="-100123456")
    assert len(normalized) == 1
    assert normalized[0]["title"] == "Submit A3 jury sheets"
    assert normalized[0]["primary_msg_id"] == 11
    assert normalized[0]["is_demo"] is False
    assert normalized[0]["telegram_link"].startswith("https://t.me/c/123456/11")


def test_extract_updates_from_batch_invalid_key_raises_400_on_sync(monkeypatch) -> None:
    async def _fake_sync(**kwargs):
        from backend.app.gemini_extractor import InvalidGeminiKeyError

        raise InvalidGeminiKeyError("Gemini API key was rejected.")

    monkeypatch.setattr("backend.app.main.sync_stateless_groups", _fake_sync)

    app = create_app(Settings())
    client = TestClient(app)

    res = client.post(
        "/api/sync",
        json={
            "api_id": 12345,
            "api_hash": "hash1234",
            "session_string": "valid-session-string-12345",
            "gemini_api_key": "bad-key-value",
            "groups": [{"chat_id": "-1001", "title": "Studio", "enabled": True}],
            "open_items": [],
            "timezone": "Asia/Kolkata",
        },
    )
    assert res.status_code == 400
    assert "Gemini API key" in res.json()["detail"]


def test_extract_updates_from_batch_rejects_bad_gemini_key_directly(monkeypatch) -> None:
    import asyncio
    from backend.app.gemini_extractor import InvalidGeminiKeyError

    monkeypatch.setattr("backend.app.gemini_extractor.genai.Client", lambda **kw: object())

    def _boom(*args, **kwargs):
        raise RuntimeError("401 API_KEY_INVALID: API key not valid")

    monkeypatch.setattr("backend.app.gemini_extractor._call_gemini_with_model", _boom)

    msgs = [
        RawMessage(
            msg_id=20,
            sender_name="CR",
            sender_username="",
            sender_role="CR",
            text="Quiz Friday at 10am",
            timestamp_iso="2026-12-01T08:00:00Z",
        )
    ]

    try:
        asyncio.run(
            extract_updates_from_batch(
                msgs,
                Settings(gemini_api_key="bad-key"),
            )
        )
        raise AssertionError("Expected InvalidGeminiKeyError")
    except InvalidGeminiKeyError as exc:
        assert "rejected" in str(exc).lower()


def test_stateless_endpoints_health_telegram_auth_dialogs_and_sync(monkeypatch) -> None:
    monkeypatch.setattr(
        "backend.app.main.start_telegram_login",
        AsyncMock(return_value=("hash-abc", "temp-session-1")),
    )
    monkeypatch.setattr(
        "backend.app.main.verify_telegram_login",
        AsyncMock(
            side_effect=[
                {"status": "password_required", "temp_session": "temp-session-2"},
                {
                    "status": "connected",
                    "session_string": "final-session-xyz",
                    "display_name": "Partish",
                },
            ]
        ),
    )
    monkeypatch.setattr(
        "backend.app.main.list_telegram_dialogs",
        AsyncMock(
            return_value=[
                {
                    "chat_id": "-100999",
                    "title": "FOD Batch 2026",
                    "username": "@fod2026",
                    "kind": "group",
                    "unread_count": 3,
                }
            ]
        ),
    )

    app = create_app(Settings())
    client = TestClient(app)

    assert client.get("/api/health").json() == {"ok": True}

    start_res = client.post(
        "/api/telegram/start",
        json={"api_id": 12345, "api_hash": "hash1234", "phone": "+919876543210"},
    )
    assert start_res.status_code == 200
    assert start_res.json() == {
        "ok": True,
        "phone_code_hash": "hash-abc",
        "temp_session": "temp-session-1",
        "step": "awaiting_code",
    }

    verify_step1 = client.post(
        "/api/telegram/verify",
        json={
            "api_id": 12345,
            "api_hash": "hash1234",
            "phone": "+919876543210",
            "phone_code_hash": "hash-abc",
            "temp_session": "temp-session-1",
            "code": "12345",
            "step": "awaiting_code",
        },
    )
    assert verify_step1.status_code == 200
    assert verify_step1.json()["status"] == "password_required"

    verify_step2 = client.post(
        "/api/telegram/verify",
        json={
            "api_id": 12345,
            "api_hash": "hash1234",
            "phone": "+919876543210",
            "phone_code_hash": "hash-abc",
            "temp_session": "temp-session-2",
            "password": "2fa-secret",
            "step": "awaiting_password",
        },
    )
    assert verify_step2.status_code == 200
    assert verify_step2.json()["status"] == "connected"
    assert verify_step2.json()["session_string"] == "final-session-xyz"

    dialogs_res = client.post(
        "/api/telegram/dialogs",
        json={
            "api_id": 12345,
            "api_hash": "hash1234",
            "session_string": "final-session-xyz",
        },
    )
    assert dialogs_res.status_code == 200
    assert dialogs_res.json()["dialogs"][0]["chat_id"] == "-100999"


def test_sync_stateless_groups_maps_supersede_alias_and_advances_cursor(monkeypatch) -> None:
    sender = SimpleNamespace(first_name="Ananya", last_name="", title="", username="ananya_cr")

    async def _fake_get_sender():
        return sender

    fake_msg = SimpleNamespace(
        id=205,
        message="Jury shifted to 4pm today in room 302",
        date=datetime(2026, 12, 7, 8, 30, tzinfo=timezone.utc),
        sender_id=42,
        get_sender=_fake_get_sender,
        document=None,
        photo=None,
        reactions=None,
        reply_to=None,
    )

    class _FakeClient:
        async def is_user_authorized(self) -> bool:
            return True

        async def get_entity(self, target):
            return SimpleNamespace(id=-100999, title="FOD Batch 2026", username="fod2026")

        async def iter_messages(self, entity, min_id=0, limit=30):
            yield fake_msg

    @asynccontextmanager
    async def _fake_client_cm(*args, **kwargs):
        yield _FakeClient()

    async def _fake_extract(batch, group_settings, open_items=None):
        assert len(open_items) == 1
        assert open_items[0]["id"] == 1
        return (
            [
                {
                    "section": "academic",
                    "kind": "deadline",
                    "subject": "Jury",
                    "tag": "JURY",
                    "title": "Jury moved to 4pm",
                    "summary": "Room 302",
                    "urgency": 5,
                    "due_date": "2026-12-07",
                    "due_time": "16:00",
                    "confidence": 0.96,
                    "updates_item_id": 1,
                    "change_note": "Shifted to 4pm",
                    "sender_name": "Ananya",
                    "sender_role": "",
                    "primary_msg_id": 205,
                    "source_msg_ids": [205],
                    "attachment_name": "",
                    "original_excerpt": fake_msg.message,
                    "telegram_link": "",
                    "msg_timestamp": "2026-12-07T08:30:00+00:00",
                }
            ],
            "gemini-2.5-flash",
        )

    monkeypatch.setattr("backend.app.telegram_sync._telegram_client", _fake_client_cm)
    monkeypatch.setattr("backend.app.telegram_sync.extract_updates_from_batch", _fake_extract)

    app = create_app(Settings())
    client = TestClient(app)

    res = client.post(
        "/api/sync",
        json={
            "api_id": 12345,
            "api_hash": "hash1234",
            "session_string": "final-session-xyz",
            "gemini_api_key": "AIzaFakeKey123",
            "groups": [
                {
                    "chat_id": "-100999",
                    "title": "",
                    "enabled": True,
                    "last_msg_id": 200,
                    "last_batch_tail": [],
                },
                {
                    "chat_id": "-100888",
                    "title": "Disabled Club",
                    "enabled": False,
                    "last_msg_id": 50,
                },
            ],
            "open_items": [
                {
                    "id": "local-uuid-77",
                    "kind": "deadline",
                    "subject": "Jury",
                    "due_date": "2026-12-07",
                    "due_time": "14:00",
                    "title": "Studio Jury",
                }
            ],
            "timezone": "Asia/Kolkata",
        },
    )

    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["groups_synced"] == 1
    assert body["messages_fetched"] == 1
    assert body["items"][0]["supersedes_local_id"] == "local-uuid-77"
    assert body["group_cursors"]["-100999"]["last_msg_id"] == 205
    assert body["group_cursors"]["-100999"]["title"] == "FOD Batch 2026"
