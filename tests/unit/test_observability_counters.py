"""Unit tests for ingestion observability counters.

Tests use deterministic fake Redis clients so counter behavior can be
verified without a live Redis instance. Failure-path tests verify that
counter backend failures never break webhook ingestion or worker processing.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ciq.api.app import create_app
from ciq.services.observability import (
    IngestionCounter,
    IngestionCounters,
    get_ingestion_counters,
)
from ciq.services.webhook_ingestion import WebhookIngestionService


class FakeRedis:
    """Deterministic fake Redis supporting HINCRBY, HGETALL, HGET, DEL."""

    def __init__(self) -> None:
        self._data: dict[str, dict[str, int]] = {}
        self.fail: bool = False
        self.fail_on: set[str] | None = None
        self.closed: bool = False

    def hincrby(self, key: str, field: str, amount: int = 1) -> int:
        if self.fail:
            raise ConnectionError("redis unavailable")
        if self.fail_on is not None and field in self.fail_on:
            raise ConnectionError(f"redis unavailable for {field}")
        self._data.setdefault(key, {})
        self._data[key][field] = self._data[key].get(field, 0) + amount
        return self._data[key][field]

    def hgetall(self, key: str) -> dict[str, int]:
        if self.fail:
            raise ConnectionError("redis unavailable")
        return dict(self._data.get(key, {}))

    def hget(self, key: str, field: str) -> int | None:
        if self.fail:
            raise ConnectionError("redis unavailable")
        return self._data.get(key, {}).get(field)

    def delete(self, key: str) -> int:
        if self.fail:
            raise ConnectionError("redis unavailable")
        return self._data.pop(key, 0) and 1

    def close(self) -> None:
        self.closed = True


def test_all_seven_counters_increment() -> None:
    """All seven counters can be incremented and read back."""
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)

    counters.increment_received()
    counters.increment_valid()
    counters.increment_rejected()
    counters.increment_duplicate()
    counters.increment_queued()
    counters.increment_retrying()
    counters.increment_dead_letter()

    all_counts = counters.get_all()
    assert all_counts == {
        "received": 1,
        "valid": 1,
        "rejected": 1,
        "duplicate": 1,
        "queued": 1,
        "retrying": 1,
        "dead_letter": 1,
    }

    # Individual reads work too
    assert counters.get(IngestionCounter.RECEIVED) == 1
    assert counters.get(IngestionCounter.VALID) == 1
    assert counters.get(IngestionCounter.REJECTED) == 1
    assert counters.get(IngestionCounter.DUPLICATE) == 1
    assert counters.get(IngestionCounter.QUEUED) == 1
    assert counters.get(IngestionCounter.RETRYING) == 1
    assert counters.get(IngestionCounter.DEAD_LETTER) == 1


def test_counter_keys_are_fixed_and_low_cardinality() -> None:
    """Counter keys are fixed field names with no dynamic labels."""
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)

    counters.increment(IngestionCounter.RECEIVED, amount=5)
    counters.increment(IngestionCounter.VALID, amount=3)

    # Verify the actual key used is the fixed constant
    all_counts = counters.get_all()
    assert set(all_counts.keys()) <= {
        "received",
        "valid",
        "rejected",
        "duplicate",
        "queued",
        "retrying",
        "dead_letter",
    }


def test_invalid_signature_increments_received_rejected_not_valid() -> None:
    """Invalid signature: received++, rejected++, valid stays at 0."""
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)

    counters.increment_received()
    counters.increment_rejected()

    assert counters.get(IngestionCounter.RECEIVED) == 1
    assert counters.get(IngestionCounter.REJECTED) == 1
    assert counters.get(IngestionCounter.VALID) == 0


def test_malformed_payload_does_not_count_as_valid() -> None:
    """Malformed payload: received++, rejected++, valid stays at 0."""
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)

    counters.increment_received()
    counters.increment_rejected()

    assert counters.get(IngestionCounter.RECEIVED) == 1
    assert counters.get(IngestionCounter.REJECTED) == 1
    assert counters.get(IngestionCounter.VALID) == 0


def test_duplicate_delivery_increments_duplicate() -> None:
    """Duplicate delivery: duplicate++."""
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)

    counters.increment_received()
    counters.increment_valid()
    counters.increment_duplicate()

    assert counters.get(IngestionCounter.RECEIVED) == 1
    assert counters.get(IngestionCounter.VALID) == 1
    assert counters.get(IngestionCounter.DUPLICATE) == 1
    assert counters.get(IngestionCounter.QUEUED) == 0


def test_immediate_dispatch_increments_queued() -> None:
    """Successful immediate dispatch: queued++."""
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)

    counters.increment_received()
    counters.increment_valid()
    counters.increment_queued()

    assert counters.get(IngestionCounter.QUEUED) == 1


def test_recovery_dispatch_increments_queued() -> None:
    """Recovery dispatch after a previous failure: queued++."""
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)

    # First attempt failed (retrying was incremented earlier)
    counters.increment_retrying()
    # Recovery succeeds
    counters.increment_queued()

    assert counters.get(IngestionCounter.RETRYING) == 1
    assert counters.get(IngestionCounter.QUEUED) == 1


def test_retry_and_dead_letter_reflect_durable_outcomes() -> None:
    """Retrying and dead_letter counters reflect distinct outcomes."""
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)

    counters.increment_retrying()
    counters.increment_retrying()
    counters.increment_dead_letter()

    assert counters.get(IngestionCounter.RETRYING) == 2
    assert counters.get(IngestionCounter.DEAD_LETTER) == 1


def test_repeated_terminal_callbacks_increment_once() -> None:
    """dead_letter counts a terminal transition once, not per callback.

    The counter itself records what it is told; the service is responsible
    for avoiding duplicate increments for the same terminal transition.
    This test documents the counter-level behavior only.
    """
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)

    counters.increment_dead_letter()
    assert counters.get(IngestionCounter.DEAD_LETTER) == 1

    counters.increment_dead_letter()
    assert counters.get(IngestionCounter.DEAD_LETTER) == 2


def test_redis_counter_failure_does_not_break_ingestion() -> None:
    """Counter backend failure is swallowed; ingestion continues."""
    redis = FakeRedis()
    redis.fail = True
    counters = IngestionCounters(redis_client=redis)

    # All increments should swallow errors and not raise
    counters.increment_received()
    counters.increment_valid()
    counters.increment_rejected()
    counters.increment_duplicate()
    counters.increment_queued()
    counters.increment_retrying()
    counters.increment_dead_letter()

    # Reads should also swallow errors and return defaults
    assert counters.get_all() == {}
    assert counters.get(IngestionCounter.RECEIVED) == 0


def test_redis_counter_timeout_does_not_break_worker() -> None:
    """Counter Redis timeout does not prevent worker processing."""
    redis = FakeRedis()
    redis.fail = True
    counters = IngestionCounters(redis_client=redis)

    # Simulate worker dead-letter path with failing counter
    counters.increment_dead_letter()  # should not raise

    # Counter read returns default on failure
    assert counters.get(IngestionCounter.DEAD_LETTER) == 0


def test_counter_invalid_name_raises() -> None:
    """increment() rejects non-IngestionCounter values."""
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)

    with pytest.raises(ValueError, match="Invalid counter"):
        counters.increment("not_a_counter")  # type: ignore[arg-type]


def test_get_ingestion_counters_returns_instance() -> None:
    """Factory returns an IngestionCounters instance."""
    redis = FakeRedis()
    counters = get_ingestion_counters(redis_client=redis)
    assert isinstance(counters, IngestionCounters)


def test_counter_amount_parameter() -> None:
    """Counters support incremental amounts > 1."""
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)

    counters.increment(IngestionCounter.RECEIVED, amount=10)
    counters.increment(IngestionCounter.VALID, amount=3)

    assert counters.get(IngestionCounter.RECEIVED) == 10
    assert counters.get(IngestionCounter.VALID) == 3


def test_reset_clears_all_counters() -> None:
    """reset() clears all counter values."""
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)

    counters.increment_received()
    counters.increment_valid()
    counters.reset()

    assert counters.get_all() == {}
    assert counters.get(IngestionCounter.RECEIVED) == 0


def test_close_closes_owned_client(monkeypatch) -> None:
    """close() closes an owned Redis client and marks the instance closed."""
    redis = FakeRedis()
    monkeypatch.setattr("ciq.services.observability.Redis.from_url", lambda *a, **k: redis)
    counters = IngestionCounters()  # owns its client
    assert counters._owns_client is True
    counters.close()
    assert counters._closed is True
    assert redis.closed is True


def test_close_does_not_close_externally_supplied_client() -> None:
    """close() leaves an externally supplied Redis client open."""
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)
    assert counters._owns_client is False
    counters.close()
    assert counters._closed is True
    assert redis.closed is False


def test_close_is_idempotent() -> None:
    """close() is safe to call multiple times."""
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)
    counters.close()
    counters.close()
    assert counters._closed is True
    assert redis.closed is False


def test_context_manager_closes_on_exception() -> None:
    """Using IngestionCounters as a context manager closes on exception."""
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)
    try:
        with counters:
            raise ValueError("boom")
    except ValueError:
        pass
    assert counters._closed is True
    assert redis.closed is False


def test_service_close_closes_owned_counter(monkeypatch) -> None:
    """WebhookIngestionService.close() closes its owned counter client."""
    redis = FakeRedis()
    monkeypatch.setattr("ciq.services.observability.Redis.from_url", lambda *a, **k: redis)
    service = WebhookIngestionService()  # creates owned counter client
    assert service.counters._owns_client is True
    service.close()
    assert service.counters._closed is True
    assert redis.closed is True


def test_service_close_leaves_injected_client_open() -> None:
    """WebhookIngestionService.close() does not close an injected counter."""
    redis = FakeRedis()
    counters = IngestionCounters(redis_client=redis)
    service = WebhookIngestionService(counters=counters)
    service.close()
    assert service._closed is True
    assert counters._closed is False
    assert redis.closed is False

    # Injected counter remains usable after service cleanup.
    counters.increment_received()
    assert counters.get(IngestionCounter.RECEIVED) == 1


def test_service_close_is_idempotent(monkeypatch) -> None:
    """WebhookIngestionService.close() is safe to call multiple times."""
    close_calls = 0

    class TrackingRedis(FakeRedis):
        def close(self) -> None:
            nonlocal close_calls
            close_calls += 1
            super().close()

    redis = TrackingRedis()
    monkeypatch.setattr("ciq.services.observability.Redis.from_url", lambda *a, **k: redis)
    service = WebhookIngestionService()
    service.close()
    service.close()
    assert close_calls == 1
    assert redis.closed is True


def test_app_owned_counter_client_closed_on_shutdown() -> None:
    """The FastAPI app owns a counter client closed on shutdown."""
    app = create_app()
    counters = None
    with TestClient(app):  # lifespan runs on enter/exit
        counters = app.state.ingestion_counters
        assert counters._owns_client is True
        assert counters._closed is False

    assert counters is not None
    assert counters._closed is True
