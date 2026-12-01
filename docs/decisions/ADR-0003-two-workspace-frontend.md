# ADR-0003: AI Studio ZIP export workflow

- Status: accepted (Phase 0 execution delegated to the human)
- Date: 2026-12-01
- Phase: 0
- Owners: CIQ project (human)

## Context

`PROJECT.md` Section 0.4 and Appendix G require the React + TypeScript + Vite
frontend to be generated in Google AI Studio Build mode, exported as ZIP and
committed under `frontend/`. The repository is the single source of truth.

During Phase 0 the in-app browser reached the Google sign-in page but Google
refused sign-in ("This browser or app may not be secure"). The agent therefore
cannot open AI Studio or download an export. The human chose to generate and
export the ZIP themselves.

## Decision

- Keep the two-workspace boundary exactly as documented: AI Studio generates
  frontend visuals/components; the agent owns backend, contracts, integration
  and verification.
- The human runs the Appendix G.1 prompt, exports the ZIP and provides the
  local path. The agent replaces only `frontend/`, reviews `package.json`,
  runs typecheck/lint/test/build and records evidence.
- No hand-written React scaffold is committed as a substitute.
- Demo fixtures must be synthetic and visibly labelled until the export exists.

## Consequences

- Phase 0 frontend evidence depends on the human's export; until then the
  frontend verification item is explicitly blocked, not marked passed.
- Endpoint names and response fields remain defined by
  `docs/contracts/openapi-v1.json`; generated code must not invent APIs.

## Verification

`pnpm -C frontend typecheck`, `lint`, `test -- --run` and `build` must pass
after the export. `docs/verification/phase-0.md` records the export path and
commands; no repository-root replacement is permitted.
