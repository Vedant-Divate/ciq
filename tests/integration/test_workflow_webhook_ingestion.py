"""Phase 3 workflow-run webhook ingestion integration tests.

GitHub HTTP is signed locally and the queue dispatcher is faked except for
one explicit real-Redis test. PostgreSQL is real and savepoint-isolated.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import hmac
import json
import os
import platform
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from ciq.api.app import create_app
from ciq.api.dependencies import get_workflow_ingestion_service
from ciq.api.routes.webhooks import _read_body_within_limit
from ciq.config import get_settings
from ciq.persistence.models import (
    IngestionOutbox,
    WebhookDelivery,
    WorkflowRun,
)
from ciq.persistence.uow import UnitOfWork
from ciq.services.observability import IngestionCounter
from ciq.services.webhook_ingestion import (
    WebhookIngestionService,
    WebhookIngestionUnavailable,
)
from ciq.workers import tasks as worker_tasks
from ciq.workers.queue import RedisWorkflowRunDispatcher

WEBHOOK_SECRET = "phase3-test-webhook-secret"
INSTALLATION_ID = 187882769
REPO_ID = 555001
RUN_ID = 987654321
OTHER_REPO_ID = 555002
HEAD_SHA = "a" * 40


class FakeDispatcher:
    def __init__(self, *, fail_first: bool = False) -> None:
        self.calls: list[tuple[UUID, UUID]] = []
        self.fail_first = fail_first
        self.always_fail = False

    def find_existing_workflow_run_job(self, *, workspace_id: UUID, workflow_run_id: UUID) -> None:
        return None

    def enqueue_workflow_run(self, *, workspace_id: UUID, workflow_run_id: UUID) -> str:
        self.calls.append((workspace_id, workflow_run_id))
        if self.always_fail or (self.fail_first and len(self.calls) == 1):
            raise RuntimeError("redis unavailable")
        return f"workflow-run-{workflow_run_id}"


@pytest.fixture
def ingestion_setup(ciq_session_factory, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "github_webhook_secret", WEBHOOK_SECRET)
    dispatcher = FakeDispatcher()
    service = WebhookIngestionService(dispatcher=dispatcher)
    app = create_app()
    app.dependency_overrides[get_workflow_ingestion_service] = lambda: service
    try:
        with TestClient(app, follow_redirects=False, raise_server_exceptions=False) as client:
            yield client, service, dispatcher
    finally:
        service.close()


def _seed_workspace(
    session,
    *,
    installation_id: int = INSTALLATION_ID,
    repo_id: int = REPO_ID,
    monitoring_enabled: bool = True,
    status: str = "active",
) -> tuple[UUID, UUID]:
    with UnitOfWork(session, close_on_exit=False) as uow:
        workspace = uow.workspaces.create(
            installation_id=installation_id,
            account_login="octocat",
            account_type="User",
            status=status,
        )
        repo = uow.repositories.create(
            workspace_id=workspace.id,
            github_repo_id=repo_id,
            owner="octocat",
            name="repo",
            full_name="octocat/repo",
            monitoring_enabled=monitoring_enabled,
        )
        uow.commit()
        return workspace.id, repo.id


def _payload(
    *,
    installation_id: int = INSTALLATION_ID,
    repo_id: int = REPO_ID,
    run_id: int = RUN_ID,
    run_attempt: int = 1,
) -> dict:
    return {
        "action": "completed",
        "installation": {"id": installation_id},
        "repository": {"id": repo_id, "full_name": "attacker-controlled/name"},
        "workflow_run": {
            "id": run_id,
            "run_attempt": run_attempt,
            "workflow_id": 424242,
            "name": "CI",
            "event": "push",
            "head_branch": "main",
            "head_sha": HEAD_SHA,
            "status": "completed",
            "conclusion": "failure",
            "created_at": "2026-12-09T10:00:00Z",
            "updated_at": "2026-12-09T10:05:00Z",
            "html_url": f"https://github.com/octocat/repo/actions/runs/{run_id}",
        },
    }


def _post(client: TestClient, payload: dict, *, delivery_id: str = "delivery-1") -> object:
    body = json.dumps(payload).encode()
    signature = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return client.post(
        "/api/webhooks/github",
        content=body,
        headers={
            "content-type": "application/json",
            "x-github-event": "workflow_run",
            "x-github-delivery": delivery_id,
            "x-hub-signature-256": f"sha256={signature}",
        },
    )


def _counts(session) -> dict[str, int]:
    with UnitOfWork(session, close_on_exit=False) as uow:
        return {
            "deliveries": uow.session.scalar(select(func.count()).select_from(WebhookDelivery))
            or 0,
            "runs": uow.session.scalar(select(func.count()).select_from(WorkflowRun)) or 0,
            "outbox": uow.session.scalar(select(func.count()).select_from(IngestionOutbox)) or 0,
        }


def _only(session, model):
    with UnitOfWork(session, close_on_exit=False) as uow:
        return uow.session.scalar(select(model))


def test_valid_signed_completed_event_is_accepted_and_queued(
    ciq_session_factory, ingestion_setup
) -> None:
    client, _, dispatcher = ingestion_setup
    session = ciq_session_factory()
    workspace_id, repository_id = _seed_workspace(session)
    session.close()

    started = time.perf_counter()
    response = _post(client, _payload())
    elapsed = time.perf_counter() - started

    assert elapsed < 10
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "queued"
    assert body["workflow_run_id"]
    assert dispatcher.calls == [(workspace_id, UUID(body["workflow_run_id"]))]

    session = ciq_session_factory()
    delivery = _only(session, WebhookDelivery)
    run = _only(session, WorkflowRun)
    outbox = _only(session, IngestionOutbox)
    assert delivery is not None and delivery.status == "queued"
    assert delivery.repository_id == repository_id
    assert run is not None and run.workspace_id == workspace_id
    assert run.repository_id == repository_id
    assert run.github_run_id == RUN_ID and run.run_attempt == 1
    assert run.ingestion_status == "queued"
    assert outbox is not None and outbox.status == "queued"
    assert outbox.workflow_run_id == run.id
    session.close()


def test_invalid_signature_is_rejected_without_persistence_or_dispatch(
    ciq_session_factory, ingestion_setup
) -> None:
    client, _, dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    body = json.dumps(_payload()).encode()
    response = client.post(
        "/api/webhooks/github",
        content=body,
        headers={
            "x-github-event": "workflow_run",
            "x-github-delivery": "delivery-bad-sig",
            "x-hub-signature-256": "sha256=" + "0" * 64,
        },
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_SIGNATURE"
    assert dispatcher.calls == []
    session = ciq_session_factory()
    assert _counts(session) == {"deliveries": 0, "runs": 0, "outbox": 0}
    session.close()


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p["workflow_run"].pop("run_attempt"),
        lambda p: p["workflow_run"].update(run_attempt=True),
        lambda p: p["workflow_run"].update(head_sha="not-a-sha"),
        lambda p: p["workflow_run"].update(head_branch=""),
        lambda p: p["workflow_run"].update(status="in_progress"),
        lambda p: p["workflow_run"].update(conclusion="bogus"),
        lambda p: p["workflow_run"].update(created_at="2026-12-09T10:00:00"),
        lambda p: p["workflow_run"].update(updated_at="not-a-date"),
        lambda p: p["workflow_run"].update(
            html_url="https://evil.example/octocat/repo/actions/runs/987654321"
        ),
        lambda p: p.update(repository={"id": "555001"}),
        lambda p: p.pop("installation"),
    ],
)
def test_malformed_completed_payload_is_rejected_safely(
    ciq_session_factory, ingestion_setup, mutate
) -> None:
    client, _, dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    payload = copy.deepcopy(_payload())
    mutate(payload)
    response = _post(client, payload, delivery_id="delivery-malformed")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_PAYLOAD"
    assert dispatcher.calls == []
    session = ciq_session_factory()
    assert _counts(session) == {"deliveries": 0, "runs": 0, "outbox": 0}
    session.close()


def test_missing_delivery_id_is_rejected(ciq_session_factory, ingestion_setup) -> None:
    client, _, dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    body = json.dumps(_payload()).encode()
    signature = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    response = client.post(
        "/api/webhooks/github",
        content=body,
        headers={
            "x-github-event": "workflow_run",
            "x-hub-signature-256": f"sha256={signature}",
        },
    )

    assert response.status_code == 422
    assert dispatcher.calls == []


def test_unsupported_action_is_ignored_without_persistence(
    ciq_session_factory, ingestion_setup
) -> None:
    client, _, dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    payload = _payload()
    payload["action"] = "requested"
    response = _post(client, payload)

    assert response.status_code == 202
    assert response.json()["status"] == "ignored"
    assert dispatcher.calls == []
    session = ciq_session_factory()
    assert _counts(session)["runs"] == 0
    session.close()


def test_unknown_installation_is_not_ingested(ciq_session_factory, ingestion_setup) -> None:
    client, _, dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    response = _post(client, _payload(installation_id=999999999))

    assert response.status_code == 202
    assert response.json()["status"] == "ignored"
    assert response.json()["reason"] == "UNKNOWN_INSTALLATION"
    assert dispatcher.calls == []
    session = ciq_session_factory()
    assert _counts(session) == {"deliveries": 0, "runs": 0, "outbox": 0}
    session.close()


def test_repository_from_another_workspace_is_never_accepted(
    ciq_session_factory, ingestion_setup
) -> None:
    client, _, dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session, installation_id=INSTALLATION_ID, repo_id=REPO_ID)
    _seed_workspace(session, installation_id=111111111, repo_id=OTHER_REPO_ID)
    session.close()

    response = _post(client, _payload(repo_id=OTHER_REPO_ID))

    assert response.status_code == 202
    assert response.json()["reason"] == "UNKNOWN_REPOSITORY"
    assert dispatcher.calls == []
    session = ciq_session_factory()
    assert _counts(session)["runs"] == 0
    assert _counts(session)["outbox"] == 0
    session.close()


def test_inactive_workspace_is_not_ingested(ciq_session_factory, ingestion_setup) -> None:
    client, _, dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session, status="suspended")
    session.close()

    response = _post(client, _payload())

    assert response.status_code == 202
    assert response.json()["reason"] == "WORKSPACE_INACTIVE"
    assert dispatcher.calls == []
    session = ciq_session_factory()
    assert _counts(session)["runs"] == 0
    session.close()


def test_monitoring_disabled_repository_is_ignored(ciq_session_factory, ingestion_setup) -> None:
    client, _, dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session, monitoring_enabled=False)
    session.close()

    response = _post(client, _payload())

    assert response.status_code == 202
    assert response.json()["reason"] == "MONITORING_DISABLED"
    assert dispatcher.calls == []
    session = ciq_session_factory()
    delivery = _only(session, WebhookDelivery)
    assert delivery is not None and delivery.status == "ignored"
    assert _counts(session)["runs"] == 0
    session.close()


def test_duplicate_delivery_id_does_not_duplicate_work(
    ciq_session_factory, ingestion_setup
) -> None:
    client, _, dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    first = _post(client, _payload())
    second = _post(client, _payload())

    assert first.json()["status"] == "queued"
    assert second.status_code == 202
    assert second.json()["status"] == "duplicate"
    assert len(dispatcher.calls) == 1
    session = ciq_session_factory()
    assert _counts(session) == {"deliveries": 1, "runs": 1, "outbox": 1}
    session.close()


def test_same_run_attempt_with_new_delivery_does_not_duplicate_run(
    ciq_session_factory, ingestion_setup
) -> None:
    client, _, dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    first = _post(client, _payload(), delivery_id="delivery-a")
    second = _post(client, _payload(), delivery_id="delivery-b")

    assert first.json()["status"] == "queued"
    assert second.json()["status"] == "duplicate"
    assert second.json()["reason"] == "DUPLICATE_RUN"
    assert len(dispatcher.calls) == 1
    session = ciq_session_factory()
    assert _counts(session) == {"deliveries": 2, "runs": 1, "outbox": 1}
    session.close()


def test_new_run_attempt_is_distinct(ciq_session_factory, ingestion_setup) -> None:
    client, _, dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    first = _post(client, _payload(run_attempt=1), delivery_id="delivery-attempt-1")
    second = _post(client, _payload(run_attempt=2), delivery_id="delivery-attempt-2")

    assert first.json()["workflow_run_id"] != second.json()["workflow_run_id"]
    assert len(dispatcher.calls) == 2
    session = ciq_session_factory()
    assert _counts(session)["runs"] == 2
    session.close()


def test_concurrent_duplicate_receipts_create_one_run(monkeypatch) -> None:
    """Real concurrent transactions on a disposable database create one run."""

    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    import ciq.persistence.uow as uow_module
    from ciq.integrations.github.workflow_run import parse_workflow_run_completed
    from ciq.persistence.models import Base

    db_name = "ciq_phase3_concurrent"
    admin_engine = create_engine(
        "postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/ciq",
        isolation_level="AUTOCOMMIT",
    )
    with admin_engine.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
        conn.execute(text(f"CREATE DATABASE {db_name}"))
    admin_engine.dispose()

    engine = create_engine(f"postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/{db_name}")
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(uow_module, "get_session_factory", lambda: maker)

    seed_session = maker()
    _seed_workspace(seed_session)
    seed_session.close()

    dispatcher = FakeDispatcher()
    service = WebhookIngestionService(dispatcher=dispatcher)
    parsed = parse_workflow_run_completed(_payload())
    barrier = Barrier(2)

    def receive() -> str:
        barrier.wait(timeout=10)
        receipt = service.receive_completed(
            event=parsed,
            delivery_id="delivery-concurrent",
            payload_sha256="a" * 64,
        )
        if receipt.outbox_id is not None and receipt.workspace_id is not None:
            service.dispatch_outbox(workspace_id=receipt.workspace_id, outbox_id=receipt.outbox_id)
        return receipt.outcome

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(lambda _: receive(), range(2)))

        assert sorted(outcomes) == ["accepted", "duplicate"]
        assert len(dispatcher.calls) == 1
        check_session = maker()
        assert _counts(check_session) == {"deliveries": 1, "runs": 1, "outbox": 1}
        check_session.close()
    finally:
        engine.dispose()
        admin_engine = create_engine(
            "postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/ciq",
            isolation_level="AUTOCOMMIT",
        )
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :name"
                ),
                {"name": db_name},
            )
            conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
        admin_engine.dispose()


def test_enqueue_failure_leaves_pending_outbox_then_recovers(
    ciq_session_factory, ingestion_setup, monkeypatch
) -> None:
    client, service, dispatcher = ingestion_setup
    dispatcher.fail_first = True
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    response = _post(client, _payload())

    assert response.status_code == 202
    assert response.json()["status"] == "accepted"
    session = ciq_session_factory()
    outbox = _only(session, IngestionOutbox)
    assert outbox is not None and outbox.status == "pending"
    assert outbox.dispatch_attempts == 1
    assert outbox.next_attempt_at is not None
    with UnitOfWork(session, close_on_exit=False) as uow:
        row = uow.session.get(IngestionOutbox, outbox.id)
        row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        uow.session.add(row)
        uow.commit()
    session.close()

    counts = service.drain_pending_outbox()

    assert counts["queued"] == 1
    session = ciq_session_factory()
    outbox = _only(session, IngestionOutbox)
    assert outbox.status == "queued"
    assert len(dispatcher.calls) == 2
    session.close()


def test_postgres_failure_does_not_enqueue(
    ciq_session_factory, ingestion_setup, monkeypatch
) -> None:
    client, _service, dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    def fail_receive(**kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(WebhookIngestionService, "receive_completed", fail_receive)
    response = _post(client, _payload())

    assert response.status_code == 500
    assert dispatcher.calls == []
    session = ciq_session_factory()
    assert _counts(session) == {"deliveries": 0, "runs": 0, "outbox": 0}
    session.close()


def test_worker_claim_is_idempotent_and_retry_safe(
    ciq_session_factory, ingestion_setup, monkeypatch
) -> None:
    client, _, _ = ingestion_setup
    session = ciq_session_factory()
    workspace_id, _ = _seed_workspace(session)
    session.close()
    response = _post(client, _payload())
    run_id = response.json()["workflow_run_id"]

    from ciq.persistence.repositories import WorkflowRunRepository

    original_update = WorkflowRunRepository.update_ingestion_status
    attempts = {"count": 0}

    def flaky_update(self, run, ingestion_status):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("transient database failure")
        return original_update(self, run, ingestion_status)

    monkeypatch.setattr(WorkflowRunRepository, "update_ingestion_status", flaky_update)
    with pytest.raises(RuntimeError, match="transient database failure"):
        worker_tasks.process_workflow_run(str(workspace_id), run_id)

    monkeypatch.setattr(WorkflowRunRepository, "update_ingestion_status", original_update)
    assert worker_tasks.process_workflow_run(str(workspace_id), run_id) == "fetching_metadata"
    assert worker_tasks.process_workflow_run(str(workspace_id), run_id) == "already_claimed"

    session = ciq_session_factory()
    run = _only(session, WorkflowRun)
    outbox = _only(session, IngestionOutbox)
    assert run.ingestion_status == "fetching_metadata"
    assert outbox.processing_attempts == 1
    session.close()


def test_worker_dead_letter_callback_marks_terminal_state(
    ciq_session_factory, ingestion_setup
) -> None:
    client, _, _ = ingestion_setup
    session = ciq_session_factory()
    workspace_id, _ = _seed_workspace(session)
    session.close()
    response = _post(client, _payload())
    run_id = response.json()["workflow_run_id"]

    class FakeJob:
        args = (str(workspace_id), run_id)
        should_retry = False

    worker_tasks.mark_workflow_run_dead_letter(
        FakeJob(), None, RuntimeError, RuntimeError("boom"), None
    )

    session = ciq_session_factory()
    run = _only(session, WorkflowRun)
    delivery = _only(session, WebhookDelivery)
    outbox = _only(session, IngestionOutbox)
    assert run.ingestion_status == "failed"
    assert delivery.status == "dead_letter"
    assert outbox.status == "dead_letter"
    session.close()


def test_real_rq_worker_claims_queued_run(ciq_session_factory, ingestion_setup) -> None:
    from redis import Redis
    from rq import Queue

    from ciq.workers.worker import build_worker

    client, _, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    workspace_id, _ = _seed_workspace(session)
    session.close()

    response = _post(client, _payload())
    assert response.status_code == 202
    run_id = UUID(response.json()["workflow_run_id"])

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        queue.enqueue(
            "ciq.workers.tasks.process_workflow_run",
            args=(str(workspace_id), str(run_id)),
            job_id=f"workflow-run-{run_id}",
        )
        worker = build_worker(connection=redis_client)
        worker.work(burst=True)
    finally:
        redis_client.flushdb()
        redis_client.close()

    session = ciq_session_factory()
    run = _only(session, WorkflowRun)
    assert run is not None and run.ingestion_status == "fetching_metadata"
    session.close()


def _assert_test_redis_url(url: str) -> None:
    """Refuse to run destructive Redis operations against a non-test database.

    The test Redis URL must explicitly reference a non-zero database number
    (e.g. /15) so that FLUSHDB cannot wipe a production Redis instance
    (typically database 0).
    """

    from urllib.parse import urlparse

    parsed = urlparse(url)
    path = parsed.path or ""
    # Extract the database number from the path (e.g. "/15" -> "15").
    db_str = path.lstrip("/")
    if not db_str or db_str == "0":
        raise ValueError(
            f"CIQ_TEST_REDIS_URL ({url!r}) targets Redis database 0, which is "
            "typically the production database. Set it to a non-zero test "
            "database (e.g. redis://localhost:6379/15) before running the "
            "POSIX SpawnWorker integration test."
        )


@pytest.mark.skipif(
    platform.system().lower().startswith("win"),
    reason="POSIX SpawnWorker runtime test requires a POSIX host",
)
def test_posix_spawn_worker_executes_in_child_process(ciq_test_engine, monkeypatch) -> None:
    """Real POSIX SpawnWorker executes a queued job in a spawned child process."""
    import rq
    from redis import Redis
    from rq import Queue, SpawnWorker
    from rq.job import Job
    from sqlalchemy.orm import Session

    from ciq.workers.worker import build_worker

    assert os.name == "posix"
    assert not platform.system().lower().startswith("win")
    assert rq.__version__ == "3.0.1"

    redis_url = os.environ.get("CIQ_TEST_REDIS_URL", "redis://127.0.0.1:6379/15")
    _assert_test_redis_url(redis_url)
    db_url = ciq_test_engine.url.render_as_string(hide_password=False)
    monkeypatch.setenv("CIQ_DATABASE_URL", db_url)
    monkeypatch.setenv("CIQ_REDIS_URL", redis_url)
    get_settings.cache_clear()

    workspace_id = None
    repository_id = None
    delivery_pk = None
    run_id = None
    outbox_id = None

    with Session(ciq_test_engine, expire_on_commit=False) as session:
        workspace_id, repository_id = _seed_workspace(
            session,
            installation_id=999001122,
            repo_id=999001,
        )
        with UnitOfWork(session, close_on_exit=False) as uow:
            delivery = uow.webhook_deliveries.create(
                workspace_id=workspace_id,
                delivery_id="posix-spawn-worker-smoke-delivery",
                repository_id=repository_id,
                event_name="workflow_run",
                action="completed",
                payload_sha256="0" * 64,
                status="queued",
            )
            run = uow.workflow_runs.create(
                workspace_id=workspace_id,
                repository_id=repository_id,
                github_run_id=999888777,
                run_attempt=1,
                workflow_id=424242,
                workflow_name="CI",
                event="push",
                branch="main",
                head_sha=HEAD_SHA,
                base_sha=None,
                status="completed",
                conclusion="failure",
                created_at_github=datetime.now(UTC),
                updated_at_github=datetime.now(UTC),
                html_url="https://github.com/octocat/repo/actions/runs/999888777",
                ingestion_status="queued",
            )
            outbox, _ = uow.ingestion_outbox.create_if_absent(
                workspace_id=workspace_id,
                repository_id=repository_id,
                workflow_run_id=run.id,
                webhook_delivery_id=delivery.id,
            )
            uow.ingestion_outbox.mark_queued(
                outbox,
                job_id=f"workflow-run-{run.id}",
                attempts=1,
            )
            uow.commit()
            delivery_pk = delivery.id
            run_id = run.id
            outbox_id = outbox.id

    redis_client = Redis.from_url(redis_url)
    redis_client.flushdb()
    try:
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        enqueued_job = queue.enqueue(
            "ciq.workers.tasks.process_workflow_run",
            args=(str(workspace_id), str(run_id)),
            job_id=f"workflow-run-{run_id}",
        )
        worker = build_worker(connection=redis_client)
        assert type(worker) is SpawnWorker
        assert isinstance(worker, SpawnWorker)

        worker.work(burst=True)

        finished_job = Job.fetch(enqueued_job.id, connection=redis_client)
        assert finished_job.get_status() == "finished", (
            f"status={finished_job.get_status()} exc={finished_job.exc_info}"
        )
        assert finished_job.return_value() == "fetching_metadata"
        assert finished_job.started_at is not None
        assert finished_job.ended_at is not None
        assert finished_job.worker_name == worker.name
        worker.refresh()
        assert worker.successful_job_count == 1
        assert worker.failed_job_count == 0
        assert enqueued_job.id in queue.finished_job_registry.get_job_ids()
        assert len(queue.jobs) == 0
        assert len(queue.failed_job_registry) == 0

        with Session(ciq_test_engine) as session:
            refreshed_run = session.get(WorkflowRun, run_id)
            refreshed_delivery = session.get(WebhookDelivery, delivery_pk)
            refreshed_outbox = session.get(IngestionOutbox, outbox_id)
            assert refreshed_run is not None
            assert refreshed_run.ingestion_status == "fetching_metadata"
            assert refreshed_delivery is not None
            assert refreshed_delivery.status == "processing"
            assert refreshed_outbox is not None
            assert refreshed_outbox.status == "processing"
            assert refreshed_outbox.processing_attempts == 1
    finally:
        # Clean up Redis and PostgreSQL independently so a failure in one
        # cannot prevent cleanup of the other.
        redis_cleanup_error = None
        try:
            redis_client.flushdb()
        except Exception as exc:
            redis_cleanup_error = exc
        finally:
            redis_client.close()

        pg_cleanup_error = None
        try:
            with Session(ciq_test_engine) as cleanup_session:
                from ciq.persistence.models import Repository, Workspace

                if outbox_id is not None:
                    obj = cleanup_session.get(IngestionOutbox, outbox_id)
                    if obj is not None:
                        cleanup_session.delete(obj)
                if run_id is not None:
                    obj = cleanup_session.get(WorkflowRun, run_id)
                    if obj is not None:
                        cleanup_session.delete(obj)
                if delivery_pk is not None:
                    obj = cleanup_session.get(WebhookDelivery, delivery_pk)
                    if obj is not None:
                        cleanup_session.delete(obj)
                if repository_id is not None:
                    obj = cleanup_session.get(Repository, repository_id)
                    if obj is not None:
                        cleanup_session.delete(obj)
                if workspace_id is not None:
                    obj = cleanup_session.get(Workspace, workspace_id)
                    if obj is not None:
                        cleanup_session.delete(obj)
                cleanup_session.commit()
        except Exception as exc:
            pg_cleanup_error = exc
        finally:
            get_settings.cache_clear()

        if redis_cleanup_error is not None:
            raise redis_cleanup_error
        if pg_cleanup_error is not None:
            raise pg_cleanup_error


def test_worker_class_selection_is_platform_safe() -> None:
    from rq import SimpleWorker, SpawnWorker

    from ciq.workers.worker import select_worker_class

    assert select_worker_class("Windows") is SimpleWorker
    assert select_worker_class("Linux") is SpawnWorker
    assert select_worker_class("Darwin") is SpawnWorker


def test_build_worker_uses_simple_worker_on_windows(monkeypatch) -> None:
    from redis import Redis
    from rq import SimpleWorker

    import ciq.workers.worker as worker_module

    monkeypatch.setattr(worker_module.platform, "system", lambda: "Windows")
    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    try:
        worker = worker_module.build_worker(connection=redis_client)
        assert isinstance(worker, SimpleWorker)
    finally:
        redis_client.close()


def test_real_redis_dispatcher_enqueues_opaque_job() -> None:
    from redis import Redis

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.delete("rq:queue:ciq-workflow-ingestion")
    dispatcher = RedisWorkflowRunDispatcher(redis_client=redis_client)
    workspace_id = UUID(int=1)
    run_id = UUID(int=2)
    try:
        job_id = dispatcher.enqueue_workflow_run(workspace_id=workspace_id, workflow_run_id=run_id)

        assert job_id == f"workflow-run-{run_id}"
        from rq import Queue
        from rq.job import Job

        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        job = Job.fetch(job_id, connection=redis_client)
        assert tuple(job.args) == (str(workspace_id), str(run_id))
        assert job.meta == {"workflow_run_id": str(run_id)}
        assert "payload" not in str(job.args).lower()
        assert queue.count == 1
        assert job.stopped_callback is not None
    finally:
        redis_client.flushdb()
        redis_client.close()


def _set_outbox_fields(session, **fields) -> None:
    outbox = _only(session, IngestionOutbox)
    assert outbox is not None
    with UnitOfWork(session, close_on_exit=False) as uow:
        row = uow.session.get(IngestionOutbox, outbox.id)
        for key, value in fields.items():
            setattr(row, key, value)
        uow.session.add(row)
        uow.commit()


def test_retryable_dispatch_failure_keeps_coherent_received_state(
    ciq_session_factory, ingestion_setup
) -> None:
    client, _, dispatcher = ingestion_setup
    dispatcher.always_fail = True
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    response = _post(client, _payload())

    assert response.status_code == 202
    assert response.json()["status"] == "accepted"
    session = ciq_session_factory()
    delivery = _only(session, WebhookDelivery)
    run = _only(session, WorkflowRun)
    outbox = _only(session, IngestionOutbox)
    assert delivery.status == "received"
    assert run.ingestion_status == "received"
    assert outbox.status == "pending"
    assert outbox.dispatch_attempts == 1
    assert outbox.dispatch_lease_token is None
    assert outbox.dispatch_lease_expires_at is None
    assert outbox.next_attempt_at is not None
    session.close()


def test_exhausted_dispatch_attempts_dead_letters_all_linked_rows(
    ciq_session_factory, ingestion_setup, monkeypatch
) -> None:
    client, service, dispatcher = ingestion_setup
    monkeypatch.setattr(service._settings, "webhook_dispatch_max_attempts", 2)
    dispatcher.always_fail = True
    session = ciq_session_factory()
    workspace_id, _ = _seed_workspace(session)
    session.close()

    response = _post(client, _payload())
    assert response.json()["status"] == "accepted"
    session = ciq_session_factory()
    outbox = _only(session, IngestionOutbox)
    outbox_id = outbox.id
    _set_outbox_fields(
        session,
        next_attempt_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    session.close()

    assert service.dispatch_outbox(workspace_id=workspace_id, outbox_id=outbox_id) is False

    session = ciq_session_factory()
    delivery = _only(session, WebhookDelivery)
    run = _only(session, WorkflowRun)
    outbox = _only(session, IngestionOutbox)
    assert outbox.status == "dead_letter"
    assert outbox.last_error_code == "QUEUE_UNAVAILABLE"
    assert delivery.status == "dead_letter"
    assert run.ingestion_status == "failed"
    session.close()


def test_new_service_instance_recovers_pending_outbox_without_new_webhook(
    ciq_session_factory, ingestion_setup
) -> None:
    client, _, dispatcher = ingestion_setup
    dispatcher.fail_first = True
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()
    assert _post(client, _payload()).json()["status"] == "accepted"

    session = ciq_session_factory()
    _set_outbox_fields(
        session,
        next_attempt_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    session.close()

    replacement_dispatcher = FakeDispatcher()
    replacement = WebhookIngestionService(dispatcher=replacement_dispatcher)
    counts = replacement.drain_pending_outbox()

    assert counts["queued"] == 1
    assert len(replacement_dispatcher.calls) == 1
    session = ciq_session_factory()
    assert _only(session, IngestionOutbox).status == "queued"
    assert _only(session, WorkflowRun).ingestion_status == "queued"
    assert _only(session, WebhookDelivery).status == "queued"
    session.close()


def test_expired_dispatch_lease_is_reclaimed_but_active_lease_is_not(
    ciq_session_factory, ingestion_setup
) -> None:
    client, service, dispatcher = ingestion_setup
    dispatcher.fail_first = True
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()
    assert _post(client, _payload()).json()["status"] == "accepted"

    session = ciq_session_factory()
    _set_outbox_fields(
        session,
        status="dispatching",
        dispatch_lease_token=UUID(int=12345),
        dispatch_lease_expires_at=datetime.now(UTC) + timedelta(minutes=5),
        next_attempt_at=None,
    )
    session.close()
    assert service.drain_pending_outbox()["attempted"] == 0

    session = ciq_session_factory()
    _set_outbox_fields(
        session,
        dispatch_lease_expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    session.close()
    assert service.drain_pending_outbox()["queued"] == 1

    session = ciq_session_factory()
    outbox = _only(session, IngestionOutbox)
    assert outbox.status == "queued"
    assert outbox.dispatch_attempts == 2
    assert outbox.dispatch_lease_token is None
    session.close()


def test_crash_after_redis_enqueue_reconciles_existing_job(
    ciq_session_factory, ingestion_setup
) -> None:
    from redis import Redis
    from rq import Queue

    _client, _, _ = ingestion_setup
    session = ciq_session_factory()
    workspace_id, _ = _seed_workspace(session)
    session.close()

    # Persist an accepted pending row without dispatching it.
    from ciq.integrations.github.workflow_run import parse_workflow_run_completed

    receipt = WebhookIngestionService(dispatcher=FakeDispatcher()).receive_completed(
        event=parse_workflow_run_completed(_payload()),
        delivery_id="delivery-crash-after-enqueue",
        payload_sha256="b" * 64,
    )
    assert receipt.outbox_id is not None
    session = ciq_session_factory()
    _set_outbox_fields(
        session,
        status="dispatching",
        dispatch_lease_token=UUID(int=999),
        dispatch_lease_expires_at=datetime.now(UTC) - timedelta(seconds=1),
        dispatch_attempts=1,
    )
    session.close()

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        real_dispatcher = RedisWorkflowRunDispatcher(redis_client=redis_client)
        job_id = real_dispatcher.enqueue_workflow_run(
            workspace_id=workspace_id, workflow_run_id=receipt.workflow_run_id
        )
        assert job_id == f"workflow-run-{receipt.workflow_run_id}"

        service = WebhookIngestionService(dispatcher=real_dispatcher)
        assert service.drain_pending_outbox()["queued"] == 1
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        assert queue.count == 1
    finally:
        redis_client.flushdb()
        redis_client.close()

    session = ciq_session_factory()
    assert _only(session, IngestionOutbox).status == "queued"
    session.close()


def test_conflicting_deterministic_job_is_not_reconciled_as_valid(
    ciq_session_factory, ingestion_setup
) -> None:
    from redis import Redis
    from rq import Queue

    client, _, _ = ingestion_setup
    session = ciq_session_factory()
    _workspace_id, _ = _seed_workspace(session)
    session.close()
    response = _post(client, _payload())
    run_id = UUID(response.json()["workflow_run_id"])

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        queue.enqueue(
            "ciq.workers.tasks.process_workflow_run",
            args=(str(UUID(int=999)), str(run_id)),
            job_id=f"workflow-run-{run_id}",
        )
        # Make the DB row claimable again as if a prior dispatcher crashed.
        session = ciq_session_factory()
        _set_outbox_fields(
            session,
            status="pending",
            dispatch_attempts=0,
            dispatch_lease_token=None,
            dispatch_lease_expires_at=None,
            next_attempt_at=datetime.now(UTC) - timedelta(seconds=1),
        )
        session.close()

        service = WebhookIngestionService(
            dispatcher=RedisWorkflowRunDispatcher(redis_client=redis_client)
        )
        assert service.drain_pending_outbox()["attempted"] == 1
        assert queue.count == 1
    finally:
        redis_client.flushdb()
        redis_client.close()

    session = ciq_session_factory()
    outbox = _only(session, IngestionOutbox)
    delivery = _only(session, WebhookDelivery)
    run = _only(session, WorkflowRun)
    assert outbox.status == "dead_letter"
    assert outbox.last_error_code == "JOB_ID_CONFLICT"
    assert delivery.status == "dead_letter"
    assert run.ingestion_status == "failed"
    session.close()


def test_late_dispatch_failure_cannot_overwrite_worker_claim(
    ciq_session_factory, ingestion_setup
) -> None:
    from ciq.services.webhook_ingestion import _DispatchClaim

    client, service, _ = ingestion_setup
    session = ciq_session_factory()
    workspace_id, _ = _seed_workspace(session)
    session.close()
    response = _post(client, _payload())
    run_id = UUID(response.json()["workflow_run_id"])
    assert worker_tasks.process_workflow_run(str(workspace_id), str(run_id)) == "fetching_metadata"

    session = ciq_session_factory()
    outbox = _only(session, IngestionOutbox)
    outbox_id = outbox.id
    session.close()
    service._record_dispatch_failure(
        _DispatchClaim(
            workspace_id=workspace_id,
            outbox_id=outbox_id,
            workflow_run_id=run_id,
            lease_token=UUID(int=54321),
            attempts=1,
        ),
        error_code="QUEUE_UNAVAILABLE",
        force_dead_letter=True,
    )

    session = ciq_session_factory()
    assert _only(session, WorkflowRun).ingestion_status == "fetching_metadata"
    assert _only(session, WebhookDelivery).status == "processing"
    assert _only(session, IngestionOutbox).status == "processing"
    session.close()


def test_recovery_loop_waits_between_polls_and_continues_after_errors() -> None:
    import threading

    from ciq.workers.worker import run_outbox_recovery_loop

    class StubService:
        def __init__(self) -> None:
            self.calls = 0

        def drain_pending_outbox(self, *, limit: int) -> dict[str, int]:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("database unavailable")
            return {"attempted": 0, "queued": 0, "failed": 0, "dead_letter": 0}

    stop = threading.Event()
    waits: list[float] = []
    stub = StubService()

    def fake_wait(seconds: float) -> bool:
        waits.append(seconds)
        if len(waits) >= 3:
            stop.set()
            return True
        return False

    run_outbox_recovery_loop(
        stop,
        service=stub,  # type: ignore[arg-type]
        poll_interval_seconds=0.25,
        batch_size=7,
        wait_func=fake_wait,
    )

    assert stub.calls == 3
    assert waits == [0.25, 0.25, 0.25]


def test_two_concurrent_dispatchers_do_not_double_enqueue(monkeypatch) -> None:
    """Two real transactions race one lease; Redis receives one job."""

    import time

    from redis import Redis
    from rq import Queue
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    import ciq.persistence.uow as uow_module
    from ciq.integrations.github.workflow_run import parse_workflow_run_completed
    from ciq.persistence.models import Base

    db_name = "ciq_phase3_dispatch_race"
    admin_engine = create_engine(
        "postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/ciq",
        isolation_level="AUTOCOMMIT",
    )
    with admin_engine.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
        conn.execute(text(f"CREATE DATABASE {db_name}"))
    admin_engine.dispose()

    engine = create_engine(f"postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/{db_name}")
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(uow_module, "get_session_factory", lambda: maker)

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        seed_session = maker()
        workspace_id, _ = _seed_workspace(seed_session)
        seed_session.close()

        receipt = WebhookIngestionService(dispatcher=FakeDispatcher()).receive_completed(
            event=parse_workflow_run_completed(_payload()),
            delivery_id="delivery-dispatch-race",
            payload_sha256="c" * 64,
        )
        assert receipt.outbox_id is not None

        real_dispatcher = RedisWorkflowRunDispatcher(redis_client=redis_client)
        enqueue_calls: list[str] = []

        class SlowDispatcher:
            def find_existing_workflow_run_job(self, **kwargs):
                return real_dispatcher.find_existing_workflow_run_job(**kwargs)

            def enqueue_workflow_run(self, **kwargs):
                enqueue_calls.append("called")
                time.sleep(0.35)
                return real_dispatcher.enqueue_workflow_run(**kwargs)

        barrier = Barrier(2)

        def dispatch_once() -> bool:
            service = WebhookIngestionService(dispatcher=SlowDispatcher())
            barrier.wait(timeout=10)
            return service.dispatch_outbox(workspace_id=workspace_id, outbox_id=receipt.outbox_id)

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: dispatch_once(), range(2)))

        assert sorted(results) == [False, True]
        assert enqueue_calls == ["called"]
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        assert queue.count == 1

        check_session = maker()
        outbox = _only(check_session, IngestionOutbox)
        assert outbox.status == "queued"
        assert outbox.dispatch_attempts == 1
        check_session.close()
    finally:
        redis_client.flushdb()
        redis_client.close()
        engine.dispose()
        admin_engine = create_engine(
            "postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/ciq",
            isolation_level="AUTOCOMMIT",
        )
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :name"
                ),
                {"name": db_name},
            )
            conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
        admin_engine.dispose()


def _real_service(redis_client) -> WebhookIngestionService:
    return WebhookIngestionService(dispatcher=RedisWorkflowRunDispatcher(redis_client=redis_client))


def _accepted_queued(ciq_session_factory, ingestion_setup):
    client, _, _ = ingestion_setup
    session = ciq_session_factory()
    workspace_id, _ = _seed_workspace(session)
    session.close()
    response = _post(client, _payload())
    assert response.status_code == 202
    return workspace_id, UUID(response.json()["workflow_run_id"])


def test_missing_queued_job_is_requeued_by_reconciliation(
    ciq_session_factory, ingestion_setup
) -> None:
    from redis import Redis
    from rq import Queue

    workspace_id, run_id = _accepted_queued(ciq_session_factory, ingestion_setup)
    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        counts = _real_service(redis_client).reconcile_queued_outbox()
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        assert counts["requeued"] == 1
        assert counts["dispatched_queued"] == 1
        assert queue.count == 1
    finally:
        redis_client.flushdb()
        redis_client.close()

    session = ciq_session_factory()
    outbox = _only(session, IngestionOutbox)
    assert outbox.status == "queued"
    assert outbox.dispatch_attempts == 2
    assert outbox.workflow_run_id == run_id
    assert outbox.workspace_id == workspace_id
    session.close()


def test_valid_queued_and_started_jobs_remain_untouched(
    ciq_session_factory, ingestion_setup
) -> None:
    from redis import Redis
    from rq import Queue
    from rq.job import JobStatus

    workspace_id, run_id = _accepted_queued(ciq_session_factory, ingestion_setup)
    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        dispatcher = RedisWorkflowRunDispatcher(redis_client=redis_client)
        dispatcher.enqueue_workflow_run(workspace_id=workspace_id, workflow_run_id=run_id)
        for status in (JobStatus.QUEUED, JobStatus.STARTED):
            queue = Queue("ciq-workflow-ingestion", connection=redis_client)
            job = queue.jobs[0]
            job.set_status(status)
            counts = _real_service(redis_client).reconcile_queued_outbox()
            assert counts["usable"] == 1
        assert queue.count == 1
    finally:
        redis_client.flushdb()
        redis_client.close()

    session = ciq_session_factory()
    assert _only(session, WorkflowRun).ingestion_status == "queued"
    assert _only(session, IngestionOutbox).status == "queued"
    session.close()


@pytest.mark.parametrize(
    ("status", "error_code"),
    [
        ("stopped", "JOB_STOPPED"),
        ("canceled", "JOB_CANCELED"),
        ("failed", "JOB_FAILED"),
        ("finished", "JOB_FINISHED_UNCLAIMED"),
    ],
)
def test_terminal_queued_job_reconciliation_dead_letters_linked_rows(
    ciq_session_factory, ingestion_setup, status, error_code
) -> None:
    from redis import Redis
    from rq import Queue
    from rq.job import JobStatus

    workspace_id, run_id = _accepted_queued(ciq_session_factory, ingestion_setup)
    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        job = queue.enqueue(
            "ciq.workers.tasks.process_workflow_run",
            args=(str(workspace_id), str(run_id)),
            job_id=f"workflow-run-{run_id}",
        )
        job.set_status(JobStatus(status))
        counts = _real_service(redis_client).reconcile_queued_outbox()
        assert counts["dead_letter"] == 1
    finally:
        redis_client.flushdb()
        redis_client.close()

    session = ciq_session_factory()
    outbox = _only(session, IngestionOutbox)
    assert outbox.status == "dead_letter"
    assert outbox.last_error_code == error_code
    assert _only(session, WebhookDelivery).status == "dead_letter"
    assert _only(session, WorkflowRun).ingestion_status == "failed"
    session.close()


def test_stopped_callback_dead_letters_linked_rows(ciq_session_factory, ingestion_setup) -> None:
    workspace_id, run_id = _accepted_queued(ciq_session_factory, ingestion_setup)

    class FakeJob:
        args = (str(workspace_id), str(run_id))

    worker_tasks.mark_workflow_run_stopped(FakeJob(), None)

    session = ciq_session_factory()
    assert _only(session, IngestionOutbox).status == "dead_letter"
    assert _only(session, IngestionOutbox).last_error_code == "JOB_STOPPED"
    assert _only(session, WorkflowRun).ingestion_status == "failed"
    session.close()


def test_wrong_queue_origin_is_rejected_and_dead_lettered(
    ciq_session_factory, ingestion_setup
) -> None:
    from redis import Redis
    from rq import Queue

    workspace_id, run_id = _accepted_queued(ciq_session_factory, ingestion_setup)
    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        other_queue = Queue("other-queue", connection=redis_client)
        other_queue.enqueue(
            "ciq.workers.tasks.process_workflow_run",
            args=(str(workspace_id), str(run_id)),
            job_id=f"workflow-run-{run_id}",
        )
        counts = _real_service(redis_client).reconcile_queued_outbox()
        assert counts["dead_letter"] == 1
    finally:
        redis_client.flushdb()
        redis_client.close()

    session = ciq_session_factory()
    assert _only(session, IngestionOutbox).last_error_code == "JOB_ID_CONFLICT"
    assert _only(session, WorkflowRun).ingestion_status == "failed"
    session.close()


def test_status_lookup_failure_fails_closed_without_queueing(
    ciq_session_factory, ingestion_setup, monkeypatch
) -> None:
    from redis import Redis
    from rq.job import Job

    from ciq.workers.queue import QueueDispatchError

    workspace_id, run_id = _accepted_queued(ciq_session_factory, ingestion_setup)
    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        dispatcher = RedisWorkflowRunDispatcher(redis_client=redis_client)
        dispatcher.enqueue_workflow_run(workspace_id=workspace_id, workflow_run_id=run_id)

        def broken_status(self):
            raise RuntimeError("redis inspection unavailable")

        monkeypatch.setattr(Job, "get_status", broken_status)
        with pytest.raises(QueueDispatchError):
            dispatcher.inspect_workflow_run_job(workspace_id=workspace_id, workflow_run_id=run_id)
        with pytest.raises(QueueDispatchError):
            dispatcher.find_existing_workflow_run_job(
                workspace_id=workspace_id, workflow_run_id=run_id
            )
    finally:
        redis_client.flushdb()
        redis_client.close()

    session = ciq_session_factory()
    # The DB row was already queued from the first accepted dispatch; the
    # failed inspection must not rewrite it to a new terminal state itself.
    assert _only(session, IngestionOutbox).status == "queued"
    session.close()


@pytest.mark.parametrize(
    ("arg_overrides", "expected"),
    [
        ({"func_name": "os.getpid"}, "conflict"),
        ({"workspace": UUID(int=999)}, "conflict"),
        ({"run": UUID(int=999)}, "conflict"),
    ],
)
def test_existing_job_validation_rejects_mismatches(arg_overrides, expected) -> None:
    from redis import Redis
    from rq import Queue

    from ciq.workers.queue import QueueDispatchError

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    workspace_id = UUID(int=1)
    run_id = UUID(int=2)
    try:
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        func = arg_overrides.get("func_name", "ciq.workers.tasks.process_workflow_run")
        ws = arg_overrides.get("workspace", workspace_id)
        run = arg_overrides.get("run", run_id)
        queue.enqueue(func, args=(str(ws), str(run)), job_id=f"workflow-run-{run_id}")
        dispatcher = RedisWorkflowRunDispatcher(redis_client=redis_client)
        with pytest.raises(QueueDispatchError) as excinfo:
            dispatcher.inspect_workflow_run_job(workspace_id=workspace_id, workflow_run_id=run_id)
        assert excinfo.value.code == "JOB_ID_CONFLICT"
        assert expected == "conflict"
    finally:
        redis_client.flushdb()
        redis_client.close()


@pytest.mark.parametrize("status_name", ["finished", "failed", "stopped", "canceled"])
def test_dispatcher_classifies_every_terminal_status(status_name) -> None:
    from redis import Redis
    from rq import Queue
    from rq.job import JobStatus

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    workspace_id = UUID(int=1)
    run_id = UUID(int=2)
    try:
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        job = queue.enqueue(
            "ciq.workers.tasks.process_workflow_run",
            args=(str(workspace_id), str(run_id)),
            job_id=f"workflow-run-{run_id}",
        )
        job.set_status(JobStatus(status_name))
        inspection = RedisWorkflowRunDispatcher(redis_client=redis_client).inspect_workflow_run_job(
            workspace_id=workspace_id, workflow_run_id=run_id
        )
        assert inspection.classification == status_name
        assert inspection.status == status_name
    finally:
        redis_client.flushdb()
        redis_client.close()


def test_duplicate_job_error_reconciles_matching_existing_job() -> None:
    from redis import Redis
    from rq import Queue

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    workspace_id = UUID(int=1)
    run_id = UUID(int=2)
    try:
        dispatcher = RedisWorkflowRunDispatcher(redis_client=redis_client)
        first = dispatcher.enqueue_workflow_run(workspace_id=workspace_id, workflow_run_id=run_id)
        second = dispatcher.enqueue_workflow_run(workspace_id=workspace_id, workflow_run_id=run_id)
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        assert first == second
        assert queue.count == 1
    finally:
        redis_client.flushdb()
        redis_client.close()


def test_duplicate_job_error_with_missing_job_is_unavailable(monkeypatch) -> None:
    from redis import Redis
    from rq import Queue
    from rq.exceptions import DuplicateJobError

    from ciq.workers.queue import QueueDispatchError

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:

        def duplicate_enqueue(self, *args, **kwargs):
            raise DuplicateJobError("exists")

        monkeypatch.setattr(Queue, "enqueue", duplicate_enqueue)
        dispatcher = RedisWorkflowRunDispatcher(redis_client=redis_client)
        with pytest.raises(QueueDispatchError) as excinfo:
            dispatcher.enqueue_workflow_run(workspace_id=UUID(int=1), workflow_run_id=UUID(int=2))
        assert excinfo.value.code == "QUEUE_UNAVAILABLE"
    finally:
        redis_client.flushdb()
        redis_client.close()


def test_created_unqueued_job_is_promoted_not_falsely_acknowledged(
    ciq_session_factory, ingestion_setup
) -> None:
    from redis import Redis
    from rq import Queue
    from rq.job import JobStatus

    workspace_id, run_id = _accepted_queued(ciq_session_factory, ingestion_setup)
    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        job = queue.create_job(
            "ciq.workers.tasks.process_workflow_run",
            args=(str(workspace_id), str(run_id)),
            job_id=f"workflow-run-{run_id}",
            status=JobStatus.CREATED,
            meta={"workflow_run_id": str(run_id)},
        )
        job.save()
        assert queue.count == 0

        dispatcher = RedisWorkflowRunDispatcher(redis_client=redis_client)
        inspection = dispatcher.inspect_workflow_run_job(
            workspace_id=workspace_id, workflow_run_id=run_id
        )
        assert inspection.classification == "created"

        counts = _real_service(redis_client).reconcile_queued_outbox()
        assert counts["requeued"] == 1
        assert counts["dispatched_queued"] == 1
        assert queue.count == 1
        promoted = queue.jobs[0]
        assert promoted.get_status() == JobStatus.QUEUED
    finally:
        redis_client.flushdb()
        redis_client.close()

    session = ciq_session_factory()
    assert _only(session, IngestionOutbox).status == "queued"
    assert _only(session, WorkflowRun).ingestion_status == "queued"
    session.close()


@pytest.mark.parametrize(
    "status_name",
    ["deferred", "ready_to_enqueue", "rate_limited"],
)
def test_unsupported_job_statuses_are_not_usable(status_name) -> None:
    from redis import Redis
    from rq import Queue
    from rq.job import JobStatus

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    workspace_id = UUID(int=1)
    run_id = UUID(int=2)
    try:
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        job = queue.enqueue(
            "ciq.workers.tasks.process_workflow_run",
            args=(str(workspace_id), str(run_id)),
            job_id=f"workflow-run-{run_id}",
        )
        job.set_status(JobStatus(status_name))
        inspection = RedisWorkflowRunDispatcher(redis_client=redis_client).inspect_workflow_run_job(
            workspace_id=workspace_id, workflow_run_id=run_id
        )
        assert inspection.classification == "unsupported"
        assert (
            RedisWorkflowRunDispatcher(redis_client=redis_client).find_existing_workflow_run_job(
                workspace_id=workspace_id, workflow_run_id=run_id
            )
            is None
        )
    finally:
        redis_client.flushdb()
        redis_client.close()


def test_scheduler_promotes_scheduled_jobs_and_recovers_after_restart() -> None:
    import time
    from datetime import UTC, datetime, timedelta

    from redis import Redis
    from rq import Queue
    from rq.job import Job, JobStatus

    from ciq.workers.worker import start_scheduler, stop_scheduler

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    scheduler = None
    try:
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        first = queue.enqueue_at(
            datetime.now(UTC) + timedelta(seconds=1),
            "os.getpid",
            job_id="scheduled-promotion-test",
        )
        assert first.get_status() == JobStatus.SCHEDULED

        scheduler = start_scheduler(redis_client)
        assert scheduler is not None and scheduler.acquired_locks
        deadline = time.time() + 5
        while (
            time.time() < deadline
            and Job.fetch(first.id, connection=redis_client).get_status() != JobStatus.QUEUED
        ):
            time.sleep(0.1)
        assert Job.fetch(first.id, connection=redis_client).get_status() == JobStatus.QUEUED

        stop_scheduler(scheduler)
        scheduler = None
        second = queue.enqueue_at(
            datetime.now(UTC) - timedelta(seconds=1),
            "os.getpid",
            job_id="scheduled-outage-test",
        )
        time.sleep(1.5)
        assert second.get_status() == JobStatus.SCHEDULED

        scheduler = start_scheduler(redis_client)
        deadline = time.time() + 5
        while (
            time.time() < deadline
            and Job.fetch(second.id, connection=redis_client).get_status() != JobStatus.QUEUED
        ):
            time.sleep(0.1)
        assert Job.fetch(second.id, connection=redis_client).get_status() == JobStatus.QUEUED
    finally:
        stop_scheduler(scheduler)
        redis_client.flushdb()
        redis_client.close()


def test_scheduled_is_usable_only_with_active_scheduler() -> None:
    from datetime import UTC, datetime, timedelta

    from redis import Redis
    from rq import Queue

    from ciq.workers.worker import start_scheduler, stop_scheduler

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    scheduler = None
    workspace_id = UUID(int=1)
    run_id = UUID(int=2)
    try:
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        queue.enqueue_at(
            datetime.now(UTC) + timedelta(hours=1),
            "ciq.workers.tasks.process_workflow_run",
            args=(str(workspace_id), str(run_id)),
            job_id=f"workflow-run-{run_id}",
        )
        dispatcher = RedisWorkflowRunDispatcher(redis_client=redis_client)
        assert (
            dispatcher.inspect_workflow_run_job(
                workspace_id=workspace_id, workflow_run_id=run_id
            ).classification
            == "scheduled_unpromoted"
        )
        scheduler = start_scheduler(redis_client)
        import time

        deadline = time.time() + 5
        classification = ""
        while time.time() < deadline:
            classification = dispatcher.inspect_workflow_run_job(
                workspace_id=workspace_id, workflow_run_id=run_id
            ).classification
            if classification == "usable":
                break
            time.sleep(0.1)
        assert classification == "usable"
    finally:
        stop_scheduler(scheduler)
        redis_client.flushdb()
        redis_client.close()


def test_interval_retry_is_promoted_by_scheduler_and_then_claims(
    ciq_session_factory, ingestion_setup, monkeypatch
) -> None:
    from redis import Redis
    from rq import Queue, Retry
    from rq.callbacks import Callback

    from ciq.persistence.repositories import WorkflowRunRepository
    from ciq.workers.worker import build_worker, start_scheduler, stop_scheduler

    workspace_id, run_id = _accepted_queued(ciq_session_factory, ingestion_setup)
    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    scheduler = None
    original_update = WorkflowRunRepository.update_ingestion_status
    attempts = {"count": 0}

    def flaky_update(self, run, ingestion_status):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("transient claim failure")
        return original_update(self, run, ingestion_status)

    monkeypatch.setattr(WorkflowRunRepository, "update_ingestion_status", flaky_update)
    try:
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        queue.enqueue(
            "ciq.workers.tasks.process_workflow_run",
            args=(str(workspace_id), str(run_id)),
            job_id=f"workflow-run-{run_id}",
            retry=Retry(max=2, interval=[1, 2]),
            on_failure=Callback("ciq.workers.tasks.mark_workflow_run_dead_letter"),
            on_stopped=Callback("ciq.workers.tasks.mark_workflow_run_stopped"),
        )
        scheduler = start_scheduler(redis_client)
        worker = build_worker(connection=redis_client)
        worker.work(burst=False, max_idle_time=8)
    finally:
        stop_scheduler(scheduler)
        redis_client.flushdb()
        redis_client.close()

    session = ciq_session_factory()
    run = _only(session, WorkflowRun)
    assert run.ingestion_status == "fetching_metadata"
    assert attempts["count"] >= 2
    session.close()


def test_interval_retry_exhaustion_dead_letters_linked_rows(
    ciq_session_factory, ingestion_setup, monkeypatch
) -> None:
    from redis import Redis
    from rq import Queue, Retry
    from rq.callbacks import Callback

    from ciq.persistence.repositories import WorkflowRunRepository
    from ciq.workers.worker import build_worker, start_scheduler, stop_scheduler

    workspace_id, run_id = _accepted_queued(ciq_session_factory, ingestion_setup)
    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    scheduler = None
    original_update = WorkflowRunRepository.update_ingestion_status
    attempts = {"count": 0}

    def flaky_update(self, run, ingestion_status):
        attempts["count"] += 1
        if attempts["count"] <= 2:
            raise RuntimeError("transient claim failure")
        return original_update(self, run, ingestion_status)

    monkeypatch.setattr(WorkflowRunRepository, "update_ingestion_status", flaky_update)
    try:
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        queue.enqueue(
            "ciq.workers.tasks.process_workflow_run",
            args=(str(workspace_id), str(run_id)),
            job_id=f"workflow-run-{run_id}",
            retry=Retry(max=1, interval=[1]),
            on_failure=Callback("ciq.workers.tasks.mark_workflow_run_dead_letter"),
            on_stopped=Callback("ciq.workers.tasks.mark_workflow_run_stopped"),
        )
        scheduler = start_scheduler(redis_client)
        worker = build_worker(connection=redis_client)
        worker.work(burst=False, max_idle_time=8)
    finally:
        stop_scheduler(scheduler)
        redis_client.flushdb()
        redis_client.close()

    session = ciq_session_factory()
    assert _only(session, WorkflowRun).ingestion_status == "failed"
    assert _only(session, WebhookDelivery).status == "dead_letter"
    assert _only(session, IngestionOutbox).status == "dead_letter"
    session.close()


def test_scheduler_election_unique_owner_and_safe_release() -> None:
    from redis import Redis
    from rq.scheduler import RQScheduler

    from ciq.workers.worker import SchedulerSupervisor

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    lock_key = RQScheduler.get_locking_key("ciq-workflow-ingestion")
    first = SchedulerSupervisor(redis_client)
    second = SchedulerSupervisor(redis_client)
    try:
        assert first.ensure() is True
        assert first.scheduler is not None
        first_process = first.scheduler._process
        assert first_process is not None and first_process.is_alive()
        owner_before = redis_client.get(lock_key)
        assert owner_before is not None
        assert owner_before.decode() == first.scheduler.name

        assert second.ensure() is False
        assert second.scheduler is None
        assert redis_client.get(lock_key) == owner_before

        second.stop()
        assert redis_client.get(lock_key) == owner_before
        assert first_process.is_alive()

        first.stop()
        assert redis_client.get(lock_key) is None
        assert not first_process.is_alive()

        assert second.ensure() is True
        assert second.scheduler is not None
        assert second.scheduler._process is not None
        assert second.scheduler._process.is_alive()
        assert redis_client.get(lock_key).decode() == second.scheduler.name
    finally:
        first.stop()
        second.stop()
        redis_client.flushdb()
        redis_client.close()


def test_scheduler_supervisor_recovers_after_unexpected_child_death() -> None:
    import time
    from datetime import UTC, datetime, timedelta

    from redis import Redis
    from rq import Queue
    from rq.job import Job, JobStatus
    from rq.scheduler import RQScheduler

    from ciq.workers.worker import SchedulerSupervisor

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    supervisor = SchedulerSupervisor(redis_client)
    lock_key = RQScheduler.get_locking_key("ciq-workflow-ingestion")
    try:
        assert supervisor.ensure() is True
        assert supervisor.scheduler is not None
        child = supervisor.scheduler._process
        assert child is not None and child.is_alive()

        child.kill()
        child.join(timeout=10)
        assert not child.is_alive()

        # The dead owner's lock remains valid until expiry; ensure must not
        # start a competing scheduler or release the dead owner's token.
        assert supervisor.ensure() is False
        assert supervisor.scheduler is None
        assert redis_client.get(lock_key) is not None

        # Simulate lock expiry elapsing, then a fresh unique candidate wins.
        redis_client.expire(lock_key, 1)
        time.sleep(1.2)
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        job = queue.enqueue_at(
            datetime.now(UTC) - timedelta(seconds=1),
            "os.getpid",
            job_id="scheduled-after-supervisor-recovery",
        )
        assert supervisor.ensure() is True
        deadline = time.time() + 5
        while (
            time.time() < deadline
            and Job.fetch(job.id, connection=redis_client).get_status() != JobStatus.QUEUED
        ):
            time.sleep(0.1)
        assert Job.fetch(job.id, connection=redis_client).get_status() == JobStatus.QUEUED
    finally:
        supervisor.stop()
        redis_client.flushdb()
        redis_client.close()


def test_scheduler_supervisor_tolerates_redis_outage_on_ensure() -> None:
    from redis import Redis

    from ciq.workers.worker import SchedulerSupervisor

    redis_client = Redis.from_url(
        "redis://127.0.0.1:6399/15", socket_connect_timeout=0.2, socket_timeout=0.2
    )
    supervisor = SchedulerSupervisor(redis_client)
    try:
        assert supervisor.ensure() is False
        assert supervisor.scheduler is None
    finally:
        redis_client.close()


def test_created_promotion_race_after_lease_expiry_creates_one_queue_entry(
    monkeypatch,
) -> None:
    """A stale claimant resuming after lease expiry cannot duplicate the queue entry."""

    import threading

    from redis import Redis
    from rq import Queue
    from rq.job import JobStatus
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    import ciq.persistence.uow as uow_module
    from ciq.integrations.github.workflow_run import parse_workflow_run_completed
    from ciq.persistence.models import Base
    from ciq.workers.worker import build_worker

    db_name = "ciq_phase3_promotion_race"
    admin_engine = create_engine(
        "postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/ciq",
        isolation_level="AUTOCOMMIT",
    )
    with admin_engine.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
        conn.execute(text(f"CREATE DATABASE {db_name}"))
    admin_engine.dispose()

    engine = create_engine(f"postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/{db_name}")
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(uow_module, "get_session_factory", lambda: maker)

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        seed_session = maker()
        workspace_id, _ = _seed_workspace(seed_session)
        seed_session.close()

        seed_service = WebhookIngestionService(dispatcher=FakeDispatcher())
        receipt = seed_service.receive_completed(
            event=parse_workflow_run_completed(_payload()),
            delivery_id="delivery-promotion-race",
            payload_sha256="e" * 64,
        )
        assert receipt.outbox_id is not None and receipt.workflow_run_id is not None

        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        created_job = queue.create_job(
            "ciq.workers.tasks.process_workflow_run",
            args=(str(workspace_id), str(receipt.workflow_run_id)),
            job_id=f"workflow-run-{receipt.workflow_run_id}",
            status=JobStatus.CREATED,
            meta={"workflow_run_id": str(receipt.workflow_run_id)},
        )
        created_job.save()
        assert queue.count == 0

        real_dispatcher = RedisWorkflowRunDispatcher(redis_client=redis_client)
        entered = threading.Event()
        release = threading.Event()
        calls: list[str] = []
        calls_lock = threading.Lock()

        class PausingDispatcher:
            def inspect_workflow_run_job(self, **kwargs):
                return real_dispatcher.inspect_workflow_run_job(**kwargs)

            def enqueue_workflow_run(self, **kwargs):
                with calls_lock:
                    calls.append("called")
                    first = len(calls) == 1
                if first:
                    entered.set()
                    assert release.wait(timeout=10)
                return real_dispatcher.enqueue_workflow_run(**kwargs)

        first_results: list[bool] = []

        def first_dispatch() -> None:
            service = WebhookIngestionService(dispatcher=PausingDispatcher())
            first_results.append(
                service.dispatch_outbox(workspace_id=workspace_id, outbox_id=receipt.outbox_id)
            )

        thread = threading.Thread(target=first_dispatch)
        thread.start()
        assert entered.wait(timeout=10)

        # Expire the first claimant's lease, then let a second claimant win.
        expire_session = maker()
        with UnitOfWork(expire_session, close_on_exit=False) as uow:
            row = uow.session.get(IngestionOutbox, receipt.outbox_id)
            row.dispatch_lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
            uow.session.add(row)
            uow.commit()
        expire_session.close()

        second_service = WebhookIngestionService(dispatcher=real_dispatcher)
        assert (
            second_service.dispatch_outbox(workspace_id=workspace_id, outbox_id=receipt.outbox_id)
            is True
        )
        release.set()
        thread.join(timeout=10)
        assert not thread.is_alive()
        # The stale claimant observes the already-queued job but must not
        # overwrite the winner's lease/attempt acknowledgement (checked below).
        assert first_results == [True]

        entries = redis_client.lrange(queue.key, 0, -1)
        assert entries.count(f"workflow-run-{receipt.workflow_run_id}".encode()) == 1
        assert queue.count == 1

        build_worker(connection=redis_client).work(burst=True)

        check_session = maker()
        run = _only(check_session, WorkflowRun)
        outbox = _only(check_session, IngestionOutbox)
        assert run.ingestion_status == "fetching_metadata"
        assert outbox.processing_attempts == 1
        assert outbox.dispatch_attempts == 2
        check_session.close()
    finally:
        redis_client.flushdb()
        redis_client.close()
        engine.dispose()
        admin_engine = create_engine(
            "postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/ciq",
            isolation_level="AUTOCOMMIT",
        )
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :name"
                ),
                {"name": db_name},
            )
            conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
        admin_engine.dispose()


def test_promoted_created_job_registers_queue_for_rq_discovery(
    ciq_session_factory, ingestion_setup
) -> None:
    """Promotion registers the queue in RQ's registry inside the Lua script."""

    from redis import Redis
    from rq import Queue
    from rq.job import Job, JobStatus

    from ciq.workers.worker import build_worker

    client, _, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    workspace_id, _ = _seed_workspace(session)
    session.close()

    response = _post(client, _payload())
    assert response.status_code == 202
    run_id = UUID(response.json()["workflow_run_id"])

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        queue.create_job(
            "ciq.workers.tasks.process_workflow_run",
            args=(str(workspace_id), str(run_id)),
            job_id=f"workflow-run-{run_id}",
            status=JobStatus.CREATED,
            meta={"workflow_run_id": str(run_id)},
        ).save()
        assert queue.count == 0
        assert "ciq-workflow-ingestion" not in {q.name for q in Queue.all(redis_client)}

        job_id = RedisWorkflowRunDispatcher(redis_client=redis_client).enqueue_workflow_run(
            workspace_id=workspace_id, workflow_run_id=run_id
        )
        assert job_id == f"workflow-run-{run_id}"

        entries = redis_client.lrange(queue.key, 0, -1)
        assert entries.count(job_id.encode()) == 1
        assert queue.count == 1
        assert "ciq-workflow-ingestion" in {q.name for q in Queue.all(redis_client)}
        promoted = Job.fetch(job_id, connection=redis_client)
        assert promoted.get_status() == JobStatus.QUEUED
        assert promoted.origin == "ciq-workflow-ingestion"

        build_worker(connection=redis_client).work(burst=True)

        session = ciq_session_factory()
        delivery = _only(session, WebhookDelivery)
        run = _only(session, WorkflowRun)
        outbox = _only(session, IngestionOutbox)
        assert delivery.status == "processing"
        assert run.ingestion_status == "fetching_metadata"
        assert outbox.processing_attempts == 1
        session.close()
    finally:
        redis_client.flushdb()
        redis_client.close()


