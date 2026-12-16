# ADR-0010: PostgreSQL transactional outbox for workflow-run dispatch

- Status: accepted
- Date: 2026-12-09
- Phase: 3
- Owners: CIQ project (human-directed agent build)

## Context

`PROJECT.md` §14 Phase 3 requires webhook receipt and queue dispatch to be
recovery-safe: a failure between committing the webhook/run rows and writing
to Redis must not silently lose an accepted event. Redis/RQ is the accepted
queue technology (ADR-0005), and PostgreSQL is authoritative storage.

## Decision

Accepted `workflow_run.completed` events are persisted in one PostgreSQL
transaction together with a row in the new `ingestion_outbox` table. The
outbox row references the webhook delivery and workflow-run UUIDs, carries a
deterministic RQ job id derived from the workflow-run UUID, and starts as
`pending`; the delivery is `received` and the run remains `received` until
Redis accepts the job.

Dispatch is claim-based. A dispatcher first commits a durable reservation:
the row becomes `dispatching`, its attempt count increments, and a random
lease token plus expiry are stored. Only after releasing the PostgreSQL lock
does it check Redis for the deterministic job and, if absent, enqueue it.
Success is acknowledged in a second transaction guarded by status and lease
token: outbox `queued`, delivery `queued`, run `received → queued`. Failure
returns the row to `pending` with backoff, or—at the bounded attempt limit
or on a deterministic job-id conflict—atomically dead-letters outbox,
delivery and run (run via `received → queued → failed` inside the
transaction). An expired `dispatching` lease is reclaimable, so a crash
before Redis enqueue does not strand the row. A crash after Redis accepts
the job but before acknowledgement is reconciled by validating any existing
job's task and workspace/run arguments; a mismatch is a conflict, not a
successful dispatch. Acknowledgements carrying a stale lease token, or
arriving after a worker has claimed the run, cannot overwrite newer state.

Immediately after the receipt transaction commits, the webhook path makes
one best-effort dispatch attempt. Independently, the worker entry point
(`uv run python -m ciq.workers.worker`) runs a recovery thread that
periodically claims due pending rows and expired dispatch leases in bounded
batches (`CIQ_WEBHOOK_OUTBOX_POLL_INTERVAL_SECONDS`,
`CIQ_WEBHOOK_OUTBOX_BATCH_SIZE`), sleeping between polls including after
errors. This recovers rows after API/worker restart or a Redis outage
without another GitHub delivery or manual invocation. Concurrent dispatchers
use `FOR UPDATE SKIP LOCKED` claiming plus the deterministic RQ job id as a
second layer; only the lease holder enqueues.

The same recovery loop reconciles `queued` outbox rows against Redis. A
queued row is first claimed with the same lease mechanism (status remains
`queued` during inspection), then the deterministic job is validated by
expected queue origin, task, workspace/run arguments and an explicitly
usable RQ status. Unknown inspection results fail closed and are retried
later; they never acknowledge dispatch. Policies:

- usable queued/started, or scheduled with a verified active scheduler:
  leave untouched;
- missing or created-but-not-enqueued while the run is still `queued`:
  transform the reconciliation lease into a dispatch claim and enqueue the
  same deterministic job, bounded by dispatch attempts;
- failed/stopped/canceled or finished-but-unclaimed: dead-letter delivery,
  outbox and run coherently;
- job-id/task/argument/queue-origin conflict: dead-letter coherently;
- run already `fetching_metadata`: stale reconciliation is ignored.

RQ jobs also register an `on_stopped` callback that dead-letters stopped
work, but periodic reconciliation remains necessary for canceled, failed or
disappeared jobs whose callbacks do not run.

