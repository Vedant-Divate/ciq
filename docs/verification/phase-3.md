# Phase 3 verification — Signed webhook ingestion and asynchronous queue (complete Phase 3)

Date: 2026-12-23
Status: **READINESS CORRECTIONS IMPLEMENTED; REQUIRED LINUX VERIFICATION BLOCKED.**
This gate covers the complete Phase 3 exit criteria: verified
`workflow_run.completed` webhook → tenant/repository validation → idempotent
durable receipt → workflow-run record → transactional outbox → Redis/RQ
dispatch → worker claim. It does **not** claim any Phase 4 log collection.
A real GitHub App delivery was verified end-to-end in this final pass.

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
  Before enqueueing it validates any existing job with that ID by task and
  workspace/run arguments; a mismatch is `JOB_ID_CONFLICT`, never a success.
- Durable dispatch lease: claiming commits `dispatching` plus a random lease
  token/expiry and incremented attempt count before any Redis I/O. `FOR UPDATE
  SKIP LOCKED` prevents concurrent dispatchers from claiming the same row;
  expired leases are reclaimable. Success/failure acknowledgements require
  the current lease token.
- Continuous recovery: `uv run python -m ciq.workers.worker` starts both the
  RQ worker and an outbox recovery thread. The thread polls PostgreSQL at
  `CIQ_WEBHOOK_OUTBOX_POLL_INTERVAL_SECONDS` (default 5s), claims at most
  `CIQ_WEBHOOK_OUTBOX_BATCH_SIZE` (default 50) due pending or expired-lease
  rows, and sleeps between polls including after errors.
- Worker runtime by platform (RQ 3.0.1): Windows uses `SimpleWorker`
  (same-process execution, no `os.fork()`, no process isolation or enforced
  death-penalty timeouts); POSIX uses `SpawnWorker` (`posix_spawn()` fresh
  interpreter per job, preserving isolation/timeouts without forking the
  multithreaded supervisor). The default fork-based `Worker` is not used.
  Before the recovery thread starts, the entry point elects and starts the
  uniquely-owned RQ scheduler for the queue (discovered by lock owner, never
  a shared constant token), so interval retries have an active promoter on
  both platforms; shutdown signals and joins that scheduler. The recovery
  loop supervises it: unexpected child death is detected, its lock is left
  to expire safely, and a replacement is spawned only after election.
- Queued-job reconciliation: the recovery loop also leases `queued` outbox
  rows and validates the deterministic Redis job by expected queue origin,
  task, workspace/run arguments and explicit usable statuses. Missing jobs
  are redispatched while the run is still `queued`; failed, stopped,
  canceled and finished-unclaimed jobs dead-letter coherently; unknown
  inspection results fail closed and are retried after lease expiry.
- Worker claim (`src/ciq/workers/tasks.py`): validates UUID arguments,
  transitions `queued → fetching_metadata`, marks delivery/outbox
  `processing`, and returns. Duplicate execution is a no-op once claimed.
  Terminal RQ failure marks run `failed` and delivery/outbox `dead_letter`
  with a sanitized code.
- **Observability counters** (`src/ciq/services/observability.py`): atomic
  Redis hash counters for `received`, `valid`, `rejected`, `duplicate`,
  `queued`, `retrying`, `dead_letter` deliveries. Updated via `HINCRBY`,
  best-effort (failures never break ingestion/queue/worker). Shared across
  API and worker processes. No high-cardinality labels; counters reset when
  Redis is cleared/restarted.
- Simulator: `scripts/simulate_workflow_webhook.py` signs one synthetic
  completed payload locally without printing the webhook secret.
