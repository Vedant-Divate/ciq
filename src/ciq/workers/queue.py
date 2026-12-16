"""Redis connectivity and workflow-ingestion dispatch.

The API process only enqueues opaque internal UUIDs through RQ. Worker
execution and its bounded-retry/dead-letter callbacks live in
``ciq.workers.tasks``. See ADR-0010 for the PostgreSQL outbox handoff.
"""

from __future__ import annotations

import logging
from typing import Protocol
from uuid import UUID

from redis import Redis
from rq import Queue, Retry
from rq.callbacks import Callback
from rq.exceptions import DuplicateJobError, NoSuchJobError
from rq.job import Job, JobStatus

from ciq.config import get_settings

logger = logging.getLogger(__name__)

WORKFLOW_RUN_JOB_NAME = "ciq.workers.tasks.process_workflow_run"
WORKFLOW_RUN_FAILURE_CALLBACK = "ciq.workers.tasks.mark_workflow_run_dead_letter"


class QueueDispatchError(RuntimeError):
    """A queue enqueue failed before Redis accepted the job."""

    def __init__(self, message: str, *, code: str = "QUEUE_UNAVAILABLE") -> None:
        super().__init__(message)
        self.code = code


class WorkflowRunDispatcher(Protocol):
    """Enqueue one workflow run by opaque internal identifiers."""

    def enqueue_workflow_run(self, *, workspace_id: UUID, workflow_run_id: UUID) -> str:
        """Return the queue job id, or raise without accepting the job."""

    def find_existing_workflow_run_job(
        self, *, workspace_id: UUID, workflow_run_id: UUID
    ) -> str | None:
        """Return a matching accepted job id, or None if Redis has none."""


def queue_available() -> bool:
    """Return True when Redis answers PING."""

    try:
        client = Redis.from_url(get_settings().redis_url, socket_connect_timeout=2)
        try:
            return bool(client.ping())
        finally:
            client.close()
    except Exception:
        return False


class RedisWorkflowRunDispatcher:
    """RQ dispatcher with deterministic job ids and bounded retries."""

    def __init__(self, redis_client: Redis | None = None) -> None:
        self._settings = get_settings()
        self._owns_client = redis_client is None
        self._redis = redis_client or Redis.from_url(
            self._settings.redis_url, socket_connect_timeout=2
        )

    def close(self) -> None:
        if self._owns_client:
            self._redis.close()

    def _job_id(self, workflow_run_id: UUID) -> str:
        return f"workflow-run-{workflow_run_id}"

    def find_existing_workflow_run_job(
        self, *, workspace_id: UUID, workflow_run_id: UUID
    ) -> str | None:
        job_id = self._job_id(workflow_run_id)
        try:
            job = Job.fetch(job_id, connection=self._redis)
        except NoSuchJobError:
            return None
        except Exception as exc:
            logger.warning(
                "workflow_ingestion_existing_job_lookup_failed error_type=%s",
                type(exc).__name__,
            )
            raise QueueDispatchError(
                "Existing workflow ingestion job could not be checked"
            ) from exc

        if job.func_name != WORKFLOW_RUN_JOB_NAME or tuple(job.args or ()) != (
            str(workspace_id),
            str(workflow_run_id),
        ):
            raise QueueDispatchError(
                "Deterministic workflow ingestion job ID conflicts with another job",
                code="JOB_ID_CONFLICT",
            )
        try:
            status = job.get_status()
        except Exception:
            status = None
        if status in {JobStatus.FAILED, JobStatus.STOPPED, JobStatus.CANCELED}:
            return None
        return str(job.id)

    def enqueue_workflow_run(self, *, workspace_id: UUID, workflow_run_id: UUID) -> str:
        existing = self.find_existing_workflow_run_job(
            workspace_id=workspace_id, workflow_run_id=workflow_run_id
        )
        if existing is not None:
            return existing
        job_id = self._job_id(workflow_run_id)
        retry = Retry(
            max=self._settings.worker_max_retries,
            interval=self._retry_intervals(),
        )
        queue = Queue(self._settings.worker_queue_name, connection=self._redis)
        try:
            job = queue.enqueue(
                WORKFLOW_RUN_JOB_NAME,
                args=(str(workspace_id), str(workflow_run_id)),
                job_id=job_id,
                timeout=self._settings.worker_job_timeout_seconds,
                result_ttl=86_400,
                failure_ttl=2_592_000,
                retry=retry,
                on_failure=Callback(WORKFLOW_RUN_FAILURE_CALLBACK),
                meta={"workflow_run_id": str(workflow_run_id)},
                unique=True,
            )
        except DuplicateJobError:
            existing = self.find_existing_workflow_run_job(
                workspace_id=workspace_id, workflow_run_id=workflow_run_id
            )
            if existing is not None:
                return existing
            raise QueueDispatchError(
                "Workflow ingestion job ID already exists with an unusable status",
                code="QUEUE_UNAVAILABLE",
            ) from None
        except QueueDispatchError:
            raise
        except Exception as exc:
            # Never include Redis URLs, payloads or job arguments in logs.
            logger.warning("workflow_ingestion_dispatch_failed error_type=%s", type(exc).__name__)
            raise QueueDispatchError("Workflow ingestion job could not be queued") from exc
        return str(job.id)

    def _retry_intervals(self) -> list[int]:
        intervals: list[int] = []
        delay = 5
        for _ in range(max(0, self._settings.worker_max_retries)):
            intervals.append(delay)
            delay = min(delay * 3, 300)
        return intervals or [5]
