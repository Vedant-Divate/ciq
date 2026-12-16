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
- The webhook response distinguishes durably accepted pending dispatch from
  confirmed queueing; neither is reported as fully processed.

## Verification

Integration and security tests cover PostgreSQL commit failure (no enqueue),
Redis enqueue failure and recovery-loop polling, expired/active dispatch
leases, reconciliation of an existing deterministic Redis job, job-id
conflicts, two concurrent real dispatchers, coherent retryable and terminal
status transitions, late-failure protection after worker claim, duplicate
deliveries/attempts, replay, worker claim idempotency and terminal
dead-letter marking.
