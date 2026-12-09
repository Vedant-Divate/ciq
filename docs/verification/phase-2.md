# Phase 2 verification — GitHub identity, App installation, and repository selection

Date: 2026-12-02 (live GitHub verification and frontend sync: 2026-12-03;
end-to-end integration correction: 2026-12-07; live setup-callback
verification: 2026-12-08)
Status: **READY FOR INDEPENDENT REVIEW — pending technical-lead approval.**
The GitHub identity, installation verification, workspace provisioning,
repository selection, monitoring toggle, disconnect and installation lifecycle
paths are verified against a real PostgreSQL database and the owner's real
GitHub App credentials. The sign-in, install, onboarding and repository
selection screens were generated in Google AI Studio and synced into
`frontend/` (`docs/verification/frontend-sync.md`). The earlier review findings
(admin authority, token refresh, permission validation, key rotation) and the
integration fixes (frontend setup CTA, strict expiry validation, rate-limit
handling and robust setup lookup) are implemented and tested. The owner's live
GitHub Setup URL callback was verified on 2026-12-08 (see “Live browser
verification” below): the browser returned to
`http://127.0.0.1:3000/onboarding?setup=complete`, the “Setup complete” banner
appeared, `/api/me` was reloaded with the real authenticated user, and the
existing workspace was reused rather than duplicated. Q-18 is resolved. No
approval is claimed by the coding agent.

No Phase 3 work was started: no workflow_run ingestion, no queue, no log
pipeline, no diagnosis, no write operations against GitHub.

## What was built

### 1. GitHub client (`src/ciq/integrations/github/client.py`)

| Client | Purpose | Credentials |
|--------|---------|-------------|
| `GitHubAppClient` | App JWT (RS256, ≤ 10 min), installation token minting, installation repositories | App private key (never persisted in the DB, never logged) |
| `GitHubUserClient` | `/user`, `/user/installations`, installation repositories | OAuth user access token (encrypted at rest) |
| `GitHubClient` | OAuth code exchange, transport injection for tests | `CIQ_GITHUB_CLIENT_ID` / `CIQ_GITHUB_CLIENT_SECRET` |

- HTTP failures are mapped to typed exceptions: `GitHubUnauthorized` (401/403),
  `GitHubNotFound` (404), `GitHubRateLimited` (429), `GitHubTransientError`
  (5xx / transport error), `GitHubClientError` (everything else).
- Pagination is followed through the `Link: rel="next"` header for
  `/user/installations` and `/installation/repositories`.
- Installation tokens are minted just-in-time, used for one request and
  discarded. They are never written to the database, a log or a response.
- No GitHub write endpoint is called anywhere in the codebase.

### 2. Sessions and OAuth state

- `src/ciq/auth/session.py`: server-side session store. The cookie value is
  `<session id>.<HMAC-SHA256>` signed with `CIQ_SESSION_SECRET` and compared
  in constant time **before** any lookup, so an injected session id
  (session fixation) never reaches the store. TTL from
  `CIQ_SESSION_TTL_SECONDS` (default 24 h); logout deletes the record.
- `src/ciq/auth/authorization.py`: single-use OAuth `state` with a 10-minute
  TTL (`CIQ_OAUTH_STATE_TTL_SECONDS`). The start flow also sets a short-lived
  `ciq_oauth` nonce cookie; only the SHA-256 hash of that nonce is stored and
  the callback rejects a mismatch, which binds the callback to the browser
  that started the flow.
- `redirect_to` is only honoured for same-origin relative paths
  (`/...`, not `//host`, not absolute, no backslash), so the callback cannot
  be turned into an open redirect.

### 3. Token storage (`src/ciq/auth/encryption.py`, `user_tokens`)

- OAuth access/refresh tokens are encrypted with Fernet. `CIQ_ENCRYPTION_KEY`
  is used directly when it is a valid Fernet key and is otherwise stretched to
  a 32-byte key with HKDF-SHA256.
- Ciphertext is stored with an explicit key version prefix (`v1:<token>`) and
  the same version is persisted in the new `user_tokens.key_version` column
  (migration `c4d8e2f1a7b3`), so a rotation job can find every row written
  with an outdated key. The rotation procedure is documented in ADR-0008.
- Installation tokens are never persisted at all.

### 4. Workspace and repository service (`src/ciq/services/workspaces.py`)

- `verify_installation()` treats the browser-supplied installation id as
  untrusted: it is only accepted when it appears in `GET /user/installations`
  for the signed-in user **and** belongs to this CIQ GitHub App.
- `connect_installation()` is idempotent: reconnecting the same installation
  returns the same workspace, keeps the repository rows and keeps the
  monitoring selection.
- `sync_repositories()` upserts by the numeric GitHub repository id, preserves
  `monitoring_enabled`, disables monitoring for repositories that left the
  installation and deletes nothing. A transient GitHub failure aborts the
  sync before any row is changed.
- `set_monitoring()` is scoped to the workspace: a repository id from another
  workspace is rejected as `REPOSITORY_NOT_ACCESSIBLE`.
- `disconnect()` revokes the CIQ-side membership (the GitHub App stays
  installed); `apply_installation_status()` applies the webhook lifecycle
  (`active`, `suspended`, `removed`, `permissions_changed`) and revokes
  memberships and monitoring on uninstall.

