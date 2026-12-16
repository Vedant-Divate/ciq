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
is set. The RQ worker itself remains responsible for job execution, bounded
retries and the terminal dead-letter callback.

Platform model (RQ 3.0.1): Windows uses ``SimpleWorker`` (same-process
execution; no fork, but no process isolation or enforced death-penalty
timeout). POSIX uses ``SpawnWorker`` (fresh interpreter per job via
``posix_spawn``; preserves isolation/timeouts and is safe to start from a
multithreaded supervisor because it never forks the supervisor).
"""

from __future__ import annotations

import contextlib
import logging
import os
import platform
import signal
import threading
from collections.abc import Callable

from redis import Redis
from rq import Queue, SimpleWorker, SpawnWorker, Worker
from rq.scheduler import RQScheduler

from ciq.config import get_settings
from ciq.services.webhook_ingestion import WebhookIngestionService
from ciq.workers.queue import RedisWorkflowRunDispatcher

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


def start_scheduler(connection: Redis | None = None) -> RQScheduler | None:
    """Start the singleton RQ scheduler for the configured queue, if elected.

    This is called before the recovery thread starts, so POSIX scheduler
    process creation never forks a multithreaded supervisor. RQ's Redis lock
    election ensures only one scheduler for the queue promotes scheduled
    retries; other worker processes proceed without a duplicate scheduler.
    """

    settings = get_settings()
    redis_client = connection or Redis.from_url(settings.redis_url, socket_connect_timeout=2)
    queue = Queue(settings.worker_queue_name, connection=redis_client)
    scheduler = RQScheduler(
        [queue],
        connection=redis_client,
        name=RedisWorkflowRunDispatcher.scheduler_name(settings.worker_queue_name),
    )
    scheduler.acquire_locks()
    if not scheduler.acquired_locks:
        logger.info("outbox_scheduler_not_elected queue=%s", settings.worker_queue_name)
        return scheduler
    scheduler.start()
    logger.info("outbox_scheduler_started queue=%s", settings.worker_queue_name)
    return scheduler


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
    else:
        scheduler.stop()


def run_outbox_recovery_loop(
    stop_event: threading.Event,
    *,
    service: WebhookIngestionService | None = None,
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
    ingestion_service = service or WebhookIngestionService()
    wait = wait_func or stop_event.wait

    while not stop_event.is_set():
        try:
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


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    connection = Redis.from_url(settings.redis_url, socket_connect_timeout=2)
    scheduler: RQScheduler | None = None
    try:
        # Start/elect the scheduler before any thread exists. On POSIX its
        # process is forked from a single-threaded parent; on Windows it is
        # spawned. Interval retries therefore always have a promoter.
        try:
            scheduler = start_scheduler(connection)
        except Exception as exc:  # recovery/worker loops surface Redis state
            logger.warning("outbox_scheduler_start_failed error_type=%s", type(exc).__name__)
        stop_event = threading.Event()
        recovery_thread = threading.Thread(
            target=run_outbox_recovery_loop,
            args=(stop_event,),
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
    finally:
        stop_scheduler(scheduler)
        connection.close()


if __name__ == "__main__":
    main()
