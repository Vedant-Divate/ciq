# ADR-0009: Installation administrator authority and required permissions

- Status: accepted
- Date: 2026-12-03
- Phase: 2 (security correction)
- Owners: CIQ project (human-directed agent build)

## Context

The first Phase 2 implementation assigned `ROLE_ADMIN` to any user whose
installation id appeared in `GET /user/installations`. GitHub documents that
endpoint as listing installations for which the user has explicit `read`,
`write` or `admin` access; it returns **no installation-level user role**. A
read-only user could therefore become a CIQ workspace administrator.

The proposed setup-URL callback was investigated against official GitHub
documentation. GitHub documents only `installation_id` on the setup URL and
explicitly warns that it can be spoofed. `state` may be added to the
*installation URL* and is preserved, but the current docs do not guarantee it
on the setup callback; `setup_action` is not documented by GitHub at all.
Those values therefore cannot be the sole authorization proof.

Separately, ADR-0004 requires four read-only installation permissions, but
the Phase 2 report recorded only three and `verify_installation()` checked
only the App id.

## Decision

1. `connect_installation()` grants **member** only. A listing in
   `/user/installations` is treated as access, not administration.
2. Administrator authority requires a separate setup flow:
   - `GET /api/installations/setup/start` creates a short-lived, single-use
     state bound to the signed-in CIQ user and a `ciq_setup` browser nonce
     cookie, then redirects to GitHub's installation URL with `state`.
   - `GET /api/installations/setup/callback` requires the CIQ session, checks
     the state (by token, or by user + nonce because GitHub does not document
     returning `state` on the setup callback), verifies the installation id
     against the user's accessible installations and the App-side installation
     record, and requires either ownership of a personal installation account
     or documented `permissions.admin` on **every** repository returned by
     `GET /user/installations/{id}/repositories`.
   - Only then is the state consumed and the initial `ROLE_ADMIN` assigned.
     If a workspace already has an active admin, their role is preserved and
     the new user is added as a member.
   - Duplicate, replayed, expired and cross-browser callbacks are rejected.
3. One canonical manifest in
   `src/ciq/integrations/github/permissions.py` defines the four approved
   read permissions. `GET /api/permissions` and installation validation both
   derive from it. An installation missing any permission, or granting a
   different access level, is rejected with `PERMISSIONS_INSUFFICIENT` and
   the exact missing entries — no workspace is created or activated.

## GitHub App Setup URL configuration

The GitHub App's configured **Setup URL must be exactly**:

```text
{CIQ_PUBLIC_URL}/api/installations/setup/callback
```

For updates to an already-installed App, the GitHub App setting
**"Redirect on update"** must also be enabled; otherwise GitHub saves the
installation change but does not call the Setup URL. Owner-controlled setting,
not changed by the agent.

For local development with the committed example settings this is
`http://localhost:8000/api/installations/setup/callback` (or the matching
`127.0.0.1` form if that is the registered callback host). The browser start
flow and the Setup URL must use the same host so the `ciq_setup` cookie is
sent back. This is a GitHub App settings change and must be made by the owner;
`GET /app` does not expose the configured Setup URL, so CIQ cannot verify it
programmatically. Until the owner confirms it, the live setup callback is an
outstanding manual verification item.

## Consequences

- The setup callback's `installation_id` is never trusted by itself.
- `setup_action` is accepted but ignored; no undocumented callback parameter
  is treated as proof.
- Admin proof through repository flags is strongest for installations whose
  repositories are all administered by the user. For installations with many
  repositories where the user has mixed rights, setup initialization is
  refused and the CIQ-side owner must be assigned by an out-of-band,
  documented process. This limitation is recorded in `docs/questions.md`.
- An existing installation with insufficient permissions must be updated by
  the account owner in GitHub before CIQ will connect it.

## Verification

`tests/security/test_installation_authorization.py` covers the authorized
setup, spoofed ids, foreign App ids, read-level users, replay, expiry,
cross-browser state, duplicate callbacks, owner preservation and every
required permission, including incorrect access levels.
