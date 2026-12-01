# ADR-0001: Monorepo layout and configuration ownership

- Status: accepted
- Date: 2026-12-01
- Phase: 0
- Owners: CIQ project (human-directed agent build)

## Context

CIQ combines a Python backend, an AI Studio-generated React frontend, Alembic
migrations, evaluation artifacts and phase verification evidence. Section 12 of
`PROJECT.md` defines the intended tree; Section 13.2 requires Ruff, mypy,
pytest, pre-commit and Conventional Commit hooks. The Phase 0 prompt forbids a
second configuration file when `pyproject.toml` can own the setting.

## Decision

- Use the Section 12 tree with `src/ciq/` for backend packages and `frontend/`
  for the exported SPA.
- `pyproject.toml` is the single source of truth for Ruff, mypy and pytest
  configuration; no `ruff.toml` is added.
- `domain/` and `diagnosis/` are pure packages with strict mypy enabled;
  framework/I/O code stays in `api/`, `persistence/`, `workers/` and
  `integrations/`.
- `pre-commit` provides trailing-whitespace/EOF/YAML/TOML/private-key checks,
  Ruff hooks and a `commit-msg` Conventional Commit hook.
- `Makefile` exposes `verify`, service and migration targets. On this Windows
  host the GNU Make binary is `mingw32-make`; no shell-specific shim is added.
- `PROJECT.md` and `AGENTS.md` stay local and gitignored.

## Consequences

- One config file reduces drift between editor, CI and local checks.
- Empty phase packages are placeholders; later phases add code without
  restructuring directories.
- Contributors on Windows must invoke `mingw32-make` (or install a `make`
  shim); CI on Linux uses `make`.

## Verification

`mingw32-make verify` passes with Ruff, mypy, pytest, OpenAPI drift check and
`docker compose config --quiet`. `uv run pre-commit run --all-files` passes
after files are tracked.
