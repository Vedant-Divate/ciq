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
`pending`.

Immediately after the transaction commits, a dispatcher attempts to enqueue
the pending outbox row to Redis/RQ. Success marks the row `queued`. Failure
leaves it `pending` with an incremented attempt count, a sanitized error code
and an exponential-backoff `next_attempt_at`; the webhook is still durably
accepted (HTTP 202 with an acceptance status that does not claim Redis
dispatch succeeded). The same dispatcher is invoked for pending rows on later
deliveries and by the worker entry point, so a Redis outage or process crash
between commit and enqueue is recoverable rather than lossy.

Only rows still marked `dead_letter` after the bounded dispatch-attempt limit
stop being retried automatically. Queue jobs carry only opaque internal UUID
arguments; no webhook payload, log content or credential is enqueued or
persisted in the outbox.

Worker execution failures use RQ's bounded retry policy. A terminal RQ job
failure invokes a failure callback that marks the run `failed`, the delivery
and outbox `dead_letter`, and records only a sanitized error code.

## Consequences

- PostgreSQL is the recovery source of truth; Redis may be rebuilt from
  pending outbox rows.
- A crash after Redis accepts a job but before the outbox is marked `queued`
  can cause a re-dispatch attempt with the same deterministic job id; worker
  claiming is idempotent by run state, so this does not duplicate records.
- Dispatch lag is observable from outbox status/age and must be monitored
  operationally in later phases.
- The webhook response distinguishes durably accepted pending dispatch from
  confirmed queueing; neither is reported as fully processed.

## Verification

Integration and security tests cover PostgreSQL commit failure (no enqueue),
Redis enqueue failure (pending outbox row preserved and later drained),
duplicate deliveries/attempts, replay, worker claim idempotency and terminal
dead-letter marking.