### 5. HTTP API

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/auth/github/start` | Start GitHub authorization (state + browser nonce + redirect allowlist) |
| GET | `/api/auth/github/callback` | Validate state/nonce, exchange the code, create the session |
| POST | `/api/auth/logout` | Revoke the local session (does not uninstall the App) |
| GET | `/api/me` | Current user + workspace summaries (no token) |
| GET | `/api/permissions` | Exact read scopes and the read-only guarantees |
| GET | `/api/installations` | Installations the signed-in user can administer |
| POST | `/api/installations/{installation_id}/connect` | Verify the installation and map it to a workspace |
| GET | `/api/workspaces` | Workspaces the user can access |
| GET | `/api/workspaces/{workspace_id}` | One workspace |
| GET | `/api/workspaces/{workspace_id}/repositories` | Installed repositories |
| PATCH | `/api/workspaces/{workspace_id}/repositories/{repository_id}` | Enable/disable monitoring |
| POST | `/api/workspaces/{workspace_id}/sync` | Re-sync the repositories from GitHub |
| POST | `/api/workspaces/{workspace_id}/disconnect` | Disconnect CIQ access |
| POST | `/api/webhooks/github` | Installation lifecycle receiver (raw-body HMAC) |

Every route resolves the session cookie and the workspace membership on the
server; the frontend never decides what a user may see. Errors always use the
documented envelope:

```json
{"error": {"code": "REPOSITORY_NOT_ACCESSIBLE", "message": "…", "request_id": "req_…", "details": {}}}
```

### 6. Permission screen text (`GET /api/permissions`)

| Scope | Access | Why CIQ needs it |
|-------|--------|------------------|
| `metadata` | read | Identify the installation and the repositories it contains |
| `actions` | read | Read workflow run metadata and job logs after a failure |
| `contents` | read | Read commit metadata and selected changed-file context |
| `pull_requests` | read | Read linked pull request titles and numbers for context |

Guarantees shown to the user: CIQ never writes to a repository, reruns a
workflow, creates a branch or pull request; never executes repository code
or shell commands; installation access tokens are minted per request and
never stored.

### 7. Frontend (Google AI Studio export)

The typed client exposes `/api/me`, `/api/permissions`, the workspace
repositories and the monitoring toggle; the browser never receives a GitHub
token. The sign-in, install, onboarding and repository-selection screens were
generated in Google AI Studio from `docs/ai-studio/phase-2-prompt.md` and the
ZIP was installed into `frontend/` only. The agent removed `bun.lock` and the
generated server-side dependencies, restored the reviewed pnpm config, and
verified every generated API path against `docs/contracts/openapi-v1.json`.
The screens were **not** hand-written by the agent, and the agent did not
independently view a running UI; the owner confirmed the AI Studio preview.
Full details are in `docs/verification/frontend-sync.md`.

## Commands run and actual output

### Full quality gate (`mingw32-make verify`, Windows host)

```text
uv run ruff check .
All checks passed!
uv run ruff format --check .
87 files already formatted
uv run mypy src/ciq/domain src/ciq/diagnosis
Success: no issues found in 4 source files
uv run pytest -q
........................................................................ [ 45%]
........................................................................ [ 90%]
...............                                                          [100%]
186 passed, 7 warnings in 9.67s
uv run python scripts/export_openapi.py --check
OpenAPI contract matches C:\Users\Vedant\Desktop\Github\CIQ\docs\contracts\openapi-v1.json
docker compose config --quiet
pnpm -C frontend typecheck
$ tsc --noEmit
pnpm -C frontend lint
$ oxlint src
pnpm -C frontend test -- --run
$ vitest run "--" "--run"

 Test Files  5 passed (5)
      Tests  19 passed (19)
pnpm -C frontend build
$ vite build
✓ 1685 modules transformed.
✓ built in 332ms
```

These are the counts from the final run after the security and end-to-end
integration, CORS and redirect corrections: 186 backend tests and 19 frontend tests across 5
frontend test files. Earlier numbers in this document (118/13/3, 159/15)
describe intermediate states and are superseded by this output.

The seven warnings are the known ones: the tracked `StarletteDeprecationWarning`
(Q-09) and the `SAWarning: transaction already deassociated` notices emitted by
the Phase 1 foreign-key tests. `make verify` was run against the staged state
of every commit in this phase, not only against the final tree.

### Phase 2 focused test run (after the security corrections)

The following focused suites were re-run after the integration corrections:
`tests/unit/test_token_expiry_validation.py`, `tests/unit/test_oauth_state.py`
and `tests/security/test_installation_authorization.py` — 45 passed in 3.40s.
The earlier focused run is retained below for traceability.

```text
$ uv run pytest tests/unit/test_session.py tests/unit/test_oauth_state.py \
    tests/unit/test_github_client.py tests/unit/test_token_refresh.py \
    tests/unit/test_encryption.py tests/integration/test_workspace_service.py \
    tests/security/test_phase2_security.py \
    tests/security/test_installation_authorization.py -q