Existing-job inspection is fail-closed. `CREATED` is usable only if the job
is actually present in the expected queue's job list; otherwise the already
validated job is promoted by a Lua-guarded Redis operation that atomically
transitions that exact job to `queued`, registers the queue in RQ's queue
registry (`Queue.redis_queues_keys`, which `Queue.all()` reads) and pushes the
job id only if absent. The check, status transition, registration and push are
one Redis-side atomic operation, so concurrent or stale claimants cannot
duplicate the queue entry, nor can they consume a job whose queue RQ cannot
discover. `SCHEDULED` is usable only when the elected scheduler discovered from
RQ's queue lock has a fresh heartbeat for the expected queue.
`DEFERRED`, `READY_TO_ENQUEUE` and `RATE_LIMITED` are unsupported for CIQ
jobs, and unknown statuses or inspection errors are never acknowledged as
queued.

Each scheduler candidate uses RQ's unique random owner identity (never a
shared constant token), so only one process can acquire/refresh the queue
lock. Inspection reads the lock owner and validates that scheduler's
metadata/heartbeat. The worker entry point starts the scheduler before the
recovery thread and supervises it from the recovery loop: unexpected child
death is detected, the dead owner's lock is left to expire safely, and a new
unique candidate is spawned (never forked) only after election. Interval
retries therefore always have a supervised promoter in the documented
deployment.

Worker runtime by platform (RQ 3.0.1): Windows uses `SimpleWorker`, which
never calls `os.fork()` but executes in-process (no process isolation and no
enforced death-penalty timeouts). POSIX uses `SpawnWorker`, which spawns a
fresh interpreter with `posix_spawn()` for each job, preserving isolation
and timeouts without forking the multithreaded recovery supervisor. The
default fork-based `Worker` is not used.

Only rows marked `dead_letter` after the bounded dispatch-attempt limit stop
being retried automatically. Queue jobs carry only opaque internal UUID
arguments; no webhook payload, log content or credential is enqueued or
persisted in the outbox.

Worker execution failures use RQ's bounded retry policy. A terminal RQ job
failure invokes a failure callback that marks the run `failed`, the delivery
and outbox `dead_letter`, and records only a sanitized error code.

## Consequences

- PostgreSQL is the recovery source of truth; Redis may be rebuilt from
  pending and expired-lease outbox rows.
- A crash after Redis accepts a job but before acknowledgement is reconciled
  against the existing deterministic job after validating its task and
  arguments; worker claiming remains idempotent by run state.
- A dispatcher that loses its lease to a later claim cannot acknowledge over
  the newer claim because acknowledgements check the lease token and current
  status. A late failure after worker claim is ignored.
- Dispatch lag is observable from outbox status/age and must be monitored
  operationally in later phases.
- On Windows, `SimpleWorker` job timeouts are not process-enforced; the
  current claim task is short and synchronous, but Phase 4 must revisit this
  before adding longer GitHub/log work on Windows.
- Canceled/stopped jobs are terminal for CIQ once reconciled; an operator
  who cancels a job should expect the linked run to dead-letter rather than
  silently requeue. Missing jobs are the exception and are safely redispatched
  while the run is still queued.
- The webhook response distinguishes durably accepted pending dispatch from
  confirmed queueing; neither is reported as fully processed.

## Verification

Integration and security tests cover PostgreSQL commit failure (no enqueue),
Redis enqueue failure and recovery-loop polling, expired/active dispatch
leases, reconciliation of an existing deterministic Redis job, job-id and
queue-origin conflicts, every terminal RQ status classification, status
lookup failure failing closed, scheduler election with distinct owners,
unexpected scheduler-child death and lock-expiry recovery, created-job
promotion race after lease expiry, two claimants concurrently running the
Lua promotion on one pre-promotion CREATED job, `Queue.all()` discovery of the
queue after promotion, missing/stopped/canceled/failed queued-job
reconciliation, two concurrent dispatchers and two concurrent reconcilers,
coherent retryable and terminal status transitions, late-failure protection
after worker claim, duplicate deliveries/attempts, replay, worker claim
idempotency, terminal dead-letter marking, and platform worker-class
selection.
