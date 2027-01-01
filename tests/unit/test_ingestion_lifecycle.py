"""Lifecycle tests for API dependency, worker tasks, and outbox recovery loop."""

from __future__ import annotations

import threading
from uuid import uuid4

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from ciq.api.app import create_app
from ciq.api.dependencies import get_workflow_ingestion_service
from ciq.services.observability import IngestionCounter, IngestionCounters
from ciq.services.webhook_ingestion import WebhookIngestionService
from ciq.workers import tasks as worker_tasks
from ciq.workers.worker import run_outbox_recovery_loop


class _FakeRedis:
    """Minimal deterministic Redis fake for lifecycle and usability checks."""

    def __init__(self) -> None:
        self._data: dict[str, dict[str, int]] = {}
        self.closed: bool = False

    def hincrby(self, key: str, field: str, amount: int = 1) -> int:
        self._data.setdefault(key, {})
        self._data[key][field] = self._data[key].get(field, 0) + amount
        return self._data[key][field]

    def hgetall(self, key: str) -> dict[str, int]:
        return dict(self._data.get(key, {}))

    def hget(self, key: str, field: str) -> int | None:
        return self._data.get(key, {}).get(field)

    def delete(self, key: str) -> int:
        return 1 if self._data.pop(key, None) is not None else 0

    def close(self) -> None:
        self.closed = True


def _patch_observability_redis(monkeypatch) -> list[_FakeRedis]:
    created: list[_FakeRedis] = []

    class _FakeRedisNamespace:
        @staticmethod
        def from_url(*args, **kwargs) -> _FakeRedis:
            client = _FakeRedis()
            created.append(client)
            return client

    monkeypatch.setattr("ciq.services.observability.Redis", _FakeRedisNamespace)
    return created


def test_api_dependency_reuses_app_counters_and_leaves_usable_until_shutdown(monkeypatch) -> None:
    """Dependency injects app.state counters and keeps them usable until lifespan exit."""
    created = _patch_observability_redis(monkeypatch)

    app = create_app()
    seen_counter_ids: list[int] = []

    @app.get("/_test/dependency-probe")
    def _probe(service: WebhookIngestionService = Depends(get_workflow_ingestion_service)):  # noqa: B008
        seen_counter_ids.append(id(service.counters))
        assert service.counters is app.state.ingestion_counters
        service.counters.increment_received()
        return {"received": service.counters.get(IngestionCounter.RECEIVED)}

    shared_counters: IngestionCounters | None = None
    with TestClient(app) as client:
        shared_counters = app.state.ingestion_counters
        assert len(created) == 1
        assert created[0].closed is False

        resp1 = client.get("/_test/dependency-probe")
        assert resp1.status_code == 200
        assert resp1.json() == {"received": 1}

        # Dependency cleanup has already run for resp1; shared counter must remain usable.
        assert created[0].closed is False
        shared_counters.increment_valid()
        assert shared_counters.get(IngestionCounter.VALID) == 1
        assert shared_counters.get(IngestionCounter.RECEIVED) == 1

        resp2 = client.get("/_test/dependency-probe")
        assert resp2.status_code == 200
        assert resp2.json() == {"received": 2}
        assert seen_counter_ids == [id(shared_counters), id(shared_counters)]

    assert shared_counters is not None
    assert created[0].closed is True
    assert shared_counters.get(IngestionCounter.RECEIVED) == 0


def test_api_dependency_no_lifespan_fallback_closes_owned_counter(monkeypatch) -> None:
    """Without lifespan, dependency creates an owned counter and closes it after request."""
    created = _patch_observability_redis(monkeypatch)

    app = create_app()

    @app.get("/_test/fallback-probe")
    def _probe(service: WebhookIngestionService = Depends(get_workflow_ingestion_service)):  # noqa: B008
        service.counters.increment_received()
        return {"received": service.counters.get(IngestionCounter.RECEIVED)}

    @app.get("/_test/fallback-error")
    def _error(service: WebhookIngestionService = Depends(get_workflow_ingestion_service)):  # noqa: B008
        service.counters.increment_received()
        raise RuntimeError("boom")

    # Do not enter TestClient as a context manager so lifespan does not run.
    client = TestClient(app, raise_server_exceptions=False)
    assert getattr(app.state, "ingestion_counters", None) is None

    resp = client.get("/_test/fallback-probe")
    assert resp.status_code == 200
    assert resp.json() == {"received": 1}
    assert len(created) == 1
    assert created[0].closed is True

    err_resp = client.get("/_test/fallback-error")
    assert err_resp.status_code == 500
    assert len(created) == 2
    assert created[1].closed is True


def _spy_service_close(monkeypatch) -> list[WebhookIngestionService]:
    closed_services: list[WebhookIngestionService] = []
    original_close = WebhookIngestionService.close

    def tracked_close(self: WebhookIngestionService) -> None:
        closed_services.append(self)
        original_close(self)

    monkeypatch.setattr(WebhookIngestionService, "close", tracked_close)
    return closed_services


def test_process_workflow_run_closes_service_on_success_and_error(monkeypatch) -> None:
    """process_workflow_run closes its internally created service on both paths."""
    created = _patch_observability_redis(monkeypatch)
    closed_services = _spy_service_close(monkeypatch)

    monkeypatch.setattr(
        WebhookIngestionService,
        "claim_workflow_run",
        lambda self, ws_id, run_id: "fetching_metadata",
    )
    result = worker_tasks.process_workflow_run(str(uuid4()), str(uuid4()))
    assert result == "fetching_metadata"
    assert len(closed_services) == 1
    assert len(created) == 1
    assert created[0].closed is True

    def failing_claim(self, ws_id: str, run_id: str) -> str:
        raise RuntimeError("db failure")

    monkeypatch.setattr(WebhookIngestionService, "claim_workflow_run", failing_claim)
    with pytest.raises(RuntimeError, match="db failure"):
        worker_tasks.process_workflow_run(str(uuid4()), str(uuid4()))
    assert len(closed_services) == 2
    assert len(created) == 2
    assert created[1].closed is True


