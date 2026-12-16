"""Redis connectivity and workflow-ingestion dispatch.

The API process only enqueues opaque internal UUIDs through RQ. Worker
execution and its bounded-retry/dead-letter callbacks live in
``ciq.workers.tasks``. See ADR-0010 for the PostgreSQL outbox handoff.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from redis import Redis
from rq import Queue, Retry
from rq.callbacks import Callback
from rq.exceptions import DuplicateJobError, NoSuchJobError
from rq.job import Job, JobStatus
from rq.scheduler import RQScheduler, SchedulerNotFound

from ciq.config import get_settings

logger = logging.getLogger(__name__)

WORKFLOW_RUN_JOB_NAME = "ciq.workers.tasks.process_workflow_run"
WORKFLOW_RUN_FAILURE_CALLBACK = "ciq.workers.tasks.mark_workflow_run_dead_letter"
WORKFLOW_RUN_STOPPED_CALLBACK = "ciq.workers.tasks.mark_workflow_run_stopped"

#: RQ statuses that prove Redis still holds a usable execution for this job.
#: `CREATED` is deliberately excluded: a persisted job is not enqueued until
#: it also appears in the expected queue. `SCHEDULED` is included only after
#: verifying an active CIQ scheduler (see `_scheduler_is_active`).
USABLE_JOB_STATUSES = frozenset(
    {
        JobStatus.QUEUED,
        JobStatus.STARTED,
        JobStatus.SCHEDULED,
    }
)
UNSUPPORTED_JOB_STATUSES = frozenset(
    {
        JobStatus.DEFERRED,
        JobStatus.READY_TO_ENQUEUE,
        JobStatus.RATE_LIMITED,
    }
)
TERMINAL_JOB_STATUSES = frozenset(
    {
        JobStatus.FINISHED,
        JobStatus.FAILED,
        JobStatus.STOPPED,
        JobStatus.CANCELED,
    }
)


class QueueDispatchError(RuntimeError):
    """A queue enqueue failed before Redis accepted the job."""

    def __init__(self, message: str, *, code: str = "QUEUE_UNAVAILABLE") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class WorkflowRunJobInspection:
    """Fail-closed classification of a deterministic RQ job."""

    classification: str  # missing|usable|finished|failed|stopped|canceled
    job_id: str
    status: str | None = None


class WorkflowRunDispatcher(Protocol):
    """Enqueue one workflow run by opaque internal identifiers."""

    def enqueue_workflow_run(self, *, workspace_id: UUID, workflow_run_id: UUID) -> str:
        """Return the queue job id, or raise without accepting the job."""

    def find_existing_workflow_run_job(
        self, *, workspace_id: UUID, workflow_run_id: UUID
    ) -> str | None:
        """Return a matching accepted job id, or None if Redis has none."""

    def inspect_workflow_run_job(
        self, *, workspace_id: UUID, workflow_run_id: UUID
    ) -> WorkflowRunJobInspection:
        """Classify the deterministic job without treating unknowns as usable."""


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

    @staticmethod
    def scheduler_name(queue_name: str) -> str:
        return f"ciq-{queue_name}"

    def _scheduler_is_active(self) -> bool:
        """Return whether the stable-name CIQ scheduler is heartbeating."""

        try:
            scheduler = RQScheduler.fetch(
                self.scheduler_name(self._settings.worker_queue_name),
                connection=self._redis,
            )
        except SchedulerNotFound:
            return False
        except Exception as exc:
            logger.warning(
                "workflow_ingestion_scheduler_lookup_failed error_type=%s",
                type(exc).__name__,
            )
            raise QueueDispatchError(
                "Workflow ingestion scheduler status could not be verified"
            ) from exc
        if self._settings.worker_queue_name not in scheduler._queue_names:
            return False
        heartbeat = scheduler.last_heartbeat
        if heartbeat is None:
            return False
        age = datetime.now(UTC).timestamp() - heartbeat.timestamp()
        return age <= 10

    def inspect_workflow_run_job(
        self, *, workspace_id: UUID, workflow_run_id: UUID
    ) -> WorkflowRunJobInspection:
        job_id = self._job_id(workflow_run_id)
        try:
            job = Job.fetch(job_id, connection=self._redis)
        except NoSuchJobError:
            return WorkflowRunJobInspection(classification="missing", job_id=job_id)
        except Exception as exc:
            logger.warning(
                "workflow_ingestion_existing_job_lookup_failed error_type=%s",
                type(exc).__name__,
            )
            raise QueueDispatchError(
                "Existing workflow ingestion job could not be checked"
            ) from exc

        if (
            job.origin != self._settings.worker_queue_name
            or job.func_name != WORKFLOW_RUN_JOB_NAME
            or tuple(job.args or ()) != (str(workspace_id), str(workflow_run_id))
        ):
            raise QueueDispatchError(
                "Deterministic workflow ingestion job ID conflicts with another job",
                code="JOB_ID_CONFLICT",
            )

        try:
            status = job.get_status()
        except Exception as exc:
            logger.warning(
                "workflow_ingestion_existing_job_status_failed error_type=%s",
                type(exc).__name__,
            )
            raise QueueDispatchError(
                "Existing workflow ingestion job status could not be verified"
            ) from exc

        status_value = status.value if isinstance(status, JobStatus) else str(status)
        if status is JobStatus.CREATED:
            queue = Queue(self._settings.worker_queue_name, connection=self._redis)
            try:
                enqueued = job_id in queue.job_ids
            except Exception as exc:
                logger.warning(
                    "workflow_ingestion_queue_membership_failed error_type=%s",
                    type(exc).__name__,
                )
                raise QueueDispatchError(
                    "Workflow ingestion queue membership could not be verified"
                ) from exc
            classification = "usable" if enqueued else "created"
        elif status is JobStatus.SCHEDULED:
            classification = "usable" if self._scheduler_is_active() else "scheduled_unpromoted"
        elif status in UNSUPPORTED_JOB_STATUSES:
            classification = "unsupported"
        elif status in USABLE_JOB_STATUSES:
            classification = "usable"
        elif status is JobStatus.FINISHED:
            classification = "finished"
        elif status is JobStatus.FAILED:
            classification = "failed"
        elif status is JobStatus.STOPPED:
            classification = "stopped"
        elif status is JobStatus.CANCELED:
            classification = "canceled"
        else:
            raise QueueDispatchError("Existing workflow ingestion job has an unknown status")
        return WorkflowRunJobInspection(
            classification=classification,
            job_id=str(job.id),
            status=status_value,
        )

    def find_existing_workflow_run_job(
        self, *, workspace_id: UUID, workflow_run_id: UUID
    ) -> str | None:
        inspection = self.inspect_workflow_run_job(
            workspace_id=workspace_id, workflow_run_id=workflow_run_id
        )
        if inspection.classification in {"usable", "finished"}:
            return inspection.job_id
        return None

    def enqueue_workflow_run(self, *, workspace_id: UUID, workflow_run_id: UUID) -> str:
        inspection = self.inspect_workflow_run_job(
            workspace_id=workspace_id, workflow_run_id=workflow_run_id
        )
        if inspection.classification in {"usable", "finished"}:
            return inspection.job_id
        if inspection.classification == "unsupported":
            raise QueueDispatchError(
                "Workflow ingestion job is in an unsupported RQ state",
                code="JOB_UNSUPPORTED_STATE",
            )
        if inspection.classification == "scheduled_unpromoted":
            raise QueueDispatchError(
                "Workflow ingestion job is scheduled but no active scheduler was verified",
                code="QUEUE_UNAVAILABLE",
            )
        if inspection.classification in {"failed", "stopped", "canceled"}:
            raise QueueDispatchError(
                "Workflow ingestion job ID already exists in a terminal state",
                code="QUEUE_UNAVAILABLE",
            )

        job_id = self._job_id(workflow_run_id)
        queue = Queue(self._settings.worker_queue_name, connection=self._redis)
        if inspection.classification == "created":
            # The deterministic job was persisted but never enqueued. Promote
            # that exact validated job; do not create a second job object.
            try:
                existing_job = Job.fetch(job_id, connection=self._redis)
                # unique=True would reject this already-persisted hash. The
                # DB lease holder is the only caller, and inspection proved
                # it is not currently a queue member, so enqueue this exact
                # validated job object without creating a second job.
                queue.enqueue_job(existing_job, unique=False)
            except DuplicateJobError:
                reconciled = self.find_existing_workflow_run_job(
                    workspace_id=workspace_id, workflow_run_id=workflow_run_id
                )
                if reconciled is not None:
                    return reconciled
                raise QueueDispatchError(
                    "Workflow ingestion job could not be promoted from created state",
                    code="QUEUE_UNAVAILABLE",
                ) from None
            except QueueDispatchError:
                raise
            except Exception as exc:
                logger.warning(
                    "workflow_ingestion_created_job_promotion_failed error_type=%s",
                    type(exc).__name__,
                )
                raise QueueDispatchError(
                    "Created workflow ingestion job could not be enqueued"
                ) from exc
            return job_id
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
                on_stopped=Callback(WORKFLOW_RUN_STOPPED_CALLBACK),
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