87 passed, 1 warning in 7.78s
```

The focused suite now includes token refresh, encryption/key rotation,
installation admin and permission validation. Representative test names from
the earlier Phase 2 suite are retained below for traceability; they all still
pass as part of the 87-test run.

```text
tests/unit/test_session.py::test_session_is_opaque_and_resolvable PASSED
tests/unit/test_session.py::test_tampered_cookie_is_rejected_before_lookup PASSED
tests/unit/test_session.py::test_cookie_signed_with_another_secret_is_rejected PASSED
tests/unit/test_session.py::test_expired_session_is_not_returned PASSED
tests/unit/test_session.py::test_logout_invalidates_the_session PASSED
tests/unit/test_session.py::test_new_session_id_is_issued_for_every_login PASSED
tests/unit/test_oauth_state.py::test_state_is_single_use PASSED
tests/unit/test_oauth_state.py::test_expired_state_is_rejected PASSED
tests/unit/test_oauth_state.py::test_unknown_state_is_rejected PASSED
tests/unit/test_oauth_state.py::test_browser_nonce_must_match PASSED
tests/unit/test_oauth_state.py::test_state_without_nonce_accepts_any_browser PASSED
tests/unit/test_oauth_state.py::test_only_same_origin_relative_redirects_are_accepted PASSED
tests/unit/test_github_client.py::test_exchange_code_returns_the_user_access_token PASSED
tests/unit/test_github_client.py::test_exchange_code_rejects_github_error_payload PASSED
tests/unit/test_github_client.py::test_exchange_code_treats_server_error_as_transient PASSED
tests/unit/test_github_client.py::test_installation_token_is_minted_and_repositories_are_paginated PASSED
tests/unit/test_github_client.py::test_user_installations_are_paginated PASSED
tests/unit/test_github_client.py::test_github_errors_are_mapped_to_typed_exceptions[401-GitHubUnauthorized] PASSED
tests/unit/test_github_client.py::test_github_errors_are_mapped_to_typed_exceptions[403-GitHubUnauthorized] PASSED
tests/unit/test_github_client.py::test_github_errors_are_mapped_to_typed_exceptions[404-GitHubNotFound] PASSED
tests/unit/test_github_client.py::test_github_errors_are_mapped_to_typed_exceptions[429-GitHubRateLimited] PASSED
tests/unit/test_github_client.py::test_github_errors_are_mapped_to_typed_exceptions[500-GitHubTransientError] PASSED
tests/integration/test_workspace_service.py::test_connect_installation_creates_workspace_membership_and_repositories PASSED
tests/integration/test_workspace_service.py::test_connect_installation_is_idempotent PASSED
tests/integration/test_workspace_service.py::test_connect_rejects_installation_not_owned_by_the_signed_in_user PASSED
tests/integration/test_workspace_service.py::test_connect_rejects_installation_of_another_github_app PASSED
tests/integration/test_workspace_service.py::test_sync_preserves_monitoring_selection_and_keeps_removed_repositories PASSED
tests/integration/test_workspace_service.py::test_failed_sync_keeps_existing_repository_rows PASSED
tests/integration/test_workspace_service.py::test_monitoring_toggle_is_scoped_to_the_workspace PASSED
tests/integration/test_workspace_service.py::test_disconnect_revokes_the_membership PASSED
tests/integration/test_workspace_service.py::test_installation_status_change_disables_monitoring_and_revokes_access PASSED
tests/security/test_phase2_security.py::test_callback_without_state_is_rejected PASSED
tests/security/test_phase2_security.py::test_callback_with_unknown_state_is_rejected PASSED
tests/security/test_phase2_security.py::test_state_cannot_be_replayed PASSED
tests/security/test_phase2_security.py::test_state_from_another_browser_is_rejected PASSED
tests/security/test_phase2_security.py::test_callback_without_nonce_cookie_is_rejected PASSED
tests/security/test_phase2_security.py::test_successful_callback_sets_an_opaque_httponly_cookie PASSED
tests/security/test_phase2_security.py::test_session_cookie_cannot_be_forged PASSED
tests/security/test_phase2_security.py::test_me_requires_a_session PASSED
tests/security/test_phase2_security.py::test_workspace_routes_reject_non_members PASSED
tests/security/test_phase2_security.py::test_monitoring_toggle_rejects_a_repository_of_another_workspace PASSED
tests/security/test_phase2_security.py::test_webhook_rejects_an_invalid_signature PASSED
tests/security/test_phase2_security.py::test_webhook_accepts_a_valid_signature PASSED
tests/security/test_phase2_security.py::test_webhook_ignores_unsupported_events PASSED
tests/security/test_phase2_security.py::test_api_responses_never_expose_the_user_access_token PASSED
tests/security/test_phase2_security.py::test_oauth_state_store_is_single_use_across_the_application PASSED

======================== 87 passed, 1 warning in 7.78s ========================
```

### Migrations

```text
$ uv run alembic heads
d7f4a1b2c3e4 (head)

$ uv run alembic current
d7f4a1b2c3e4 (head)
```

`c4d8e2f1a7b3` adds `user_tokens.key_version` (NOT NULL, server default `v1`).
`d7f4a1b2c3e4` adds nullable `user_tokens.refresh_token_expires_at` for the six
month refresh-token lifetime. Both are forward migrations on top of the Phase
2 `user_tokens` table (`99fca62b94da`); no earlier migration was modified and
the Phase 1 head `02636bf480f9` is untouched.

```text
$ CIQ_DATABASE_URL=.../ciq_phase2_fix_mig uv run alembic upgrade head
$ CIQ_DATABASE_URL=.../ciq_phase2_fix_mig uv run alembic downgrade -1
$ CIQ_DATABASE_URL=.../ciq_phase2_fix_mig uv run alembic upgrade head
has_refresh_token_expires_at: True
has_key_version: True
existing_token_rows_preserved: True
disposable_db_dropped
```

The disposable database was dropped after the smoke test; the development
volume was not deleted.

### Contract

```text
$ uv run python scripts/export_openapi.py
wrote C:\Users\Vedant\Desktop\Github\CIQ\docs\contracts\openapi-v1.json

