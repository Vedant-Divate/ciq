# CIQ — PHASE 2 FINAL SECURITY & ACCEPTANCE CORRECTION REPORT

Date: 2026-12-03
Prepared by: coding agent (not an approver)

## A. Repository baseline

| Item | Value |
| --- | --- |
| Branch | `main` |
| Starting HEAD | `77c21619393af39f33a4e63914bf27affc0bb3e9` |
| Starting working tree | clean |
| Local-only files | `PROJECT.md`, `AGENTS.md`, `CIQ_PROJECT.md` left untracked/modified outside git |
| Final implementation commit | `0380c94` (documentation-only report committed separately afterward) |
| Push status | every commit pushed to `origin/main`; no force-push, no history rewrite |
| Final working tree | clean after the report commit |

## B. Installation administrator authorization

**Problem:** `connect_installation()` assigned `ROLE_ADMIN` whenever an
installation appeared in `GET /user/installations`. GitHub documents that
endpoint as returning installations with explicit `read`, `write` **or**
`admin` access; its Installation schema has **no user-role field**. A read-only
user could therefore become a CIQ workspace administrator.

**Official behavior checked:** GitHub documents only `installation_id` on the
setup URL and explicitly warns it can be spoofed. `state` may be added to the
*installation URL* and is preserved, but current docs do not guarantee it on
the setup callback; `setup_action` is not documented at all. These values are
not treated as proof.

**Correction (ADR-0009):**

1. `GET /api/installations/setup/start` (session required) creates a random,
   single-use state in `InstallationSetupStore` (600 s TTL) with only a SHA-256
   hash of the `ciq_setup` browser nonce cookie, and redirects to
   `https://github.com/apps/{slug}/installations/new?state=...`.
2. `GET /api/installations/setup/callback` (session required) resolves the
   state by token **or** by signed-in user + browser nonce (because GitHub may
   not echo `state`), verifies the installation id against
   `GET /user/installations`, verifies App identity and permissions from the
   App-side installation record, and requires either ownership of a personal
   installation account or documented `permissions.admin == true` on **every**
   repository from `GET /user/installations/{id}/repositories`.
3. Only after all checks pass is the state consumed and `ROLE_ADMIN` assigned.
   An existing active admin is preserved; a second authorized user becomes a
   member. Plain `connect_installation()` now grants `ROLE_MEMBER` only.

**Security tests** (`tests/security/test_installation_authorization.py`, 17
passed): authorized setup, spoofed installation id, foreign App id, read-level
user without admin proof, non-admin attempting initialization, valid admin
initialization, replay, expired state, cross-browser state, duplicate
callback, existing owner/membership preservation. No owner GitHub id is
hardcoded as an authorization rule.

## C. OAuth token lifecycle

- `GitHubClient.refresh_user_token()` posts `client_id`, `client_secret`,
  `grant_type=refresh_token` and `refresh_token` to
  `POST /login/oauth/access_token` as a **form body** (not a query string,
  because HTTP client loggers record URLs). GitHub rotates both tokens;
  `expires_in` and `refresh_token_expires_in` are validated.
- `AuthService.load_user_access_token()` refreshes inside a 5-minute safety
  window under `SELECT … FOR UPDATE` on `user_tokens`. A concurrent request
  waits, re-reads the rotated row and reuses the current token instead of
  replaying a consumed refresh token. Replacement ciphertext and both expiry
  timestamps are written atomically before the plaintext is returned to the
  server-side caller.
- Missing, expired, revoked or invalid refresh material returns `NEEDS_REAUTH`.
  GitHub 5xx returns `GITHUB_UNAVAILABLE` and leaves the stored row unchanged.
  Tokens never reach an API response or log line.
- Verification: 10 tests in `tests/unit/test_token_refresh.py`; a log test
  caught and fixed a real credential leak through the httpx request URL.

## D. Encryption and key rotation

- `EncryptionKeyRing` maps version → key. New ciphertext uses
  `CIQ_ENCRYPTION_KEY_VERSION` (default `v1`); historical ciphertext is
  decrypted with `CIQ_ENCRYPTION_PREVIOUS_KEY` /
  `CIQ_ENCRYPTION_PREVIOUS_KEY_VERSION` while migration is in progress.
  Unknown versions and invalid ciphertext fail closed; unprefixed legacy
  ciphertext is reported as `v0`.
- Rotation procedure documented in ADR-0008: add new key → keep old key
  available → mark new version current → re-encrypt rows → verify all rows →
  retire old key. The owner's development key was **not** rotated.
