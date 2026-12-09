# Phase 3 verification — Signed webhook ingestion and asynchronous queue (first slice)

Date: 2026-12-09
Status: **READY FOR INDEPENDENT REVIEW — pending technical-lead approval.**
This gate covers only the first complete vertical slice: verified
`workflow_run.completed` webhook → tenant/repository validation → idempotent
durable receipt → workflow-run record → transactional outbox → Redis/RQ
dispatch → worker claim. It does **not** claim the complete Phase 3 exit
criteria or any Phase 4 log collection. No live GitHub delivery was sent in
this slice.

## What was built

- Strict parser for completed workflow-run payloads
  (`src/ciq/integrations/github/workflow_run.py`): positive numeric GitHub
  IDs, bounded workflow/branch text, 40-hex head SHA, completed status,
  recognized conclusion, timezone-aware timestamps and an HTTPS
  `github.com/.../actions/runs/{run_id}` URL. Error details contain field
  names only, never values.
- Webhook ingestion service (`src/ciq/services/webhook_ingestion.py`):
  resolves installation → workspace and GitHub repository ID → repository in
  that same workspace. Workspace must be `active` and monitoring enabled.
  It never creates workspaces/memberships from a webhook.
- Durable transaction per accepted event: workflow run, webhook delivery and
  `ingestion_outbox` row commit together (ADR-0010).
- Idempotency:
  - global unique GitHub delivery ID;
  - unique `(repository_id, github_run_id, run_attempt)`;
  - scoped repository row lock (`FOR UPDATE`) serializes concurrent receipts
    for one repository;
  - conflict-safe `ON CONFLICT DO NOTHING` repository inserts handle races.
- Outbox dispatcher (`src/ciq/workers/queue.py`): deterministic RQ job ID
  `workflow-run-{workflow_run_uuid}`, arguments are only workspace/run UUID
  strings, bounded `Retry` policy, job timeout and terminal failure callback.
- Worker claim (`src/ciq/workers/tasks.py`): validates UUID arguments,
  transitions `queued → fetching_metadata`, marks delivery `processing`, and
  returns. Duplicate execution is a no-op once claimed. Terminal RQ failure
  marks run `failed` and delivery/outbox `dead_letter` with a sanitized code.
- Worker entry point: `uv run python -m ciq.workers.worker`.
- Simulator: `scripts/simulate_workflow_webhook.py` signs one synthetic
  completed payload locally without printing the webhook secret.
- Existing installation lifecycle webhook behavior is preserved.

## Architecture and data flow

```text
GitHub webhook (raw body)
  → size/secret/HMAC verification
  → event/action gate (workflow_run + completed)
  → strict field validation
  → installation → active workspace
  → GitHub repository ID → same-workspace repository (row locked)
  → monitoring_enabled check
  → PostgreSQL transaction:
       webhook_deliveries (unique delivery_id, SHA-256 payload hash)
       workflow_runs (unique repository/run/attempt, state queued)
       ingestion_outbox (unique run/delivery, status pending)
  → Redis/RQ enqueue(workflow_run_uuid) with deterministic job ID
  → outbox queued, or pending with backoff if Redis is unavailable
  → worker claim: queued → fetching_metadata (Phase 4 handoff)
```

Failure semantics:

- PostgreSQL commit failure: no Redis enqueue; the service retries the
  transaction for constraint races and otherwise reports unavailable.
- Redis enqueue failure after commit: HTTP 202 `accepted`, outbox remains
  `pending` with attempt/backoff metadata; a later delivery or
  `drain_pending_outbox()` retries it. It is never reported as queued or
  processed.
- Duplicate delivery: HTTP 202 `duplicate`; one run/outbox/job.
- Same run/attempt, new delivery: HTTP 202 `duplicate` (`DUPLICATE_RUN`);
  second delivery row is retained, no second run/outbox/job.
- Unknown installation: HTTP 202 `ignored`/`UNKNOWN_INSTALLATION`, no rows.
- Unknown repository, inactive workspace or disabled monitoring: HTTP 202
  `ignored` with the specific reason; known-workspace cases retain a minimal
  ignored delivery row. No run or outbox is created.
