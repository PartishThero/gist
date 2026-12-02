"""FastAPI backend for Gist multi-user BYOK Telegram planner (PostgreSQL + Supabase)."""

from __future__ import annotations

import asyncio
import contextvars
import ipaddress
import json
import logging
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from datetime import date as dt_date
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .auth import SupabaseJWTVerifier, delete_supabase_auth_user, get_current_user
from .config import PROJECT_ROOT, Settings, get_settings, validate_production_settings
from .database import Database
from .security import SecretBox, mask_secret
from .telegram_sync import (
    list_telegram_dialogs,
    revoke_telegram_session,
    start_telegram_login,
    verify_telegram_login,
)

logger = logging.getLogger(__name__)
_request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

_VALID_REQ_ID_RE = re.compile(r"^[A-Za-z0-9._-]{4,64}$")
_HH_MM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")

_STATUS_ERROR_CODES: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    413: "payload_too_large",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
    502: "upstream_error",
    503: "service_unavailable",
    504: "request_timeout",
}


class _PayloadTooLargeError(Exception):
    """Internal signal raised while streaming request chunks beyond byte limit."""


def _error_code_for_status(status_code: int) -> str:
    return _STATUS_ERROR_CODES.get(status_code, "request_error")


def _request_id_from_request(request: Request) -> str:
    rid = getattr(request.state, "request_id", None)
    if isinstance(rid, str) and rid:
        return rid
    ctx_rid = _request_id_ctx.get("-")
    if ctx_rid and ctx_rid != "-":
        return ctx_rid
    return uuid.uuid4().hex


