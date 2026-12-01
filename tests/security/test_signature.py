"""Raw-body HMAC validation evidence for the Phase 0 GitHub spike."""

import hashlib
import hmac
from pathlib import Path

from ciq.integrations.github.webhooks import verify_signature

SECRET = "spike-only-webhook-secret"
PAYLOAD = b'{"action":"completed","workflow_run":{"id":1}}'


def _signature(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_valid_signature_is_accepted() -> None:
    assert verify_signature(PAYLOAD, _signature(PAYLOAD), SECRET) is True


def test_tampered_body_is_rejected() -> None:
    assert verify_signature(PAYLOAD + b" ", _signature(PAYLOAD), SECRET) is False


def test_wrong_secret_is_rejected() -> None:
    assert verify_signature(PAYLOAD, _signature(PAYLOAD, "wrong"), SECRET) is False


def test_missing_or_malformed_header_is_rejected() -> None:
    assert verify_signature(PAYLOAD, None, SECRET) is False
    assert verify_signature(PAYLOAD, "sha1=deadbeef", SECRET) is False
    assert verify_signature(PAYLOAD, "sha256=not-hex", SECRET) is False


def test_synthetic_workflow_run_fixture_is_accepted() -> None:
    fixture = (
        Path(__file__).resolve().parents[2] / "tests/fixtures/webhooks/workflow_run.completed.json"
    ).read_bytes()
    assert verify_signature(fixture, _signature(fixture), SECRET) is True
    assert verify_signature(fixture + b" ", _signature(fixture), SECRET) is False