def test_concurrent_lua_promotion_of_created_job_is_atomic(
    ciq_session_factory, ingestion_setup
) -> None:
    """Two claimants holding a pre-promotion CREATED job both run the Lua script.

    Both claimant paths validate and fetch the identical job while it is still
    `CREATED` and absent from the queue, so each holds its own pre-promotion
    `Job` object before a barrier releases the two real `_promote_created_job()`
    calls together. Redis must serialize the check/update/push/register, so
    exactly one caller performs the insertion and the other observes the job
    already present.
    """

    from redis import Redis
    from rq import Queue
    from rq.job import Job, JobStatus

    from ciq.workers.worker import build_worker

    client, _, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    workspace_id, _ = _seed_workspace(session)
    session.close()

    response = _post(client, _payload())
    assert response.status_code == 202
    run_id = UUID(response.json()["workflow_run_id"])
    job_id = f"workflow-run-{run_id}"

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        queue.create_job(
            "ciq.workers.tasks.process_workflow_run",
            args=(str(workspace_id), str(run_id)),
            job_id=job_id,
            status=JobStatus.CREATED,
            meta={"workflow_run_id": str(run_id)},
        ).save()
        assert queue.count == 0
        assert "ciq-workflow-ingestion" not in {q.name for q in Queue.all(redis_client)}

        # Released together, immediately before the two Lua promotions.
        release = Barrier(2, timeout=10)

        def claimant() -> int:
            dispatcher = RedisWorkflowRunDispatcher(redis_client=redis_client)
            inspection = dispatcher.inspect_workflow_run_job(
                workspace_id=workspace_id, workflow_run_id=run_id
            )
            assert inspection.classification == "created"
            assert job_id not in queue.job_ids
            assert Job.fetch(job_id, connection=redis_client).get_status() == JobStatus.CREATED
            fetched = Job.fetch(job_id, connection=redis_client)
            release.wait(timeout=10)
            return dispatcher._promote_created_job(fetched, queue)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(claimant), pool.submit(claimant)]
            results = [future.result(timeout=10) for future in futures]

        assert sorted(results) == [1, 2]

        entries = redis_client.lrange(queue.key, 0, -1)
        assert entries.count(job_id.encode()) == 1
        assert queue.count == 1
        assert Job.fetch(job_id, connection=redis_client).get_status() == JobStatus.QUEUED
        assert "ciq-workflow-ingestion" in {q.name for q in Queue.all(redis_client)}

        build_worker(connection=redis_client).work(burst=True)

        session = ciq_session_factory()
        delivery = _only(session, WebhookDelivery)
        run = _only(session, WorkflowRun)
        outbox = _only(session, IngestionOutbox)
        assert delivery.status == "processing"
        assert run.ingestion_status == "fetching_metadata"
        assert outbox.processing_attempts == 1
        assert outbox.dispatch_attempts == 1
        session.close()
    finally:
        redis_client.flushdb()
        redis_client.close()