$ uv run python scripts/export_openapi.py --check
OpenAPI contract matches C:\Users\Vedant\Desktop\Github\CIQ\docs\contracts\openapi-v1.json
```

The contract now contains the 18 documented paths:

```text
/api/auth/github/callback   /api/auth/github/start   /api/auth/logout
/api/health   /api/installations   /api/installations/setup/start
/api/installations/setup/callback   /api/installations/{installation_id}/connect
/api/me   /api/permissions   /api/ready   /api/webhooks/github
/api/workspaces   /api/workspaces/{workspace_id}
/api/workspaces/{workspace_id}/disconnect
/api/workspaces/{workspace_id}/repositories
/api/workspaces/{workspace_id}/repositories/{repository_id}
/api/workspaces/{workspace_id}/sync
```

## Tests and fixtures

| File | Level | Covers |
|------|-------|--------|
| `tests/unit/test_session.py` | unit | Opaque session ids, signed cookie, forged cookie, wrong secret, expiry, logout invalidation, rotation |
| `tests/unit/test_oauth_state.py` | unit | Single-use state, expiry, unknown state, nonce binding, open-redirect rejection |
| `tests/unit/test_github_client.py` | unit | OAuth exchange, token refresh, GitHub error payload, 5xx as transient, installation-token minting, pagination, error mapping |
| `tests/unit/test_token_refresh.py` | unit/PostgreSQL | Expiry-window refresh, token rotation, expiry metadata, no unnecessary refresh, expired/revoked/invalid refresh, transient 5xx preserves storage, no token values in logs |
| `tests/unit/test_encryption.py` | unit | Version-aware encrypt/decrypt, historical keys, unknown version rejection, invalid ciphertext, multi-row re-encryption, no key material in logs |
| `tests/security/test_installation_authorization.py` | security/PostgreSQL | Setup admin proof, spoofed id, foreign App, read-level user, replay/expiry/cross-browser/duplicate state, owner preservation, all four permissions |
| `tests/integration/test_workspace_service.py` | PostgreSQL | Installation verification, spoofed/foreign installation rejection, idempotent connect, sync keeps the monitoring selection, failed sync keeps rows, monitoring scoping, disconnect, uninstall lifecycle |
| `tests/security/test_phase2_security.py` | API | Missing/unknown/replayed state, cross-browser state, missing nonce cookie, session fixation, missing membership, cross-workspace tampering, webhook signature, unsupported events, no token in any response |
| `tests/conftest.py` | fixture | Ephemeral RSA key for fake App JWTs, `httpx.MockTransport` GitHub client factory, savepoint-isolated PostgreSQL session factory (Phase 1 pattern, reused) |

The GitHub API is always mocked (`httpx.MockTransport`); no test performs a
network call and no test uses a real credential. The integration tests run
against the disposable `ciq_test` database and are rolled back after each
test.

## Manual verification

The transcript below was produced by driving the **real** CIQ application
(FastAPI routes, services, repositories, PostgreSQL) with a mocked GitHub
transport, in a disposable `ciq_phase2_evidence` database that was dropped
after the run. Every credential in the transcript is redacted.

**Historical / pre-correction evidence:** this transcript predates the
administrator-authority and permission-validation corrections. The mocked
installation payload shows only three permissions and the plain connect
response shows `role: admin`; neither describes the current implementation.
Current behavior is recorded in the live permission map and the security test
sections below, not in this transcript.

### Authorization start and callback

```text
$ GET /api/auth/github/start?redirect_to=/app/repositories   ->  302
Location: https://github.com/login/oauth/authorize?client_id=Iv1.****&redirect_uri=http%3A%2F%2Flocalhost%3A8000%2Fapi%2Fauth%2Fgithub%2Fcallback&scope=read%3Auser&state=_l0JpVgUYKEi...
Set-Cookie: ciq_oauth=<redacted-session-id>.<redacted-hmac>; HttpOnly; SameSite=lax; Path=/

$ GET /api/auth/github/callback?code=...&state=not-the-issued-state   ->  400
{
  "error": {
    "code": "INVALID_STATE",
    "message": "Invalid or expired state parameter",
    "request_id": "req_lMa4w8r1NAiGPIdb",
    "details": {}
  }
}

$ GET /api/auth/github/callback?code=...&state=<issued-state>   ->  302
Location: /app/repositories
Set-Cookie: ciq_session=<redacted-session-id>.<redacted-hmac>; HttpOnly; SameSite=lax; Path=/; Max-Age=86400

$ GET /api/auth/github/callback?code=...&state=<same-state>   ->  400
{
  "error": {
    "code": "INVALID_STATE",
    "message": "Invalid or expired state parameter",
    "request_id": "req_KRHn3RZj6V2zffdN",
    "details": {}
  }
}
```

The `state` is accepted once; a replay and a wrong state are both rejected
with `INVALID_STATE` and no session cookie is issued.

### Current user and permission screen

```text
$ GET /api/me   ->  200
{
  "user": {
    "user_id": "b32b6995-48db-441e-8052-a0558645922a",
    "github_user_id": 4242,
    "github_login": "octocat",
    "avatar_url": null
  },
  "workspaces": []
}

$ GET /api/permissions   ->  200
{
  "app_slug": "ciq-phase0-dev",
  "scopes": [
    {"scope": "metadata", "access": "read", "reason": "Identify the installation and the repositories it contains."},
    {"scope": "actions", "access": "read", "reason": "Read workflow run metadata and job logs after a failure."},
    {"scope": "contents", "access": "read", "reason": "Read commit metadata and selected changed-file context."},
    {"scope": "pull_requests", "access": "read", "reason": "Read linked pull request titles and numbers for context."}
  ],
  "guarantees": [
    "CIQ never writes to a repository, reruns a workflow, creates a branch or pull request.",
    "CIQ never executes repository code or shell commands.",
    "Installation access tokens are minted per request and never stored."
  ]
}
```

### Installation verification and workspace provisioning

```text
$ GET /api/installations   ->  200
{
  "installations": [
    {
      "installation_id": 187882769,
      "account_login": "Vedant-Divate",
      "account_type": "User",
      "target_type": "User",
      "app_id": 6009287,
      "repository_selection": "selected",
      "permissions": {"metadata": "read", "actions": "read", "contents": "read"},
      "suspended": false
    }
  ]
}