- Verification: 11 tests in `tests/unit/test_encryption.py`, including
  historical decryption, multi-record re-encryption and absence of keys or
  plaintext in logs.

## E. Installation permissions

Real App API result (`GET /app/installations/187882769`, App JWT, 2026-12-03):

```text
installation_id: 187882769
app_id: 6009287
repository_selection: selected
permissions: {actions: read, contents: read, metadata: read, pull_requests: read}
```

All four ADR-0004 read permissions are present, including `pull_requests:
read`. The earlier three-permission value in the verification report came from
a mock fixture, not the live installation. One canonical manifest
(`src/ciq/integrations/github/permissions.py`) now drives both
`GET /api/permissions` and installation validation; missing or elevated access
returns `PERMISSIONS_INSUFFICIENT` with the exact missing entries and prevents
workspace creation/activation. Tests cover all four missing permissions,
incorrect access level, foreign App id with insufficient scopes, and a valid
installation.

## F. Frontend

Google AI Studio export (ZIP) installed into `frontend/` only; no visual
redesign and no agent-written screens. Generated `bun.lock`, `@google/genai`,
`express`, `dotenv` and ESLint dependencies were removed; reviewed pnpm config
and `oxlint 1.95.0` were restored. All generated API paths were checked
against `docs/contracts/openapi-v1.json`. Frontend checks: typecheck, lint, 4
test files / 15 tests, production build (1685 modules) all pass. **Honest
visual status:** no screenshots or recording were captured and the coding
agent did not independently inspect a running UI; the owner confirmed the AI
Studio preview before export (`docs/verification/frontend-sync.md`).

## G. Webhooks and scope

Only installation lifecycle events are processed: `installation`
(suspended/unsuspended/deleted/new_permissions_accepted) and
`installation_repositories` (added/removed). HMAC-SHA256 is verified against
the raw body; no payload body is persisted. `workflow_run` and all other
events are acknowledged as ignored. No queue, log collection, redaction,
fingerprinting, retrieval, embeddings, RAG, diagnosis, dashboard, workflow
rerun or GitHub write operation was added. Phase 3 has not started.

## H. API contracts

New endpoints: `GET /api/installations/setup/start` and
`GET /api/installations/setup/callback`. Existing `GET /api/permissions` now
derives from the canonical manifest; `POST /api/installations/{id}/connect`
returns `member` unless the setup proof is supplied. Error envelope details
now include permission discrepancies. `docs/contracts/openapi-v1.json`
regenerated and checked (18 paths).

## I. Security tests

Actual focused run:

```text
$ uv run pytest tests/unit/test_session.py tests/unit/test_oauth_state.py \
    tests/unit/test_github_client.py tests/unit/test_token_refresh.py \
    tests/unit/test_encryption.py tests/integration/test_workspace_service.py \
    tests/security/test_phase2_security.py \
    tests/security/test_installation_authorization.py -q
87 passed, 1 warning in 7.78s
```

includes session fixation/state replay/cross-browser state, webhook signature,
tenant scoping, installation spoofing/foreign App/read-level user, permission
matrix, refresh/rotation and keyring tests.

## J. Full regression verification

```text
$ mingw32-make verify
All checks passed!                         # ruff check
87 files already formatted                 # ruff format --check
Success: no issues found in 4 source files # mypy (domain, diagnosis)
186 passed, 7 warnings in 9.67s             # pytest
OpenAPI contract matches docs/contracts/openapi-v1.json
docker compose config --quiet
pnpm -C frontend typecheck  -> passed
pnpm -C frontend lint       -> passed
pnpm -C frontend test -- --run -> 5 files, 19 tests passed
pnpm -C frontend build      -> 1685 modules, built
exit 0
```

These counts are recorded from the local verification run; they are not newly
executed GitHub Actions checks.

Migration smoke test on disposable DB `ciq_phase2_fix_mig`: upgrade head,
downgrade -1, upgrade head, `has_refresh_token_expires_at: True`,
`has_key_version: True`, `existing_token_rows_preserved: True`, DB dropped.
Development volume untouched.

## K. Documentation

Updated: ADR-0008 (actual keyring/refresh behavior), ADR-0009 (new),
`docs/questions.md` (Q-14 corrected, Q-17 added),
`docs/verification/phase-2.md` (counts 159/15, 4 frontend test files, Section 7
reconciled, live evidence preserved, status pending review),
`docs/verification/frontend-sync.md` (159 backend tests).

## L. Commits

