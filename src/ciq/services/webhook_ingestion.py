"""Durable workflow-run webhook ingestion service.

The service validates tenant scope, persists the delivery, workflow run and
outbox row in one PostgreSQL transaction, and only then asks Redis/RQ to
dispatch opaque internal identifiers. See ADR-0010 for the outbox semantics.
"""

from __future__ import annotations

import logging
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from ciq.config import get_settings
from ciq.domain.types import IngestionState, is_valid_transition, now_utc
from ciq.integrations.github.workflow_run import WorkflowRunCompletedEvent
from ciq.persistence.uow import unit_of_work
from ciq.workers.queue import (
    QueueDispatchError,
    RedisWorkflowRunDispatcher,
    WorkflowRunDispatcher,
)

logger = logging.getLogger(__name__)

_ERROR_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


class WebhookIngestionUnavailable(RuntimeError):
    """The event could not be durably accepted in PostgreSQL."""


@dataclass(frozen=True)
class WorkflowIngestionReceipt:
    """Outcome of one signed workflow-run delivery."""

    outcome: str  # queued, duplicate, ignored
    reason: str | None = None
    workspace_id: UUID | None = None
    repository_id: UUID | None = None
    workflow_run_id: UUID | None = None
    webhook_delivery_pk: UUID | None = None
    outbox_id: UUID | None = None


def _log_outcome(outcome: str, *, workflow_run_id: UUID | None = None) -> None:
    logger.info(
        "webhook_ingestion outcome=%s workflow_run_id=%s",
        outcome,
        workflow_run_id,
    )


def _safe_error_code(value: str | None) -> str:
    if value and _ERROR_CODE_RE.fullmatch(value):
        return value
    return "WORKER_FAILED"


