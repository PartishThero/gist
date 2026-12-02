"""Fernet/MultiFernet secret encryption and masking helpers (no file-based key fallbacks)."""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken, MultiFernet


def mask_secret(value: str, prefix: int = 4, suffix: int = 3) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= prefix + suffix:
        return "••••"
    return f"{cleaned[:prefix]}••••{cleaned[-suffix:]}"


def is_valid_fernet_key(raw: str) -> bool:
    """Return True only when raw encodes a canonical URL-safe base64 32-byte Fernet key."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return False
    try:
        Fernet(cleaned.encode("utf-8"))
        return True
    except Exception:
        return False


def _coerce_fernet_key(raw: str, *, strict: bool = False) -> bytes:
    cleaned = raw.strip().encode("utf-8")
    try:
        Fernet(cleaned)
        return cleaned
    except Exception as exc:
        if strict:
            raise RuntimeError("Invalid Fernet key configured for APP_ENCRYPTION_KEY.") from exc
        digest = hashlib.sha256(cleaned).digest()
        return base64.urlsafe_b64encode(digest)


class SecretBox:
    """Symmetric authenticated encryption using env-configured MultiFernet keys."""

    def __init__(
        self,
        env_key: str = "",
        old_env_key: str = "",
        *,
        require_key: bool = False,
        strict_fernet: bool = False,
    ):
        raw_key = (env_key or os.getenv("APP_ENCRYPTION_KEY", "")).strip()
        raw_old = (old_env_key or os.getenv("APP_ENCRYPTION_KEY_OLD", "")).strip()
        if not raw_key:
            if require_key or strict_fernet:
                raise RuntimeError("APP_ENCRYPTION_KEY is required.")
            self._fernet: MultiFernet | None = None
            return

        keys = [Fernet(_coerce_fernet_key(raw_key, strict=strict_fernet))]
        if raw_old:
            keys.append(Fernet(_coerce_fernet_key(raw_old, strict=strict_fernet)))
        self._fernet = MultiFernet(keys)

    @property
    def is_configured(self) -> bool:
        return self._fernet is not None

    def can_decrypt(self, ciphertext: str) -> bool:
        if not ciphertext:
            return True
        if self._fernet is None:
            return False
        try:
            self._fernet.decrypt(ciphertext.encode("ascii"))
            return True
        except InvalidToken:
            return False

    def encrypt(self, plaintext: str) -> str:
        if not plaintext:
            return ""
        if self._fernet is None:
            raise RuntimeError("APP_ENCRYPTION_KEY is not configured.")
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        if not ciphertext:
            return ""
        if self._fernet is None:
            raise RuntimeError("APP_ENCRYPTION_KEY is not configured.")
        try:
            return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
        except InvalidToken:
            return ""

    def rotate(self, ciphertext: str) -> str:
        if not ciphertext:
            return ""
        if self._fernet is None:
            raise RuntimeError("APP_ENCRYPTION_KEY is not configured.")
        return self._fernet.rotate(ciphertext.encode("ascii")).decode("ascii")
