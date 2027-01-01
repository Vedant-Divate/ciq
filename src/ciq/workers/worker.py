"""RQ worker entry point with durable outbox recovery.

Run with:

    uv run python -m ciq.workers.worker

The process runs two cooperating loops:

* an RQ worker executing claimed workflow-run jobs; and
* a PostgreSQL outbox recovery thread that periodically claims due pending
  rows (including expired dispatch leases) and enqueues them to Redis/RQ.

The recovery thread therefore recovers accepted work after API/worker
restart or a Redis outage without requiring another GitHub delivery. It
sleeps between polls, including after errors, and stops when the stop event
is set. Before each poll it also supervises the scheduler subprocess: each
candidate uses a unique RQ lock-owner identity, a dead child's lock is left
to expire safely, and a replacement is spawned only after election. The RQ
worker itself remains responsible for job execution, bounded retries and the
terminal dead-letter callback.

Platform model (RQ 3.0.1): Windows uses ``SimpleWorker`` (same-process
execution; no fork, but no process isolation or enforced death-penalty
timeout). POSIX uses ``SpawnWorker`` (fresh interpreter per job via
``posix_spawn``; preserves isolation/timeouts and is safe to start from a
multithreaded supervisor because it never forks the supervisor).
"""

from __future__ import annotations

import contextlib
import logging
import multiprocessing
import os
import platform
import signal
import threading
from collections.abc import Callable

from redis import Redis
from rq import Queue, SimpleWorker, SpawnWorker, Worker
from rq.scheduler import RQScheduler
from rq.scheduler import run as run_scheduler

from ciq.config import get_settings
from ciq.services.webhook_ingestion import WebhookIngestionService

logger = logging.getLogger(__name__)


def select_worker_class(system_name: str | None = None) -> type[Worker]:
    """Select an RQ worker that never forks from the recovery-thread process.

    Windows has no ``fork`` execution model, so RQ's in-process
    ``SimpleWorker`` is used (trading process isolation/timeout enforcement
    for platform support). POSIX uses ``SpawnWorker``: each job runs in a
    freshly spawned interpreter via ``posix_spawn`` rather than forking the
    multithreaded supervisor, preserving process isolation and timeouts.
    """

    system = (system_name or platform.system()).lower()
    if system.startswith("win"):
        return SimpleWorker  # type: ignore[return-value]
    return SpawnWorker


def build_worker(
    connection: Redis | None = None,
    *,
    worker_class: type[Worker] | None = None,
) -> Worker:
    settings = get_settings()
    redis_client = connection or Redis.from_url(settings.redis_url, socket_connect_timeout=2)
    queue = Queue(settings.worker_queue_name, connection=redis_client)
    selected = worker_class or select_worker_class()
    return selected([queue], connection=redis_client, name="ciq-workflow-ingestion")


def build_transactional_worker(connection: Redis | None = None) -> Worker:
    """Build an RQ worker that runs in-process (SimpleWorker) for transactional tests.

    Unlike build_worker (which selects SpawnWorker on POSIX), this always uses
    SimpleWorker so the worker runs in the same process as the test. This is
    essential for tests that rely on transactional fixtures with uncommitted
    PostgreSQL data, since SpawnWorker spawns a child process that cannot see
    uncommitted changes made within an outer transaction's savepoint.

    Production code should use build_worker() which selects SpawnWorker on POSIX
    for proper process isolation. This helper is test-only.
    """
    settings = get_settings()
    redis_client = connection or Redis.from_url(settings.redis_url, socket_connect_timeout=2)
    queue = Queue(settings.worker_queue_name, connection=redis_client)
    return SimpleWorker([queue], connection=redis_client, name="ciq-workflow-ingestion")


def _start_scheduler_process(scheduler: RQScheduler) -> None:
    """Start an elected scheduler in a spawned process (never via fork).

    RQ's own ``RQScheduler.start`` uses fork on POSIX. Spawning a fresh
    interpreter avoids forking either the single-threaded entry point or,
    when a replacement is elected later, the multithreaded recovery process.
    The scheduler's unique name (its lock owner token) is preserved in the
    pickled scheduler object across spawn.
    """

    scheduler._status = RQScheduler.Status.STARTED
    scheduler._connection = None
    process = multiprocessing.get_context("spawn").Process(
        target=run_scheduler, args=(scheduler,), name="Scheduler"
    )
    scheduler._process = process
    process.start()


def stop_scheduler(scheduler: RQScheduler | None) -> None:
    """Stop a scheduler started by :func:`start_scheduler`, if elected."""

    if scheduler is None or not scheduler.acquired_locks:
        return
    process = scheduler._process  # RQ exposes no public accessor for its process
    if process is not None and process.pid:
        with contextlib.suppress(OSError):
            os.kill(process.pid, signal.SIGTERM)
        process.join(timeout=10)
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)
        if not process.is_alive():
            # Windows termination can bypass the child's cleanup handler.
            # Release only locks still owned by this scheduler's unique token
            # (RQ's release script is token-checked).
            with contextlib.suppress(Exception):
                scheduler.release_locks()
    else:
        scheduler.stop()