- **Local integration guide**: `docs/guides/webhook-local-testing.md` covers
  PostgreSQL/Redis startup, migrations, workspace seeding, webhook secret
  configuration, FastAPI startup, tunnel/forwarder options (smee.io, ngrok,
  cloudflared), GitHub App webhook configuration, synthetic and real delivery
  testing, database/queue/worker verification, and cleanup.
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
       webhook_deliveries (unique delivery_id, SHA-256 payload hash, received)
       workflow_runs (unique repository/run/attempt, state received)
       ingestion_outbox (unique run/delivery, status pending)
  → claim outbox in PostgreSQL (dispatching + lease token/expiry, committed)
  → Redis/RQ enqueue(workflow_run_uuid) with deterministic job ID
       (or reconcile that exact existing job)
  → acknowledgement transaction guarded by lease token:
       outbox queued, delivery queued, run received → queued
  → worker claim: queued → fetching_metadata (Phase 4 handoff)
```

Recovery loop (same worker process):

```text
every CIQ_WEBHOOK_OUTBOX_POLL_INTERVAL_SECONDS:
  claim up to CIQ_WEBHOOK_OUTBOX_BATCH_SIZE due pending rows
  or expired dispatching leases with FOR UPDATE SKIP LOCKED
  → dispatch outside the claim transaction
  → sleep, including after database/Redis errors
