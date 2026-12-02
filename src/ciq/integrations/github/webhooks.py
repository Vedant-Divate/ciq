"""GitHub webhook signature verification.

Shared helper for the GitHub webhook receivers. The signature is computed
over the **raw** request body with HMAC-SHA256 and compared in constant
time, as required by PROJECT.md Section 6.6.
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
    if not secret:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, supplied)
