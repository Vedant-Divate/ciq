# Open questions and provisional behaviors (Phase 0)

Per `AGENTS.md` rule 10, unresolved items use the safest documented default and
are recorded here rather than invented.

| # | Question | Provisional behavior / default | Revisit when |
| --- | --- | --- | --- |
| Q-01 | Can a development GitHub App be created and installed on the dedicated test repository? | ✅ Resolved: App created (ID 6009287), installed on `Vedant-Divate/ciq-phase0-spike`, installation ID `187882769`. Installation token minted via private key and used for read-only GET matrix (runs, jobs, logs, commits, pulls). | N/A |
| Q-02 | Has a real `workflow_run.completed` webhook been delivered to CIQ? | ✅ Resolved: Real `workflow_run.completed` event delivered via `https://smee.io/KupdQ5bwe1Mh4ty` tunnel to local receiver at `127.0.0.1:3001`. HMAC-SHA256 signature verified against `.secrets/webhook-secret.txt`. Sanitized delivery metadata logged (delivery_id, event_name, action, conclusion). Smee forwarding stopped after verification. | N/A |
| Q-03 | GitHub API version for MVP | `2022-11-28`, accepted by the proxy spike (`X-GitHub-Api-Version-Selected: 2022-11-28`). | Confirm with the App installation (ADR-0004). |
| Q-04 | Does the log-download redirect expire during a short worker run? | Not safely testable without waiting for expiry. Observed: 302 to a pre-signed URL; clean GET 200 with 2,289 bytes; immediate reuse also 200. Never store the redirect URL; fetch immediately before download. | Add a delayed-expiry live check when the App spike is available. |
| Q-05 | Permission-denied behavior for log download | Unauthenticated GET to the logs endpoint returned 403; missing run returned 404. No installation-token permission test performed yet. | Repeat with read-only App installation token. |
| Q-06 | Frontend generated in Google AI Studio? | Resolved: human generated/exported the ZIP; agent replaced only `frontend/`, reviewed scripts, fixed the API contract to match FastAPI, removed server-side deps, and passed typecheck/lint/test/build. | N/A |
| Q-07 | Python version 3.14 vs documented 3.12 floor | Use 3.14.7 because it is installed and all Phase 0 dependencies resolve. Recorded in ADR-0002. | If a dependency drops 3.14 support, repin via `uv python pin`. |
| Q-08 | Host port 5432 conflict | Native PostgreSQL owns host 5432; Compose publishes CIQ Postgres on 55432. Documented in ADR-0002/0005. | Move back to 5432 only after stopping the native service. |
| Q-09 | `StarletteDeprecationWarning` for httpx TestClient | Non-fatal; tests pass. Tracked rather than suppressing warnings. | Upgrade when Starlette/httpx2 path is stable. |
| Q-10 | GNU Make binary name on this host | `make` is absent; `mingw32-make` 4.4.1 is used locally. Makefile targets are standard GNU make. | Install a `make` shim if local ergonomics matter. |
| Q-11 | pnpm minimum-release-age policy blocked `oxlint@1.96.0` | Pinned `oxlint` to 1.95.0 and regenerated `pnpm-lock.yaml`. | Upgrade when 1.96.0 clears the policy window. |
| Q-12 | Phase 2 API prefix: `PROJECT.md` §7.7 says `/api/v1`, Phase 0 shipped `/api/health` and `/api/ready` | Kept the single `/api` prefix for every endpoint; recorded the deviation in ADR-0007 before committing Phase 2 routes. | Introduce a versioned prefix only with a dedicated ADR and a compatibility window. |
| Q-13 | Where are CIQ sessions and OAuth state stored in Phase 2? | Process-local in-memory stores behind `SessionStore` / `OAuthStateStore`. Chosen because Phase 2 has no worker or multi-replica deployment; documented as a Phase 9 migration to Redis in ADR-0008. | Before the first multi-replica deployment. |
| Q-14 | Which workspace roles exist in MVP? | `admin` (the CIQ user who connected the installation, i.e. the workspace owner) and `member`. `PROJECT.md` §3.4 says complex team administration is out of scope; invitations are Phase 8+. | When invitations/roles are implemented. |
| Q-15 | Can the Phase 2 live journey be exercised on this machine? | Resolved on 2026-12-03. The owner configured the OAuth client credentials; the real App installation, repository listing, OAuth code exchange and the full workspace/repository journey were verified and recorded in `docs/verification/phase-2.md`. | None. |
| Q-16 | How are the Phase 2 frontend screens produced? | Backend contracts were implemented and exported; the sign-in/install/onboarding/repository-selection screens must come from a Google AI Studio export (AGENTS.md rule 14). Only API-client types and a minimal CTA wiring were maintained in `frontend/`. The ready-to-paste prompt is in `docs/ai-studio/phase-2-prompt.md` and the sync checklist in `docs/verification/frontend-sync.md`. | Next AI Studio session by the owner. |

No assumption was silently treated as verified. Items Q-01 and Q-02 were hard blockers for the full Phase 0 exit criteria and have been resolved via the real GitHub App spike. Q-06 (frontend ZIP) is resolved.