```

Failure semantics:

- PostgreSQL commit failure: no Redis enqueue; the service retries the
  transaction for constraint races and otherwise reports unavailable.
- Redis enqueue failure after commit: HTTP 202 `accepted`; outbox returns to
  `pending` with attempt/backoff metadata, delivery remains `received`, and
  run remains `received`. The worker recovery loop retries it when due; it is
  never reported as queued or processed.
- Crash after PostgreSQL commit but before Redis: the pending row (or an
  expired `dispatching` lease if the crash followed claiming) is reclaimed and
  dispatched by the recovery loop.
- Crash after Redis accepts but before PostgreSQL acknowledgement: recovery
  validates the existing deterministic job's task and UUID arguments and
  reconciles it as queued; stale-lease acknowledgements cannot overwrite a
  newer claim or a worker-claimed run.
- Dispatch attempts exhausted or deterministic job-ID conflict: one
  transaction sets outbox/delivery `dead_letter` and run `failed` (via
  `received → queued → failed` internally); no linked row remains queued.
- Queued job missing in Redis: while the run is still `queued`, reconciliation
  transforms its lease into a fresh dispatch claim (bounded by dispatch
  attempts) and re-enqueues the same deterministic job.
- Queued job stopped/canceled/failed, or finished without a worker claim:
  terminal reconciliation dead-letters outbox, delivery and run. RQ's
  `on_stopped` callback applies the same policy immediately; periodic
  reconciliation also covers jobs canceled or removed without a callback.
- Queued/started usable job: reconciliation clears its lease and leaves all
  rows untouched. A run already `fetching_metadata` is never rewound.
- Job persisted as `CREATED` but absent from the queue: not acknowledged as
  usable; the validated existing job is then promoted through the
  Lua-guarded Redis operation (see ADR-0010) under the dispatch/redispatch
  claim, not by creating a second RQ job.
- Job `SCHEDULED`: usable only while the elected scheduler discovered from
  the RQ queue lock has a fresh heartbeat for the expected queue; otherwise
  it remains unpromoted and is retried later without a false queued
  acknowledgement. The worker supervisor restarts a dead scheduler only
  after its lock expires or is safely released.
- Deferred, ready-to-enqueue, rate-limited or unknown statuses: unsupported;
  reconciliation dead-letters coherently instead of acknowledging them.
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

State model:

| Stage | Delivery | Workflow run ingestion | Outbox |
| --- | --- | --- | --- |
| Durable receipt | `received` | `received` | `pending` |
| Dispatcher claimed | `received` | `received` | `dispatching` (+ lease) |
| Redis accepted | `queued` | `queued` | `queued` |
| Retryable dispatch failure | `received` | `received` | `pending` (backoff) |
| Terminal dispatch failure | `dead_letter` | `failed` | `dead_letter` |
| Worker claimed | `processing` | `fetching_metadata` | `processing` |
| Worker terminal failure | `dead_letter` | `failed` | `dead_letter` |

No raw webhook payload, log, token, credential or arbitrary URL is persisted.
The stored HTML URL must be an HTTPS `github.com` actions-run URL for the
validated numeric run ID.

## Migrations

Forward migration `b7c8d9e0f1a2_add_ingestion_outbox.py` (from
`d7f4a1b2c3e4`) creates `ingestion_outbox` with workspace/repository/run/
delivery composite tenant constraints and unique run/delivery indexes. It
idempotently repairs two referenced tenant constraints that were absent on
one long-lived development database. Correction migration
`c9e2f4a6b8d0_add_outbox_dispatch_lease.py` adds nullable
`dispatch_lease_token` and `dispatch_lease_expires_at` columns; its downgrade
drops only those columns.

Disposable-database cycle actually run:

```text
upgrade_head: ok
has_outbox: True
has_dispatch_lease: True
downgrade_lease: ok
has_dispatch_lease_after_downgrade: False
downgrade_outbox: ok
has_outbox_after_downgrade: False
reupgrade_head: ok
has_outbox_after_reupgrade: True
has_dispatch_lease_after_reupgrade: True
disposable_db_dropped
```

## Commands run and actual output

Focused Phase 3 suite (PostgreSQL + real Redis DB 15 for dispatcher/worker
tests; GitHub HTTP otherwise mocked):

```text
$ uv run pytest tests/integration/test_workflow_webhook_ingestion.py -q
74 passed, 1 warning in 163.22s
```

Full gate after the implementation and test slices (exact final run):

```text
$ mingw32-make verify
uv run ruff check .
All checks passed!
uv run ruff format --check .
101 files already formatted
uv run mypy src/ciq/domain src/ciq/diagnosis
Success: no issues found in 4 source files
uv run pytest -q
260 passed, 7 warnings in 176.89s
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
✓ built in 1.02s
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
| Redis failure | fake dispatch failure → 202 `accepted`, coherent received/pending states; later recovery drain queues it |
| Recovery loop | stub-service loop waits the configured interval after success and after an exception, without a tight loop |
| Dispatch lease expiry | active lease is not stolen; expired lease is reclaimed and dispatched |
| **Crash between DB commit and Redis enqueue** | **durable DB commit → process crash simulation → fresh recovery instance → outbox drain → exactly one RQ job → coherent queued states → one worker claim, no duplicate** |
| Crash after Redis enqueue | existing deterministic job is validated and reconciled; no second queue entry |
| Conflicting job ID | mismatched task/args → `JOB_ID_CONFLICT`, linked rows dead-letter/failed |
| Concurrent dispatchers | disposable-DB real transactions + real Redis: one claim/enqueue, one no-op |
| Exhausted dispatch | linked outbox/delivery/run transition consistently to dead-letter/failed |
| Late dispatch failure | cannot overwrite a worker-claimed fetching/processing run |
| Worker retry | transient claim failure rolls back; retry claims once; duplicate claim no-op |
| Dead letter | terminal callback marks run failed, delivery/outbox dead-letter |
| Worker runtime selection | Windows→`SimpleWorker`, Linux/Darwin→`SpawnWorker`; selected worker burst-claims a real Redis job |
| Queued-job reconciliation | missing job redispatched; queued/started untouched; stopped/canceled/failed/finished-unclaimed dead-lettered |
| Existing-job validation | wrong queue/task/workspace/run rejected; `get_status()` failure fails closed; every terminal status classified |
| DuplicateJobError | matching job reconciled with one Redis entry; missing job after duplicate error is unavailable, not queued |
| Concurrent reconcilers | disposable-DB real transactions: one inspection/redispatch, one queue entry |
| CREATED/scheduled classification | persisted-not-enqueued job promoted; scheduled accepted only with fresh scheduler heartbeat; deferred/ready/rate-limited unsupported |
| Scheduler retry lifecycle | real scheduler promotes interval retry to claim; exhaustion dead-letters linked rows |
| **Observability counters** | **all seven counters increment correctly for each outcome; counter backend failure does not break ingestion or queue processing** |
| Lifecycle/security regressions | included in full suite run |

## Manual verification

