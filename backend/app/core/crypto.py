from __future__ import annotations

import base64
import hashlib
import logging

from cryptography.fernet import Fernet

from app.core.config import get_settings

logger = logging.getLogger("ledgerprime.crypto")
_WARNED_EPHEMERAL_DERIVATION = False


def get_fernet() -> Fernet:
    """
    Returns the configured Fernet cipher instance.
    - Production: requires a valid LEDGERPRIME_FIELD_ENCRYPTION_KEY (fail-fast).
    - Development/Test: derives a deterministic key from SECRET_KEY if unset,
      emitting a one-time warning.
    """
    global _WARNED_EPHEMERAL_DERIVATION
    settings = get_settings()
    raw_key = (settings.field_encryption_key or "").strip()

    if raw_key:
        try:
            return Fernet(raw_key.encode("utf-8"))
        except Exception as exc:
            raise RuntimeError(
                "Invalid LEDGERPRIME_FIELD_ENCRYPTION_KEY; expected 32-byte URL-safe base64 Fernet key."
            ) from exc

    if settings.app_env.strip().lower() == "production":
        raise RuntimeError(
            "LEDGERPRIME_FIELD_ENCRYPTION_KEY is required when APP_ENV=production."
        )

    if not _WARNED_EPHEMERAL_DERIVATION:
        logger.warning(
            "LEDGERPRIME_FIELD_ENCRYPTION_KEY is unset; deriving deterministic dev/test Fernet key from SECRET_KEY."
        )
        _WARNED_EPHEMERAL_DERIVATION = True

    digest = hashlib.sha256(settings.secret_key.encode("utf-8")).digest()
    derived_key = base64.urlsafe_b64encode(digest)
    return Fernet(derived_key)


def encrypt_secret(plaintext: str) -> str:
    """Encrypts a UTF-8 integration secret into a Fernet ASCII token."""
    return get_fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str) -> str:
    """Decrypts a Fernet token back into UTF-8 plaintext."""
    return get_fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")


def mask_secret_hint(secret: str | None) -> str | None:
    """Returns a non-reversible masked hint (e.g. '••••4f9a') or None when unset."""
    cleaned = (secret or "").strip()
    if not cleaned:
        return None
    if len(cleaned) <= 4:
        return "••••"
    return f"••••{cleaned[-4:]}"