def test_two_concurrent_reconcilers_do_not_recover_same_row(monkeypatch) -> None:
    """Two real transactions race one queued row; only one inspects/redispatches."""

    import time

    from redis import Redis
    from rq import Queue
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    import ciq.persistence.uow as uow_module
    from ciq.integrations.github.workflow_run import parse_workflow_run_completed
    from ciq.persistence.models import Base

    db_name = "ciq_phase3_reconcile_race"
    admin_engine = create_engine(
        "postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/ciq",
        isolation_level="AUTOCOMMIT",
    )
    with admin_engine.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
        conn.execute(text(f"CREATE DATABASE {db_name}"))
    admin_engine.dispose()

    engine = create_engine(f"postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/{db_name}")
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(uow_module, "get_session_factory", lambda: maker)

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        seed_session = maker()
        workspace_id, _ = _seed_workspace(seed_session)
        seed_session.close()

        seed_service = WebhookIngestionService(dispatcher=FakeDispatcher())
        receipt = seed_service.receive_completed(
            event=parse_workflow_run_completed(_payload()),
            delivery_id="delivery-reconcile-race",
            payload_sha256="d" * 64,
        )
        assert receipt.outbox_id is not None
        assert seed_service.dispatch_outbox(workspace_id=workspace_id, outbox_id=receipt.outbox_id)

        real_dispatcher = RedisWorkflowRunDispatcher(redis_client=redis_client)

        class SlowInspectDispatcher:
            def inspect_workflow_run_job(self, **kwargs):
                time.sleep(0.35)
                return real_dispatcher.inspect_workflow_run_job(**kwargs)

            def enqueue_workflow_run(self, **kwargs):
                return real_dispatcher.enqueue_workflow_run(**kwargs)

        barrier = Barrier(2)

        def reconcile_once() -> int:
            service = WebhookIngestionService(dispatcher=SlowInspectDispatcher())
            barrier.wait(timeout=10)
            return service.reconcile_queued_outbox()["inspected"]

        with ThreadPoolExecutor(max_workers=2) as executor:
            inspected = list(executor.map(lambda _: reconcile_once(), range(2)))

        assert sorted(inspected) == [0, 1]
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        assert queue.count == 1

        check_session = maker()
        outbox = _only(check_session, IngestionOutbox)
        assert outbox.status == "queued"
        assert outbox.dispatch_attempts == 2
        check_session.close()
    finally:
        redis_client.flushdb()
        redis_client.close()
        engine.dispose()
        admin_engine = create_engine(
            "postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/ciq",
            isolation_level="AUTOCOMMIT",
        )
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :name"
                ),
                {"name": db_name},
            )
            conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
        admin_engine.dispose()