- **Real GitHub App delivery verified**: A live `workflow_run.completed` delivery
  from the dedicated test repository (installation `187882769`, repository
  `555001`) was redelivered via the GitHub App settings UI through an smee.io
  tunnel to the local FastAPI endpoint. The delivery passed HMAC verification,
  was accepted, persisted to PostgreSQL, dispatched to Redis/RQ, and claimed by
  the Windows `SimpleWorker`. Sanitized delivery metadata: delivery ID
  `[REDACTED_PLACEHOLDER]` (the real `X-GitHub-Delivery` UUID is retained in
  local audit records but not committed to the repository), event `workflow_run`,
  action `completed`, conclusion `failure`.
- The simulator script was executed with `--help` and with synthetic payloads
  against the local API.
- A live/manual run requires a seeded active workspace/repository in the target
  database and the local webhook secret.
- Database migration cycle was run on a disposable database, then dropped.
- Real Redis dispatch and a real RQ worker burst were exercised in tests
  against local Redis DB 15 using the platform-selected worker factory
  (`build_worker()`); on this Windows host that selects `SimpleWorker`.
- The recovery loop itself was exercised with a stub service (success and
  exception iterations both wait the configured interval); the real claim,
  enqueue and reconciliation paths were exercised against PostgreSQL/Redis.
- **Windows worker process smoke test**: Started `uv run python -m
  ciq.workers.worker` with local PostgreSQL/Redis. Confirmed:
  - Scheduler election and startup (`outbox_scheduler_started`)
  - Recovery polling continues (logs every 5s: `outbox_recovery attempted=0...`)
  - Synthetic valid workflow event submitted via local API
  - Worker claimed the run and transitioned it to `fetching_metadata`
  - Observed multiple recovery intervals
  - Stopped worker gracefully (Ctrl+C)
  - No stale scheduler lock or orphan process remained
- **POSIX runtime smoke test**: Verified on Debian 12 / Python 3.12.10 /
  RQ 3.0.1 container on the `ciq_default` Compose network. The
  `test_posix_spawn_worker_executes_in_child_process` integration test ran
  against PostgreSQL 16.16 and Redis 7.4.12: `SpawnWorker` executed a queued
  job in a spawned child process, the job reached `finished` status with
  return value `fetching_metadata`, and linked run/delivery/outbox rows
  transitioned coherently (`processing`/`fetching_metadata`/`processing`).
- MVP worker/recovery command:
  `uv run python -m ciq.workers.worker` (starts RQ execution plus the
  PostgreSQL outbox recovery thread).

## Observability Counters

Seven aggregate counters are maintained in a Redis hash (`ciq:webhook:counters`)
via atomic `HINCRBY` operations. Counter failures are best-effort and never
break webhook acknowledgement, worker execution, or state transitions.

| Counter | Meaning | When incremented |
|---------|---------|------------------|
| `received` | Every request reaching the webhook receiver | Before any rejection logic |
| `valid` | Valid signed + structurally valid webhook | After HMAC + JSON + payload validation all pass |
| `rejected` | Invalid signature, oversized body, malformed/rejected payload | On signature failure, 413, invalid JSON, non-object payload, missing delivery ID, failed field validation |
| `duplicate` | Duplicate delivery ID or duplicate (repository, run, attempt) | On duplicate receipt |
| `queued` | Successful effective queue dispatch to Redis/RQ | After DB transaction acknowledges dispatch (immediate path and recovery path) |
| `retrying` | Failed dispatch with retry state durably persisted | After DB transaction records retryable failure |
| `dead_letter` | Durable transition into terminal dead-letter state | After DB transaction records terminal failure |

### Counter semantics notes

- Request-level counters (`received`, `valid`, `rejected`) describe request
  processing stages and are not tied to a database transaction.
- Durable-outcome counters (`queued`, `retrying`, `dead_letter`) are
  incremented only after the corresponding database state transition commits.
  Because database commits and Redis counter increments are separate
  operations (they cannot participate in one transaction), a process crash or
  Redis failure after a successful database commit can cause an undercount,
  never a false increment. A database rollback never produces a
  `retrying`/`dead_letter`/`queued` increment.