$ POST /api/installations/999999999/connect   ->  404
{
  "error": {
    "code": "INSTALLATION_NOT_ACCESSIBLE",
    "message": "Installation is not accessible with the signed-in GitHub account",
    "request_id": "req_UIV3-ZAua3--3N_T",
    "details": {}
  }
}

$ POST /api/installations/187882769/connect   ->  200
{
  "workspace": {
    "id": "03a68f96-0ebf-4643-ae22-b7ba53bdd967",
    "installation_id": 187882769,
    "account_login": "Vedant-Divate",
    "account_type": "User",
    "status": "active",
    "role": "admin",
    "repository_count": 2,
    "monitored_repository_count": 0
  },
  "repositories": [
    {"id": "6c839896-9b49-45be-83be-2b7b5112e10c", "github_repo_id": 555001,
     "owner": "Vedant-Divate", "name": "ciq-phase0-spike",
     "full_name": "Vedant-Divate/ciq-phase0-spike", "default_branch": "main",
     "private": false, "monitoring_enabled": false, "last_seen_at": null},
    {"id": "f7a75195-1025-4d41-b92c-bb43c7ce15e2", "github_repo_id": 555002,
     "owner": "Vedant-Divate", "name": "ciq-phase2-demo",
     "full_name": "Vedant-Divate/ciq-phase2-demo", "default_branch": "main",
     "private": true, "monitoring_enabled": false, "last_seen_at": null}
  ]
}
```

The spoofed installation id (`999999999`, not owned by the signed-in account)
is rejected before any row is written.

### Repository selection and monitoring

```text
$ GET /api/workspaces/03a68f96-0ebf-4643-ae22-b7ba53bdd967/repositories   ->  200
{ "repositories": [ …the two repositories above… ] }

$ PATCH /api/workspaces/03a68f96-0ebf-4643-ae22-b7ba53bdd967/repositories/6c839896-9b49-45be-83be-2b7b5112e10c   ->  200
{
  "id": "6c839896-9b49-45be-83be-2b7b5112e10c",
  "github_repo_id": 555001,
  "owner": "Vedant-Divate",
  "name": "ciq-phase0-spike",
  "full_name": "Vedant-Divate/ciq-phase0-spike",
  "default_branch": "main",
  "private": false,
  "monitoring_enabled": true,
  "last_seen_at": null
}

$ PATCH /api/workspaces/03a68f96-0ebf-4643-ae22-b7ba53bdd967/repositories/00000000-0000-0000-0000-000000000000   ->  404
{
  "error": {
    "code": "REPOSITORY_NOT_ACCESSIBLE",
    "message": "Repository not found",
    "request_id": "req_n7RF02V76UGeqIEs",
    "details": {}
  }
}

$ POST /api/workspaces/03a68f96-0ebf-4643-ae22-b7ba53bdd967/sync   ->  200
{
  "repositories": [
    { … "github_repo_id": 555001 … "monitoring_enabled": true,
      "last_seen_at": "2026-12-02T11:35:21.172291Z" },
    { … "github_repo_id": 555002 … "monitoring_enabled": false,
      "last_seen_at": "2026-12-02T11:35:21.176745Z" }
  ]
}
```

The monitoring selection survives the re-sync, and a repository id that does
not belong to the workspace is rejected.

### Session forgery

```text
$ GET /api/me (cookie ciq_session=attacker-session-id.deadbeef)   ->  401
{
  "error": {
    "code": "UNAUTHENTICATED",
    "message": "Sign in with GitHub to continue",
    "request_id": "req_w-kcAsWQYjGiedUd",
    "details": {}
  }
}
```

### Database records (opaque CIQ ids only)

```text
-- users
   id=b32b6995-48db-441e-8052-a0558645922a github_user_id=4242 login=octocat

-- user_tokens (ciphertext redacted)
   id=b9e75af9-a4d1-4e65-84b1-c1b864733ff1 user_id=b32b6995-48db-441e-8052-a0558645922a
   provider=github key_version=v1 scopes=read:user expires_at=2026-12-02 19:35:20+00:00
   access_token_encrypted=<redacted 123 bytes>

-- workspaces
   id=03a68f96-0ebf-4643-ae22-b7ba53bdd967 installation_id=187882769
   account_login=Vedant-Divate status=active

-- workspace_members
   id=6fdc403a-eda2-4676-a963-96fb3d9d7472 workspace_id=03a68f96-0ebf-4643-ae22-b7ba53bdd967
   user_id=b32b6995-48db-441e-8052-a0558645922a role=admin revoked_at=None

-- repositories
   id=6c839896-9b49-45be-83be-2b7b5112e10c workspace_id=03a68f96-… github_repo_id=555001
   full_name=Vedant-Divate/ciq-phase0-spike private=False monitoring_enabled=True
   id=f7a75195-1025-4d41-b92c-bb43c7ce15e2 workspace_id=03a68f96-… github_repo_id=555002
   full_name=Vedant-Divate/ciq-phase2-demo private=True monitoring_enabled=False

-- audit_events (minimal, no payload bodies)
   id=9a9aecf5-… event_type=workspace.connected        target_type=workspace
   id=2386480a-… event_type=workspace.repositories_synced target_type=workspace
   id=dd34de8a-… event_type=repository.monitoring_changed target_type=repository
   id=db4f5193-… event_type=workspace.repositories_synced target_type=workspace
```

No token, key or webhook payload is stored in any of these tables.

### Disconnect and uninstall

```text
$ POST /api/workspaces/03a68f96-0ebf-4643-ae22-b7ba53bdd967/disconnect   ->  200
{
  "workspace_id": "03a68f96-0ebf-4643-ae22-b7ba53bdd967",
  "disconnected": true
}

