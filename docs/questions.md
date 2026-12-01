# Open questions and provisional behaviors (Phase 0)

Per `AGENTS.md` rule 10, unresolved items use the safest documented default and
are recorded here rather than invented.

| # | Question | Provisional behavior / default | Revisit when |
| --- | --- | --- | --- |
| Q-01 | Can a development GitHub App be created and installed on the dedicated test repository? | Proxy spike only: read-only GETs with the local `gh` token against `Vedant-Divate/ciq-phase0-spike`; no App credentials or tokens stored. Real App delivery remains unverified. | Human creates the App and supplies local ignored credentials; repeat the matrix with an installation token. |
| Q-02 | Has a real `workflow_run.completed` webhook been delivered to CIQ? | No. A sanitized synthetic `workflow_run.completed` fixture is used for raw-body HMAC tests; payload shape checked against documented fields and the REST run object. | Real App webhook delivery is captured in a later manual gate. |
| Q-03 | GitHub API version for MVP | `2022-11-28`, accepted by the proxy spike (`X-GitHub-Api-Version-Selected: 2022-11-28`). | Confirm with the App installation (ADR-0004). |
| Q-04 | Does the log-download redirect expire during a short worker run? | Not safely testable without waiting for expiry. Observed: 302 to a pre-signed URL; clean GET 200 with 2,289 bytes; immediate reuse also 200. Never store the redirect URL; fetch immediately before download. | Add a delayed-expiry live check when the App spike is available. |
| Q-05 | Permission-denied behavior for log download | Unauthenticated GET to the logs endpoint returned 403; missing run returned 404. No installation-token permission test performed yet. | Repeat with read-only App installation token. |
| Q-06 | Frontend generated in Google AI Studio? | Resolved: human generated/exported the ZIP; agent replaced only `frontend/`, reviewed scripts, fixed the API contract to match FastAPI, removed server-side deps, and passed typecheck/lint/test/build. | N/A |
| Q-07 | Python version 3.14 vs documented 3.12 floor | Use 3.14.7 because it is installed and all Phase 0 dependencies resolve. Recorded in ADR-0002. | If a dependency drops 3.14 support, repin via `uv python pin`. |
| Q-08 | Host port 5432 conflict | Native PostgreSQL owns host 5432; Compose publishes CIQ Postgres on 55432. Documented in ADR-0002/0005. | Move back to 5432 only after stopping the native service. |
| Q-09 | `StarletteDeprecationWarning` for httpx TestClient | Non-fatal; tests pass. Tracked rather than suppressing warnings. | Upgrade when Starlette/httpx2 path is stable. |
| Q-10 | GNU Make binary name on this host | `make` is absent; `mingw32-make` 4.4.1 is used locally. Makefile targets are standard GNU make. | Install a `make` shim if local ergonomics matter. |
| Q-11 | pnpm minimum-release-age policy blocked `oxlint@1.96.0` | Pinned `oxlint` to 1.95.0 and regenerated `pnpm-lock.yaml`. | Upgrade when 1.96.0 clears the policy window. |

No assumption was silently treated as verified. Items Q-01, Q-02 and Q-06 are
hard blockers for the full Phase 0 exit criteria and are called out in
`docs/verification/phase-0.md`.
