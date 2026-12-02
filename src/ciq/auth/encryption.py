"""Encryption utilities for at-rest secrets.

Tokens and other secrets are encrypted with Fernet (AES-128 in CBC mode with
HMAC-SHA256 authentication) using a key derived from ``CIQ_ENCRYPTION_KEY``.

The encryption key must be a URL-safe base64-encoded 32-byte value. If not
configured, encryption is disabled and a clear error is raised when any code
attempts to encrypt or decrypt.
"""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ciq.config import get_settings

_ENCRYPTER: Fernet | None = None


def _get_encrypter() -> Fernet:
    """Return a Fernet encrypter derived from CIQ_ENCRYPTION_KEY.

    Raises ``ValueError`` if no encryption key is configured.
    """
    global _ENCRYPTER
    if _ENCRYPTER is not None:
        return _ENCRYPTER

    settings = get_settings()
    key_material = settings.encryption_key
    if not key_material:
        raise ValueError(
            "CIQ_ENCRYPTION_KEY is not configured. Set it to a base64-encoded "
            "32-byte value (e.g. output of `python -c "
            "from cryptography.fernet import Fernet; "
            "print(Fernet.generate_key().decode())`)"
        )

    try:
        key = key_material.encode("utf-8")
        _ENCRYPTER = Fernet(key)
    except (ValueError, TypeError):
        # Fernet requires a valid URL-safe base64-encoded 32-byte key.
        # Derive a proper key from arbitrary input as a fallback so that
        # operators are not forced to use an exact Fernet string.
        derived = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=None,
            info=b"ciq-encryption-key",
        ).derive(key_material.encode("utf-8"))
        import base64

        _ENCRYPTER = Fernet(base64.urlsafe_b64encode(derived))

    return _ENCRYPTER


def encrypt(value: str) -> str:
    """Encrypt a plaintext string and return a base64-encoded ciphertext."""
    encrypter = _get_encrypter()
    return encrypter.encrypt(value.encode("utf-8")).decode("utf-8")


def decrypt(ciphertext: str) -> str:
    """Decrypt a base64-encoded ciphertext and return the plaintext string."""
    encrypter = _get_encrypter()
    try:
        return encrypter.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Failed to decrypt token: invalid or corrupted token") from exc
