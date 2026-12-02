"""Supabase JWT verification (JWKS + optional legacy HS256) and Auth Admin helpers."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any

import httpx
import jwt
from fastapi import HTTPException, Request

logger = logging.getLogger(__name__)

CONSTANT_AUTH_ERROR = "Invalid or expired authentication credentials"
ASYMMETRIC_ALGS = {"ES256", "ES384", "RS256", "EdDSA"}


class AuthError(Exception):
    """Raised whenever Bearer JWT validation fails (never exposes failure reason)."""


class SupabaseJWTVerifier:
    """Stateless verifier for Supabase Auth access tokens using cached JWKS."""

    def __init__(
        self,
        *,
        supabase_url: str = "",
        jwt_secret: str = "",
        jwks_ttl_seconds: float = 300.0,
        http_client: httpx.Client | None = None,
    ):
        self.supabase_url = (supabase_url or "").strip().rstrip("/")
        self.jwt_secret = (jwt_secret or "").strip()
        self.jwks_ttl_seconds = max(10.0, float(jwks_ttl_seconds))
        self._http_client = http_client

        self._lock = threading.Lock()
        self._keys_by_kid: dict[str, jwt.PyJWK] = {}
        self._jwks_fetched_at: float = 0.0

    @property
    def issuer(self) -> str:
        return f"{self.supabase_url}/auth/v1" if self.supabase_url else ""

    @property
    def jwks_url(self) -> str:
        return f"{self.issuer}/.well-known/jwks.json" if self.issuer else ""

    @property
    def is_configured(self) -> bool:
        return bool(self.supabase_url or self.jwt_secret)

    def _fetch_jwks_locked(self) -> dict[str, jwt.PyJWK]:
        if not self.jwks_url:
            raise AuthError(CONSTANT_AUTH_ERROR)
        try:
            if self._http_client is not None:
                resp = self._http_client.get(self.jwks_url, timeout=5.0)
            else:
                with httpx.Client(timeout=5.0) as client:
                    resp = client.get(self.jwks_url)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            logger.warning("JWKS fetch failed: %s", type(exc).__name__)
            raise AuthError(CONSTANT_AUTH_ERROR) from exc

        keys = payload.get("keys") if isinstance(payload, dict) else None
        if not isinstance(keys, list):
            raise AuthError(CONSTANT_AUTH_ERROR)

        parsed: dict[str, jwt.PyJWK] = {}
        for jwk_data in keys:
            if not isinstance(jwk_data, dict):
                continue
            try:
                jwk_obj = jwt.PyJWK.from_dict(jwk_data)
                kid = str(jwk_data.get("kid") or jwk_obj.key_id or "")
                if kid:
                    parsed[kid] = jwk_obj
            except Exception:
                continue

        self._keys_by_kid = parsed
        self._jwks_fetched_at = time.monotonic()
        return parsed

    def _get_signing_key(self, kid: str | None) -> jwt.PyJWK:
        if not kid or not self.jwks_url:
            raise AuthError(CONSTANT_AUTH_ERROR)

        now = time.monotonic()
        need_initial_or_ttl = False
        refetched = False

        with self._lock:
            is_stale = (now - self._jwks_fetched_at) >= self.jwks_ttl_seconds
            if not self._keys_by_kid or is_stale:
                self._fetch_jwks_locked()
                need_initial_or_ttl = True
                refetched = True
            jwk_obj = self._keys_by_kid.get(kid)
            if jwk_obj is not None:
                return jwk_obj

            # Unknown kid while cache was warm: refetch at most once for key rotation
            if not refetched:
                self._fetch_jwks_locked()
                jwk_obj = self._keys_by_kid.get(kid)
                if jwk_obj is not None:
                    return jwk_obj

        if need_initial_or_ttl:
            logger.debug("Unknown JWT kid after JWKS refresh")
        raise AuthError(CONSTANT_AUTH_ERROR)

    def verify_token(self, token: str) -> dict[str, Any]:
        """Verify Supabase JWT and return normalized user dict, or raise AuthError."""
        cleaned = (token or "").strip()
        if not cleaned:
            raise AuthError(CONSTANT_AUTH_ERROR)

        try:
            header = jwt.get_unverified_header(cleaned)
        except jwt.PyJWTError as exc:
            raise AuthError(CONSTANT_AUTH_ERROR) from exc

        alg = str(header.get("alg") or "")
        kid = header.get("kid")
        if alg == "none" or not alg:
            raise AuthError(CONSTANT_AUTH_ERROR)

        decode_kwargs: dict[str, Any] = {
            "audience": "authenticated",
            "leeway": 0,
            "options": {
                "require": ["exp", "iss", "aud", "sub"],
                "verify_signature": True,
                "verify_exp": True,
                "verify_aud": True,
                "verify_iss": bool(self.issuer),
            },
        }
        if self.issuer:
            decode_kwargs["issuer"] = self.issuer

        try:
            if alg in ASYMMETRIC_ALGS and self.jwks_url:
                jwk_obj = self._get_signing_key(str(kid) if kid else None)
                jwk_alg = jwk_obj._jwk_data.get("alg") if isinstance(getattr(jwk_obj, "_jwk_data", None), dict) else None
                if jwk_alg and str(jwk_alg) != alg:
                    raise AuthError(CONSTANT_AUTH_ERROR)
                claims = jwt.decode(
                    cleaned,
                    jwk_obj.key,
                    algorithms=[alg],
                    **decode_kwargs,
                )
            elif alg == "HS256" and self.jwt_secret:
                claims = jwt.decode(
                    cleaned,
                    self.jwt_secret,
                    algorithms=["HS256"],
                    **decode_kwargs,
                )
            else:
                raise AuthError(CONSTANT_AUTH_ERROR)
        except AuthError:
            raise
        except jwt.PyJWTError as exc:
            raise AuthError(CONSTANT_AUTH_ERROR) from exc

        role = str(claims.get("role") or "")
        if role != "authenticated":
            raise AuthError(CONSTANT_AUTH_ERROR)
        if claims.get("is_anonymous") is True:
            raise AuthError(CONSTANT_AUTH_ERROR)

        raw_sub = claims.get("sub")
        try:
            uid = str(uuid.UUID(str(raw_sub)))
        except Exception as exc:
            raise AuthError(CONSTANT_AUTH_ERROR) from exc

        meta = claims.get("user_metadata")
        display_name = ""
        if isinstance(meta, dict):
            display_name = str(
                meta.get("full_name") or meta.get("name") or meta.get("display_name") or ""
            ).strip()

        return {
            "id": uid,
            "email": str(claims.get("email") or "").strip(),
            "display_name": display_name,
            "claims": claims,
        }


def get_current_user(request: Request) -> dict[str, Any]:
    """FastAPI dependency: verify Authorization Bearer token using Supabase JWKS."""
    auth_header = request.headers.get("authorization", "")
    parts = auth_header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(
            status_code=401,
            detail=CONSTANT_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )

    verifier: SupabaseJWTVerifier | None = getattr(request.app.state, "jwt_verifier", None)
    if verifier is None or not verifier.is_configured:
        raise HTTPException(
            status_code=401,
            detail=CONSTANT_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        return verifier.verify_token(parts[1])
    except AuthError as exc:
        raise HTTPException(
            status_code=401,
            detail=CONSTANT_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


async def delete_supabase_auth_user(
    *,
    supabase_url: str,
    service_role_key: str,
    user_id: str,
    async_http_client: httpx.AsyncClient | None = None,
) -> None:
    """Delete an auth user via Supabase Auth Admin API (idempotent on 404)."""
    base_url = (supabase_url or "").strip().rstrip("/")
    secret = (service_role_key or "").strip()
    if not base_url or not secret:
        raise RuntimeError("Supabase Auth Admin API is not configured.")

    uid = str(uuid.UUID(str(user_id)))
    endpoint = f"{base_url}/auth/v1/admin/users/{uid}"
    headers = {
        "apikey": secret,
        "Authorization": f"Bearer {secret}",
    }

    try:
        if async_http_client is not None:
            resp = await async_http_client.delete(endpoint, headers=headers, timeout=10.0)
        else:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.delete(endpoint, headers=headers)
    except Exception as exc:
        logger.warning("Supabase Admin delete_user request failed: %s", type(exc).__name__)
        raise RuntimeError("Failed to contact Supabase Auth service.") from exc

    if resp.status_code in (200, 204, 404):
        return

    logger.warning("Supabase Admin delete_user returned HTTP %s", resp.status_code)
    raise RuntimeError(f"Auth deletion failed with status {resp.status_code}.")
