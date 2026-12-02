"""Encryption utilities for at-rest secrets.

Tokens and other secrets are encrypted with Fernet (AES-128 in CBC mode with
HMAC-SHA256 authentication) using a key derived from ``CIQ_ENCRYPTION_KEY``.

Ciphertext is stored with an explicit key version prefix (``v1:<ciphertext>``)
so that key rotation is possible without guessing which key produced a stored
value. The version is also persisted next to the ciphertext (see
``UserToken.key_version``) so rotation jobs can find rows encrypted with an
outdated key.

The encryption key may be a URL-safe base64-encoded 32-byte Fernet key; any
other configured value is stretched to a valid key with HKDF-SHA256 so that
operators are not forced to use an exact Fernet string.
"""

from __future__ import annotations

import base64

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ciq.config import get_settings

#: Version marker written in front of every ciphertext produced by CIQ.
CURRENT_KEY_VERSION = "v1"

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
        # Derive a proper key from arbitrary input as a fallback.
        derived = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=None,
            info=b"ciq-encryption-key",
        ).derive(key_material.encode("utf-8"))
        _ENCRYPTER = Fernet(base64.urlsafe_b64encode(derived))

    return _ENCRYPTER


def encrypt(value: str, *, key_version: str = CURRENT_KEY_VERSION) -> str:
    """Encrypt a plaintext string and return a versioned ciphertext."""

    encrypter = _get_encrypter()
    token = encrypter.encrypt(value.encode("utf-8")).decode("utf-8")
    return f"{key_version}:{token}"


def split_key_version(ciphertext: str) -> tuple[str, str]:
    """Split a stored ciphertext into ``(key_version, token)``.

    Ciphertexts written before key versioning (no prefix) are reported as
    version ``"v0"`` so a rotation job can re-encrypt them.
    """

    version, separator, token = ciphertext.partition(":")
    if not separator:
        return "v0", ciphertext
    return version, token


def decrypt(ciphertext: str) -> str:
    """Decrypt a versioned ciphertext and return the plaintext string."""

    version, token = split_key_version(ciphertext)
    if version != CURRENT_KEY_VERSION:
        raise ValueError(f"Unsupported encryption key version: {version}")
    encrypter = _get_encrypter()
    try:
        return encrypter.decrypt(token.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Failed to decrypt token: invalid or corrupted token") from exc