def test_mark_workflow_run_stopped_closes_service_on_success_and_error(monkeypatch) -> None:
    """mark_workflow_run_stopped closes its internally created service on both paths."""
    created = _patch_observability_redis(monkeypatch)
    closed_services = _spy_service_close(monkeypatch)

    class FakeJob:
        args = (str(uuid4()), str(uuid4()))

    monkeypatch.setattr(
        WebhookIngestionService,
        "mark_workflow_run_dead_letter",
        lambda self, ws_id, run_id, *, error_code="WORKER_FAILED": None,
    )
    worker_tasks.mark_workflow_run_stopped(FakeJob(), None)
    assert len(closed_services) == 1
    assert created[0].closed is True

    def failing_dlq(self, ws_id: str, run_id: str, *, error_code: str = "WORKER_FAILED") -> None:
        raise RuntimeError("dlq failure")

    monkeypatch.setattr(WebhookIngestionService, "mark_workflow_run_dead_letter", failing_dlq)
    with pytest.raises(RuntimeError, match="dlq failure"):
        worker_tasks.mark_workflow_run_stopped(FakeJob(), None)
    assert len(closed_services) == 2
    assert created[1].closed is True


def test_mark_workflow_run_dead_letter_closes_service_on_success_and_error(monkeypatch) -> None:
    """mark_workflow_run_dead_letter closes its internally created service on both paths."""
    created = _patch_observability_redis(monkeypatch)
    closed_services = _spy_service_close(monkeypatch)

    class FakeJob:
        args = (str(uuid4()), str(uuid4()))
        should_retry = False

    monkeypatch.setattr(
        WebhookIngestionService,
        "mark_workflow_run_dead_letter",
        lambda self, ws_id, run_id, *, error_code="WORKER_FAILED": None,
    )
    worker_tasks.mark_workflow_run_dead_letter(FakeJob(), None)
    assert len(closed_services) == 1
    assert created[0].closed is True

    def failing_dlq(self, ws_id: str, run_id: str, *, error_code: str = "WORKER_FAILED") -> None:
        raise RuntimeError("dlq failure")

    monkeypatch.setattr(WebhookIngestionService, "mark_workflow_run_dead_letter", failing_dlq)
    with pytest.raises(RuntimeError, match="dlq failure"):
        worker_tasks.mark_workflow_run_dead_letter(FakeJob(), None)
    assert len(closed_services) == 2
    assert created[1].closed is True


def test_recovery_loop_closes_owned_service_on_normal_and_exceptional_exit(monkeypatch) -> None:
    """run_outbox_recovery_loop closes its internally created service on any exit."""
    created = _patch_observability_redis(monkeypatch)
    closed_services = _spy_service_close(monkeypatch)
    monkeypatch.setattr(
        WebhookIngestionService,
        "drain_pending_outbox",
        lambda self, *, limit=50: {"attempted": 0, "queued": 0, "failed": 0, "dead_letter": 0},
    )

    stop_event = threading.Event()

    def stop_immediately(_timeout: float) -> bool:
        stop_event.set()
        return True

    run_outbox_recovery_loop(
        stop_event,
        poll_interval_seconds=0.0,
        wait_func=stop_immediately,
    )
    assert len(closed_services) == 1
    assert created[0].closed is True

    stop_event_err = threading.Event()

    def raise_on_wait(_timeout: float) -> bool:
        raise RuntimeError("wait interrupted")

    with pytest.raises(RuntimeError, match="wait interrupted"):
        run_outbox_recovery_loop(
            stop_event_err,
            poll_interval_seconds=0.0,
            wait_func=raise_on_wait,
        )
    assert len(closed_services) == 2
    assert created[1].closed is True


def test_recovery_loop_does_not_close_external_service(monkeypatch) -> None:
    """run_outbox_recovery_loop leaves an externally supplied service open."""
    closed_services = _spy_service_close(monkeypatch)
    monkeypatch.setattr(
        WebhookIngestionService,
        "drain_pending_outbox",
        lambda self, *, limit=50: {"attempted": 0, "queued": 0, "failed": 0, "dead_letter": 0},
    )

    external_redis = _FakeRedis()
    external_counters = IngestionCounters(redis_client=external_redis)
    external_service = WebhookIngestionService(counters=external_counters)

    stop_event = threading.Event()

    def stop_immediately(_timeout: float) -> bool:
        stop_event.set()
        return True

    run_outbox_recovery_loop(
        stop_event,
        service=external_service,
        poll_interval_seconds=0.0,
        wait_func=stop_immediately,
    )
    assert len(closed_services) == 0
    assert external_redis.closed is False
    external_counters.increment_queued()
    assert external_counters.get(IngestionCounter.QUEUED) == 1

    stop_event_err = threading.Event()

    def raise_on_wait(_timeout: float) -> bool:
        raise RuntimeError("wait interrupted")

    with pytest.raises(RuntimeError, match="wait interrupted"):
        run_outbox_recovery_loop(
            stop_event_err,
            service=external_service,
            poll_interval_seconds=0.0,
            wait_func=raise_on_wait,
        )
    assert len(closed_services) == 0
    assert external_redis.closed is False
    external_counters.increment_queued()
    assert external_counters.get(IngestionCounter.QUEUED) == 2
