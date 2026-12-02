"""Password hashing, session token hashing, and Fernet secret encryption."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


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


def generate_reset_token() -> str:
    """Generate a high-entropy single-use password reset token."""
    return secrets.token_urlsafe(18)


_RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_recovery_key() -> str:
    """Generate a 20-character (100-bit) formatted personal recovery key."""
    chars = [secrets.choice(_RECOVERY_ALPHABET) for _ in range(20)]
    return "-".join("".join(chars[i : i + 4]) for i in range(0, 20, 4))


def normalize_recovery_key(value: str) -> str:
    """Normalize user-entered recovery key by stripping whitespace/hyphens and uppercasing."""
    return "".join(ch for ch in (value or "").upper() if ch.isalnum())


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
    """Symmetric authenticated encryption for user Telegram sessions and API keys."""

    def __init__(self, key_file_dir: Path, env_key: str = ""):
        raw_key = (env_key or os.getenv("APP_ENCRYPTION_KEY", "")).strip()
        if raw_key:
            self._fernet = Fernet(_coerce_fernet_key(raw_key))
            return

        key_file_dir.mkdir(parents=True, exist_ok=True)
        key_path = key_file_dir / ".secret.key"
        if key_path.exists():
            raw = key_path.read_text(encoding="utf-8").strip()
            self._fernet = Fernet(_coerce_fernet_key(raw))
        else:
            generated = Fernet.generate_key().decode("ascii")
            key_path.write_text(generated, encoding="utf-8")
            try:
                os.chmod(key_path, 0o600)
            except OSError:
                pass
            self._fernet = Fernet(generated.encode("ascii"))

    def encrypt(self, plaintext: str) -> str:
        if not plaintext:
            return ""
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        if not ciphertext:
            return ""
        try:
            return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
        except InvalidToken:
            return ""