class WebhookIngestionService:
    """Application service for verified workflow-run webhook deliveries."""

    def __init__(self, dispatcher: WorkflowRunDispatcher | None = None) -> None:
        self._dispatcher = dispatcher
        self._settings = get_settings()

    # -- receipt ---------------------------------------------------------

    def receive_completed(
        self,
        *,
        event: WorkflowRunCompletedEvent,
        delivery_id: str,
        payload_sha256: str,
    ) -> WorkflowIngestionReceipt:
        """Persist a validated completed run and its pending outbox row.

        Concurrent identical deliveries are serialized by locking the scoped
        repository row and by the database unique constraints. A constraint
        race retries the whole transaction, then observes the winning rows.
        """

        if not delivery_id or len(delivery_id) > 255:
            raise ValueError("Invalid GitHub delivery id")

        for _ in range(3):
            try:
                with unit_of_work() as uow:
                    receipt = self._receive_in_transaction(
                        uow,
                        event=event,
                        delivery_id=delivery_id,
                        payload_sha256=payload_sha256,
                    )
                _log_outcome(receipt.outcome, workflow_run_id=receipt.workflow_run_id)
                return receipt
            except IntegrityError:
                continue
        raise WebhookIngestionUnavailable("Workflow webhook could not be persisted safely")

    def _receive_in_transaction(
        self,
        uow,
        *,
        event: WorkflowRunCompletedEvent,
        delivery_id: str,
        payload_sha256: str,
    ) -> WorkflowIngestionReceipt:
        existing_delivery = uow.webhook_deliveries.get_by_delivery_id_any(delivery_id)
        if existing_delivery is not None:
            return self._duplicate_receipt(uow, existing_delivery)

        workspace = uow.workspaces.get_by_installation_id(event.installation_id)
        if workspace is None:
            return WorkflowIngestionReceipt(
                outcome="ignored",
                reason="UNKNOWN_INSTALLATION",
            )

        repository = uow.repositories.get_by_github_id_for_update(
            workspace_id=workspace.id,
            github_repo_id=event.github_repository_id,
        )
        if repository is None:
            return self._ignored_receipt(
                uow,
                workspace_id=workspace.id,
                repository_id=None,
                delivery_id=delivery_id,
                payload_sha256=payload_sha256,
                reason="UNKNOWN_REPOSITORY",
            )

        if workspace.status != "active":
            return self._ignored_receipt(
                uow,
                workspace_id=workspace.id,
                repository_id=repository.id,
                delivery_id=delivery_id,
                payload_sha256=payload_sha256,
                reason="WORKSPACE_INACTIVE",
            )

        if not repository.monitoring_enabled:
            return self._ignored_receipt(
                uow,
                workspace_id=workspace.id,
                repository_id=repository.id,
                delivery_id=delivery_id,
                payload_sha256=payload_sha256,
                reason="MONITORING_DISABLED",
            )

        existing_run = uow.workflow_runs.get_by_github_run(
            workspace_id=workspace.id,
            github_run_id=event.github_run_id,
            run_attempt=event.run_attempt,
        )
        if existing_run is not None:
            delivery, created = uow.webhook_deliveries.create_if_absent(
                workspace_id=workspace.id,
                delivery_id=delivery_id,
                repository_id=repository.id,
                event_name="workflow_run",
                action="completed",
                payload_sha256=payload_sha256,
                status="duplicate",
                error_code="DUPLICATE_RUN",
            )
            if not created:
                return self._duplicate_receipt(uow, delivery)
            outbox = uow.ingestion_outbox.get_by_workflow_run_id(
                workspace_id=workspace.id, workflow_run_id=existing_run.id
            )
            return WorkflowIngestionReceipt(
                outcome="duplicate",
                reason="DUPLICATE_RUN",
                workspace_id=workspace.id,
                repository_id=repository.id,
                workflow_run_id=existing_run.id,
                webhook_delivery_pk=delivery.id,
                outbox_id=outbox.id if outbox else None,
            )

        delivery, created = uow.webhook_deliveries.create_if_absent(
            workspace_id=workspace.id,
            delivery_id=delivery_id,
            repository_id=repository.id,
            event_name="workflow_run",
            action="completed",
            payload_sha256=payload_sha256,
            status="queued",
        )
        if not created:
            return self._duplicate_receipt(uow, delivery)

        run, run_created = uow.workflow_runs.create_if_absent(
            workspace_id=workspace.id,
            repository_id=repository.id,
            github_run_id=event.github_run_id,
            run_attempt=event.run_attempt,
            workflow_id=event.workflow_id,
            workflow_name=event.workflow_name,
            event=event.event_name,
            branch=event.branch,
            head_sha=event.head_sha,
            base_sha=None,
            status=str(event.status),
            conclusion=str(event.conclusion),
            created_at_github=event.created_at,
            updated_at_github=event.updated_at,
            html_url=event.html_url,
            ingestion_status=str(IngestionState.RECEIVED),
        )
        if not run_created:
            uow.webhook_deliveries.update_status(
                delivery, status="duplicate", error_code="DUPLICATE_RUN"
            )
            outbox = uow.ingestion_outbox.get_by_workflow_run_id(
                workspace_id=workspace.id, workflow_run_id=run.id
            )
            return WorkflowIngestionReceipt(
                outcome="duplicate",
                reason="DUPLICATE_RUN",
                workspace_id=workspace.id,
                repository_id=repository.id,
                workflow_run_id=run.id,
                webhook_delivery_pk=delivery.id,
                outbox_id=outbox.id if outbox else None,
            )

        uow.workflow_runs.update_ingestion_status(run, str(IngestionState.QUEUED))
        outbox, outbox_created = uow.ingestion_outbox.create_if_absent(
            workspace_id=workspace.id,
            repository_id=repository.id,
            workflow_run_id=run.id,
            webhook_delivery_id=delivery.id,
        )
        if not outbox_created:  # pragma: no cover - repository lock makes this defensive
            uow.webhook_deliveries.update_status(
                delivery, status="duplicate", error_code="DUPLICATE_RUN"
            )
            return WorkflowIngestionReceipt(
                outcome="duplicate",
                reason="DUPLICATE_RUN",
                workspace_id=workspace.id,
                repository_id=repository.id,
                workflow_run_id=run.id,
                webhook_delivery_pk=delivery.id,
                outbox_id=outbox.id,
            )

        return WorkflowIngestionReceipt(
            outcome="queued",
            workspace_id=workspace.id,
            repository_id=repository.id,
            workflow_run_id=run.id,
            webhook_delivery_pk=delivery.id,
            outbox_id=outbox.id,
        )

    def _ignored_receipt(
        self,
        uow,
        *,
        workspace_id: UUID,
        repository_id: UUID | None,
        delivery_id: str,
        payload_sha256: str,
        reason: str,
    ) -> WorkflowIngestionReceipt:
        delivery, created = uow.webhook_deliveries.create_if_absent(
            workspace_id=workspace_id,
            delivery_id=delivery_id,
            repository_id=repository_id,
            event_name="workflow_run",
            action="completed",
            payload_sha256=payload_sha256,
            status="ignored",
            error_code=reason,
        )
        if not created:
            return self._duplicate_receipt(uow, delivery)
        return WorkflowIngestionReceipt(
            outcome="ignored",
            reason=reason,
            workspace_id=workspace_id,
            repository_id=repository_id,
            webhook_delivery_pk=delivery.id,
        )

    def _duplicate_receipt(self, uow, delivery) -> WorkflowIngestionReceipt:
        outbox = uow.ingestion_outbox.get_by_webhook_delivery_id(
            workspace_id=delivery.workspace_id,
            webhook_delivery_id=delivery.id,
        )
        return WorkflowIngestionReceipt(
            outcome="duplicate",
            reason="DUPLICATE_DELIVERY",
            workspace_id=delivery.workspace_id,
            repository_id=delivery.repository_id,
            workflow_run_id=outbox.workflow_run_id if outbox else None,
            webhook_delivery_pk=delivery.id,
            outbox_id=outbox.id if outbox else None,
        )

    # -- outbox dispatch ---------------------------------------------------

    def _get_dispatcher(self) -> WorkflowRunDispatcher:
        if self._dispatcher is None:
            self._dispatcher = RedisWorkflowRunDispatcher()
        return self._dispatcher

    def dispatch_outbox(self, *, workspace_id: UUID, outbox_id: UUID) -> bool:
        """Attempt one pending outbox row; return True when Redis accepted it."""

        with unit_of_work() as uow:
            row = uow.ingestion_outbox.get_by_id_for_update(
                workspace_id=workspace_id, outbox_id=outbox_id
            )
            if row is None:
                _log_outcome("dispatch_missing")
                return False
            if row.status == "queued":
                _log_outcome("dispatch_already_queued", workflow_run_id=row.workflow_run_id)
                return True
            if row.status != "pending":
                _log_outcome("dispatch_not_pending", workflow_run_id=row.workflow_run_id)
                return False
            attempts = row.dispatch_attempts + 1
            row.dispatch_attempts = attempts
            row.updated_at = now_utc()
            uow.session.add(row)
            uow.session.flush()
            workflow_run_id = row.workflow_run_id

        try:
            job_id = self._get_dispatcher().enqueue_workflow_run(
                workspace_id=workspace_id,
                workflow_run_id=workflow_run_id,
            )
        except Exception as exc:  # queue errors are sanitized below
            code = exc.code if isinstance(exc, QueueDispatchError) else "QUEUE_UNAVAILABLE"
            self._record_dispatch_failure(
                workspace_id=workspace_id,
                outbox_id=outbox_id,
                attempts=attempts,
                error_code=_safe_error_code(code),
            )
            _log_outcome("dispatch_failed", workflow_run_id=workflow_run_id)
            return False

        with unit_of_work() as uow:
            row = uow.ingestion_outbox.get_by_id_for_update(
                workspace_id=workspace_id, outbox_id=outbox_id
            )
            if row is not None and row.status == "pending":
                uow.ingestion_outbox.mark_queued(row, job_id=job_id, attempts=attempts)
        _log_outcome("dispatch_queued", workflow_run_id=workflow_run_id)
        return True

    def _record_dispatch_failure(
        self,
        *,
        workspace_id: UUID,
        outbox_id: UUID,
        attempts: int,
        error_code: str,
    ) -> None:
        dead_letter = attempts >= max(1, self._settings.webhook_dispatch_max_attempts)
        delay = min(
            self._settings.webhook_dispatch_retry_base_seconds * (2 ** max(0, attempts - 1)),
            self._settings.webhook_dispatch_retry_max_seconds,
        )
        next_attempt = datetime.now(UTC) + timedelta(seconds=delay + secrets.randbelow(1000) / 1000)
        with unit_of_work() as uow:
            row = uow.ingestion_outbox.get_by_id_for_update(
                workspace_id=workspace_id, outbox_id=outbox_id
            )
            if row is not None and row.status == "pending":
                uow.ingestion_outbox.mark_dispatch_failed(
                    row,
                    attempts=attempts,
                    error_code=error_code,
                    next_attempt_at=next_attempt,
                    dead_letter=dead_letter,
                )
        if dead_letter:
            _log_outcome("dispatch_dead_letter")

    def drain_pending_outbox(self, *, limit: int = 50) -> dict[str, int]:
        """Dispatch due pending rows; safe to call after Redis recovery."""

        now = datetime.now(UTC)
        with unit_of_work() as uow:
            candidates = [
                (row.workspace_id, row.id)
                for row in uow.ingestion_outbox.list_pending(now=now, limit=limit)
            ]
        counts = {"attempted": 0, "queued": 0, "failed": 0}
        for workspace_id, outbox_id in candidates:
            counts["attempted"] += 1
            if self.dispatch_outbox(workspace_id=workspace_id, outbox_id=outbox_id):
                counts["queued"] += 1
            else:
                counts["failed"] += 1
        _log_outcome("dispatch_drained")
        return counts

    # -- worker claim and terminal failure --------------------------------

    def claim_workflow_run(self, workspace_id: str, workflow_run_id: str) -> str:
        """Claim a queued run for the next ingestion stage, idempotently."""

        try:
            workspace_uuid = UUID(workspace_id)
            run_uuid = UUID(workflow_run_id)
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid workflow ingestion job arguments") from exc

        with unit_of_work() as uow:
            run = uow.workflow_runs.get_by_id_for_update(
                workspace_id=workspace_uuid, run_id=run_uuid
            )
            if run is None:
                raise LookupError("Workflow run not found")
            outbox = uow.ingestion_outbox.get_by_workflow_run_for_update(
                workspace_id=workspace_uuid, workflow_run_id=run_uuid
            )
            if outbox is None:
                raise LookupError("Workflow ingestion outbox row not found")
            delivery = uow.webhook_deliveries.get_by_id_for_update(
                workspace_id=workspace_uuid, delivery_pk=outbox.webhook_delivery_id
            )
            if delivery is None:
                raise LookupError("Workflow webhook delivery not found")

            current = IngestionState(run.ingestion_status)
            if current is IngestionState.FETCHING_METADATA:
                _log_outcome("worker_already_claimed", workflow_run_id=run_uuid)
                return "already_claimed"
            if current is IngestionState.FAILED:
                return "dead_letter"
            if current is not IngestionState.QUEUED or not is_valid_transition(
                current, IngestionState.FETCHING_METADATA
            ):
                raise ValueError("Workflow run is not claimable")

            uow.workflow_runs.update_ingestion_status(run, str(IngestionState.FETCHING_METADATA))
            uow.webhook_deliveries.update_status(delivery, status="processing")
            outbox.status = "processing"
            uow.ingestion_outbox.record_processing_attempt(outbox)

        _log_outcome("worker_claimed", workflow_run_id=run_uuid)
        return "fetching_metadata"

    def mark_workflow_run_dead_letter(
        self, workspace_id: str, workflow_run_id: str, *, error_code: str = "WORKER_FAILED"
    ) -> None:
        """Mark run/delivery/outbox terminal after bounded worker retries."""

        try:
            workspace_uuid = UUID(workspace_id)
            run_uuid = UUID(workflow_run_id)
        except (TypeError, ValueError):
            return

        safe_code = _safe_error_code(error_code)
        with unit_of_work() as uow:
            run = uow.workflow_runs.get_by_id_for_update(
                workspace_id=workspace_uuid, run_id=run_uuid
            )
            if run is None:
                return
            outbox = uow.ingestion_outbox.get_by_workflow_run_for_update(
                workspace_id=workspace_uuid, workflow_run_id=run_uuid
            )
            delivery = None
            if outbox is not None:
                delivery = uow.webhook_deliveries.get_by_id_for_update(
                    workspace_id=workspace_uuid, delivery_pk=outbox.webhook_delivery_id
                )

            current = IngestionState(run.ingestion_status)
            if current is IngestionState.FAILED:
                return
            if current is IngestionState.RECEIVED:
                uow.workflow_runs.update_ingestion_status(run, str(IngestionState.QUEUED))
                current = IngestionState.QUEUED
            if current in {IngestionState.QUEUED, IngestionState.FETCHING_METADATA}:
                uow.workflow_runs.update_ingestion_status(run, str(IngestionState.FAILED))
            else:
                return

            if delivery is not None:
                uow.webhook_deliveries.update_status(
                    delivery, status="dead_letter", error_code=safe_code
                )
            if outbox is not None:
                uow.ingestion_outbox.mark_dead_letter(outbox, error_code=safe_code)

        _log_outcome("worker_dead_letter", workflow_run_id=run_uuid)
