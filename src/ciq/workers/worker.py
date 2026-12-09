"""RQ worker entry point for CIQ workflow ingestion.

Run with:

    uv run python -m ciq.workers.worker

The worker executes only the Phase 3 claim skeleton in
``ciq.workers.tasks``; downstream metadata/log collection is Phase 4.
"""

from __future__ import annotations

import logging

from redis import Redis
from rq import Queue, Worker

from ciq.config import get_settings


def build_worker(connection: Redis | None = None) -> Worker:
    settings = get_settings()
    redis_client = connection or Redis.from_url(settings.redis_url, socket_connect_timeout=2)
    queue = Queue(settings.worker_queue_name, connection=redis_client)
    return Worker([queue], connection=redis_client, name="ciq-workflow-ingestion")


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    worker = build_worker()
    worker.work(with_scheduler=False)


if __name__ == "__main__":
    main()