$ GET /api/workspaces/03a68f96-0ebf-4643-ae22-b7ba53bdd967/repositories   ->  404
{
  "error": {
    "code": "WORKSPACE_NOT_ACCESSIBLE",
    "message": "Workspace not found",
    "request_id": "req_pIwBMmViCI2NdGlR",
    "details": {}
  }
}

$ POST /api/webhooks/github (x-github-event: installation, action: deleted)   ->  202
{
  "status": "processed",
  "event": "installation",
  "action": "deleted"
}

$ POST /api/webhooks/github (invalid signature)   ->  401
{
  "error": {
    "code": "INVALID_SIGNATURE",
    "message": "Webhook signature verification failed",
    "request_id": "req_dfXePHmsUTgTftFs",
    "details": {}
  }
}

-- workspace + memberships after uninstall
   id=03a68f96-0ebf-4643-ae22-b7ba53bdd967 installation_id=187882769 status=removed
      uninstalled_at=2026-12-02 11:35:21+00:00
   member id=6fdc403a-… role=admin revoked_at=2026-12-02 11:35:21+00:00
   repository id=6c839896-… github_repo_id=555001 monitoring_enabled=False
   repository id=f7a75195-… github_repo_id=555002 monitoring_enabled=False

-- plaintext token scan of the API responses printed above
   user/installation token present in /api/me or /api/permissions: []
```

Disconnect removes the CIQ-side access only (the GitHub App stays installed);
the uninstall webhook marks the workspace `removed`, revokes the membership
and disables monitoring for every repository.

### Live GitHub App verification (read-only, owner credentials)

With the owner's real `.env` credentials and App private key, the client was
exercised against GitHub itself. No token was printed or persisted and no
write endpoint was called.

```text
$ uv run python <temp>/live_app_check.py   # temporary local script, not committed
app_id_matches: True
get_installation_ok: True
installation_id_matches: True
account_login_present: True
list_repositories_ok: True
repository_count: 1
all_repositories_have_numeric_ids: True
```

The OAuth start endpoint was also exercised against the real configuration:
it returned 302 to `github.com/login/oauth/authorize`, with `client_id` equal
to the configured value, `redirect_uri` equal to
`http://localhost:8000/api/auth/github/callback`, `scope=read:user`, a
non-empty `state` and an `HttpOnly`/`SameSite=lax` `ciq_oauth` cookie. A wrong
state was rejected with `INVALID_STATE` without any token exchange.

The live check found a real client defect: GitHub returns the installation
token expiry as an ISO 8601 string (`2026-12-03T05:38:23Z`), while the client
called `int()` on it, so every installation repository listing failed with
`ValueError`. Fixed in `43abd77` with a regression test using the real
response shape.

### Live GitHub journey (owner-approved, 2026-12-03)

With the owner's real OAuth client credentials and a real browser approval on
GitHub, the full journey was executed against the local backend. The browser
could not load the local start endpoint through VS Code's port-preview, so the
flow was started by a local script that retained the `ciq_oauth` nonce; the
owner approved on GitHub and copied the final callback URL from the browser
address bar. The script then replayed that exact callback with the correct
nonce. Every call below hit the real GitHub API and the real PostgreSQL DB.
No code, state, token or cookie value is reproduced here.

```text
oauth callback: status=302, session_cookie_set: True
GET /api/me:             status=200, github_login_present: True
GET /api/installations:  status=200, installation_count: 1
POST /api/installations/999999999/connect: status=404, INSTALLATION_NOT_ACCESSIBLE
POST /api/installations/187882769/connect: status=200, repository_count: 1
GET  /api/workspaces/{id}/repositories:    status=200, listed_count: 1
PATCH /api/workspaces/{id}/repositories/{id}: status=200, monitoring_enabled: True
PATCH foreign repository id: status=404, REPOSITORY_NOT_ACCESSIBLE
POST /api/workspaces/{id}/sync: status=200, monitoring selection preserved
POST /api/workspaces/{id}/disconnect: status=200, disconnected: True
GET  /api/workspaces/{id}/repositories: status=404 after disconnect
POST /api/installations/187882769/connect: status=200, workspace restored
```

Two defects found during this live verification were fixed and re-verified:
ISO-formatted token expiry (`43abd77`) and the default-body 404 (`c26c146`).
A nonce mismatch used to burn the single-use state and force a new flow; that
was fixed in `30abbfc`, which is what allowed the callback replay above.

**Scope of this evidence:** the journey recorded above predates the
administrator-authority correction. Under the corrected implementation the
same plain `connect` call returns `member`, not `admin`; `admin` requires the
setup flow. At the time of that transcript the live setup callback had not
been executed against GitHub; it was subsequently verified by the owner on
2026-12-08 (see “Live browser verification” below). The mocked-transport and
PostgreSQL coverage is in `tests/security/test_installation_authorization.py`.

### Real installation permission map (App API, 2026-12-03)

```text
$ GET /app/installations/187882769 (App JWT)
installation_id: 187882769
app_id: 6009287
repository_selection: selected
permissions: {actions: read, contents: read, metadata: read, pull_requests: read}
```

All four ADR-0004 read permissions are present on the real installation. The
earlier mocked example in this document that showed only three was from a
test fixture, not the live installation, and validation now rejects such a
payload with `PERMISSIONS_INSUFFICIENT`.

### Security corrections after independent review