def test_crash_between_db_commit_and_redis_dispatch_recovers_correctly(monkeypatch) -> None:
    """Crash after durable DB commit but before Redis enqueue is recovered by outbox drain.

    This test exercises the exact crash window where:
    1. A valid completed event is durably committed to PostgreSQL (webhook delivery, workflow run,
       and ingestion_outbox row with status='pending')
    2. Process terminates AFTER the transaction commits but BEFORE Redis dispatch begins
    3. A fresh ingestion/recovery service instance starts
    4. The normal recovery drain runs without another webhook delivery
    5. The existing outbox row is dispatched to Redis
    6. Exactly one deterministic RQ job exists
    7. Linked delivery/run/outbox states are coherent
    8. One worker claim succeeds, no duplicate processing
    """
    from redis import Redis
    from rq import Queue
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    import ciq.persistence.uow as uow_module
    from ciq.integrations.github.workflow_run import parse_workflow_run_completed
    from ciq.persistence.models import Base, IngestionOutbox, WebhookDelivery, WorkflowRun
    from ciq.services.webhook_ingestion import WebhookIngestionService
    from ciq.workers.queue import RedisWorkflowRunDispatcher
    from ciq.workers.worker import build_worker

    db_name = "ciq_phase3_crash_window"
    admin_engine = create_engine(
        "postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/ciq",
        isolation_level="AUTOCOMMIT",
    )
    with admin_engine.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
        conn.execute(text(f"CREATE DATABASE {db_name}"))
    admin_engine.dispose()

    engine = create_engine(f"postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/{db_name}")
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(uow_module, "get_session_factory", lambda: maker)

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        # --- Step 1: Seed workspace in the disposable DB ---
        seed_session = maker()
        _workspace_id, _ = _seed_workspace(seed_session)
        seed_session.close()

        # --- Step 2: Receive a valid webhook (this commits to PostgreSQL) ---
        # Use a FakeDispatcher that NEVER actually enqueues to Redis
        class NeverEnqueueDispatcher:
            def find_existing_workflow_run_job(self, **kwargs):
                return None

            def enqueue_workflow_run(self, **kwargs):
                raise AssertionError("Dispatch should not happen during receive")

        seed_service = WebhookIngestionService(dispatcher=NeverEnqueueDispatcher())
        parsed_event = parse_workflow_run_completed(_payload())
        receipt = seed_service.receive_completed(
            event=parsed_event,
            delivery_id="delivery-crash-window",
            payload_sha256="f" * 64,
        )
        assert receipt.outcome == "accepted"
        assert receipt.outbox_id is not None
        assert receipt.workflow_run_id is not None
        assert receipt.workspace_id is not None

        # Verify DB state: pending outbox, received delivery, received run
        check_session = maker()
        outbox = check_session.get(IngestionOutbox, receipt.outbox_id)
        delivery = check_session.get(WebhookDelivery, receipt.webhook_delivery_pk)
        run = check_session.get(WorkflowRun, receipt.workflow_run_id)
        assert outbox.status == "pending"
        assert outbox.dispatch_attempts == 0
        assert delivery.status == "received"
        assert run.ingestion_status == "received"
        check_session.close()

        # --- CRASH SIMULATION ---
        # At this point the process would have crashed. The DB has the pending outbox row
        # but Redis has NOTHING (no enqueue ever happened).

        # --- Step 3: Fresh service instance (simulating process restart) ---
        real_dispatcher = RedisWorkflowRunDispatcher(redis_client=redis_client)
        recovery_service = WebhookIngestionService(dispatcher=real_dispatcher)

        # --- Step 4: Run recovery drain (no new webhook delivery) ---
        drain_counts = recovery_service.drain_pending_outbox()

        # --- Step 5: Verify outbox was dispatched ---
        assert drain_counts["queued"] == 1
        assert drain_counts["dead_letter"] == 0

        # --- Step 6: Verify exactly one deterministic RQ job exists ---
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        assert queue.count == 1
        job_ids = redis_client.lrange(queue.key, 0, -1)
        expected_job_id = f"workflow-run-{receipt.workflow_run_id}"
        assert job_ids.count(expected_job_id.encode()) == 1

        # --- Step 7: Verify linked DB states are coherent (queued) ---
        check_session = maker()
        outbox = check_session.get(IngestionOutbox, receipt.outbox_id)
        delivery = check_session.get(WebhookDelivery, receipt.webhook_delivery_pk)
        run = check_session.get(WorkflowRun, receipt.workflow_run_id)
        assert outbox.status == "queued"
        assert outbox.dispatch_attempts == 1
        assert outbox.job_id == expected_job_id
        assert delivery.status == "queued"
        assert run.ingestion_status == "queued"
        check_session.close()

        # --- Step 8: Worker claims the job exactly once ---
        worker = build_worker(connection=redis_client)
        worker.work(burst=True)

        # Verify worker claim transition
        check_session = maker()
        outbox = check_session.get(IngestionOutbox, receipt.outbox_id)
        delivery = check_session.get(WebhookDelivery, receipt.webhook_delivery_pk)
        run = check_session.get(WorkflowRun, receipt.workflow_run_id)
        assert outbox.status == "processing"
        assert outbox.processing_attempts == 1
        assert delivery.status == "processing"
        assert run.ingestion_status == "fetching_metadata"
        check_session.close()

        # Verify no duplicate queue entries or processing (job is moved to finished registry)
        # Queue count is 0 after job completion - this is expected
        assert queue.count == 0
    finally:
        redis_client.flushdb()
        redis_client.close()
        engine.dispose()
        admin_engine = create_engine(
            "postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/ciq",
            isolation_level="AUTOCOMMIT",
        )
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :name"
                ),
                {"name": db_name},
            )
            conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
        admin_engine.dispose()


