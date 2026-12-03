"""Version-aware encryption for at-rest secrets.

OAuth tokens are encrypted with Fernet (AES-128-CBC + HMAC-SHA256). Ciphertext
is stored as ``<version>:<fernet-token>`` and the same version is persisted in
``user_tokens.key_version``. An :class:`EncryptionKeyRing` maps each version
to the key that produced it, so old rows stay decryptable after rotation while
new rows use the active version. Unknown versions and invalid ciphertext are
rejected; no plaintext or key material is ever logged.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping
from dataclasses import dataclass

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ciq.config import Settings, get_settings

#: Version written when no explicit version is configured (pre-rotation rows).
DEFAULT_KEY_VERSION = "v1"
#: Backwards-compatible constant used by existing callers and fixtures.
CURRENT_KEY_VERSION = DEFAULT_KEY_VERSION


def _derive_fernet(key_material: str) -> Fernet:
    """Derive a Fernet key from configured material, without logging it."""

    if not key_material:
        raise ValueError("No encryption key is configured")
    try:
        return Fernet(key_material.encode("utf-8"))
    except (ValueError, TypeError):
        derived = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=None,
            info=b"ciq-encryption-key",
        ).derive(key_material.encode("utf-8"))
        return Fernet(base64.urlsafe_b64encode(derived))


def split_key_version(ciphertext: str) -> tuple[str, str]:
    """Split stored ciphertext into ``(version, token)``.

    Unprefixed legacy ciphertext is reported as ``v0`` so a rotation job can
    find and re-encrypt it.
    """

    version, separator, token = ciphertext.partition(":")
    if not separator:
        return "v0", ciphertext
    return version, token


@dataclass(frozen=True)
class EncryptionKeyRing:
    """Map key versions to their Fernet keys and select the active version."""

    current_version: str
    keys: Mapping[str, str]

    @classmethod
    def from_settings(cls, settings: Settings) -> EncryptionKeyRing:
        current_version = settings.encryption_key_version or DEFAULT_KEY_VERSION
        keys: dict[str, str] = {current_version: settings.encryption_key}
        previous_version = settings.encryption_previous_key_version
        if settings.encryption_previous_key and previous_version != current_version:
            keys[previous_version] = settings.encryption_previous_key
        return cls(current_version=current_version, keys=keys)

    def encrypter(self, version: str) -> Fernet:
        if version not in self.keys:
            raise ValueError(f"Unsupported encryption key version: {version}")
        return _derive_fernet(self.keys[version])

    def encrypt(self, value: str, *, key_version: str | None = None) -> str:
        version = key_version or self.current_version
        token = self.encrypter(version).encrypt(value.encode("utf-8")).decode("ascii")
        return f"{version}:{token}"

    def decrypt(self, ciphertext: str) -> str:
        version, token = split_key_version(ciphertext)
        encrypter = self.encrypter(version)
        try:
            return encrypter.decrypt(token.encode("ascii")).decode("utf-8")
        except (InvalidToken, UnicodeDecodeError) as exc:
            raise ValueError("Failed to decrypt token: invalid or corrupted token") from exc


_key_ring: EncryptionKeyRing | None = None


def get_key_ring() -> EncryptionKeyRing:
    """Return the process keyring built from configuration."""

    global _key_ring
    if _key_ring is None:
        _key_ring = EncryptionKeyRing.from_settings(get_settings())
    return _key_ring


def current_key_version() -> str:
    """Return the version used for newly written ciphertext."""

    return get_key_ring().current_version


def encrypt(
    value: str,
    *,
    key_version: str | None = None,
    key_ring: EncryptionKeyRing | None = None,
) -> str:
    """Encrypt a secret and return a version-prefixed ciphertext."""

    return (key_ring or get_key_ring()).encrypt(value, key_version=key_version)


def decrypt(ciphertext: str, *, key_ring: EncryptionKeyRing | None = None) -> str:
    """Decrypt using the key that matches the ciphertext version."""

    return (key_ring or get_key_ring()).decrypt(ciphertext)
