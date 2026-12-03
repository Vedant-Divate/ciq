"""Version-aware encryption keyring and rotation tests."""

from __future__ import annotations

import logging

import pytest
from cryptography.fernet import Fernet

from ciq.auth.encryption import (
    EncryptionKeyRing,
    current_key_version,
    encrypt,
    split_key_version,
)

OLD_KEY = Fernet.generate_key().decode("utf-8")
NEW_KEY = Fernet.generate_key().decode("utf-8")
OTHER_KEY = Fernet.generate_key().decode("utf-8")


def _ring() -> EncryptionKeyRing:
    return EncryptionKeyRing(current_version="v2", keys={"v2": NEW_KEY, "v1": OLD_KEY})


def test_current_version_encrypt_decrypt() -> None:
    ring = _ring()
    ciphertext = ring.encrypt("secret-token")

    assert split_key_version(ciphertext)[0] == "v2"
    assert ring.decrypt(ciphertext) == "secret-token"


def test_historical_version_decrypts_after_rotation() -> None:
    old_ring = EncryptionKeyRing(current_version="v1", keys={"v1": OLD_KEY})
    legacy = old_ring.encrypt("legacy-token")

    assert _ring().decrypt(legacy) == "legacy-token"


def test_new_encryption_uses_active_version() -> None:
    assert split_key_version(encrypt("x", key_ring=_ring()))[0] == "v2"
    assert current_key_version() == "v1"  # default until an operator rotates


def test_unknown_version_is_rejected() -> None:
    unknown = f"v9:{Fernet(OLD_KEY.encode()).encrypt(b'x').decode()}"

    with pytest.raises(ValueError, match="Unsupported encryption key version"):
        _ring().decrypt(unknown)


def test_invalid_ciphertext_is_rejected() -> None:
    with pytest.raises(ValueError, match="invalid or corrupted token"):
        _ring().decrypt("v2:not-a-fernet-token")


def test_unprefixed_legacy_ciphertext_is_v0_and_rejected() -> None:
    legacy = Fernet(OLD_KEY.encode()).encrypt(b"x").decode()

    assert split_key_version(legacy)[0] == "v0"
    with pytest.raises(ValueError, match="Unsupported encryption key version"):
        _ring().decrypt(legacy)


def test_multiple_records_can_be_reencrypted_without_loss() -> None:
    old_ring = EncryptionKeyRing(current_version="v1", keys={"v1": OLD_KEY})
    records = [old_ring.encrypt(f"token-{index}") for index in range(5)]

    rotated = [encrypt(old_ring.decrypt(row), key_ring=_ring()) for row in records]

    assert [_ring().decrypt(row) for row in rotated] == [f"token-{i}" for i in range(5)]
    assert all(split_key_version(row)[0] == "v2" for row in rotated)


def test_missing_current_key_fails_closed() -> None:
    ring = EncryptionKeyRing(current_version="v2", keys={"v2": ""})

    with pytest.raises(ValueError, match="No encryption key is configured"):
        ring.encrypt("secret")


def test_settings_builds_ring_with_previous_key(monkeypatch) -> None:
    from ciq.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "encryption_key", NEW_KEY)
    monkeypatch.setattr(settings, "encryption_key_version", "v2")
    monkeypatch.setattr(settings, "encryption_previous_key", OLD_KEY)
    monkeypatch.setattr(settings, "encryption_previous_key_version", "v1")

    ring = EncryptionKeyRing.from_settings(settings)
    legacy = EncryptionKeyRing(current_version="v1", keys={"v1": OLD_KEY}).encrypt("old")

    assert ring.current_version == "v2"
    assert ring.decrypt(legacy) == "old"
    assert split_key_version(ring.encrypt("new"))[0] == "v2"


def test_no_plaintext_or_keys_in_logs(caplog) -> None:
    ring = _ring()
    with caplog.at_level(logging.DEBUG):
        ciphertext = ring.encrypt("super-secret-token")
        ring.decrypt(ciphertext)

    assert "super-secret-token" not in caplog.text
    assert OLD_KEY not in caplog.text
    assert NEW_KEY not in caplog.text


def test_other_key_cannot_decrypt_token() -> None:
    foreign = EncryptionKeyRing(current_version="v1", keys={"v1": OTHER_KEY})
    ciphertext = foreign.encrypt("x")

    with pytest.raises(ValueError, match="invalid or corrupted token"):
        _ring().decrypt(ciphertext)