- Counter keys are fixed and low-cardinality only. No workspace IDs,
  repository names, delivery IDs, workflow IDs, raw error text, or log
  contents are used as counter keys.
- Counters are shared across API and worker processes via their own Redis-backed
  counter clients against the same fixed Redis hash (`ciq:webhook:counters`).
  Each process creates its own `IngestionCounters` instance; owned Redis
  connections are closed via `counters.close()`.
- Counters reset when Redis is cleared or restarted. No metrics endpoint or
  dashboard is exposed (Phase 8 follow-up).

### Counter test evidence

Unit tests (`tests/unit/test_observability_counters.py`, 22 tests) prove:
- All seven counter values increment correctly and can be read back
- Invalid signatures increment `received`/`rejected` but not `valid`
- Malformed payloads do not count as `valid`
- Duplicate deliveries increment `duplicate`
- Immediate dispatch increments `queued`
- Recovery dispatch after a previous failure increments `queued`
- Retry and dead-letter counts reflect durable state outcomes
- Redis counter failure/timeout does not break ingestion or worker processing
- Counter keys remain fixed and low-cardinality

Integration tests (`tests/integration/test_workflow_webhook_ingestion.py`) prove:
- Invalid signature via HTTP: `received++`, `rejected++`, `valid` unchanged
- Malformed payload via HTTP: `received++`, `rejected++`, `valid` unchanged
- Duplicate delivery: `duplicate++`
- Successful immediate dispatch: `queued++`
- Recovery dispatch after failure: `queued++`
- Oversized body via HTTP: `received++`, `rejected++`, `valid` unchanged
- Missing server secret via HTTP: `received++`, `rejected` unchanged
- Valid counter increments even when DB persistence fails (503)
- Dispatch exhaustion: `dead_letter++` once
- Reconciliation of terminal job: `dead_letter++` once
- Repeated worker terminal callback: `dead_letter++` once total (no double-count)
- Counter hash contains only the seven fixed field names
- `reset()` clears all counter values


## Security/privacy checks

- Raw-body HMAC verification with constant-time comparison remains before
  parsing; oversized bodies retain the existing 413 path.
- Numeric IDs only authorize tenant routing; payload owner/repository names
  are ignored for authorization.
- Repository queries are workspace-scoped and the repository row is locked
  before run creation; composite FKs remain in force.
- No workspace, membership, repository, token or raw payload is created from
  a webhook.
- Queue arguments and job metadata contain only UUID/job-ID values; lease
  tokens are server-side database values and are never exposed in API
  responses, queue arguments or logs.
- An existing deterministic Redis job is accepted only after validating its
  function and workspace/run arguments.
- Error details expose field/reason codes only; logs use opaque UUIDs and
  outcome codes.
- No GitHub write endpoint, workflow rerun, repository modification or code
  execution exists in this slice.
- **Trusted-Redis boundary:** RQ's default pickle serializer can execute code
  if an attacker can write crafted jobs to Redis. Redis must remain trusted
  infrastructure. JSON serialization was evaluated for these UUID/string-only
  jobs but not adopted in this correction to avoid a partial serializer
  migration across dispatcher, worker, scheduler and existing jobs; it remains
  a deployment follow-up.
- Domain and diagnosis packages remain independent of framework/IO imports;
  the new parser/service live outside those packages.
- Observability counters use only fixed, low-cardinality keys. No workspace
  IDs, repository names, delivery IDs, workflow IDs, raw error text, or log
  contents are used as metric labels or counter keys.