| Commit | Purpose |
| --- | --- |
| `9508e3d` | regenerate OpenAPI contract for auth routes |
| `0b9207c` | align pre-commit ruff with locked version |
| `420819d` | GitHub installation/repository service |
| `2842d4d` | auth, workspace and repository API |
| `a3a4a39` | installation lifecycle webhook |
| `9b52716` | Phase 2 test suite |
| `6ac8d27` | Phase 2 API client |
| `cba55bb` | ADR-0007/0008 |
| `1ce93dd` | .env.example Phase 2 settings |
| `7db31c5` | original GitHub user authorization (earlier in phase) |
| `43abd77` | ISO installation token expiry |
| `c26c146` | error envelope for unmatched routes |
| `30abbfc` | do not burn OAuth state on nonce mismatch |
| `513cd9d` | live GitHub journey evidence |
| `77c2161` | AI Studio frontend export sync |
| `a5c886d` | permission validation + setup admin authority |
| `dd6a6ec` | version-aware encryption keyring |
| `156358b` | expiring user token refresh |
| `0380c94` | ADR-0009 and question register |
| `39f0086` | verification reconciliation |
| `8d49cea` | strict OAuth expiry validation and 429 handling |
| `2bfe532` | robust setup-state lookup |
| `06d793b` | frontend secure setup integration |
| documentation-only report commit | this report and verification reconciliation |

## M. Remaining limitations

- The GitHub App Setup URL cannot be independently retrieved through the
  available App API (`GET /app` does not expose it). The setting therefore rests
  on the owner's own configuration and observation: the owner configured the
  GitHub App Setup URL to `{CIQ_PUBLIC_URL}/api/installations/setup/callback`
  and enabled "Redirect on update" (Q-18, resolved by owner observation on
  2026-12-08). The coding agent did not change GitHub App settings.
- The live browser journey was owner-verified on 2026-12-08, not independently
  executed by the coding agent: the browser returned to
  `http://127.0.0.1:3000/onboarding?setup=complete`, the "Setup complete"
  banner appeared, `/api/me` was reloaded with the real authenticated user,
  and the existing workspace was reused rather than duplicated. The in-process
  derivation of the same flow (mocked GitHub transport, disposable DB: OAuth
  callback 302 → session, setup start 302 + `ciq_setup` cookie, setup callback
  302, workspace role `admin`, repositories visible, replay rejected) remains
  recorded separately as automated evidence and is not presented as live-browser
  evidence. The December 8 callback screenshot alone does not prove the live
  `Role: admin` assignment or visibility of specific repositories such as
  `ciq-phase0-spike` and `seekr`; administrator authorization is evidenced by
  the backend tests in `tests/security/test_installation_authorization.py`.
- GitHub does not document an installation-level user role; admin proof uses
  personal account ownership or repository-level admin flags. Installations
  with mixed admin rights cannot be initialized by CIQ and need an
  out-of-band, documented owner assignment (Q-17).
- No screenshot/recording and no independent visual inspection by the agent.
- Token expiry and concurrent refresh were exercised deterministically with
  mocks, not by waiting eight hours or spawning multiple API processes.
- Sessions and OAuth/setup state remain process-local; Redis migration is a
  documented Phase 9 item (Q-13).

## N. Acceptance matrix

| Review finding | Status | Evidence |
| --- | --- | --- |
| 1. Installation admin authority | corrected | B; ADR-0009; 17 tests; commit `a5c886d` |
| 2. Expiring token refresh | corrected | C; 10 tests; migration `d7f4a1b2c3e4`; commit `156358b` |
| 3. Required permissions | corrected | E; canonical manifest; 17 tests; live map; commit `a5c886d` |
| 4. Encryption key versioning | corrected | D; 11 tests; ADR-0008; commit `dd6a6ec` |
| 5. Verification documentation | corrected | K; final gate output; status pending review |
| 6. Frontend secure setup integration | corrected | B/F/H; 19 frontend tests; commit `06d793b` |
| 7. Strict expiry metadata | corrected | E; validation tests; commit `8d49cea` |
| 8. Rate-limit handling | corrected | F; 429 regression test; commit `8d49cea` |
| 9. Setup-state lookup | corrected | G; multi-state test; commit `2bfe532` |
| 10. Live Setup URL / callback | verified by owner | Q-18 resolved; callback landed on `/onboarding?setup=complete`, workspace reused |

## O. Final recommendation

**READY FOR INDEPENDENT REVIEW.** All code-level corrections and the owner's
live browser verification are recorded and the full gate passes. The coding
agent does not approve its own implementation; the Technical Lead decision is
awaited. Phase 3 remains not authorized and not started.