- Worker transient failure: transaction rolls back to `queued`, RQ retries.
  Exhausted retries invoke the failure callback and persist dead-letter state.
- Malformed field sets: HTTP 422 `INVALID_PAYLOAD` with only the field name.

No raw webhook payload, log, token, credential or arbitrary URL is persisted.
The stored HTML URL must be an HTTPS `github.com` actions-run URL for the
validated numeric run ID.

## Migrations

New forward migration `b7c8d9e0f1a2_add_ingestion_outbox.py` (from
`d7f4a1b2c3e4`) creates `ingestion_outbox` with workspace/repository/run/
delivery composite tenant constraints and unique run/delivery indexes. It
idempotently repairs two referenced tenant constraints that were absent on
one long-lived development database. Downgrade drops only the outbox table
and indexes.

Disposable-database cycle actually run:

```text
upgrade_head: ok
has_outbox: True
downgrade_outbox: ok
outbox_after_downgrade: False
reupgrade_head: ok
has_outbox_after_reupgrade: True
disposable_db_dropped
```

## Commands run and actual output

Focused Phase 3 suite (PostgreSQL + real Redis DB 15 for dispatcher/worker
tests; GitHub HTTP otherwise mocked):

```text
$ uv run pytest tests/integration/test_workflow_webhook_ingestion.py -q
29 passed, 1 warning in 4.37s
```

Full gate after the implementation and test slices (exact final run is
repeated after this document is written; counts are recorded here from the
run that gated the test commit):

```text
$ mingw32-make verify
uv run ruff check .
All checks passed!
uv run ruff format --check .
98 files already formatted
uv run mypy src/ciq/domain src/ciq/diagnosis
Success: no issues found in 4 source files
uv run pytest -q
215 passed, 7 warnings in 9.66s
uv run python scripts/export_openapi.py --check
OpenAPI contract matches C:\Users\Vedant\Desktop\Github\CIQ\docs\contracts\openapi-v1.json
docker compose config --quiet
pnpm -C frontend typecheck
$ tsc --noEmit
pnpm -C frontend lint
$ oxlint src
pnpm -C frontend test -- --run
 Test Files  5 passed (5)
      Tests  19 passed (19)
pnpm -C frontend build
✓ 1685 modules transformed.
✓ built in 556ms
exit 0
```

Warnings remain the previously tracked Starlette deprecation and Phase 1
savepoint warnings. No hosted CI result is claimed.

Simulator help was executed successfully:

```text
$ uv run python scripts/simulate_workflow_webhook.py --help
usage: simulate_workflow_webhook.py [-h] [--base-url BASE_URL]
                                    --installation-id INSTALLATION_ID
                                    --repository-id REPOSITORY_ID
...
```

## Tests and fixtures

| Area | Evidence |
| --- | --- |
| Valid signed completed event | accepted, `queued`, run/delivery/outbox persisted, handler < 10 s assertion |
| Signature | invalid digest → 401, no rows or dispatch |
| Malformed fields | parameterized missing/boolean/SHA/branch/status/conclusion/timestamp/URL/repository-type cases → 422 fields only |
| Delivery header | missing → 422 |
| Unsupported action | `requested` → 202 ignored, no run |
| Unknown installation | 202 ignored, no rows |
| Cross-workspace repository ID | 202 `UNKNOWN_REPOSITORY`, no run/outbox |
| Inactive/disabled monitoring | explicit ignored reasons, no run |
| Duplicate delivery | one delivery/run/outbox/dispatch |
| Same run attempt, new delivery | second delivery retained as duplicate, one run/outbox/dispatch |
| New attempt | distinct run record and dispatch |
| Concurrency | two real transactions on disposable DB → one queued, one duplicate |
| PostgreSQL failure | simulated receive failure → 500, zero dispatches/rows |
| Redis failure | fake dispatch failure → 202 `accepted`, pending outbox; later drain queues it |
| Worker retry | transient claim failure rolls back; retry claims once; duplicate claim no-op |
| Dead letter | terminal callback marks run failed, delivery/outbox dead-letter |
| Real Redis/RQ | dispatcher writes opaque UUID job; `SimpleWorker` claims seeded run |
| Lifecycle/security regressions | included in full 215-test run |

## Manual verification