- Counter failures never break webhook acknowledgement, worker execution, or
  state transitions.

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
| Signed completed event accepted | implemented/tested | focused suite; 202 queued; real delivery verified |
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
| Redis failure after commit | implemented/tested | coherent received/pending states, then recovery drain |
| Automatic durable recovery | implemented/tested | worker recovery loop polls due pending/expired leases without a new webhook |
| **Crash between DB commit and Redis enqueue** | **implemented/tested** | **disposable DB: commit → crash sim → recovery drain → one job → coherent states → one claim** |
| Dispatch lease crash windows | implemented/tested | active lease respected; expired reclaimed; Redis-accepted job reconciled |
| Concurrent dispatchers | implemented/tested | disposable-DB claims + real Redis: one enqueue |
| Conflicting deterministic job | implemented/tested | task/args validation; `JOB_ID_CONFLICT` dead-letters linked rows |
| Exhausted dispatch states | implemented/tested | outbox/delivery dead-letter and run failed atomically |
| Late dispatch failure after claim | implemented/tested | fetching/processing states preserved |
| Worker retry safety | implemented/tested | rollback + idempotent claim |
| Windows/POSIX worker selection | implemented/tested | Windows `SimpleWorker`, POSIX `SpawnWorker`; selected-worker burst test |
| Queued-job reconciliation | implemented/tested | missing redispatch; stopped/canceled/failed/finished dead-letter; usable untouched |
| Existing-job fail-closed validation | implemented/tested | queue/task/args/status validation; lookup failure never queues |
| Concurrent reconcilers | implemented/tested | disposable-DB lease race: one inspection/redispatch |
| CREATED not falsely queued | implemented/tested | persisted job absent from queue is promoted by the atomic Lua promotion |
| CREATED queue registration | implemented/tested | promotion registers the queue in RQ's `rq:queues` registry inside the same script; `Queue.all()` discovers it afterwards |
| Concurrent Lua promotion | implemented/tested | barrier-released callers on one pre-promotion CREATED job: exactly one insertion, one `QUEUED` job, one worker claim |
| Scheduled only with active scheduler | implemented/tested | elected-owner heartbeat required; promotion/outage/restart and unexpected-death recovery exercised |
| Scheduler election/supervision | implemented/tested | unique owner per candidate; second candidate cannot acquire or release owner's lock; dead child replaced after expiry |
| Created promotion race | implemented/tested | Lua-atomic promotion: stale claimant resumes with exactly one queue entry and one worker claim |
| Interval retry lifecycle | implemented/tested | scheduler promotes retry to claim; exhaustion dead-letters linked rows |
| **Observability counters** | **implemented/tested** | **seven counters, atomic HINCRBY, shared across processes, failure-safe** |
| **Integration guide** | **implemented** | **`docs/guides/webhook-local-testing.md`** |
| **Windows worker smoke test** | **verified** | **scheduler elected, recovery loop running, job claimed, graceful shutdown** |
| **POSIX SpawnWorker smoke test** | **verified** | **Debian 12 / Python 3.12.10 / RQ 3.0.1 container on `ciq_default`: `test_posix_spawn_worker_executes_in_child_process` passed against PostgreSQL 16.16 & Redis 7.4.12** |
| **Linux worker Compose profile** | **verified** | **`docker compose --profile worker` (`Dockerfile.worker`) starts `SpawnWorker` + scheduler/recovery, connects via `postgres`/`redis` DNS, shuts down cleanly on `SIGTERM`** |
| Lifecycle regressions | implemented/tested | full suite |
| Tenant/HMAC security regressions | implemented/tested | full suite |

## Known limitations / deferred work

- The worker claims `fetching_metadata` but does not yet call GitHub. Phase 4
  must implement bounded metadata/log collection before any run may advance.
- On Windows, native `SimpleWorker` executes in-process: RQ job timeouts are
  not process-enforced and a crashing job can terminate the worker process.
  POSIX `SpawnWorker` is the verified process-isolated execution path; on
  Windows hosts, use the `docker compose --profile worker` Linux container for
  Phase 4 and longer-running jobs.
- A canceled/stopped deterministic job is terminal for CIQ once reconciled;
  operators canceling a queued job should expect dead-letter state rather
  than silent requeue. Missing jobs are redispatched only while unclaimed.
- Unknown installations cannot be persisted because `webhook_deliveries` has a
  non-null workspace FK; they are acknowledged ignored without an orphan row.
- Successful and other conclusions are recorded/queued; Phase 4 must apply
  the documented log-download policy.
