# ADR-0004: GitHub integration permissions and Phase 0 spike scope

- Status: accepted for the read-only design; live App verification still open
- Date: 2026-12-01
- Phase: 0
- Owners: CIQ project (human-directed agent build)

## Context

Section 6.5 proposes minimum read-only GitHub App permissions:
Metadata (read), Actions (read), Contents (read), Pull requests (read). No write
permission is allowed. Phase 0 asks for a development App and a real
`workflow_run.completed` delivery. No App credentials, private key, webhook
secret or installed test App existed on this machine, and GitHub Apps cannot be
created through the CLI/API. The human chose a proxy spike against a dedicated
disposable repository.

## Decision

- Keep the requested App permission set unchanged: read-only Metadata, Actions,
  Contents and Pull requests.
- Prove endpoint behavior in Phase 0 with a dedicated test repository
  (`Vedant-Divate/ciq-phase0-spike`) using the authenticated `gh` CLI token
  (scopes `repo`, `workflow`) strictly for read-only GET calls. This token is
  not stored, printed or used for writes through the application.
- Implement signature validation as an isolated helper using raw-body
  HMAC-SHA256 and `hmac.compare_digest`; no webhook receiver or persistence is
  added in Phase 0.
- Treat the real App installation, real webhook delivery and installation
  token behavior as an open manual check (see `docs/questions.md`).

## Consequences

- Endpoint status evidence is real, but authorization is proven with a user
  token rather than an installation token. A later phase must repeat the
  matrix with the read-only App before claiming MVP integration readiness.
- No secret, private key, webhook secret or token is committed; the spike
  script obtains the token from the local `gh` keyring at runtime and never
  prints it.
- The log redirect is fetched with a clean client because the pre-signed URL
  rejects the API Bearer header; log bytes stay in memory and are discarded.

## Verification

Endpoint/permission matrix and statuses are recorded in
`docs/verification/phase-0.md`; signature tests cover valid, tampered, missing
and malformed headers.