def _error_json(
    status_code: int,
    message: str,
    request_id: str,
    *,
    error: str | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    merged_headers = dict(headers or {})
    merged_headers["X-Request-ID"] = request_id
    return JSONResponse(
        status_code=status_code,
        content={
            "error": error or _error_code_for_status(status_code),
            "message": message,
            "detail": message,
            "request_id": request_id,
        },
        headers=merged_headers,
    )


def _has_path_traversal(raw_path: bytes, path: str) -> bool:
    raw_lower = raw_path.lower()
    if b"%2e%2e" in raw_lower or b".." in raw_lower.split(b"/"):
        return True
    decoded = unquote(path or "")
    return ".." in decoded.split("/")


class RequestHardeningMiddleware:
    """ASGI middleware enforcing request IDs, traversal blocking, size limits, timeouts, and PII-free logs."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_body_bytes: int,
        timeout_seconds: float,
    ) -> None:
        self.app = app
        self.max_body_bytes = max(1024, int(max_body_bytes))
        self.timeout_seconds = max(0.1, float(timeout_seconds))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        started_at = time.monotonic()
        raw_headers = dict(scope.get("headers") or [])
        incoming_rid = raw_headers.get(b"x-request-id", b"").decode("ascii", errors="ignore").strip()
        request_id = incoming_rid if _VALID_REQ_ID_RE.fullmatch(incoming_rid) else uuid.uuid4().hex

        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        ctx_token = _request_id_ctx.set(request_id)

        response_started = False
        status_code = 500
        method = str(scope.get("method") or "GET")
        path = str(scope.get("path") or "/")

        async def send_wrapped(message: Message) -> None:
            nonlocal response_started, status_code
            if message.get("type") == "http.response.start":
                response_started = True
                status_code = int(message.get("status", 200))
                hdrs = [(k, v) for k, v in (message.get("headers") or []) if k.lower() != b"x-request-id"]
                hdrs.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": hdrs}
            await send(message)

        try:
            raw_path = scope.get("raw_path") or b""
            if _has_path_traversal(raw_path, path):
                resp = _error_json(404, "Not found", request_id)
                await resp(scope, receive, send_wrapped)
                return

            content_len_raw = raw_headers.get(b"content-length")
            if content_len_raw is not None:
                try:
                    content_len = int(content_len_raw.decode("ascii").strip())
                except Exception:
                    resp = _error_json(400, "Invalid Content-Length header", request_id)
                    await resp(scope, receive, send_wrapped)
                    return
                if content_len < 0:
                    resp = _error_json(400, "Invalid Content-Length header", request_id)
                    await resp(scope, receive, send_wrapped)
                    return
                if content_len > self.max_body_bytes:
                    resp = _error_json(
                        413,
                        f"Request body exceeds limit of {self.max_body_bytes} bytes",
                        request_id,
                    )
                    await resp(scope, receive, send_wrapped)
                    return

            buffered_chunks: list[bytes] = []
            bytes_seen = 0

            async def _read_bounded_body() -> bool:
                nonlocal bytes_seen
                while True:
                    msg = await receive()
                    msg_type = msg.get("type")
                    if msg_type == "http.request":
                        chunk = msg.get("body") or b""
                        bytes_seen += len(chunk)
                        if bytes_seen > self.max_body_bytes:
                            raise _PayloadTooLargeError()
                        if chunk:
                            buffered_chunks.append(chunk)
                        if not msg.get("more_body", False):
                            return True
                    elif msg_type == "http.disconnect":
                        return False

            body_payload: bytes | None = None
            delivered = False

            async def replay_receive() -> Message:
                nonlocal delivered
                if not delivered and body_payload is not None:
                    delivered = True
                    return {"type": "http.request", "body": body_payload, "more_body": False}
                return await receive()

            async def _run_bounded_request() -> None:
                nonlocal body_payload
                if method not in ("GET", "HEAD", "OPTIONS"):
                    await _read_bounded_body()
                    body_payload = b"".join(buffered_chunks)
                app_receive = replay_receive if body_payload is not None else receive
                await self.app(scope, app_receive, send_wrapped)

            try:
                await asyncio.wait_for(_run_bounded_request(), timeout=self.timeout_seconds)
            except _PayloadTooLargeError:
                if not response_started:
                    resp = _error_json(
                        413,
                        f"Request body exceeds limit of {self.max_body_bytes} bytes",
                        request_id,
                    )
                    await resp(scope, receive, send_wrapped)
            except asyncio.TimeoutError:
                logger.warning(
                    json.dumps(
                        {
                            "event": "http_timeout",
                            "request_id": request_id,
                            "method": method,
                            "path": path,
                        }
                    )
                )
                if not response_started:
                    resp = _error_json(504, "Request timed out", request_id)
                    await resp(scope, receive, send_wrapped)
        finally:
            duration_ms = round((time.monotonic() - started_at) * 1000.0, 2)
            logger.info(
                json.dumps(
                    {
                        "event": "http_request",
                        "request_id": request_id,
                        "method": method,
                        "path": path,
                        "status": status_code,
                        "duration_ms": duration_ms,
                    }
                )
            )
            _request_id_ctx.reset(ctx_token)


def _strip_input(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


def _validate_non_blank_when_present(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        cleaned = value.strip()
        if value and not cleaned:
            raise ValueError("Value must not be whitespace-only")
        return cleaned
    return value


def _parse_strict_date_or_none(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("due_date must be a YYYY-MM-DD string or null")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("due_date cannot be blank; pass null to clear")
    try:
        dt_date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError("due_date must be a valid YYYY-MM-DD date") from exc
    return cleaned


def _parse_strict_time_or_none(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("due_time must be an HH:MM string or null")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("due_time cannot be blank; pass null to clear")
    if not _HH_MM_RE.fullmatch(cleaned):
        raise ValueError("due_time must be formatted as 24-hour HH:MM")
    return cleaned


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GeminiKeyPayload(_StrictModel):
    api_key: str = Field(min_length=10, max_length=256)

    @field_validator("api_key", mode="before")
    @classmethod
    def _strip_key(cls, v: Any) -> Any:
        return _strip_input(v)


class TelegramStartPayload(_StrictModel):
    api_id: int = Field(ge=1, le=2_147_483_647)
    api_hash: str = Field(min_length=8, max_length=128)
    phone: str = Field(min_length=6, max_length=32)

    @field_validator("api_hash", "phone", mode="before")
    @classmethod
    def _strip_fields(cls, v: Any) -> Any:
        return _strip_input(v)


class TelegramVerifyPayload(_StrictModel):
    flow_id: str = Field(min_length=8, max_length=128)
    code: str = Field(default="", max_length=32)
    password: str = Field(default="", max_length=256)

    @field_validator("flow_id", "code", mode="before")
    @classmethod
    def _strip_fields(cls, v: Any) -> Any:
        return _strip_input(v)

    @field_validator("flow_id")
    @classmethod
    def _validate_flow_uuid(cls, v: str) -> str:
        try:
            return str(uuid.UUID(v))
        except ValueError as exc:
            raise ValueError("Invalid flow_id UUID") from exc


class MonitoredGroupInput(_StrictModel):
    chat_id: str = Field(min_length=1, max_length=128)
    title: str = Field(default="", max_length=120)
    enabled: bool = True

    @field_validator("chat_id", "title", mode="before")
    @classmethod
    def _strip_fields(cls, v: Any) -> Any:
        return _strip_input(v)


class SaveGroupsPayload(_StrictModel):
    groups: list[MonitoredGroupInput] = Field(default_factory=list, max_length=200)


class ManualGroupPayload(_StrictModel):
    chat_id: str = Field(min_length=1, max_length=128)
    title: str = Field(default="", max_length=120)

    @field_validator("chat_id", "title", mode="before")
    @classmethod
    def _strip_fields(cls, v: Any) -> Any:
        return _strip_input(v)


class UpdatePatchPayload(_StrictModel):
    status: Literal["active", "done", "pinned"] | None = None
    title: str | None = Field(default=None, min_length=1, max_length=240)
    summary: str | None = Field(default=None, max_length=2000)
    due_date: str | None = None
    due_time: str | None = None
    section: Literal["academic", "events", "lost_found"] | None = None
    kind: Literal["deadline", "event", "info"] | None = None
    subject: str | None = Field(default=None, min_length=1, max_length=80)

    @field_validator("title", "subject", mode="before")
    @classmethod
    def _strip_text_fields(cls, v: Any) -> Any:
        return _strip_input(v)

    @field_validator("summary", mode="before")
    @classmethod
    def _strip_summary(cls, v: Any) -> Any:
        return _validate_non_blank_when_present(v)

    @field_validator("status", "title", "summary", "section", "kind")
    @classmethod
    def _reject_explicit_null_required_cols(cls, v: Any) -> Any:
        if v is None:
            raise ValueError("Field cannot be null")
        return v

    @field_validator("due_date", mode="before")
    @classmethod
    def _validate_due_date(cls, v: Any) -> str | None:
        return _parse_strict_date_or_none(v)

    @field_validator("due_time", mode="before")
    @classmethod
    def _validate_due_time(cls, v: Any) -> str | None:
        return _parse_strict_time_or_none(v)


class RestoreManyPayload(_StrictModel):
    ids: list[str] = Field(min_length=1, max_length=200)


class PersonalTodoPayload(_StrictModel):
    title: str = Field(min_length=1, max_length=240)
    due_date: str | None = None
    due_time: str | None = None
    section: Literal["academic", "events", "lost_found"] = "academic"
    subject: str | None = Field(default="Personal", min_length=1, max_length=80)

    @field_validator("title", "subject", mode="before")
    @classmethod
    def _strip_fields(cls, v: Any) -> Any:
        return _strip_input(v)

    @field_validator("due_date", mode="before")
    @classmethod
    def _validate_due_date(cls, v: Any) -> str | None:
        return _parse_strict_date_or_none(v)

    @field_validator("due_time", mode="before")
    @classmethod
    def _validate_due_time(cls, v: Any) -> str | None:
        return _parse_strict_time_or_none(v)


class ReorderPayload(_StrictModel):
    ordered_ids: list[str] = Field(min_length=1, max_length=200)


def _mask_phone(phone: str) -> str:
    cleaned = phone.strip()
    if len(cleaned) <= 5:
        return "••••"
    return f"{cleaned[:4]}••••{cleaned[-3:]}"


def _parse_uuid_or_404(raw: str, detail: str = "Not found") -> str:
    try:
        return str(uuid.UUID(str(raw).strip()))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=detail) from exc


def _parse_optional_uuid(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = str(raw).strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail="group_id must not be blank")
    try:
        return str(uuid.UUID(cleaned))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid UUID parameter") from exc


def _clean_query_text(
    raw: str | None,
    *,
    field_name: str,
    max_length: int = 200,
    allowed_values: set[str] | None = None,
) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail=f"{field_name} must not be blank")
    if len(cleaned) > max_length:
        raise HTTPException(status_code=422, detail=f"{field_name} exceeds maximum length of {max_length}")
    if allowed_values is not None and cleaned not in allowed_values:
        raise HTTPException(status_code=422, detail=f"Invalid {field_name} value")
    return cleaned


def _clean_date_query(raw: str | None) -> str | None:
    cleaned = _clean_query_text(raw, field_name="date", max_length=20)
    if cleaned is None:
        return None
    if cleaned == "undated":
        return "undated"
    try:
        dt_date.fromisoformat(cleaned)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="date must be 'undated' or YYYY-MM-DD") from exc
    return cleaned


def _clean_subject_query(raw: list[str] | None) -> list[str] | None:
    if raw is None:
        return None
    cleaned_list: list[str] = []
    for item in raw:
        cleaned = _clean_query_text(item, field_name="subject", max_length=100)
        if cleaned is not None:
            cleaned_list.append(cleaned)
    return cleaned_list


def _compile_trusted_proxies(
    entries: list[str],
) -> tuple[bool, list[ipaddress.IPv4Network | ipaddress.IPv6Network]]:
    trust_all = False
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for entry in entries:
        cleaned = entry.strip()
        if not cleaned:
            continue
        if cleaned == "*":
            trust_all = True
            continue
        try:
            networks.append(ipaddress.ip_network(cleaned, strict=False))
        except ValueError:
            logger.warning("Ignoring invalid TRUSTED_PROXIES entry")
    return trust_all, networks


def _is_trusted_ip(
    candidate: str,
    trust_all: bool,
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    if trust_all:
        return True
    try:
        addr = ipaddress.ip_address(candidate)
    except ValueError:
        return False
    return any(addr in net for net in networks)


def _extract_client_ip(request: Request, trusted_proxies: list[str]) -> str:
    peer = (request.client.host if request.client and request.client.host else "unknown").strip()
    trust_all, networks = _compile_trusted_proxies(trusted_proxies)
    if not (trust_all or networks) or not _is_trusted_ip(peer, trust_all, networks):
        return peer

    xff = request.headers.get("x-forwarded-for", "")
    if not xff.strip():
        return peer

    hops = [part.strip() for part in xff.split(",") if part.strip()]
    for hop in reversed(hops):
        try:
            ipaddress.ip_address(hop)
        except ValueError:
            continue
        if not _is_trusted_ip(hop, trust_all, networks):
            return hop
    return hops[0] if hops else peer


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Create the FastAPI application with zero DB/network side effects at import time."""
    settings = settings_override or get_settings()
    db = Database(
        settings.database_url_backend,
        min_size=settings.db_pool_min,
        max_size=settings.db_pool_max,
    )
    secret_box = SecretBox(
        env_key=settings.app_encryption_key,
        old_env_key=settings.app_encryption_key_old,
    )
    jwt_verifier = SupabaseJWTVerifier(
        supabase_url=settings.supabase_url,
        jwt_secret=settings.supabase_jwt_secret,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if settings.is_production:
            validate_production_settings(settings)
            SecretBox(
                env_key=settings.app_encryption_key,
                old_env_key=settings.app_encryption_key_old,
                require_key=True,
                strict_fernet=True,
            )
        if settings.database_url_backend:
            db.open()
            if settings.is_production:
                try:
                    ok = await asyncio.to_thread(db.ping, 3000)
                except Exception as exc:
                    db.close()
                    raise RuntimeError("Production database health check failed during startup.") from exc
                if not ok:
                    db.close()
                    raise RuntimeError("Production database health check failed during startup.")
        try:
            yield
        finally:
            db.close()

    app = FastAPI(title="Gist API", version="4.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.db = db
    app.state.secret_box = secret_box
    app.state.jwt_verifier = jwt_verifier

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
        rid = _request_id_from_request(request)
        msg = str(exc.detail) if exc.detail else "Request failed"
        hdrs = {str(k): str(v) for k, v in (exc.headers or {}).items()}
        return _error_json(exc.status_code, msg, rid, headers=hdrs)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        rid = _request_id_from_request(request)
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(p) for p in (first.get("loc") or []) if p != "body")
        raw_msg = str(first.get("msg") or "Invalid request parameters")
        msg = f"{loc}: {raw_msg}" if loc else raw_msg
        return _error_json(422, msg, rid, error="validation_error")

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        rid = _request_id_from_request(request)
        logger.error("Unhandled request exception (%s) request_id=%s", type(exc).__name__, rid)
        return _error_json(500, "An internal server error occurred", rid, error="internal_error")

    app.add_middleware(
        RequestHardeningMiddleware,
        max_body_bytes=settings.max_request_body_bytes,
        timeout_seconds=settings.request_timeout_seconds,
    )

    explicit_origins = [o for o in settings.allowed_origins if o and o != "*"]
    if explicit_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=explicit_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type"],
        )

    def _get_or_create_profile(user: dict[str, Any]) -> dict[str, Any]:
        uid = str(uuid.UUID(str(user["id"])))
        return db.ensure_profile(
            uid,
            email=str(user.get("email") or ""),
            display_name=str(user.get("display_name") or ""),
            timezone_name=settings.timezone,
            group_title=settings.group_title,
        )

    def _enforce_rate_limit(request: Request, *, user_id: str, action: str) -> None:
        user_limit, window_s = settings.rate_limits.get(action, (60, 60))
        ip_limit, ip_window_s = settings.rate_limits.get(
            f"{action}_ip",
            (user_limit * 2, window_s),
        )
        client_ip = _extract_client_ip(request, settings.trusted_proxies)

        user_ok, user_retry = db.check_rate_limit(
            f"rl:{action}:user:{user_id}",
            limit=user_limit,
            window_seconds=window_s,
        )
        if not user_ok:
            raise HTTPException(
                status_code=429,
                detail="Too many requests. Please try again shortly.",
                headers={"Retry-After": str(user_retry)},
            )

        ip_ok, ip_retry = db.check_rate_limit(
            f"rl:{action}:ip:{client_ip}",
            limit=ip_limit,
            window_seconds=ip_window_s,
        )
        if not ip_ok:
            raise HTTPException(
                status_code=429,
                detail="Too many requests. Please try again shortly.",
                headers={"Retry-After": str(ip_retry)},
            )

    # ------------------------------------------------------------------
    # Health Route
    # ------------------------------------------------------------------

    @app.get("/api/health")
    async def health() -> JSONResponse:
        if not settings.database_url_backend:
            return JSONResponse({"ok": False, "db": "unconfigured"}, status_code=503)
        try:
            ok = await asyncio.to_thread(db.ping, 2000)
        except Exception:
            logger.warning("Health check DB ping failed")
            return JSONResponse({"ok": False, "db": "unavailable"}, status_code=503)
        if not ok:
            return JSONResponse({"ok": False, "db": "unavailable"}, status_code=503)
        return JSONResponse({"ok": True, "db": "ok"}, status_code=200)

    # ------------------------------------------------------------------
    # BYOK Connections & Monitored Groups Routes
    # ------------------------------------------------------------------

    @app.put("/api/connections/gemini")
    def save_gemini_key(
        payload: GeminiKeyPayload,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        cleaned = payload.api_key.strip()
        hint = mask_secret(cleaned)
        db.update_user_gemini_key(
            profile["id"],
            secret_box.encrypt(cleaned),
            hint,
            status="active",
        )
        return {"ok": True, "gemini_configured": True, "gemini_key_hint": hint}

    @app.delete("/api/connections/gemini")
    def remove_gemini_key(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        db.update_user_gemini_key(profile["id"], "", "", status="unset")
        return {"ok": True, "gemini_configured": False, "gemini_key_hint": ""}

    @app.post("/api/connections/telegram/start")
    async def telegram_connect_start(
        payload: TelegramStartPayload,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = await asyncio.to_thread(_get_or_create_profile, user)
        await asyncio.to_thread(
            _enforce_rate_limit,
            request,
            user_id=profile["id"],
            action="telegram_start",
        )
        try:
            phone_code_hash, temp_session = await start_telegram_login(
                api_id=payload.api_id,
                api_hash=payload.api_hash.strip(),
                phone=payload.phone.strip(),
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Telegram error ({type(exc).__name__})",
            ) from exc

        flow_id = await asyncio.to_thread(
            db.create_telegram_flow,
            profile["id"],
            payload.phone.strip(),
            payload.api_id,
            secret_box.encrypt(payload.api_hash.strip()),
            phone_code_hash,
            secret_box.encrypt(temp_session),
        )
        return {"ok": True, "flow_id": flow_id, "step": "awaiting_code"}

    @app.post("/api/connections/telegram/verify")
    async def telegram_connect_verify(
        payload: TelegramVerifyPayload,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = await asyncio.to_thread(_get_or_create_profile, user)
        uid = profile["id"]
        await asyncio.to_thread(
            _enforce_rate_limit,
            request,
            user_id=uid,
            action="telegram_verify",
        )
        flow = await asyncio.to_thread(db.get_telegram_flow, payload.flow_id, uid)
        if not flow:
            raise HTTPException(
                status_code=404,
                detail="Login session expired. Start Telegram connect again.",
            )

        api_hash = secret_box.decrypt(flow["api_hash_enc"])
        temp_session = secret_box.decrypt(flow["temp_session_enc"])

        try:
            res = await verify_telegram_login(
                api_id=int(flow["api_id"]),
                api_hash=api_hash,
                phone=flow["phone"],
                phone_code_hash=flow["phone_code_hash"],
                temp_session=temp_session,
                code=payload.code,
                password=payload.password,
                step=flow["step"],
            )
        except RuntimeError as exc:
            await asyncio.to_thread(db.delete_telegram_flow, flow["flow_id"], uid)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            await asyncio.to_thread(db.delete_telegram_flow, flow["flow_id"], uid)
            raise HTTPException(
                status_code=502,
                detail=f"Telegram verification failed ({type(exc).__name__})",
            ) from exc

        if res["status"] == "password_required":
            await asyncio.to_thread(
                db.update_telegram_flow_step,
                flow["flow_id"],
                uid,
                "awaiting_password",
                secret_box.encrypt(res["temp_session"]),
            )
            return {"ok": True, "status": "password_required", "flow_id": flow["flow_id"]}

        await asyncio.to_thread(
            db.update_user_telegram,
            uid,
            int(flow["api_id"]),
            flow["api_hash_enc"],
            secret_box.encrypt(res["session_string"]),
            _mask_phone(flow["phone"]),
            res["display_name"],
            status="active",
        )
        await asyncio.to_thread(db.delete_telegram_flow, flow["flow_id"], uid)
        return {
            "ok": True,
            "status": "connected",
            "telegram_phone_hint": _mask_phone(flow["phone"]),
            "telegram_display_name": res["display_name"],
        }

    async def _revoke_user_telegram(uid: str) -> None:
        if not secret_box.is_configured:
            return
        try:
            tg_conn = await asyncio.to_thread(db.get_telegram_connection, uid)
        except Exception:
            return
        api_id = tg_conn.get("telegram_api_id")
        api_hash = secret_box.decrypt(tg_conn.get("telegram_api_hash_enc", ""))
        session_str = secret_box.decrypt(tg_conn.get("telegram_session_string_enc", ""))
        if api_id and api_hash and session_str:
            await revoke_telegram_session(int(api_id), api_hash, session_str)

    @app.get("/api/me/export")
    def export_my_data(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        return db.get_user_export(profile["id"])

    @app.delete("/api/me")
    async def delete_my_account(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        uid = str(uuid.UUID(str(user["id"])))
        await asyncio.to_thread(
            _enforce_rate_limit,
            request,
            user_id=uid,
            action="delete_me",
        )
        if not settings.supabase_url or not settings.supabase_service_role_key:
            raise HTTPException(status_code=503, detail="Account deletion is not configured")
        await _revoke_user_telegram(uid)
        await asyncio.to_thread(db.delete_user_data, uid)
        try:
            await delete_supabase_auth_user(
                supabase_url=settings.supabase_url,
                service_role_key=settings.supabase_service_role_key,
                user_id=uid,
                async_http_client=getattr(app.state, "auth_admin_http_client", None),
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"ok": True, "deleted": True}

    @app.post("/api/connections/telegram/disconnect")
    async def telegram_disconnect(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = await asyncio.to_thread(_get_or_create_profile, user)
        uid = profile["id"]
        await asyncio.to_thread(_enforce_rate_limit, request, user_id=uid, action="write")
        await _revoke_user_telegram(uid)
        await asyncio.to_thread(db.update_user_telegram, uid, None, "", "", "", "", status="disconnected")
        return {"ok": True}

    @app.get("/api/connections/telegram/dialogs")
    async def get_telegram_dialogs(
        limit: int = Query(default=200, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = await asyncio.to_thread(_get_or_create_profile, user)
        uid = profile["id"]
        tg_conn = await asyncio.to_thread(db.get_telegram_connection, uid)
        api_id = tg_conn.get("telegram_api_id")
        api_hash = secret_box.decrypt(tg_conn.get("telegram_api_hash_enc", ""))
        session_str = secret_box.decrypt(tg_conn.get("telegram_session_string_enc", ""))
        if not api_id or not api_hash or not session_str:
            raise HTTPException(status_code=400, detail="Connect your Telegram account first.")

        try:
            dialogs = await list_telegram_dialogs(int(api_id), api_hash, session_str)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Could not fetch groups ({type(exc).__name__})",
            ) from exc

        groups = await asyncio.to_thread(db.list_monitored_groups, uid)
        monitored_enabled = {g["chat_id"]: g["enabled"] for g in groups}
        for d in dialogs:
            d["is_monitored"] = bool(monitored_enabled.get(d["chat_id"], False))
        sliced = dialogs[offset : offset + limit]
        return {"dialogs": sliced, "total": len(dialogs)}

    @app.get("/api/groups")
    def list_groups(
        limit: int = Query(default=200, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        return {"groups": db.list_monitored_groups(user_id=profile["id"], limit=limit, offset=offset)}

    @app.put("/api/groups")
    def save_groups(
        payload: SaveGroupsPayload,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        groups = db.save_monitored_groups(
            user_id=profile["id"],
            groups=[g.model_dump() for g in payload.groups],
        )
        return {"ok": True, "groups": groups}

    @app.post("/api/groups/manual")
    def add_manual_group(
        payload: ManualGroupPayload,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        grp = db.add_manual_group(
            user_id=profile["id"],
            chat_id=payload.chat_id,
            title=payload.title,
        )
        return {"ok": True, "group": grp}

    # ------------------------------------------------------------------
    # User-Isolated Planner API Routes & Bootstrap
    # ------------------------------------------------------------------

    @app.get("/api/bootstrap")
    def bootstrap(
        section: str | None = Query(default=None),
        status: str | None = Query(default=None),
        kind: str | None = Query(default=None),
        subject: list[str] | None = Query(default=None),
        tag: str | None = Query(default=None),
        date: str | None = Query(default=None),
        q: str | None = Query(default=None),
        search: str | None = Query(default=None),
        urgency_min: int | None = Query(default=None, ge=1, le=5),
        min_urgency: int | None = Query(default=None, ge=1, le=5),
        has_attachment: bool | None = Query(default=None),
        sender: str | None = Query(default=None),
        group_id: str | None = Query(default=None),
        include_past: bool = Query(default=True),
        limit: int = Query(default=200, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        cleaned_section = _clean_query_text(
            section, field_name="section", allowed_values={"all", "academic", "events", "lost_found"}
        )
        cleaned_status = _clean_query_text(
            status, field_name="status", allowed_values={"all", "active", "done", "pinned"}
        )
        cleaned_kind = _clean_query_text(
            kind, field_name="kind", allowed_values={"all", "deadline", "event", "info"}
        )
        cleaned_subjects = _clean_subject_query(subject)
        cleaned_tag = _clean_query_text(tag, field_name="tag", max_length=60)
        cleaned_date = _clean_date_query(date)
        raw_q = q if q is not None else search
        cleaned_search = _clean_query_text(raw_q, field_name="q", max_length=200)
        cleaned_sender = _clean_query_text(sender, field_name="sender", max_length=120)
        gid = _parse_optional_uuid(group_id)

        return db.get_bootstrap_payload(
            user_id=profile["id"],
            section=cleaned_section,
            status=cleaned_status,
            kind=cleaned_kind,
            subject=cleaned_subjects,
            tag=cleaned_tag,
            event_date=cleaned_date,
            search=cleaned_search,
            min_urgency=urgency_min if urgency_min is not None else min_urgency,
            has_attachment=has_attachment,
            sender=cleaned_sender,
            group_id=gid,
            include_past=include_past,
            default_timezone=settings.timezone,
            default_info_archive_days=settings.info_archive_days,
            default_gemini_daily_limit=settings.gemini_daily_limit,
            gemini_model=settings.gemini_model,
            batch_interval_minutes=settings.batch_interval_minutes,
            batch_max_messages=settings.batch_max_messages,
            limit=limit,
            offset=offset,
        )

    @app.get("/api/status")
    def status_route(user: dict[str, Any] = Depends(get_current_user)) -> dict:
        profile = _get_or_create_profile(user)
        return db.get_status_payload(
            user_id=profile["id"],
            default_timezone=settings.timezone,
            default_info_archive_days=settings.info_archive_days,
            default_gemini_daily_limit=settings.gemini_daily_limit,
            gemini_model=settings.gemini_model,
            batch_interval_minutes=settings.batch_interval_minutes,
            batch_max_messages=settings.batch_max_messages,
        )

    @app.get("/api/counts")
    def counts(
        section: str | None = Query(default=None),
        group_id: str | None = Query(default=None),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        cleaned_section = _clean_query_text(
            section, field_name="section", allowed_values={"all", "academic", "events", "lost_found"}
        )
        gid = _parse_optional_uuid(group_id)
        tz_name = profile.get("timezone") or settings.timezone
        info_days = int(profile.get("info_archive_days") or settings.info_archive_days)
        return db.get_counts(
            user_id=profile["id"],
            section=cleaned_section,
            group_id=gid,
            tz_name=tz_name,
            info_archive_days=info_days,
        )

    @app.get("/api/updates")
    def list_updates(
        section: str | None = Query(default=None),
        status: str | None = Query(default=None),
        kind: str | None = Query(default=None),
        subject: list[str] | None = Query(default=None),
        tag: str | None = Query(default=None),
        date: str | None = Query(default=None),
        q: str | None = Query(default=None),
        search: str | None = Query(default=None),
        urgency_min: int | None = Query(default=None, ge=1, le=5),
        min_urgency: int | None = Query(default=None, ge=1, le=5),
        has_attachment: bool | None = Query(default=None),
        sender: str | None = Query(default=None),
        group_id: str | None = Query(default=None),
        include_past: bool = Query(default=False),
        limit: int = Query(default=200, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        cleaned_section = _clean_query_text(
            section, field_name="section", allowed_values={"all", "academic", "events", "lost_found"}
        )
        cleaned_status = _clean_query_text(
            status, field_name="status", allowed_values={"all", "active", "done", "pinned"}
        )
        cleaned_kind = _clean_query_text(
            kind, field_name="kind", allowed_values={"all", "deadline", "event", "info"}
        )
        cleaned_subjects = _clean_subject_query(subject)
        cleaned_tag = _clean_query_text(tag, field_name="tag", max_length=60)
        cleaned_date = _clean_date_query(date)
        raw_q = q if q is not None else search
        cleaned_search = _clean_query_text(raw_q, field_name="q", max_length=200)
        cleaned_sender = _clean_query_text(sender, field_name="sender", max_length=120)
        gid = _parse_optional_uuid(group_id)

        tz_name = profile.get("timezone") or settings.timezone
        info_days = int(profile.get("info_archive_days") or settings.info_archive_days)
        items, total = db.list_updates_paginated(
            user_id=profile["id"],
            section=cleaned_section,
            status=cleaned_status,
            kind=cleaned_kind,
            subject=cleaned_subjects,
            tag=cleaned_tag,
            event_date=cleaned_date,
            search=cleaned_search,
            min_urgency=urgency_min if urgency_min is not None else min_urgency,
            has_attachment=has_attachment,
            sender=cleaned_sender,
            group_id=gid,
            include_past=include_past,
            tz_name=tz_name,
            info_archive_days=info_days,
            limit=limit,
            offset=offset,
        )
        return {"items": items, "total": total}

    @app.patch("/api/updates/{update_id}")
    def patch_update(
        update_id: str,
        payload: UpdatePatchPayload,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        uid = profile["id"]
        _enforce_rate_limit(request, user_id=uid, action="write")
        target_id = _parse_uuid_or_404(update_id, "Update not found")

        existing = db.get_update(target_id, user_id=uid)
        if existing is None:
            raise HTTPException(status_code=404, detail="Update not found")

        data = payload.model_dump(exclude_unset=True)
        if not data:
            raise HTTPException(status_code=400, detail="No fields to update")

        status_val = data.pop("status", None)
        updated = existing
        if data:
            edited = db.edit_update(target_id, data, user_id=uid)
            if edited is not None:
                updated = edited
        if status_val is not None:
            if status_val == "active":
                db.unacknowledge_update(target_id, user_id=uid)
            status_updated = db.update_status(target_id, status_val, user_id=uid)
            if status_updated is not None:
                updated = status_updated

        return {"item": updated}

    @app.post("/api/updates/{update_id}/acknowledge")
    def acknowledge_update(
        update_id: str,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        target_id = _parse_uuid_or_404(update_id, "Update not found")
        updated = db.acknowledge_update(target_id, user_id=profile["id"])
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/{update_id}/restore")
    def restore_update(
        update_id: str,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        target_id = _parse_uuid_or_404(update_id, "Update not found")
        restored = db.restore_update(target_id, user_id=profile["id"])
        if not restored:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": restored}

    @app.post("/api/updates/{update_id}/accept-suggestion")
    def accept_suggestion(
        update_id: str,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        target_id = _parse_uuid_or_404(update_id, "Update not found")
        updated = db.accept_suggested_change(target_id, user_id=profile["id"])
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/{update_id}/ignore-suggestion")
    def ignore_suggestion(
        update_id: str,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        target_id = _parse_uuid_or_404(update_id, "Update not found")
        updated = db.ignore_suggested_change(target_id, user_id=profile["id"])
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/{update_id}/keep-pinned")
    def keep_pinned(
        update_id: str,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        target_id = _parse_uuid_or_404(update_id, "Update not found")
        updated = db.snooze_archive_prompt(target_id, days=30, user_id=profile["id"])
        if not updated:
            raise HTTPException(status_code=404, detail="Update not found")
        return {"item": updated}

    @app.post("/api/updates/clear-past")
    def clear_past_updates(
        request: Request,
        section: str | None = Query(default=None),
        group_id: str | None = Query(default=None),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        cleaned_section = _clean_query_text(
            section, field_name="section", allowed_values={"all", "academic", "events", "lost_found"}
        )
        gid = _parse_optional_uuid(group_id)
        tz_name = profile.get("timezone") or settings.timezone
        info_days = int(profile.get("info_archive_days") or settings.info_archive_days)
        cleared_ids = db.clear_past(
            user_id=profile["id"],
            section=cleaned_section,
            group_id=gid,
            tz_name=tz_name,
            info_archive_days=info_days,
        )
        return {"ok": True, "cleared_ids": cleared_ids, "count": len(cleared_ids)}

    @app.post("/api/updates/dismiss-old-overdue")
    def dismiss_old_overdue_updates(
        request: Request,
        section: str | None = Query(default=None),
        group_id: str | None = Query(default=None),
        days: int = Query(default=14, ge=1, le=365),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        cleaned_section = _clean_query_text(
            section, field_name="section", allowed_values={"all", "academic", "events", "lost_found"}
        )
        gid = _parse_optional_uuid(group_id)
        tz_name = profile.get("timezone") or settings.timezone
        info_days = int(profile.get("info_archive_days") or settings.info_archive_days)
        cleared_ids = db.dismiss_old_overdue(
            user_id=profile["id"],
            section=cleaned_section,
            group_id=gid,
            min_days=days,
            tz_name=tz_name,
            info_archive_days=info_days,
        )
        return {"ok": True, "cleared_ids": cleared_ids, "count": len(cleared_ids)}

    @app.post("/api/updates/personal")
    def create_personal_todo(
        payload: PersonalTodoPayload,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        uid = profile["id"]
        _enforce_rate_limit(request, user_id=uid, action="write")
        tz_name = profile.get("timezone") or settings.timezone
        info_days = int(profile.get("info_archive_days") or settings.info_archive_days)
        item = db.create_personal_todo(
            title=payload.title,
            due_date=payload.due_date,
            due_time=payload.due_time,
            section=payload.section,
            subject=payload.subject,
            user_id=uid,
        )
        enriched = [
            it
            for it in db.list_updates(
                user_id=uid,
                include_past=True,
                tz_name=tz_name,
                info_archive_days=info_days,
            )
            if it["id"] == item["id"]
        ]
        return {"ok": True, "item": enriched[0] if enriched else item}

    @app.post("/api/updates/reorder")
    def reorder_updates(
        payload: ReorderPayload,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        valid_ids = [_parse_uuid_or_404(item_id, "Update not found") for item_id in payload.ordered_ids]
        updated = db.reorder_bucket(valid_ids, user_id=profile["id"])
        return {"ok": True, "updated": updated}

    @app.post("/api/updates/restore-many")
    def restore_many_updates(
        payload: RestoreManyPayload,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        valid_ids = [_parse_uuid_or_404(item_id, "Update not found") for item_id in payload.ids]
        restored = db.restore_many(valid_ids, user_id=profile["id"])
        return {"ok": True, "restored": restored}

    @app.post("/api/seen")
    def mark_seen(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        ts = db.mark_seen(user_id=profile["id"])
        return {"ok": True, "last_visit_at": ts}

    @app.delete("/api/updates/{update_id}")
    def dismiss_single_update(
        update_id: str,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = _get_or_create_profile(user)
        _enforce_rate_limit(request, user_id=profile["id"], action="write")
        target_id = _parse_uuid_or_404(update_id, "Update not found")
        if not db.dismiss_update(target_id, user_id=profile["id"]):
            raise HTTPException(status_code=404, detail="Update not found")
        return {"ok": True, "dismissed_id": target_id}

    async def _dispatch_github_sync_workflow() -> bool:
        if not settings.github_dispatch_token or not settings.github_repo:
            return False
        endpoint = (
            f"https://api.github.com/repos/{settings.github_repo.strip('/')}"
            "/actions/workflows/sync.yml/dispatches"
        )
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {settings.github_dispatch_token}",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        try:
            inject_client = getattr(app.state, "github_dispatch_http_client", None)
            if inject_client is not None:
                resp = await inject_client.post(endpoint, headers=headers, json={"ref": "main"}, timeout=4.0)
            else:
                async with httpx.AsyncClient(timeout=4.0) as client:
                    resp = await client.post(endpoint, headers=headers, json={"ref": "main"})
            if resp.status_code in (200, 201, 204):
                return True
            logger.warning("GitHub workflow_dispatch returned HTTP %s", resp.status_code)
            return False
        except Exception as exc:
            logger.warning("GitHub workflow_dispatch failed: %s", type(exc).__name__)
            return False

    @app.post("/api/sync")
    async def trigger_sync(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict:
        profile = await asyncio.to_thread(_get_or_create_profile, user)
        uid = profile["id"]
        await asyncio.to_thread(_enforce_rate_limit, request, user_id=uid, action="sync")
        job, created = await asyncio.to_thread(db.enqueue_sync_job, uid)
        dispatched = False
        if job.get("status") == "queued":
            dispatched = await _dispatch_github_sync_workflow()
        return {
            "ok": True,
            "job": job,
            "status": job.get("status", "queued"),
            "created": created,
            "dispatched": dispatched,
        }

    # Unknown /api/* routes always return JSON 404 (never SPA HTML)
    @app.api_route("/api", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
    @app.api_route("/api/{full_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
    def api_not_found(full_path: str = "") -> JSONResponse:
        raise HTTPException(status_code=404, detail="API route not found")

    # Local dev SPA serving only (production hosts frontend separately)
    dist_dir = Path(settings.frontend_dist_dir) if settings.frontend_dist_dir else (PROJECT_ROOT / "frontend" / "dist")
    if not settings.is_production and not os.getenv("VERCEL") and dist_dir.exists():
        resolved_dist = dist_dir.resolve()
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            decoded = unquote(full_path or "")
            if decoded == "api" or decoded.startswith("api/"):
                raise HTTPException(status_code=404, detail="API route not found")
            parts = [p for p in decoded.replace("\\", "/").split("/") if p]
            if any(p in ("..", ".") or p.startswith(".") for p in parts):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (dist_dir / decoded).resolve()
            if not candidate.is_relative_to(resolved_dist):
                raise HTTPException(status_code=404, detail="Not found")
            if decoded and candidate.exists() and candidate.is_file():
                return FileResponse(str(candidate))
            # Non-existent file extensions (e.g. missing .js/.css/.map/.txt) return 404 rather than HTML
            if parts and "." in parts[-1]:
                raise HTTPException(status_code=404, detail="Not found")
            return FileResponse(str(dist_dir / "index.html"))

    return app


app = create_app()
