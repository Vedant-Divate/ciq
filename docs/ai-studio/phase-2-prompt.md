# AI Studio prompt — CIQ Phase 2 screens

Use this prompt verbatim in a **new session of the existing CIQ project** in
Google AI Studio. Keep the Phase 0 design tokens, typography and layout
(ODesignMD / Vercel-inspired light-neutral palette). Do **not** redesign the
application.

## Prompt

```text
Continue the existing CIQ React frontend. Add the Phase 2 screens only:

1. Sign-in: a "Continue with GitHub" action that navigates the top-level
   browser window to:
     ${VITE_CIQ_API_BASE_URL}/api/auth/github/start
   Show the exact read-only permission text returned by GET /api/permissions
   before the user clicks. Never ask for a GitHub token, PAT, App private key
   or OAuth client secret in the UI.
2. Install: explain that the user will install the GitHub App on GitHub, and
   that CIQ never writes to repositories, reruns workflows, creates branches
   or PRs, or executes repository code.
3. Onboarding: render GET /api/me (user + workspace summaries) and an empty
   state that directs the user to connect an installation.
4. Repository selection: list GET /api/workspaces/{workspace_id}/repositories,
   let the user toggle PATCH
   /api/workspaces/{workspace_id}/repositories/{repository_id} with body
   {"monitoring_enabled": true|false}, and call POST
   /api/workspaces/{workspace_id}/sync and POST
   /api/workspaces/{workspace_id}/disconnect.

Constraints:
- Use only the endpoints below. Do not invent endpoints, query parameters or
  response fields. Do not add backend code, secrets handling, server runtime
  code or a package manager other than pnpm.
- All requests must include credentials (the backend sets an HttpOnly,
  SameSite=Lax session cookie). The browser must never store a GitHub token.
- Keep demo mode working with synthetic fixtures when VITE_CIQ_API_BASE_URL
  is empty. Show loading, partial and error states using the existing toast
  or inline-error patterns; surface the error envelope's error.code and
  error.message, never a raw exception or traceback.
- Mobile and keyboard accessible; keep existing focus-visible and ARIA
  patterns. Do not mutate the diagnosis or dashboard screens.
- Reuse frontend/src/lib/api (phase2.ts, phase2Client.ts) and import types
  from there. Do not duplicate API client code.

Contracts (verbatim, generated from src/ciq/api/contracts.py):

GET /api/me -> {
  "user": {"user_id": "uuid", "github_user_id": 123,
           "github_login": "string", "avatar_url": null|"string"},
  "workspaces": [{
    "id": "uuid", "installation_id": 123, "account_login": "string",
    "account_type": "string",
    "status": "active|suspended|removed|permissions_changed|needs_reauth",
    "role": "admin|member", "repository_count": 0,
    "monitored_repository_count": 0
  }]
}

GET /api/permissions -> {
  "app_slug": "string|null",
  "scopes": [{"scope": "metadata|actions|contents|pull_requests",
              "access": "read", "reason": "string"}],
  "guarantees": ["string", ...]
}

GET /api/installations -> {"installations": [{
  "installation_id": 123, "account_login": "string",
  "account_type": "string", "target_type": "string", "app_id": 123,
  "repository_selection": "string", "permissions": {"scope": "access"},
  "suspended": false
}]}

POST /api/installations/{installation_id}/connect -> {
  "workspace": {WorkspaceSummary}, "repositories": [Repository]
}

GET /api/workspaces -> {"workspaces": [WorkspaceSummary]}
GET /api/workspaces/{workspace_id} -> WorkspaceSummary
GET /api/workspaces/{workspace_id}/repositories -> {"repositories": [Repository]}
PATCH /api/workspaces/{workspace_id}/repositories/{repository_id} -> Repository
POST /api/workspaces/{workspace_id}/sync -> {"repositories": [Repository]}
POST /api/workspaces/{workspace_id}/disconnect ->
  {"workspace_id": "uuid", "disconnected": true}
GET /api/auth/github/start -> 302 to GitHub
GET /api/auth/github/callback -> 302 with HttpOnly session cookie
POST /api/auth/logout -> {"detail": "logged out"}

Repository = {
  "id": "uuid", "github_repo_id": 123, "owner": "string",
  "name": "string", "full_name": "owner/name",
  "default_branch": "string|null", "private": false,
  "monitoring_enabled": false, "last_seen_at": "ISO8601|null"
}

Errors are always:
{"error": {"code": "string", "message": "string",
           "request_id": "req_...", "details": {}}}
```

## Known integration constraint

The backend redirects after login to a **relative** `/app` path on its own
origin (`http://localhost:8000/app`). The Vite dev server runs on port 3000,
so a cross-origin SPA cannot receive that redirect directly. Either verify
the flow through the backend API (recommended for the Phase 2 gate) or serve
the built frontend from the same origin / through a proxy. Ask the agent to
add CORS/proxy wiring if you want to test the full SPA round trip locally.

## After the export

Follow `PROJECT.md` §13.5 and `docs/verification/frontend-sync.md`.
