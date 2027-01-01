"""RQ worker entry points for workflow-run ingestion.

Jobs carry only opaque internal UUID strings. This first Phase 3 slice claims
a durably queued run for the next ingestion stage; log collection belongs to
Phase 4 and is deliberately not performed here.
"""

from __future__ import annotations

import logging
from typing import Any

from ciq.services.webhook_ingestion import WebhookIngestionService

logger = logging.getLogger(__name__)


def process_workflow_run(workspace_id: str, workflow_run_id: str) -> str:
    """Claim a queued workflow run exactly once per ingestion state."""

    if not isinstance(workspace_id, str) or not isinstance(workflow_run_id, str):
        raise ValueError("Invalid workflow ingestion job arguments")
    service = WebhookIngestionService()
    try:
        return service.claim_workflow_run(workspace_id, workflow_run_id)
    finally:
        service.close()


def mark_workflow_run_stopped(job: Any, connection: Any) -> None:
    """RQ stopped callback: a deliberately stopped job is terminal for CIQ."""

    args = getattr(job, "args", ()) or ()
    if len(args) != 2:
        logger.warning("workflow_ingestion_stopped invalid_job_arguments")
        return
    workspace_id, workflow_run_id = args
    if not isinstance(workspace_id, str) or not isinstance(workflow_run_id, str):
        logger.warning("workflow_ingestion_stopped invalid_job_arguments")
        return
    service = WebhookIngestionService()
    try:
        service.mark_workflow_run_dead_letter(
            workspace_id,
            workflow_run_id,
            error_code="JOB_STOPPED",
        )
    finally:
        service.close()


def mark_workflow_run_dead_letter(job: Any, connection: Any, *exc_info: Any) -> None:
    """RQ terminal-failure callback: persist the dead-letter outcome."""

    args = getattr(job, "args", ()) or ()
    if len(args) != 2:
        logger.warning("workflow_ingestion_dead_letter invalid_job_arguments")
        return
    workspace_id, workflow_run_id = args
    if not isinstance(workspace_id, str) or not isinstance(workflow_run_id, str):
        logger.warning("workflow_ingestion_dead_letter invalid_job_arguments")
        return
    if getattr(job, "should_retry", False):
        return
    service = WebhookIngestionService()
    try:
        service.mark_workflow_run_dead_letter(
            workspace_id,
            workflow_run_id,
            error_code="WORKER_FAILED",
        )
    finally:
        service.close()
