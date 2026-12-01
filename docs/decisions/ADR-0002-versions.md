# ADR-0002: Toolchain and dependency versions

- Status: accepted
- Date: 2026-12-01
- Phase: 0
- Owners: CIQ project (human-directed agent build)

## Context

Phase 0 requires exact tool versions to be recorded so builds are reproducible.
The development machine is a Windows host with 16 GB RAM. `PROJECT.md` asks for
Python 3.12+ managed by `uv`, PostgreSQL 16+, Redis, Docker Compose and a
React/Vite frontend. A native PostgreSQL service already owns host port 5432.

## Decision

Use current installed/stable versions at build time:

| Tool | Exact version observed |
| --- | --- |
| Python | 3.14.7 |
| uv | 0.13.0 (4ecd0eff2 2026-10-09 x86_64-pc-windows-msvc) |
| Node | v24.14.0 |
| pnpm | 12.6.0 |
| Docker | 29.4.0, build 9d7ad9f |
| Docker Compose | v5.1.1 |
| Git | 2.53.0.windows.2 |
| GNU Make | mingw32-make 4.4.1 (no `make` shim installed) |

`.python-version` pins Python 3.14; `uv.lock` pins Python dependencies.
Selected resolved versions: FastAPI 0.165.0, Pydantic 2.14.4,
pydantic-settings 2.16.3, SQLAlchemy 2.1.9, Alembic 1.20.1, psycopg 3.3.9,
pgvector 0.5.1, redis 8.2.0, RQ 3.0.1, httpx 0.29.0, cryptography 50.0.2,
pytest 9.2.0, Ruff 0.17.6, mypy 2.4.1, pre-commit 4.7.0,
pytest-cov 7.1.0, Hypothesis 6.170.27.

Compose publishes PostgreSQL on host port **55432** (container 5432) to avoid
the conflicting native service. Redis uses host 6379.

## Consequences

- Python 3.14 is above the documented 3.12 floor; all Phase 0 dependencies
  resolved and tests pass on it. Future dependency upgrades must recheck 3.14.
- `make verify` in CI (Linux) and `mingw32-make verify` locally run the same
  Makefile targets.
- `httpx`/Starlette emit a non-fatal `StarletteDeprecationWarning` recommending
  `httpx2` for the TestClient; tracked as an open question rather than hidden.

## Verification

Version commands and `uv sync` output are pasted in
`docs/verification/phase-0.md`; `uv.lock` is committed.
