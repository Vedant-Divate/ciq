# Frontend sync — Phase 2 (pending)

Status: **pending AI Studio export**. The agent must not hand-write the
Phase 2 screens; they come from a Google AI Studio export (AGENTS.md rule 14).

## Planned session

- Prompt source: `docs/ai-studio/phase-2-prompt.md` (paste verbatim into the
  existing CIQ project).
- Screens requested: sign-in, install, onboarding, repository selection with
  monitoring toggles. Demo mode must stay available without credentials.
- Session date: _to be filled by the owner_
- Exported commit SHA: _to be filled by the owner_

## Pre-export checks (owner, in AI Studio)

1. Open the existing CIQ project (do not create a new design system).
2. Paste the prompt from `docs/ai-studio/phase-2-prompt.md`.
3. Preview all four screens and click through the full demo path.
4. Download the ZIP via **Export → Download ZIP**. Do not use a sync path
   that writes to the repository root.

## Post-export steps (agent or owner)

1. Unzip to a temporary folder and inspect `package.json`, scripts,
   dependencies and routes.
2. Remove generated server/backend code, secrets handling, `@google/genai`,
   `express`, `dotenv` and any `.env` containing real values.
3. Replace **only** `frontend/`; never replace `PROJECT.md`, `AGENTS.md`,
   `src/`, `docs/` or `.git/`.
4. Restore the API client from git if the export dropped it:
   ```powershell
   git checkout HEAD -- frontend/src/lib/api frontend/src/test/phase2Api.test.ts frontend/src/components/ConnectGitHubDialog.tsx
   ```
5. Adapt generated components to import from `@/src/lib/api`; do not invent
   endpoints.
6. Run `mingw32-make verify` and commit with
   `feat(frontend): sync Phase 2 screens from AI Studio export`.

## Results (fill after the export)

- AI Studio session date / exported commit SHA: _pending_
- Files removed from the export: _pending_
- `pnpm -C frontend typecheck`: _pending_
- `pnpm -C frontend lint`: _pending_
- `pnpm -C frontend test -- --run`: _pending_
- `pnpm -C frontend build`: _pending_
- Full `mingw32-make verify`: _pending_