def test_error_code_validation_accepts_numeric_codes() -> None:
    """_safe_error_code accepts numeric error codes such as HTTP_429."""

    from ciq.services.webhook_ingestion import _safe_error_code

    assert _safe_error_code("HTTP_429") == "HTTP_429"
    assert _safe_error_code("QUEUE_UNAVAILABLE") == "QUEUE_UNAVAILABLE"
    assert _safe_error_code("JOB_ID_CONFLICT") == "JOB_ID_CONFLICT"
    assert _safe_error_code("DISPATCH_EXHAUSTED") == "DISPATCH_EXHAUSTED"


def test_error_code_validation_rejects_invalid_strings() -> None:
    """_safe_error_code falls back to WORKER_FAILED for invalid strings."""

    from ciq.services.webhook_ingestion import _safe_error_code

    assert _safe_error_code("") == "WORKER_FAILED"
    assert _safe_error_code("lowercase") == "WORKER_FAILED"
    assert _safe_error_code("has spaces") == "WORKER_FAILED"
    assert _safe_error_code("has-dashes") == "WORKER_FAILED"
    assert _safe_error_code("a" * 65) == "WORKER_FAILED"
    assert _safe_error_code(None) == "WORKER_FAILED"  # type: ignore[arg-type]


def test_webhook_counters_invalid_signature(ciq_session_factory, ingestion_setup) -> None:
    """Invalid signature: received++, rejected++, valid stays at 0."""

    client, service, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    counters_before = service.counters.get_all()

    body = json.dumps(_payload()).encode()
    response = client.post(
        "/api/webhooks/github",
        content=body,
        headers={
            "x-github-event": "workflow_run",
            "x-github-delivery": "delivery-bad-sig",
            "x-hub-signature-256": "sha256=" + "0" * 64,
        },
    )

    assert response.status_code == 401
    counters_after = service.counters.get_all()

    assert counters_after.get("received", 0) == counters_before.get("received", 0) + 1
    assert counters_after.get("rejected", 0) == counters_before.get("rejected", 0) + 1
    assert counters_after.get("valid", 0) == counters_before.get("valid", 0)