- Outbox recovery runs as a thread inside the worker process. Deployments
  must run `uv run python -m ciq.workers.worker`; running only the API does
  not provide periodic recovery. A separate sweeper deployment and alerting
  on dispatch lag remain operational follow-ups.
- RQ stays pinned at `3.0.1` (`redis==8.2.0`); RQ `3.1.0` does not add Windows
  `SimpleWorker` timeout enforcement and introduces breaking internal worker
  execution-signature changes without benefit to CIQ.
- Observability counters reset when Redis is cleared or restarted. No
  persistent metrics storage or dashboard was added (Phase 8 follow-up).

## Commits

- `0eebef0` `feat(db): add ingestion outbox persistence`
- `4484666` `feat(webhook): ingest completed workflow runs via outbox`
- `84d9f92` `test(webhook): cover replay tampering and queue failure cases`
- `2b9906e` `test(webhook): assert handler latency budget`
- `db3e7dc` `docs(verification): add Phase 3 first-slice gate`
- `993249d` `feat(db): add durable outbox dispatch lease`
- `291c9a6` `feat(queue): make outbox dispatch lease-safe and recoverable`
- `30b1f4d` `feat(queue): reconcile queued jobs and select safe worker runtime`
- `0a2fd5a` `fix(queue): fail closed on unusable RQ job states and run scheduler`
- `264ac63` `docs(verification): record RQ scheduler and job-state corrections`
- `4096b73` `fix(queue): elect unique scheduler owner and atomically promote created jobs`
- `9207f02` `fix(queue): register promoted queue in RQ registry`
- `feat(observability): add atomic Redis ingestion counters`
- `test(webhook): add crash-between-DB-and-queue recovery test`
- `docs(guides): add webhook-local-testing.md integration guide`
- This documentation commit

Phase 4 has not been started.

## Final readiness corrections — verification pending

The correction changes below were made after the command results documented
above. Those earlier results do not verify this correction set.

- PostgreSQL test URLs now use SQLAlchemy URL parsing and the explicit
  `ciq_test` / `ciq_test_<lowercase_suffix>` database-name convention.
  Database creation uses that validated name; schema teardown revalidates
  immediately before `drop_all`.
- Integration Redis clients now use the shared validated test URL/client
  factory. The factory requires a non-zero numeric database and an approved
  local/test host; remote hosts require `CIQ_ALLOW_REMOTE_TEST_REDIS=1`.
- The POSIX SpawnWorker cleanup scope now includes initial Redis setup, tries
  Redis close independently of Redis flush, always attempts PostgreSQL
  cleanup, aggregates cleanup failures, and clears settings caches.
- The worker Dockerfile and Compose worker command/profile were left unchanged.
  Docker build-context exclusions were extended for private-key formats and
  generated/cache artifacts. No image build or container runtime verification
  is claimed.

### Environment and static checks

```text
$ git diff --check
warning: in the working copy of '.dockerignore', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'tests/integration/test_persistence.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'tests/integration/test_tenant_integrity.py', LF will be replaced by CRLF the next time Git touches it
exit 0

$ wsl --list --verbose
NAME                 STATE      VERSION
* Ubuntu             Stopped    2
  docker-desktop     Stopped    2

$ docker version --format '{{.Server.Version}}'
failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine;
check if the path is correct and if the daemon is running: open
//./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.
exit 1
```

The required PostgreSQL/Redis integration tests, POSIX SpawnWorker test, full
pytest suite, Ruff checks, mypy checks, Docker image build, and worker Compose
runtime checks were not run. The available WSL distribution is stopped and is
Ubuntu rather than Debian; the Docker daemon is unavailable. Compose
configuration validation is not being substituted for runtime verification.
Static source review found no direct Redis URL construction in integration
tests: all 57 `flushdb()` call sites use clients created by the shared guarded
factory. The three remaining `Redis.from_url` references in unit tests are
mock replacements, not live connections.

No commit was created or pushed because the required verification gate is
blocked. The correction worktree remains on `phase-3/workflow-ingestion`;
Phase 4 has not been started.
