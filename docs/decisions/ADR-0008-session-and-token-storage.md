# ADR-0008: Session, OAuth state and token storage design

- Status: accepted
- Date: 2026-12-02
- Phase: 2
- Owners: CIQ project (human-directed agent build)

## Context

`PROJECT.md` Phase 2 requires (task 2) an opaque server-side session whose
cookie is HttpOnly, Secure in production, SameSite-compatible with the OAuth
redirect flow, rotated on login and invalidated on logout; and (task 3)
encrypted OAuth access/refresh tokens at rest with key version metadata and a
documented rotation procedure.

`PROJECT.md` Section 6.6 requires that installation tokens are minted on
demand, kept in memory for the request only and never persisted in plaintext.

Three different credentials exist and must not be confused:

| Credential | Lifetime | Stored by CIQ |
| --- | --- | --- |
| App JWT (RS256, signed with the App private key) | ≤ 10 minutes | Never persisted |
| User access token (OAuth) | Until revoked / expired | Encrypted at rest |
| Installation access token | ≤ 1 hour | Never persisted |

## Decision

### Sessions

- The session record (CIQ user id, GitHub identity, created/last-accessed
  timestamps) lives **server-side only**, in a process-local store
  (`ciq.auth.session.SessionStore`).
- The browser receives the cookie `ciq_session` whose value is
  `<session id>.<HMAC-SHA256 signature>` computed with `CIQ_SESSION_SECRET`.
  The signature is compared in constant time *before* any session lookup, so
  an injected or guessed session id (session fixation) is rejected.
- Cookie attributes: `HttpOnly`, `SameSite=Lax` (Lax is required so the
  cookie is sent on the top-level GitHub redirect back to CIQ),
  `Secure` outside `development`/`local`/`test`, `Path=/`, lifetime
  `CIQ_SESSION_TTL_SECONDS` (default 24 h).
- A successful login always issues a **new** session id and deletes the
  previous session of the same browser (rotation). Logout deletes the
  server-side record and clears the cookie.
- If `CIQ_SESSION_SECRET` is unset, the process generates an ephemeral
  secret: sessions then do not survive a restart, which fails safe instead
  of shipping an unsigned cookie.

### OAuth state (CSRF protection)

- The `state` parameter is a cryptographically random, **single-use** token
  with a 10-minute TTL (`CIQ_OAUTH_STATE_TTL_SECONDS`).
- Starting the flow also sets a short-lived `ciq_oauth` cookie containing a
  random nonce. Only the SHA-256 hash of that nonce is stored with the
  state record. The callback rejects the exchange when the presented cookie
  does not match, which binds the callback to the browser that started it.
- `redirect_to` is only honoured for same-origin relative paths
  (`/...`, not `//host` and not absolute URLs), so the callback cannot be
  used as an open redirect.

### Token storage, expiry and key rotation

- OAuth access/refresh tokens are encrypted with Fernet. A valid Fernet key
  is used as-is; any other configured value is stretched to 32 bytes with
  HKDF-SHA256.
- Ciphertext is stored as `<version>:<token>` and the same version is
  persisted in `user_tokens.key_version`. `EncryptionKeyRing` maps each
  version to the key that produced it. `CIQ_ENCRYPTION_KEY_VERSION` (default
  `v1`) selects the version used for new writes; `CIQ_ENCRYPTION_PREVIOUS_KEY`
  plus `CIQ_ENCRYPTION_PREVIOUS_KEY_VERSION` keep the old key available for
  decryption during migration. Unknown versions and invalid ciphertext are
  rejected. Unprefixed legacy ciphertext is reported as `v0` and must be
  re-encrypted.
- Expiring user access tokens are refreshed before a 5-minute safety window.
  The `user_tokens` row is locked with `FOR UPDATE` for the decision: a
  concurrent request waits, re-reads the rotated row and reuses the current
  token rather than replaying GitHub's one-time refresh token.
  `refresh_token_expires_at` records the six-month refresh-token lifetime.
  Missing, expired, revoked or invalid refresh material returns
  `NEEDS_REAUTH`; transient GitHub errors return `GITHUB_UNAVAILABLE` and
  leave the stored row unchanged.
- Rotation procedure: (1) configure the new key as `CIQ_ENCRYPTION_KEY` with a
  new `CIQ_ENCRYPTION_KEY_VERSION` (for example `v2`); (2) keep the old key in
  `CIQ_ENCRYPTION_PREVIOUS_KEY` under `CIQ_ENCRYPTION_PREVIOUS_KEY_VERSION=v1`;
  (3) re-encrypt every row whose `key_version` differs from the current one
  using the keyring's `encrypt`; (4) verify every row decrypts with the new
  key; (5) only then retire the previous key. Never remove the only key
  before the rows have been migrated.
- No API response, log line, error message or database row contains a
  plaintext token. GitHub refresh parameters are sent in the POST body, not
  the URL, because HTTP client loggers record the full query string.

### Installation tokens

- Installation access tokens are minted just-in-time from the App JWT for the
  single request that needs them and are never written to the database, a
  log or an API response.

## Consequences

- Sessions are process-local: they do not survive a restart and cannot be
  shared between API replicas. Phase 9 must move the store to Redis, which
  is the same infrastructure decision as ADR-0005. The store interface is
  already isolated behind `SessionStore`, so the migration is contained.
- `CIQ_SESSION_SECRET` and `CIQ_ENCRYPTION_KEY` are now load-bearing
  secrets and are documented in `.env.example`.
- The state store has the same process-local limitation as the session
  store; the OAuth flow must hit the same API instance that started it.

## Verification

`tests/unit/test_session.py`, `tests/unit/test_oauth_state.py`,
`tests/unit/test_token_refresh.py`, `tests/unit/test_encryption.py` and
`tests/security/test_phase2_security.py` cover session expiry, logout
invalidation, cookie forgery, state replay, cross-browser state reuse,
open-redirect rejection, token refresh/rotation, version-aware decryption and
the absence of tokens in API responses and logs.