class SchedulerSupervisor:
    """Own at most one unique-identity RQ scheduler for the CIQ queue.

    Each candidate uses RQ's default random scheduler name as its lock owner
    token, so two supervisors cannot both refresh one lock. The supervisor
    discovers the elected owner from Redis when checking liveness. If its
    child dies, the dead owner's lock is left to expire naturally (or until
    an operator/Redis expiry), then a fresh unique candidate can be elected;
    no competing scheduler is started while that lock remains valid.
    """

    def __init__(self, connection: Redis | None = None) -> None:
        self._settings = get_settings()
        self._owns_connection = connection is None
        self._connection = connection or Redis.from_url(
            self._settings.redis_url, socket_connect_timeout=2
        )
        self.scheduler: RQScheduler | None = None

    def _lock_owner(self) -> str | None:
        owner = self._connection.get(RQScheduler.get_locking_key(self._settings.worker_queue_name))
        if owner is None:
            return None
        return owner.decode("utf-8") if isinstance(owner, bytes) else str(owner)

    def ensure(self) -> bool:
        """Ensure an elected scheduler process exists; return whether one is active."""

        try:
            if self.scheduler is not None:
                process = self.scheduler._process
                if process is not None and process.is_alive():
                    owner = self._lock_owner()
                    if owner == self.scheduler.name:
                        return True
                    if owner is not None:
                        # Another unique scheduler owns the queue. Stop ours;
                        # RQ's token-checked release cannot free their lock.
                        stop_scheduler(self.scheduler)
                        self.scheduler = None
                        return True
                    return False
                self.scheduler = None

            queue = Queue(self._settings.worker_queue_name, connection=self._connection)
            candidate = RQScheduler([queue], connection=self._connection)
            candidate.acquire_locks()
            if not candidate.acquired_locks:
                logger.info(
                    "outbox_scheduler_not_elected queue=%s",
                    self._settings.worker_queue_name,
                )
                return False
            try:
                _start_scheduler_process(candidate)
            except Exception:
                with contextlib.suppress(Exception):
                    candidate.release_locks()
                raise
            self.scheduler = candidate
            logger.info(
                "outbox_scheduler_started queue=%s",
                self._settings.worker_queue_name,
            )
            return True
        except Exception as exc:  # Redis/process failures are retried next poll
            logger.warning(
                "outbox_scheduler_supervision_failed error_type=%s",
                type(exc).__name__,
            )
            return False

    def stop(self) -> None:
        stop_scheduler(self.scheduler)
        self.scheduler = None
        if self._owns_connection:
            self._connection.close()


def start_scheduler(connection: Redis | None = None) -> RQScheduler | None:
    """Start one uniquely identified scheduler candidate, if elected."""

    supervisor = SchedulerSupervisor(connection)
    supervisor.ensure()
    return supervisor.scheduler


def run_outbox_recovery_loop(
    stop_event: threading.Event,
    *,
    service: WebhookIngestionService | None = None,
    scheduler_supervisor: SchedulerSupervisor | None = None,
    poll_interval_seconds: float | None = None,
    batch_size: int | None = None,
    wait_func: Callable[[float], bool] | None = None,
) -> None:
    """Poll PostgreSQL for due outbox rows until ``stop_event`` is set."""

    settings = get_settings()
    interval = (
        settings.webhook_outbox_poll_interval_seconds
        if poll_interval_seconds is None
        else poll_interval_seconds
    )
    batch = settings.webhook_outbox_batch_size if batch_size is None else batch_size
    # Own the service (and therefore its counter client) when none is supplied,
    # so it can be cleaned up when the loop exits. An externally supplied
    # service is not closed here.
    owns_service = service is None
    ingestion_service = service or WebhookIngestionService()
    wait = wait_func or stop_event.wait

    try:
        while not stop_event.is_set():
            try:
                if scheduler_supervisor is not None:
                    scheduler_supervisor.ensure()
                counts = ingestion_service.drain_pending_outbox(limit=batch)
                logger.info(
                    "outbox_recovery attempted=%s queued=%s failed=%s dead_letter=%s",
                    counts.get("attempted", 0),
                    counts.get("queued", 0),
                    counts.get("failed", 0),
                    counts.get("dead_letter", 0),
                )
            except Exception as exc:  # keep recovery alive through transient outages
                logger.warning(
                    "outbox_recovery_failed error_type=%s",
                    type(exc).__name__,
                )
            wait(max(0.0, interval))
    finally:
        if owns_service:
            ingestion_service.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    connection = Redis.from_url(settings.redis_url, socket_connect_timeout=2)
    supervisor = SchedulerSupervisor(connection)
    recovery_thread: threading.Thread | None = None
    shutdown_incomplete = False
    try:
        # Elect/start the scheduler before any thread exists. Its process is
        # spawned (never forked), and the recovery loop supervises it from
        # this point onward. Interval retries therefore have a promoter.
        supervisor.ensure()
        stop_event = threading.Event()
        recovery_thread = threading.Thread(
            target=run_outbox_recovery_loop,
            args=(stop_event,),
            kwargs={"scheduler_supervisor": supervisor},
            name="ciq-outbox-recovery",
            daemon=True,
        )
        recovery_thread.start()
        try:
            build_worker(connection).work(with_scheduler=False)
        finally:
            stop_event.set()
            recovery_thread.join(
                timeout=max(1.0, settings.webhook_outbox_poll_interval_seconds + 1)
            )
            if recovery_thread.is_alive():
                shutdown_incomplete = True
                logger.error(
                    "worker_shutdown_incomplete component=recovery_thread still_alive=True",
                    extra={"worker": "ciq-workflow-ingestion"},
                )
    finally:
        # Scheduler cleanup and the Redis connection must finish before any
        # successful-shutdown signal. If either raises, the completion log
        # below is never reached.
        supervisor.stop()
        connection.close()
        if shutdown_incomplete:
            raise RuntimeError(
                "worker shutdown incomplete: recovery thread still alive after join timeout"
            )
        logger.info(
            "worker_shutdown_complete",
            extra={"worker": "ciq-workflow-ingestion"},
        )


if __name__ == "__main__":
    main()