def test_webhook_counters_malformed_payload_not_valid(ciq_session_factory, ingestion_setup) -> None:
    """Malformed payload: received++, rejected++, valid stays at 0."""

    client, service, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    counters_before = service.counters.get_all()

    payload = copy.deepcopy(_payload())
    payload["workflow_run"]["head_sha"] = "not-a-sha"
    body = json.dumps(payload).encode()
    signature = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    response = client.post(
        "/api/webhooks/github",
        content=body,
        headers={
            "content-type": "application/json",
            "x-github-event": "workflow_run",
            "x-github-delivery": "delivery-malformed",
            "x-hub-signature-256": f"sha256={signature}",
        },
    )

    assert response.status_code == 422
    counters_after = service.counters.get_all()

    assert counters_after.get("received", 0) == counters_before.get("received", 0) + 1
    assert counters_after.get("rejected", 0) == counters_before.get("rejected", 0) + 1
    assert counters_after.get("valid", 0) == counters_before.get("valid", 0)


def test_webhook_counters_duplicate_delivery(ciq_session_factory, ingestion_setup) -> None:
    """Duplicate delivery: duplicate++."""

    client, service, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    counters_before = service.counters.get_all()

    first = _post(client, _payload())
    second = _post(client, _payload())

    assert first.json()["status"] == "queued"
    assert second.json()["status"] == "duplicate"

    counters_after = service.counters.get_all()

    assert counters_after.get("duplicate", 0) == counters_before.get("duplicate", 0) + 1


