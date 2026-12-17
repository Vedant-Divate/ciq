"""Process-safe aggregate observability counters for webhook ingestion.

Counters are stored in a Redis hash with fixed field names and updated via
atomic HINCRBY operations. Counter failures never break webhook acknowledgement,
worker execution, or state transitions.

Counter semantics (exactly once per delivery outcome where practical):

- ``received``: every request that reaches the webhook receiver, including
  requests subsequently rejected (oversized body, invalid signature,
  malformed payload). Incremented first, before any rejection logic.
- ``valid``: a webhook that passes raw-body HMAC-SHA256 verification AND
  structurally valid JSON/payload parsing. Incremented only after both
  conditions pass. An invalid signature or malformed payload never counts
  as valid.
- ``rejected``: invalid signature, oversized body, or malformed/rejected
  payload (invalid JSON, non-object payload, missing delivery ID, failed
  field validation).
- ``duplicate``: duplicate delivery ID or duplicate (repository, run,
  attempt) combination.
- ``queued``: successful effective queue dispatch to Redis/RQ. Includes both
  immediate dispatch in the webhook request path and recovery dispatch after
  a previous failure/outage.
- ``retrying``: a dispatch attempt that failed and had its retry state
  durably persisted (outbox returned to ``pending`` with backoff).
- ``dead_letter``: a durable transition into terminal dead-letter state
  (exhausted dispatch attempts, deterministic job conflict, or terminal RQ
  job status).

Counters are intentionally approximate: Redis and PostgreSQL cannot
participate in a single transaction, so a counter may be incremented even if
the enclosing database transaction later rolls back. Counter operations are
best-effort — any Redis error is logged and swallowed. Counters share fixed,
low-cardinality keys only; no workspace IDs, repository names, delivery IDs,
workflow IDs, raw error text, or log contents are used as counter keys.

Counters are stored in Redis and reset when Redis is cleared or restarted.
No metrics endpoint or dashboard is exposed.
"""

from __future__ import annotations

import logging
from enum import StrEnum

from redis import Redis

from ciq.config import get_settings

logger = logging.getLogger(__name__)


class IngestionCounter(StrEnum):
    """Fixed counter names — no dynamic labels or high-cardinality keys."""

    RECEIVED = "received"
    VALID = "valid"
    REJECTED = "rejected"
    DUPLICATE = "duplicate"
    QUEUED = "queued"
    RETRYING = "retrying"
    DEAD_LETTER = "dead_letter"


_COUNTER_KEY = "ciq:webhook:counters"


class IngestionCounters:
    """Atomic Redis-backed counters for webhook ingestion outcomes.

    All operations are best-effort: any Redis error is logged and swallowed
    so that counter failures never affect the primary ingestion flow.

    A single shared instance should be injected into both the API route and
    the ingestion service so that both paths update the same Redis hash.
    Owned Redis connections are closed via :meth:`close`.
    """

    def __init__(self, redis_client: Redis | None = None) -> None:
        self._settings = get_settings()
        self._owns_client = redis_client is None
        self._redis = redis_client or Redis.from_url(
            self._settings.redis_url,
            socket_connect_timeout=2,
            socket_timeout=2,
        )

    def close(self) -> None:
        if self._owns_client:
            self._redis.close()

    def _safe_incr(self, counter: IngestionCounter, amount: int = 1) -> None:
        """Atomically increment a counter, swallowing any Redis errors.

        A bounded socket timeout ensures best-effort telemetry never holds
        the webhook request or worker indefinitely.
        """
        try:
            self._redis.hincrby(_COUNTER_KEY, counter.value, amount)
        except Exception as exc:  # pragma: no cover - best-effort only
            logger.warning(
                "ingestion_counter_increment_failed counter=%s error_type=%s",
                counter.value,
                type(exc).__name__,
            )

    def increment(self, counter: IngestionCounter, amount: int = 1) -> None:
        """Public increment API — validates counter name before calling Redis."""
        if not isinstance(counter, IngestionCounter):
            raise ValueError(f"Invalid counter: {counter}")
        self._safe_incr(counter, amount)

    def increment_received(self) -> None:
        self._safe_incr(IngestionCounter.RECEIVED)

    def increment_valid(self) -> None:
        self._safe_incr(IngestionCounter.VALID)

    def increment_rejected(self) -> None:
        self._safe_incr(IngestionCounter.REJECTED)

    def increment_duplicate(self) -> None:
        self._safe_incr(IngestionCounter.DUPLICATE)

    def increment_queued(self) -> None:
        self._safe_incr(IngestionCounter.QUEUED)

    def increment_retrying(self) -> None:
        self._safe_incr(IngestionCounter.RETRYING)

    def increment_dead_letter(self) -> None:
        self._safe_incr(IngestionCounter.DEAD_LETTER)

    def get_all(self) -> dict[str, int]:
        """Return all counters as a plain dict (strings decoded to int)."""
        try:
            raw = self._redis.hgetall(_COUNTER_KEY)
            return {k.decode() if isinstance(k, bytes) else k: int(v) for k, v in raw.items()}
        except Exception as exc:  # pragma: no cover - best-effort only
            logger.warning("ingestion_counter_fetch_failed error_type=%s", type(exc).__name__)
            return {}

    def get(self, counter: IngestionCounter) -> int:
        """Return a single counter value, or 0 if unavailable."""
        try:
            val = self._redis.hget(_COUNTER_KEY, counter.value)
            return int(val) if val is not None else 0
        except Exception as exc:  # pragma: no cover - best-effort only
            logger.warning(
                "ingestion_counter_fetch_failed counter=%s error_type=%s",
                counter.value,
                type(exc).__name__,
            )
            return 0

    def reset(self) -> None:
        """Reset all counters (for testing or operational clearing)."""
        try:
            self._redis.delete(_COUNTER_KEY)
        except Exception as exc:  # pragma: no cover - best-effort only
            logger.warning("ingestion_counter_reset_failed error_type=%s", type(exc).__name__)


def get_ingestion_counters(redis_client: Redis | None = None) -> IngestionCounters:
    """Factory for ingestion counters — allows injection in tests."""
    return IngestionCounters(redis_client)
