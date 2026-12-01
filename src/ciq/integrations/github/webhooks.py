"""Isolated GitHub webhook signature helper (Phase 0 spike).

This is not the Phase 3 webhook receiver. It only proves raw-body HMAC-SHA256
validation with constant-time comparison.
"""

import hashlib
import hmac
import string

HEX_DIGITS = frozenset(string.hexdigits)


def verify_signature(raw_body: bytes, signature_header: str | None, secret: str) -> bool:
    """Validate ``X-Hub-Signature-256`` against the raw request body."""

    if not signature_header or not signature_header.startswith("sha256="):
        return False
    supplied = signature_header[len("sha256=") :]
    if len(supplied) != 64 or any(char not in HEX_DIGITS for char in supplied):
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, supplied)