def test_webhook_counters_immediate_dispatch_increments_queued(
    ciq_session_factory, ingestion_setup
) -> None:
    """Successful immediate dispatch: queued++."""

    client, service, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    counters_before = service.counters.get_all()

    response = _post(client, _payload())
    assert response.status_code == 202
    assert response.json()["status"] == "queued"

    counters_after = service.counters.get_all()

    assert counters_after.get("queued", 0) == counters_before.get("queued", 0) + 1


def test_webhook_counters_recovery_dispatch_increments_queued(
    ciq_session_factory, ingestion_setup
) -> None:
    """Recovery dispatch after a previous failure: queued++."""

    client, service, dispatcher = ingestion_setup
    dispatcher.always_fail = True
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    counters_before = service.counters.get_all()

    # First attempt: dispatch fails, retrying is recorded internally
    response = _post(client, _payload())
    assert response.status_code == 202
    assert response.json()["status"] == "accepted"

    counters_after_first = service.counters.get_all()
    assert counters_after_first.get("retrying", 0) == counters_before.get("retrying", 0) + 1

    # Recovery: make dispatcher work and set next_attempt_at to the past
    dispatcher.always_fail = False
    session = ciq_session_factory()
    outbox = _only(session, IngestionOutbox)
    outbox_id = outbox.id
    from datetime import UTC, datetime, timedelta

    from ciq.persistence.uow import UnitOfWork

    with UnitOfWork(session, close_on_exit=False) as uow:
        row = uow.session.get(IngestionOutbox, outbox_id)
        row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        uow.session.add(row)
        uow.commit()
    session.close()

    # Drain via recovery
    counts = service.drain_pending_outbox()
    assert counts["queued"] == 1

    counters_after_recovery = service.counters.get_all()
    assert counters_after_recovery.get("queued", 0) == counters_after_first.get("queued", 0) + 1


def test_counter_keys_are_fixed_low_cardinality(ciq_session_factory, ingestion_setup) -> None:
    """Counter hash contains only the seven fixed field names."""

    client, service, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    _post(client, _payload())

    all_keys = set(service.counters.get_all().keys())
    expected_keys = {
        "received",
        "valid",
        "rejected",
        "duplicate",
        "queued",
        "retrying",
        "dead_letter",
    }
    assert all_keys <= expected_keys


def test_counter_reset_clears_all(ciq_session_factory, ingestion_setup) -> None:
    """reset() clears all counter values."""

    client, service, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    _post(client, _payload())
    assert service.counters.get(IngestionCounter.RECEIVED) >= 1

    service.counters.reset()
    assert service.counters.get_all() == {}
    assert service.counters.get(IngestionCounter.RECEIVED) == 0


def test_webhook_counters_oversized_body(ciq_session_factory, ingestion_setup) -> None:
    """Oversized body: received +1, rejected +1, valid unchanged."""
    client, service, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    counters_before = service.counters.get_all()

    # Body larger than max_webhook_bytes (1 MiB)
    app_settings = get_settings()
    oversized = b"x" * (app_settings.max_webhook_bytes + 1)
    signature = hmac.new(WEBHOOK_SECRET.encode(), oversized, hashlib.sha256).hexdigest()
    response = client.post(
        "/api/webhooks/github",
        content=oversized,
        headers={
            "x-github-event": "workflow_run",
            "x-github-delivery": "delivery-oversized",
            "x-hub-signature-256": f"sha256={signature}",
        },
    )

    assert response.status_code == 413
    counters_after = service.counters.get_all()

    assert counters_after.get("received", 0) == counters_before.get("received", 0) + 1
    assert counters_after.get("rejected", 0) == counters_before.get("rejected", 0) + 1
    assert counters_after.get("valid", 0) == counters_before.get("valid", 0)


def test_webhook_counters_missing_server_secret(
    ciq_session_factory, ingestion_setup, monkeypatch
) -> None:
    """Missing server webhook secret: received +1, not rejected."""
    client, service, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    counters_before = service.counters.get_all()

    monkeypatch.setattr(get_settings(), "github_webhook_secret", "")

    body = json.dumps(_payload()).encode()
    signature = hmac.new(b"", body, hashlib.sha256).hexdigest()
    response = client.post(
        "/api/webhooks/github",
        content=body,
        headers={
            "x-github-event": "workflow_run",
            "x-github-delivery": "delivery-no-secret",
            "x-hub-signature-256": f"sha256={signature}",
        },
    )

    assert response.status_code == 500
    counters_after = service.counters.get_all()

    assert counters_after.get("received", 0) == counters_before.get("received", 0) + 1
    assert counters_after.get("rejected", 0) == counters_before.get("rejected", 0)
    assert counters_after.get("valid", 0) == counters_before.get("valid", 0)


def test_webhook_counters_valid_on_database_failure(
    ciq_session_factory, ingestion_setup, monkeypatch
) -> None:
    """Valid increments even when DB persistence fails (503)."""
    client, service, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    counters_before = service.counters.get_all()

    def fail_receive(**kwargs):
        raise WebhookIngestionUnavailable("database outage")

    # Monkeypatch the instance method, not the class method
    monkeypatch.setattr(service, "receive_completed", fail_receive)

    body = json.dumps(_payload()).encode()
    signature = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    response = client.post(
        "/api/webhooks/github",
        content=body,
        headers={
            "x-github-event": "workflow_run",
            "x-github-delivery": "delivery-db-fail",
            "x-hub-signature-256": f"sha256={signature}",
        },
    )

    assert response.status_code == 503
    counters_after = service.counters.get_all()

    assert counters_after.get("received", 0) == counters_before.get("received", 0) + 1
    assert counters_after.get("valid", 0) == counters_before.get("valid", 0) + 1
    assert counters_after.get("rejected", 0) == counters_before.get("rejected", 0)