| Finding | Correction | Evidence |
| --- | --- | --- |
| Member could become admin from a listing | Setup state + account/repository admin proof; plain connect grants member | `ADR-0009`, 17 tests in `tests/security/test_installation_authorization.py` |
| Expiring token never refreshed | 5-minute window, `FOR UPDATE` row lock, rotated refresh token, forward migration | 10 tests in `tests/unit/test_token_refresh.py` |
| Permissions not validated | Canonical manifest, App-side validation before activation, `PERMISSIONS_INSUFFICIENT` | Same 17-test suite; live permission map above |
| ADR claimed old ciphertext decryptable | Version-aware keyring with previous key, safe rotation procedure | 11 tests in `tests/unit/test_encryption.py`, updated ADR-0008 |


### Phase 2 frontend screens (AI Studio export, 2026-12-03)

The sign-in, install, onboarding and repository-selection screens were
generated in Google AI Studio from `docs/ai-studio/phase-2-prompt.md` and
exported as a ZIP. The ZIP was inspected, stripped of `bun.lock`, the
`@google/genai`/`express`/`dotenv`/ESLint dependencies and the unpinned
`oxlint` version, and installed into `frontend/` only. The reviewed pnpm
config files were restored from git and all generated API paths were checked
against `docs/contracts/openapi-v1.json`.

The export was not regenerated. On 2026-12-07 the existing screens were
updated in place: `InstallPage` now starts installation through
`GET /api/installations/setup/start` with a plain top-level anchor;
`OnboardingPage` separates administrator setup from plain member connect and
reloads `/api/me` after the callback. The callback now redirects to
`/onboarding?setup=complete`, not the synthetic demo `/app`.

```text
pnpm -C frontend typecheck: passed
pnpm -C frontend lint:      passed
pnpm -C frontend test -- --run: 5 files, 19 tests passed
pnpm -C frontend build:     1685 modules transformed, build passed
mingw32-make verify:        exit 0, 186 backend + 19 frontend tests
```

Full export details are in `docs/verification/frontend-sync.md`. No
screenshots or recording were produced in this environment; the AI Studio
preview was confirmed by the owner before export.

### In-process end-to-end setup verification (mocked GitHub, 2026-12-07)

The full setup path was exercised against the real FastAPI application with a
mocked GitHub transport and a disposable PostgreSQL database (dropped after
the run). No live GitHub callback is claimed by this evidence; it proves the
backend state/cookie/redirect chain and role assignment.

```text
oauth_callback_status: 302
me_status: 200
setup_start_status: 302
setup_redirect_host: github.com
setup_redirect_has_state: True
setup_cookie_set: True
setup_callback_status: 302
setup_callback_location: http://127.0.0.1:3000/onboarding?setup=complete
me_after_status: 200
workspace_count: 1
workspace_role: admin
workspace_id_is_uuid: True
repositories_status: 200
repository_count: 1
replay_status: 400
replay_code: INVALID_SETUP_STATE
disposable_db_dropped
```

### Live browser verification, partial (owner, 2026-12-08)

The owner confirmed by screenshot that after GitHub sign-in the browser lands
on `http://127.0.0.1:3000/onboarding` (frontend origin, not the API), that
`/api/me` shows the real signed-in GitHub user and one workspace with
`Role: admin`, and that `GET /api/installations` lists all four read scopes
(`actions:read`, `contents:read`, `metadata:read`, `pull_requests:read`).
The "Start secure setup as administrator" CTA and the "Connect as member"
CTA are visible in `OnboardingPage`. The role shown is the pre-correction
workspace owner from earlier evidence; this screenshot does not by itself
prove the new setup callback path.

The owner then clicked "Start secure setup as administrator": the browser
left CIQ and reached GitHub's installation confirmation at
`https://github.com/settings/installations/187882769`, showing a GitHub sudo
challenge ("Confirm access", signed in as `@Vedant-Divate`). This confirms
the backend setup start redirect reaches GitHub; the GitHub approval and
return callback are still in progress.

The owner then completed GitHub's sudo confirmation and reached the
installation settings page for `187882769`, which displayed all four approved
read scopes ("Read access to actions, code, metadata, and pull requests") and
two selected repositories. Adding a repository and saving did **not** call the
Setup URL: the App's "Redirect on update" setting was unchecked. This is
recorded in ADR-0009 and Q-18 as an owner-controlled configuration requirement;
no App settings were changed by the agent.

After the owner enabled "Redirect on update" and repeated the setup, the
live callback succeeded: the browser returned to
`http://127.0.0.1:3000/onboarding?setup=complete`, the "Setup complete" banner
was displayed, `/api/me` was reloaded, and the same live signed-in user with
one workspace was shown. The workspace was correctly **reused**, not
duplicated. (Opaque UUIDs and redacted values only; no cookie, state or token
values were recorded.)

### Remaining actions

1. **Owner (completed):** the GitHub App Setup URL is configured, "Redirect
   on update" was enabled, and the live sign-in → secure setup → GitHub
   install → callback journey was verified (evidence above). Q-18 is resolved
   by owner observation; `GET /app` still cannot expose the setting
   programmatically. No GitHub App settings were changed by the agent.
2. **Technical Lead:** independent review and explicit approval of this gate.
   The coding agent does not approve its own implementation. Phase 3 has not
   started.

## Security/privacy checks

- **No credential reaches the browser.** The only browser credential is the
  opaque `ciq_session` cookie. A scan of the API responses for the user and
  installation tokens returned an empty list, and
  `test_api_responses_never_expose_the_user_access_token` asserts it.
- **Tokens at rest.** OAuth tokens are Fernet-encrypted with a version
  prefix; the database only holds ciphertext (`access_token_encrypted=<redacted>`).
  Installation tokens are never persisted.
