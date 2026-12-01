# ADR-0006: Frontend visual direction (Vercel design tokens)

- Status: accepted
- Date: 2026-12-01
- Phase: 0
- Owners: CIQ project (human-directed agent build)

## Context

The AI Studio export was functionally correct and honestly labelled, but its
default light blue-gray SaaS styling gave CIQ a generic look: low information
density, weak technical hierarchy, and no clear status language for
`failure` / `timed_out` / `insufficient_evidence`. `PROJECT.md` §11.7 asks for a
restrained developer-tool visual language with neutral surfaces, compact
tables, clear status labels, and accessibility.

The human asked to compare the export against design references on
`https://opendesignmd.com/` and choose the best. Relevant candidates were
Vercel, Linear, Sentry and Buildkite:

| Reference | Fit | Decision |
| --- | --- | --- |
| Vercel | Developer-platform (deploy/CI) family; ink/gray ladder, Geist + Geist Mono, hairlines, explicit error/warning/success tokens | **Chosen** |
| Linear | Excellent dark triage console, but dark-only and a single accent limits multi-status labelling | Runner-up |
| Sentry | Perfect problem domain, but lime chips, sticker mascots and starfield conflict with "restrained" | Rejected |
| Buildkite | CI-native, but all-monospace + ASCII art harms table readability and WCAG AA clarity | Rejected |

## Decision

Adopt the Vercel token system from `https://opendesignmd.com/designs/vercel/`
as CIQ's visual direction, implemented as global Tailwind `@theme` overrides in
`frontend/src/index.css`:

- Neutral ladder: canvas `#ffffff`, soft `#fafafa`, soft-2 `#f5f5f5`,
  hairline `#ebebeb`, hairline-strong `#a1a1a1`, body `#4d4d4d`, mute
  `#888888`, ink `#171717`.
- Link `#0070f3`, link-deep `#0761d1`, soft-link `#d3e5ff`; semantic
  error `#c50000`, warning `#ab570a`, success/link `#0070f3`. All states remain
  paired with text labels, so colour is never the only signal.
- Primary CTA is ink `#171717` with white text, hover `#000000` — not a blue
  button.
- Radii 6/8/12/16 px and stacked, understated shadows.
- Fonts: **Inter** and **JetBrains Mono**, the documented open substitutes for
  proprietary Geist / Geist Mono. Display weight capped at 600 with negative
  tracking.
- The source design's hero mesh gradient is deliberately omitted: a failure
  triage console must stay restrained. No other decoration was added.

This is a visual-only change. Routes, synthetic demo fixtures, read-only copy,
the Phase 0 API contract and all tests are unchanged.

## Consequences

- The app keeps Vercel's calm hierarchy while remaining dense enough for run
  tables, log excerpts and evidence line numbers.
- Inter/JetBrains Mono are open substitutes, so no proprietary font license is
  introduced.
- Because tokens are CSS variables, later visual iteration can be done in one
  file without touching component logic.

## Verification

`pnpm -C frontend typecheck`, `lint`, `test -- --run` (6 tests) and `build`
pass after the restyle. Browser screenshots of `/` and `/app` confirm the ink
CTA, hairline borders, mono technical labels and legible status colours while
the synthetic-demo and read-only notices remain visible.