def test_dispatch_exhaustion_increments_dead_letter_once(
    ciq_session_factory, ingestion_setup
) -> None:
    """Exhausted dispatch attempts increment dead_letter once."""
    client, service, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    counters_before = service.counters.get_all()

    response = _post(client, _payload())
    assert response.status_code == 202

    session = ciq_session_factory()
    outbox = _only(session, IngestionOutbox)
    outbox_id = outbox.id
    workspace_id = outbox.workspace_id

    # Set dispatch_attempts very high so the row is exhausted on next claim
    # (default max_attempts is 5; 100 >> 5)

    with UnitOfWork(session, close_on_exit=False) as uow:
        row = uow.session.get(IngestionOutbox, outbox_id)
        row.dispatch_attempts = 100
        row.status = "pending"
        row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        uow.session.add(row)
        uow.commit()
    session.close()

    # Dispatch attempt will find attempts >= max and dead-letter
    result = service.dispatch_outbox(workspace_id=workspace_id, outbox_id=outbox_id)
    assert result is False

    counters_after = service.counters.get_all()
    assert counters_after.get("dead_letter", 0) == counters_before.get("dead_letter", 0) + 1


def test_reconciliation_terminal_increments_dead_letter_once(
    ciq_session_factory, ingestion_setup
) -> None:
    """Reconciliation of a terminal job increments dead_letter once."""
    client, _service, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    response = _post(client, _payload())
    run_id = UUID(response.json()["workflow_run_id"])
    session.close()

    # Get actual workspace_id from the outbox row
    session = ciq_session_factory()
    outbox = _only(session, IngestionOutbox)
    workspace_id = outbox.workspace_id
    session.close()

    from redis import Redis
    from rq import Queue
    from rq.job import JobStatus

    redis_client = Redis.from_url("redis://127.0.0.1:6379/15")
    redis_client.flushdb()
    try:
        queue = Queue("ciq-workflow-ingestion", connection=redis_client)
        queue.enqueue(
            "ciq.workers.tasks.process_workflow_run",
            args=(str(workspace_id), str(run_id)),
            job_id=f"workflow-run-{run_id}",
        )
        job = queue.jobs[0]
        job.set_status(JobStatus.FAILED)

        real_dispatcher = RedisWorkflowRunDispatcher(redis_client=redis_client)
        reconcile_service = WebhookIngestionService(dispatcher=real_dispatcher)

        counters_before = reconcile_service.counters.get_all()

        counts = reconcile_service.reconcile_queued_outbox()
        assert counts["dead_letter"] == 1

        counters_after = reconcile_service.counters.get_all()
        assert counters_after.get("dead_letter", 0) == counters_before.get("dead_letter", 0) + 1
    finally:
        redis_client.flushdb()
        redis_client.close()


def test_repeated_terminal_callback_increments_once(ciq_session_factory, ingestion_setup) -> None:
    """Repeated worker terminal callback increments dead_letter once total."""
    client, service, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    response = _post(client, _payload())
    run_id = UUID(response.json()["workflow_run_id"])
    session.close()

    # Get actual workspace_id from the outbox row
    session = ciq_session_factory()
    outbox = _only(session, IngestionOutbox)
    workspace_id = outbox.workspace_id
    session.close()

    from ciq.workers import tasks as worker_tasks

    class FakeJob:
        args = (str(workspace_id), str(run_id))
        should_retry = False

    counters_before = service.counters.get_all()

    # First callback
    worker_tasks.mark_workflow_run_dead_letter(FakeJob(), None)
    counters_after_first = service.counters.get_all()
    assert counters_after_first.get("dead_letter", 0) == counters_before.get("dead_letter", 0) + 1

    # Second callback for same run - should not increment again
    worker_tasks.mark_workflow_run_dead_letter(FakeJob(), None)
    counters_after_second = service.counters.get_all()
    assert counters_after_second.get("dead_letter", 0) == counters_after_first.get("dead_letter", 0)


def test_dead_letter_counter_not_incremented_on_db_rollback(
    ciq_session_factory, ingestion_setup, monkeypatch
) -> None:
    """Dead-letter counter must not increment when DB commit fails/rolls back.

    Exercises the real dispatch path: an outbox row with exhausted attempts is
    claimed, the unit_of_work commit is forced to fail, and the test verifies
    that (a) the exception propagates, (b) the counter is not incremented,
    and (c) the DB does not retain the dead-letter transition.
    """
    client, service, _dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    counters_before = service.counters.get_all()

    response = _post(client, _payload())
    assert response.status_code == 202

    session = ciq_session_factory()
    outbox = _only(session, IngestionOutbox)
    outbox_id = outbox.id
    workspace_id = outbox.workspace_id

    # Make attempts exceed max to trigger dead-letter on next claim
    with UnitOfWork(session, close_on_exit=False) as uow:
        row = uow.session.get(IngestionOutbox, outbox_id)
        row.dispatch_attempts = 100
        row.status = "pending"
        row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        uow.session.add(row)
        uow.commit()
    session.close()

    # Force commit to fail inside unit_of_work so the dead-letter transition
    # rolls back and the post-commit counter increment never runs.
    def failing_commit(self) -> None:
        raise RuntimeError("database commit failed")

    monkeypatch.setattr(UnitOfWork, "commit", failing_commit)

    with pytest.raises(RuntimeError, match="database commit failed"):
        service.dispatch_outbox(workspace_id=workspace_id, outbox_id=outbox_id)

    # Counter must NOT have been incremented despite the attempted transition
    counters_after = service.counters.get_all()
    assert counters_after.get("dead_letter", 0) == counters_before.get("dead_letter", 0)

    # DB must not retain the dead-letter transition
    session = ciq_session_factory()
    outbox = session.get(IngestionOutbox, outbox_id)
    assert outbox is not None
    assert outbox.status != "dead_letter"
    session.close()


class _StreamingRequest:
    """Mock request with a controllable stream() for early-stop testing."""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = list(chunks)
        self.consumed_count = 0

    async def stream(self):  # type: ignore[no-untyped-def]
        for chunk in self._chunks:
            self.consumed_count += 1
            yield chunk


def test_streaming_body_exact_limit_is_accepted() -> None:
    """Body exactly at max_webhook_bytes proceeds through validation."""
    settings = get_settings()
    exact = b"x" * settings.max_webhook_bytes

    request = _StreamingRequest([exact])
    body, within_limit = asyncio.run(_read_body_within_limit(request, settings.max_webhook_bytes))

    assert within_limit is True
    assert body == exact


def test_streaming_body_over_limit_by_one_byte_is_rejected() -> None:
    """Body exceeding max_webhook_bytes by one byte is not within limit."""
    settings = get_settings()
    over = b"x" * (settings.max_webhook_bytes + 1)

    request = _StreamingRequest([over])
    _body, within_limit = asyncio.run(_read_body_within_limit(request, settings.max_webhook_bytes))

    assert within_limit is False


def test_streaming_early_stop_does_not_consume_remainder() -> None:
    """Consumption stops as soon as the limit is exceeded; later chunks unread."""
    settings = get_settings()
    limit = settings.max_webhook_bytes

    # First chunk within limit, second chunk pushes it over, third should
    # never be read.
    chunk1 = b"x" * (limit // 2)
    chunk2 = b"x" * (limit // 2 + 10)
    chunk3 = b"x" * 100

    request = _StreamingRequest([chunk1, chunk2, chunk3])
    _body, within_limit = asyncio.run(_read_body_within_limit(request, settings.max_webhook_bytes))

    assert within_limit is False
    # Only the first two chunks should have been consumed; the third was
    # not read because the limit was already exceeded by chunk2.
    assert request.consumed_count == 2


def test_oversized_request_no_persistence_or_dispatch(ciq_session_factory, ingestion_setup) -> None:
    """Oversized body: 413, rejected +1, no DB rows or dispatch."""
    client, service, dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    counters_before = service.counters.get_all()
    dispatch_calls_before = len(dispatcher.calls)

    app_settings = get_settings()
    oversized = b"x" * (app_settings.max_webhook_bytes + 1)
    signature = hmac.new(WEBHOOK_SECRET.encode(), oversized, hashlib.sha256).hexdigest()
    response = client.post(
        "/api/webhooks/github",
        content=oversized,
        headers={
            "x-github-event": "workflow_run",
            "x-github-delivery": "delivery-oversized-no-persist",
            "x-hub-signature-256": f"sha256={signature}",
        },
    )

    assert response.status_code == 413
    counters_after = service.counters.get_all()

    assert counters_after.get("received", 0) == counters_before.get("received", 0) + 1
    assert counters_after.get("rejected", 0) == counters_before.get("rejected", 0) + 1
    assert counters_after.get("valid", 0) == counters_before.get("valid", 0)
    assert len(dispatcher.calls) == dispatch_calls_before

    # No DB rows persisted
    session = ciq_session_factory()
    assert _counts(session) == {"deliveries": 0, "runs": 0, "outbox": 0}
    session.close()


def test_valid_request_hmac_against_original_bytes(ciq_session_factory, ingestion_setup) -> None:
    """Valid request verifies HMAC against exact original raw bytes."""
    client, _service, dispatcher = ingestion_setup
    session = ciq_session_factory()
    _seed_workspace(session)
    session.close()

    body = json.dumps(_payload()).encode()
    signature = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    response = client.post(
        "/api/webhooks/github",
        content=body,
        headers={
            "content-type": "application/json",
            "x-github-event": "workflow_run",
            "x-github-delivery": "delivery-hmac-verify",
            "x-hub-signature-256": f"sha256={signature}",
        },
    )

    assert response.status_code == 202
    assert response.json()["status"] == "queued"
    assert len(dispatcher.calls) == 1


def test_endpoint_exact_limit_valid_webhook_accepted(ciq_session_factory, ingestion_setup) -> None:
    """Valid workflow_run.completed payload padded to exact max_webhook_bytes is accepted."""
    client, service, dispatcher = ingestion_setup
    session = ciq_session_factory()
    workspace_id, repository_id = _seed_workspace(session)
    session.close()

    counters_before = service.counters.get_all()
    dispatch_calls_before = len(dispatcher.calls)

    settings = get_settings()
    base_body = json.dumps(_payload()).encode()
    padding_len = settings.max_webhook_bytes - len(base_body)
    assert padding_len > 0
    exact_body = base_body + (b" " * padding_len)
    assert len(exact_body) == settings.max_webhook_bytes

    # Sign the exact padded raw bytes. If the endpoint normalized or
    # reserialized the JSON before HMAC verification, this signature would fail.
    signature = hmac.new(WEBHOOK_SECRET.encode(), exact_body, hashlib.sha256).hexdigest()
    response = client.post(
        "/api/webhooks/github",
        content=exact_body,
        headers={
            "content-type": "application/json",
            "x-github-event": "workflow_run",
            "x-github-delivery": "delivery-exact-limit",
            "x-hub-signature-256": f"sha256={signature}",
        },
    )

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "queued"
    assert body["workflow_run_id"]
    assert len(dispatcher.calls) == dispatch_calls_before + 1
    assert dispatcher.calls[-1] == (workspace_id, UUID(body["workflow_run_id"]))

    counters_after = service.counters.get_all()
    assert counters_after.get("received", 0) == counters_before.get("received", 0) + 1
    assert counters_after.get("valid", 0) == counters_before.get("valid", 0) + 1
    assert counters_after.get("queued", 0) == counters_before.get("queued", 0) + 1
    assert counters_after.get("rejected", 0) == counters_before.get("rejected", 0)

    session = ciq_session_factory()
    delivery = _only(session, WebhookDelivery)
    run = _only(session, WorkflowRun)
    outbox = _only(session, IngestionOutbox)
    assert delivery is not None and delivery.status == "queued"
    assert delivery.repository_id == repository_id
    assert delivery.payload_sha256 == hashlib.sha256(exact_body).hexdigest()
    assert delivery.payload_sha256 != hashlib.sha256(base_body).hexdigest()
    assert run is not None and run.workspace_id == workspace_id
    assert run.repository_id == repository_id
    assert outbox is not None and outbox.status == "queued"
    session.close()