- **CSRF / state.** The `state` is random, single-use, expires after 10
  minutes and is bound to a browser nonce cookie; the callback rejects a
  mismatch, a replay and an unknown state with `INVALID_STATE`.
- **Session fixation.** The cookie value is signed with
  `CIQ_SESSION_SECRET` and verified in constant time before the session id
  is used; a forged cookie returns `UNAUTHENTICATED`.
- **Tenancy.** Workspace membership is resolved on the server; a foreign
  workspace returns `WORKSPACE_NOT_ACCESSIBLE` (404, so ids cannot be
  enumerated) and a foreign repository returns `REPOSITORY_NOT_ACCESSIBLE`.
- **Webhook.** The raw body is verified against `X-Hub-Signature-256` with a
  constant-time comparison, malformed digests and oversized bodies are
  rejected, and no payload body is persisted.
- **Read-only GitHub App.** No write endpoint is called; the permission
  manifest states the four read scopes and the guarantees to the user.
- **Secrets.** The App private key and the webhook secret stay in the
  gitignored `.secrets/` directory; `.env.example` only contains placeholders.
  No token, key or private log is committed.
- **Domain purity.** `domain/` and `diagnosis/` remain free of FastAPI,
  SQLAlchemy, Redis, GitHub SDK and frontend imports.

## Deviations / ADRs

- [ADR-0007](../decisions/ADR-0007-api-route-prefix.md): every endpoint uses
  the single `/api` prefix that Phase 0 shipped instead of the `/api/v1`
  prefix in `PROJECT.md` §7.7. The deviation is recorded before the code was
  committed.
- [ADR-0008](../decisions/ADR-0008-session-and-token-storage.md): session
  cookie signing, browser-bound OAuth state, version-aware encrypted token
  storage, refresh/rotation and the key rotation procedure.
- [ADR-0009](../decisions/ADR-0009-installation-admin-and-permissions.md):
  setup-based administrator authority and the canonical four-permission
  manifest, including the undocumented setup-callback limitation.
- `docs/questions.md` Q-12 … Q-17 record the route prefix, in-memory
  session/state stores, the corrected MVP role rule, the resolved live journey
  and AI Studio export, and the setup-callback limitation.
- **Fixed while verifying this phase:** the previous Phase 2 auth commit
  (`7db31c5`) added `/api/auth` routes without regenerating
  `docs/contracts/openapi-v1.json`, so `make verify` failed the contract
  drift check on a clean checkout. Fixed in `9508e3d`.
- **Fixed while verifying this phase:** `.pre-commit-config.yaml` pinned the
  ruff hook to `v0.6.9` while the project locks ruff `0.17.6`; the two
  versions format asserts differently, so every commit failed the hook.
  Aligned in `0b9207c`.
- **Fixed while running the live browser UI:** the OAuth callback also used a
  relative `/app` redirect and landed on `127.0.0.1:8000/app` (404) after
  sign-in. It now redirects to `${CIQ_FRONTEND_URL}/onboarding`.
- **Fixed while running the live browser UI:** the frontend on port 3000
  received `NETWORK_ERROR` for `/api/permissions` because the API had no CORS
  middleware. `4c18a3b` adds credentialed CORS for the configured dev origins.
- **Fixed while configuring the owner environment:** the real GitHub API
  returns `expires_at` as an ISO 8601 string, which broke the installation
  repository listing. `43abd77` parses both numeric and ISO timestamps.
- The in-memory session and OAuth-state stores are a deliberate Phase 2
  simplification; they must move to Redis before the first multi-replica
  deployment (Phase 9), as recorded in ADR-0008 and `docs/questions.md` Q-13.

## Commits

- `9508e3d` `fix(contracts): regenerate OpenAPI contract for the auth routes`
- `0b9207c` `chore(tooling): align pre-commit ruff with the locked version`
- `420819d` `feat(github): add installation verification and repository sync service`
- `2842d4d` `feat(api): add GitHub sign-in, workspace and repository endpoints`
- `a3a4a39` `feat(webhook): handle GitHub installation lifecycle events`
- `9b52716` `test(auth): cover callback state, sessions and repository authorization`
- `6ac8d27` `feat(frontend): add Phase 2 API client and sign-in contract`
- `cba55bb` `docs(decisions): record Phase 2 route prefix and session design`
- `1ce93dd` `chore(env): document Phase 2 session and webhook settings`
- `7db31c5` `feat(auth): add GitHub user authorization and secure sessions` (earlier in this phase)
- `43abd77` `fix(github): accept ISO installation token expiry`
- `c26c146` `fix(api): use error envelope for unmatched routes`
- `30abbfc` `fix(auth): keep OAuth state usable after a nonce mismatch`
- `513cd9d` `docs(verification): confirm the live GitHub journey`
- `77c2161` `feat(frontend): sync Phase 2 screens from AI Studio export`
- `a5c886d` `security(github): verify permissions and setup admin authority`
- `dd6a6ec` `security(auth): add version-aware encryption keyring`
- `156358b` `feat(auth): refresh expiring GitHub user tokens`
- `0380c94` `docs(decisions): record installation admin and permission rules`
- `39f0086` `docs(verification): reconcile Phase 2 gate after security corrections`
- `8d49cea` `fix(auth): validate OAuth expiry metadata strictly`
- `2bfe532` `fix(auth): resolve setup state by user and browser nonce`
- `06d793b` `feat(frontend): wire secure installation setup into existing screens`
- `4c18a3b` `fix(api): allow frontend origins to call API with cookies`
- `7e1f245` `docs(verification): record CORS fix and final counts`
- `f30b2f7` `docs(verification): record in-process setup flow verification`
- `fix(api): redirect setup callback to configured frontend origin` (this correction)

Phase 3 has not been started.
