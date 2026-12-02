"""Fernet/MultiFernet secret encryption and masking helpers (no file-based key fallbacks)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

from cryptography.fernet import Fernet, InvalidToken, MultiFernet


def hash_password(password: str) -> str:
    """Hash a password with per-user salt using scrypt."""
    salt = os.urandom(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    return "scrypt$%s$%s" % (
        base64.urlsafe_b64encode(salt).decode("ascii"),
        base64.urlsafe_b64encode(digest).decode("ascii"),
    )


def verify_password(password: str, stored: str) -> bool:
    """Verify a password against a stored scrypt hash in constant time."""
    if not stored or not stored.startswith("scrypt$"):
        return False
    parts = stored.split("$")
    if len(parts) != 3:
        return False
    try:
        salt = base64.urlsafe_b64decode(parts[1].encode("ascii"))
        expected = base64.urlsafe_b64decode(parts[2].encode("ascii"))
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=2**14,
            r=8,
            p=1,
            dklen=32,
        )
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def mask_secret(value: str, prefix: int = 4, suffix: int = 3) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= prefix + suffix:
        return "••••"
    return f"{cleaned[:prefix]}••••{cleaned[-suffix:]}"


def _coerce_fernet_key(raw: str) -> bytes:
    cleaned = raw.strip().encode("utf-8")
    try:
        Fernet(cleaned)
        return cleaned
    except Exception:
        digest = hashlib.sha256(cleaned).digest()
        return base64.urlsafe_b64encode(digest)


class SecretBox:
    """Symmetric authenticated encryption using env-configured MultiFernet keys."""

    def __init__(self, env_key: str = "", old_env_key: str = "", *, require_key: bool = False):
        raw_key = (env_key or os.getenv("APP_ENCRYPTION_KEY", "")).strip()
        raw_old = (old_env_key or os.getenv("APP_ENCRYPTION_KEY_OLD", "")).strip()
        if not raw_key:
            if require_key:
                raise RuntimeError("APP_ENCRYPTION_KEY is required.")
            self._fernet: MultiFernet | None = None
            return

        keys = [Fernet(_coerce_fernet_key(raw_key))]
        if raw_old:
            keys.append(Fernet(_coerce_fernet_key(raw_old)))
        self._fernet = MultiFernet(keys)

    @property
    def is_configured(self) -> bool:
        return self._fernet is not None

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
