# Frontend sync — Phase 2

Status: **synced on 2026-12-03**. The Phase 2 screens were generated in
Google AI Studio and exported as a ZIP, then installed into `frontend/`
only. No backend or repository-root file was replaced.

## Session

- Prompt source: `docs/ai-studio/phase-2-prompt.md` (pasted verbatim).
- Screens generated: sign-in (`/signin`), install (`/install`), onboarding
  (`/onboarding`), repository selection
  (`/workspaces/:workspaceId/repositories`); demo mode remains available.
- Exported commit SHA: N/A — AI Studio produced a ZIP export, not a git
  commit. Source ZIP: `ciq—github-actions-failure-investigation.zip`
  (kept outside version control).
- Additional files in the export: `ApiErrorBanner`, `Phase2Layout`,
  `DemoPhase2Context`, `phase2Fixtures`, `phase2Screens.test.tsx`, and an
  extended typed Phase 2 API client.

## Pre-export checks (owner, in AI Studio)

1. Existing CIQ project reopened; Phase 0 design tokens kept.
2. Prompt pasted from `docs/ai-studio/phase-2-prompt.md`.
3. All four screens previewed in AI Studio.
4. ZIP downloaded with **Export → Download ZIP**.

## Post-export actions (agent)

1. ZIP extracted to a temporary folder and inspected: 43 entries, frontend
   only, no server runtime code and no real secrets.
2. Removed from the export before installing:
   - `bun.lock` (the repo uses pnpm only);
   - `package.json` entries `@google/genai`, `express`, `dotenv`, the ESLint
     stack and `@types/express` — none are imported by the generated screens;
   - `oxlint ^1.96.0` (blocked by the pnpm minimum-release-age policy, Q-11)
     — kept the reviewed pin `1.95.0`.
3. Restored the reviewed `package.json`, `pnpm-lock.yaml`,
   `pnpm-workspace.yaml`, `vite.config.ts`, `vitest.config.ts`,
   `tsconfig.json`, `.env.example` and `.gitignore` from git.
4. Replaced only the contents of `frontend/`. `PROJECT.md`, `AGENTS.md`,
   `src/`, `docs/` and `.git/` were untouched.
5. Verified every generated API path against
   `docs/contracts/openapi-v1.json`: only the documented `/api/...` paths
   are used; no invented endpoint or response field.
6. Ran `pnpm -C frontend install --no-frozen-lockfile` (123 packages, no new
   downloads) and the checks below.

## Results

- `pnpm -C frontend typecheck`: passed (`tsc --noEmit`)
- `pnpm -C frontend lint`: passed (`oxlint src`)
- `pnpm -C frontend test -- --run`: passed — 5 files, 19 tests after the
  secure setup integration
- `pnpm -C frontend build`: passed — 1685 modules, `dist/` generated
- `mingw32-make verify`: exit 0 — 184 backend tests, 19 frontend tests after
  the Phase 2 security and integration corrections, OpenAPI contract match,
  Docker Compose config valid

The AI Studio export itself was not regenerated. The secure setup CTA, the
member-vs-admin distinction and the post-callback `/api/me` reload were wired
into the existing exported screens in place (`InstallPage.tsx`,
`OnboardingPage.tsx`, `phase2*.ts`).
