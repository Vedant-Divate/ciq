# ADR-0005: PostgreSQL and Redis development choices

- Status: accepted
- Date: 2026-12-01
- Phase: 0
- Owners: CIQ project (human-directed agent build)

## Context

Section 5 selects PostgreSQL 16+ as the authoritative store with `pgvector`
available for later dense retrieval, and Redis + RQ for queue/cache only.
Phase 0 needs a reproducible local environment with health checks and named
volumes. A native PostgreSQL service occupies host port 5432 on this machine.

## Decision

- Run `postgres:16` and `redis:7` in Docker Compose with `pg_isready` and
  `redis-cli ping` health checks and named volumes `ciq_postgres_data` /
  `ciq_redis_data`.
- Use local-only credentials from `.env.example` variables
  (`ciq` / `ciq-local-only`); no real secret or production credential is used.
- Publish PostgreSQL on host port 55432 to avoid the native service conflict;
  containers keep their standard ports.
- Alembic uses the shared SQLAlchemy URL from settings. Phase 0 has a baseline
  revision with no domain tables; Phase 1 adds the schema.
- Redis is used only for connectivity readiness in Phase 0; no queue jobs are
  enqueued yet.

## Consequences

- Host-specific port mapping is documented and must be reflected in `.env`
  copies; CI uses ephemeral services on their standard ports.
- Persistent named volumes survive `docker compose down`; `down -v` is needed
  for a genuinely empty database.
- No raw logs are written to mounted volumes.

## Verification

`docker compose up -d` reports both services healthy, `alembic upgrade head`
reaches `0001_baseline (head)`, and `/api/ready` reports
`{"database":"ok","queue":"ok"}`.