- No live GitHub webhook was sent for this slice, and no real delivery ID is
  claimed.
- The simulator script was executed with `--help` only. A live/manual run
  still requires a seeded active workspace/repository in the target database
  and the local webhook secret.
- Database migration cycle was run on a disposable database, then dropped.
- Real Redis dispatch and a real RQ `SimpleWorker` burst were exercised in
  tests against local Redis DB 15.

## Security/privacy checks

- Raw-body HMAC verification with constant-time comparison remains before
  parsing; oversized bodies retain the existing 413 path.
- Numeric IDs only authorize tenant routing; payload owner/repository names
  are ignored for authorization.
- Repository queries are workspace-scoped and the repository row is locked
  before run creation; composite FKs remain in force.
- No workspace, membership, repository, token or raw payload is created from
  a webhook.
- Queue arguments and job metadata contain only UUID/job-ID values.
- Error details expose field/reason codes only; logs use opaque UUIDs and
  outcome codes.
- No GitHub write endpoint, workflow rerun, repository modification or code
  execution exists in this slice.
- Domain and diagnosis packages remain independent of framework/IO imports;
  the new parser/service live outside those packages.

## Deviations / ADRs

- [ADR-0010](../decisions/ADR-0010-transactional-outbox.md): PostgreSQL
  transactional outbox and Redis/RQ recovery semantics.
- `docs/questions.md` Q-19…Q-21 record unknown-installation persistence,
  conclusion acceptance and the worker-claim stopping point.
- Route prefix remains the accepted Phase 0/2 `/api` prefix (ADR-0007), not
  `/api/v1`.
- The worker deliberately stops at `fetching_metadata`; treating that as
  completed collection would be a Phase 4 claim and is not made here.

## Acceptance matrix

| Requirement | Status | Evidence |
| --- | --- | --- |
| Signed completed event accepted | implemented/tested | focused suite; 202 queued |
| Invalid signature rejected | implemented/tested | 401, no rows/dispatch |
| Strict fields | implemented/tested | 422 field-only errors |
| Unsupported action ignored | implemented/tested | 202 ignored |
| Unknown installation | implemented/tested | ignored, no rows |
| Cross-workspace repository | implemented/tested | scoped lookup + composite FK |
| Monitoring disabled | implemented/tested | ignored delivery, no run |
| Duplicate delivery | implemented/tested | unique constraint + duplicate outcome |
| Same run/attempt | implemented/tested | unique run key + duplicate delivery |
| New attempt | implemented/tested | distinct run/outbox/dispatch |
| Concurrent duplicates | implemented/tested | disposable-DB real transactions |
| PG failure before enqueue | implemented/tested | no dispatch on receive failure |
| Redis failure after commit | implemented/tested | pending outbox then drain |
| Worker retry safety | implemented/tested | rollback + idempotent claim |
| Lifecycle regressions | implemented/tested | full suite |
| Tenant/HMAC security regressions | implemented/tested | full suite |

## Known limitations / deferred work

- This is the first Phase 3 slice only. Complete Phase 3 exit criteria are
  **not** claimed: no live App delivery, hosted CI, tunnel/manual run,
  production latency benchmark beyond the local <10 s assertion, or long
  running worker deployment was performed.
- The worker claims `fetching_metadata` but does not yet call GitHub. Phase 4
  must implement bounded metadata/log collection before any run may advance.
- Unknown installations cannot be persisted because `webhook_deliveries` has a
  non-null workspace FK; they are acknowledged ignored without an orphan row.
- Successful and other conclusions are recorded/queued; Phase 4 must apply
  the documented log-download policy.
- Outbox dispatch attempts use process-local scheduling after enqueue failure;
  there is no periodic sweeper process in this slice. Later deliveries and
  explicit drain calls recover pending rows.
- Structured log outcomes are emitted, but no metrics endpoint/dashboard was
  added.

## Commits

- `0eebef0` `feat(db): add ingestion outbox persistence`
- `4484666` `feat(webhook): ingest completed workflow runs via outbox`
- `84d9f92` `test(webhook): cover replay tampering and queue failure cases`
- `2b9906e` `test(webhook): assert handler latency budget`
- This documentation commit (implementation report SHA is in the final report)

Phase 4 has not been started.
