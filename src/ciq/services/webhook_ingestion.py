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
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError

from ciq.config import get_settings
from ciq.domain.types import IngestionState, is_valid_transition, now_utc
from ciq.integrations.github.workflow_run import WorkflowRunCompletedEvent
from ciq.persistence.uow import unit_of_work
from ciq.services.observability import IngestionCounters, get_ingestion_counters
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
class _DispatchClaim:
    workspace_id: UUID
    outbox_id: UUID
    workflow_run_id: UUID
    lease_token: UUID
    attempts: int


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

    def __init__(
        self,
        dispatcher: WorkflowRunDispatcher | None = None,
        counters: IngestionCounters | None = None,
    ) -> None:
        self._dispatcher = dispatcher
        self._settings = get_settings()
        self._owns_counters = counters is None
        self._counters = counters if counters is not None else get_ingestion_counters()
        self._closed = False

    @property
    def counters(self) -> IngestionCounters:
        """Return the counter instance used by this service."""
        return self._counters

    def close(self) -> None:
        """Close the counter instance this service owns, if any.

        Externally supplied counter instances are never closed here.
        Safe to call multiple times.
        """

        if self._closed:
            return
        self._closed = True
        if self._owns_counters:
            self._counters.close()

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
            status="received",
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
            outcome="accepted",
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

    def _mark_linked_dead_letter(
        self,
        uow,
        outbox,
        *,
        error_code: str,
        run=None,
        delivery=None,
    ) -> None:
        """Transition outbox/run/delivery consistently. Caller holds locks."""

        if run is None:
            run = uow.workflow_runs.get_by_id_for_update(
                workspace_id=outbox.workspace_id, run_id=outbox.workflow_run_id
            )
        if delivery is None:
            delivery = uow.webhook_deliveries.get_by_id_for_update(
                workspace_id=outbox.workspace_id,
                delivery_pk=outbox.webhook_delivery_id,
            )
        if run is not None:
            current = IngestionState(run.ingestion_status)
            if current is IngestionState.RECEIVED:
                uow.workflow_runs.update_ingestion_status(run, str(IngestionState.QUEUED))
                current = IngestionState.QUEUED
            if current in {IngestionState.QUEUED, IngestionState.FETCHING_METADATA}:
                uow.workflow_runs.update_ingestion_status(run, str(IngestionState.FAILED))
        if delivery is not None:
            uow.webhook_deliveries.update_status(
                delivery, status="dead_letter", error_code=_safe_error_code(error_code)
            )
        uow.ingestion_outbox.mark_dead_letter(outbox, error_code=_safe_error_code(error_code))

    def _claim_dispatches(
        self,
        *,
        workspace_id: UUID | None = None,
        outbox_id: UUID | None = None,
        limit: int = 50,
    ) -> tuple[list[_DispatchClaim], int]:
        """Durably claim due rows; no Redis I/O happens while locks are held."""

        now = datetime.now(UTC)
        lease_expires_at = now + timedelta(
            seconds=max(1, self._settings.webhook_dispatch_lease_seconds)
        )
        max_attempts = max(1, self._settings.webhook_dispatch_max_attempts)
        claims: list[_DispatchClaim] = []
        dead_lettered = 0
        with unit_of_work() as uow:
            rows = uow.ingestion_outbox.list_due_for_update(
                now=now,
                limit=limit,
                workspace_id=workspace_id,
                outbox_id=outbox_id,
            )
            for row in rows:
                if row.dispatch_attempts >= max_attempts:
                    self._mark_linked_dead_letter(uow, row, error_code="DISPATCH_EXHAUSTED")
                    dead_lettered += 1
                    continue
                token = uuid4()
                row.status = "dispatching"
                row.dispatch_attempts += 1
                row.dispatch_lease_token = token
                row.dispatch_lease_expires_at = lease_expires_at
                row.updated_at = now_utc()
                uow.session.add(row)
                claims.append(
                    _DispatchClaim(
                        workspace_id=row.workspace_id,
                        outbox_id=row.id,
                        workflow_run_id=row.workflow_run_id,
                        lease_token=token,
                        attempts=row.dispatch_attempts,
                    )
                )
            uow.session.flush()
        # Counter increments after DB transaction commits so a rollback cannot
        # leave counters inconsistent with persisted state.
        for _ in range(dead_lettered):
            self._counters.increment_dead_letter()
        return claims, dead_lettered

    def dispatch_outbox(self, *, workspace_id: UUID, outbox_id: UUID) -> bool:
        """Claim and dispatch one outbox row if it is due and unclaimed."""

        claims, _dead_lettered = self._claim_dispatches(
            workspace_id=workspace_id, outbox_id=outbox_id, limit=1
        )
        if not claims:
            with unit_of_work() as uow:
                row = uow.ingestion_outbox.get_by_id(workspace_id=workspace_id, outbox_id=outbox_id)
                if row is not None and row.status in {"queued", "processing"}:
                    return True
            _log_outcome("dispatch_not_claimable")
            return False
        return self._dispatch_claim(claims[0])

    def _dispatch_claim(self, claim: _DispatchClaim) -> bool:
        dispatcher = self._get_dispatcher()
        try:
            job_id: str | None = None
            inspect_job = getattr(dispatcher, "inspect_workflow_run_job", None)
            if callable(inspect_job):
                inspection = inspect_job(
                    workspace_id=claim.workspace_id,
                    workflow_run_id=claim.workflow_run_id,
                )
                if inspection.classification in {"usable", "finished"}:
                    job_id = inspection.job_id
            else:
                find_existing = getattr(dispatcher, "find_existing_workflow_run_job", None)
                if callable(find_existing):
                    job_id = find_existing(
                        workspace_id=claim.workspace_id,
                        workflow_run_id=claim.workflow_run_id,
                    )
            if job_id is None:
                job_id = dispatcher.enqueue_workflow_run(
                    workspace_id=claim.workspace_id,
                    workflow_run_id=claim.workflow_run_id,
                )
        except Exception as exc:  # queue errors are sanitized below
            code = exc.code if isinstance(exc, QueueDispatchError) else "QUEUE_UNAVAILABLE"
            safe_code = _safe_error_code(code)
            self._record_dispatch_failure(
                claim,
                error_code=safe_code,
                force_dead_letter=safe_code in {"JOB_ID_CONFLICT", "JOB_UNSUPPORTED_STATE"},
            )
            _log_outcome("dispatch_failed", workflow_run_id=claim.workflow_run_id)
            return False

        accepted = self._record_dispatch_success(claim, job_id=job_id)
        # Increment queued after successful dispatch acknowledgement, whether
        # the dispatch came from the immediate webhook path or the recovery
        # loop. Only count when the DB transaction actually acknowledged the
        # dispatch (not when it was stale or already queued).
        if accepted:
            self._counters.increment_queued()
        _log_outcome(
            "dispatch_queued" if accepted else "dispatch_ack_stale",
            workflow_run_id=claim.workflow_run_id,
        )
        return accepted

    def _record_dispatch_success(self, claim: _DispatchClaim, *, job_id: str) -> bool:
        with unit_of_work() as uow:
            row = uow.ingestion_outbox.get_by_id_for_update(
                workspace_id=claim.workspace_id, outbox_id=claim.outbox_id
            )
            if row is None:
                return False
            if row.status in {"queued", "processing"}:
                return True
            if row.status != "dispatching" or row.dispatch_lease_token != claim.lease_token:
                return False

            run = uow.workflow_runs.get_by_id_for_update(
                workspace_id=claim.workspace_id, run_id=claim.workflow_run_id
            )
            delivery = uow.webhook_deliveries.get_by_id_for_update(
                workspace_id=claim.workspace_id,
                delivery_pk=row.webhook_delivery_id,
            )
            if run is None or delivery is None:
                return False
            current = IngestionState(run.ingestion_status)
            if current is IngestionState.FETCHING_METADATA:
                row.status = "processing"
                row.dispatch_lease_token = None
                row.dispatch_lease_expires_at = None
                row.updated_at = now_utc()
                uow.session.add(row)
                uow.session.flush()
                return True
            if current is IngestionState.RECEIVED:
                uow.workflow_runs.update_ingestion_status(run, str(IngestionState.QUEUED))
            elif current is not IngestionState.QUEUED:
                return False
            if delivery.status == "received":
                uow.webhook_deliveries.update_status(delivery, status="queued")
            uow.ingestion_outbox.mark_queued(row, job_id=job_id, attempts=claim.attempts)
            return True

    def _record_dispatch_failure(
        self,
        claim: _DispatchClaim,
        *,
        error_code: str,
        force_dead_letter: bool = False,
    ) -> None:
        safe_code = _safe_error_code(error_code)
        dead_letter = force_dead_letter or claim.attempts >= max(
            1, self._settings.webhook_dispatch_max_attempts
        )
        delay = min(
            self._settings.webhook_dispatch_retry_base_seconds * (2 ** max(0, claim.attempts - 1)),
            self._settings.webhook_dispatch_retry_max_seconds,
        )
        next_attempt = datetime.now(UTC) + timedelta(seconds=delay + secrets.randbelow(1000) / 1000)
        increment_dead_letter = False
        increment_retrying = False
        with unit_of_work() as uow:
            row = uow.ingestion_outbox.get_by_id_for_update(
                workspace_id=claim.workspace_id, outbox_id=claim.outbox_id
            )
            if row is None:
                return
            if row.status == "processing":
                _log_outcome(
                    "dispatch_failure_after_worker_claim",
                    workflow_run_id=claim.workflow_run_id,
                )
                return
            if row.status != "dispatching" or row.dispatch_lease_token != claim.lease_token:
                _log_outcome(
                    "dispatch_failure_stale_lease",
                    workflow_run_id=claim.workflow_run_id,
                )
                return

            run = uow.workflow_runs.get_by_id_for_update(
                workspace_id=claim.workspace_id, run_id=claim.workflow_run_id
            )
            delivery = uow.webhook_deliveries.get_by_id_for_update(
                workspace_id=claim.workspace_id,
                delivery_pk=row.webhook_delivery_id,
            )
            if run is not None and IngestionState(run.ingestion_status) is (
                IngestionState.FETCHING_METADATA
            ):
                _log_outcome(
                    "dispatch_failure_after_worker_claim",
                    workflow_run_id=claim.workflow_run_id,
                )
                return

            if dead_letter:
                self._mark_linked_dead_letter(
                    uow,
                    row,
                    error_code=safe_code,
                    run=run,
                    delivery=delivery,
                )
                increment_dead_letter = True
            else:
                uow.ingestion_outbox.mark_dispatch_failed(
                    row,
                    attempts=claim.attempts,
                    error_code=safe_code,
                    next_attempt_at=next_attempt,
                    dead_letter=False,
                )
                increment_retrying = True
        # Counter increments happen after the DB transaction commits so that
        # a rollback cannot leave counters inconsistent with persisted state.
        # Redis and PostgreSQL cannot share a transaction, so counters remain
        # best-effort approximations.
        if increment_dead_letter:
            self._counters.increment_dead_letter()
        elif increment_retrying:
            self._counters.increment_retrying()
        _log_outcome(
            "dispatch_dead_letter" if dead_letter else "dispatch_pending",
            workflow_run_id=claim.workflow_run_id,
        )

    def _claim_reconciliations(self, *, limit: int = 50) -> list[_DispatchClaim]:
        now = datetime.now(UTC)
        lease_expires_at = now + timedelta(
            seconds=max(1, self._settings.webhook_dispatch_lease_seconds)
        )
        claims: list[_DispatchClaim] = []
        with unit_of_work() as uow:
            rows = uow.ingestion_outbox.list_queued_for_update(now=now, limit=limit)
            for row in rows:
                token = uuid4()
                row.dispatch_lease_token = token
                row.dispatch_lease_expires_at = lease_expires_at
                row.updated_at = now_utc()
                uow.session.add(row)
                claims.append(
                    _DispatchClaim(
                        workspace_id=row.workspace_id,
                        outbox_id=row.id,
                        workflow_run_id=row.workflow_run_id,
                        lease_token=token,
                        attempts=row.dispatch_attempts,
                    )
                )
            uow.session.flush()
        return claims

    def _acknowledge_reconciliation(
        self,
        claim: _DispatchClaim,
        classification: str,
    ) -> tuple[str, _DispatchClaim | None]:
        """Apply one inspection result; return outcome and any redispatch claim.

        Counter increments for dead_letter outcomes happen after the DB
        transaction commits so that a rollback cannot leave counters
        inconsistent with persisted state. Dead-letter branches record the
        intended outcome inside the transaction and fall through to the
        post-commit increment rather than returning early.
        """

        increment_dead_letter = False
        outcome: str = "stale"
        redispatch: _DispatchClaim | None = None

        with unit_of_work() as uow:
            row = uow.ingestion_outbox.get_by_id_for_update(
                workspace_id=claim.workspace_id, outbox_id=claim.outbox_id
            )
            if (
                row is None
                or row.status != "queued"
                or row.dispatch_lease_token != claim.lease_token
            ):
                return "stale", None

            run = uow.workflow_runs.get_by_id_for_update(
                workspace_id=claim.workspace_id, run_id=claim.workflow_run_id
            )
            delivery = uow.webhook_deliveries.get_by_id_for_update(
                workspace_id=claim.workspace_id,
                delivery_pk=row.webhook_delivery_id,
            )
            if run is None or delivery is None:
                return "stale", None

            current = IngestionState(run.ingestion_status)
            if current is IngestionState.FETCHING_METADATA:
                row.status = "processing"
                row.dispatch_lease_token = None
                row.dispatch_lease_expires_at = None
                row.updated_at = now_utc()
                uow.session.add(row)
                uow.session.flush()
                return "already_claimed", None
            if current is IngestionState.FAILED:
                self._mark_linked_dead_letter(
                    uow, row, error_code="JOB_FAILED", run=run, delivery=delivery
                )
                increment_dead_letter = True
                outcome = "dead_letter"
            elif current is not IngestionState.QUEUED:
                return "stale", None

            if not increment_dead_letter:
                if classification == "scheduled_unpromoted":
                    delay = min(
                        self._settings.webhook_dispatch_retry_base_seconds
                        * (2 ** max(0, claim.attempts - 1)),
                        self._settings.webhook_dispatch_retry_max_seconds,
                    )
                    row.dispatch_lease_expires_at = datetime.now(UTC) + timedelta(
                        seconds=delay + secrets.randbelow(1000) / 1000
                    )
                    row.last_error_code = "SCHEDULER_UNAVAILABLE"
                    row.updated_at = now_utc()
                    uow.session.add(row)
                    uow.session.flush()
                    outcome = "unavailable"

                elif classification == "usable":
                    row.dispatch_lease_token = None
                    row.dispatch_lease_expires_at = None
                    row.updated_at = now_utc()
                    uow.session.add(row)
                    uow.session.flush()
                    outcome = "usable"

                elif classification in {"missing", "created"}:
                    if claim.attempts >= max(1, self._settings.webhook_dispatch_max_attempts):
                        self._mark_linked_dead_letter(
                            uow,
                            row,
                            error_code="DISPATCH_EXHAUSTED",
                            run=run,
                            delivery=delivery,
                        )
                        increment_dead_letter = True
                        outcome = "dead_letter"
                    else:
                        attempts = claim.attempts + 1
                        row.status = "dispatching"
                        row.job_id = None
                        row.dispatch_attempts = attempts
                        row.dispatch_lease_expires_at = datetime.now(UTC) + timedelta(
                            seconds=max(1, self._settings.webhook_dispatch_lease_seconds)
                        )
                        row.updated_at = now_utc()
                        uow.session.add(row)
                        uow.session.flush()
                        outcome = "requeued"
                        redispatch = _DispatchClaim(
                            workspace_id=claim.workspace_id,
                            outbox_id=claim.outbox_id,
                            workflow_run_id=claim.workflow_run_id,
                            lease_token=claim.lease_token,
                            attempts=attempts,
                        )

                else:
                    error_by_classification = {
                        "finished": "JOB_FINISHED_UNCLAIMED",
                        "failed": "JOB_FAILED",
                        "stopped": "JOB_STOPPED",
                        "canceled": "JOB_CANCELED",
                        "unsupported": "JOB_UNSUPPORTED_STATE",
                    }
                    error_code = error_by_classification.get(classification)
                    if error_code is not None:
                        self._mark_linked_dead_letter(
                            uow, row, error_code=error_code, run=run, delivery=delivery
                        )
                        increment_dead_letter = True
                        outcome = "dead_letter"

        # Counter increments after DB transaction commit
        if increment_dead_letter:
            self._counters.increment_dead_letter()

        return outcome, redispatch

    def _acknowledge_reconciliation_unavailable(self, claim: _DispatchClaim) -> str:
        delay = min(
            self._settings.webhook_dispatch_retry_base_seconds * (2 ** max(0, claim.attempts - 1)),
            self._settings.webhook_dispatch_retry_max_seconds,
        )
        with unit_of_work() as uow:
            row = uow.ingestion_outbox.get_by_id_for_update(
                workspace_id=claim.workspace_id, outbox_id=claim.outbox_id
            )
            if (
                row is None
                or row.status != "queued"
                or row.dispatch_lease_token != claim.lease_token
            ):
                return "stale"
            row.dispatch_lease_expires_at = datetime.now(UTC) + timedelta(
                seconds=delay + secrets.randbelow(1000) / 1000
            )
            row.last_error_code = "QUEUE_UNAVAILABLE"
            row.updated_at = now_utc()
            uow.session.add(row)
            uow.session.flush()
            return "unavailable"

    def reconcile_queued_outbox(self, *, limit: int = 50) -> dict[str, int]:
        """Reconcile queued rows against their deterministic RQ jobs."""

        claims = self._claim_reconciliations(limit=limit)
        counts = {
            "inspected": 0,
            "usable": 0,
            "requeued": 0,
            "dispatched_queued": 0,
            "dispatched_failed": 0,
            "dead_letter": 0,
            "unavailable": 0,
            "stale": 0,
        }
        dispatcher = self._get_dispatcher()
        inspect_job = getattr(dispatcher, "inspect_workflow_run_job", None)
        for claim in claims:
            counts["inspected"] += 1
            try:
                if not callable(inspect_job):
                    raise QueueDispatchError("Queue job inspection is unavailable")
                inspection = inspect_job(
                    workspace_id=claim.workspace_id,
                    workflow_run_id=claim.workflow_run_id,
                )
            except QueueDispatchError as exc:
                if exc.code == "JOB_ID_CONFLICT":
                    increment_dead_letter = False
                    with unit_of_work() as uow:
                        row = uow.ingestion_outbox.get_by_id_for_update(
                            workspace_id=claim.workspace_id,
                            outbox_id=claim.outbox_id,
                        )
                        if row is not None and row.dispatch_lease_token == claim.lease_token:
                            self._mark_linked_dead_letter(uow, row, error_code="JOB_ID_CONFLICT")
                            increment_dead_letter = True
                    # Counter increment after DB transaction commit
                    if increment_dead_letter:
                        self._counters.increment_dead_letter()
                    counts["dead_letter"] += 1
                else:
                    outcome = self._acknowledge_reconciliation_unavailable(claim)
                    counts[outcome] = counts.get(outcome, 0) + 1
                continue
            except Exception:
                outcome = self._acknowledge_reconciliation_unavailable(claim)
                counts[outcome] = counts.get(outcome, 0) + 1
                continue

            outcome, redispatch = self._acknowledge_reconciliation(claim, inspection.classification)
            if outcome == "usable":
                counts["usable"] += 1
            elif outcome == "dead_letter":
                counts["dead_letter"] += 1
            elif outcome == "requeued" and redispatch is not None:
                counts["requeued"] += 1
                if self._dispatch_claim(redispatch):
                    counts["dispatched_queued"] += 1
                else:
                    counts["dispatched_failed"] += 1
            else:
                counts["stale"] += 1
        _log_outcome("reconciliation_drained")
        return counts

    def drain_pending_outbox(self, *, limit: int = 50) -> dict[str, int]:
        """Reconcile queued jobs, then claim and dispatch due pending rows."""

        reconciled = self.reconcile_queued_outbox(limit=limit)
        claims, dead_lettered = self._claim_dispatches(limit=limit)
        counts = {
            "attempted": reconciled["requeued"] + len(claims),
            "queued": reconciled["dispatched_queued"],
            "failed": reconciled["dispatched_failed"],
            "dead_letter": reconciled["dead_letter"] + dead_lettered,
            "reconciled_usable": reconciled["usable"],
            "reconciled_unavailable": reconciled["unavailable"],
        }
        for claim in claims:
            if self._dispatch_claim(claim):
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
            # Lock order is outbox → run → delivery across dispatch and worker
            # paths, preventing deadlocks between those transactions.
            outbox = uow.ingestion_outbox.get_by_workflow_run_for_update(
                workspace_id=workspace_uuid, workflow_run_id=run_uuid
            )
            if outbox is None:
                raise LookupError("Workflow ingestion outbox row not found")
            run = uow.workflow_runs.get_by_id_for_update(
                workspace_id=workspace_uuid, run_id=run_uuid
            )
            if run is None:
                raise LookupError("Workflow run not found")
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
        """Mark run/delivery/outbox terminal after bounded worker retries.

        Only increments the dead_letter counter when this invocation causes
        a new terminal transition. A repeated callback for an already
        dead-lettered outbox/delivery/run must not increment again.
        """

        try:
            workspace_uuid = UUID(workspace_id)
            run_uuid = UUID(workflow_run_id)
        except (TypeError, ValueError):
            return

        safe_code = _safe_error_code(error_code)
        increment_dead_letter = False
        with unit_of_work() as uow:
            outbox = uow.ingestion_outbox.get_by_workflow_run_for_update(
                workspace_id=workspace_uuid, workflow_run_id=run_uuid
            )
            run = uow.workflow_runs.get_by_id_for_update(
                workspace_id=workspace_uuid, run_id=run_uuid
            )
            if run is None:
                return
            delivery = None
            if outbox is not None:
                # Only count as a new dead_letter transition if not already
                # dead_lettered. A repeated callback must not double-count.
                if outbox.status != "dead_letter":
                    delivery = uow.webhook_deliveries.get_by_id_for_update(
                        workspace_id=workspace_uuid, delivery_pk=outbox.webhook_delivery_id
                    )
                    self._mark_linked_dead_letter(
                        uow,
                        outbox,
                        error_code=safe_code,
                        run=run,
                        delivery=delivery,
                    )
                    increment_dead_letter = True
            else:
                current = IngestionState(run.ingestion_status)
                if current is IngestionState.FAILED:
                    return
                if current is IngestionState.RECEIVED:
                    uow.workflow_runs.update_ingestion_status(run, str(IngestionState.QUEUED))
                    current = IngestionState.QUEUED
                if current in {
                    IngestionState.QUEUED,
                    IngestionState.FETCHING_METADATA,
                }:
                    uow.workflow_runs.update_ingestion_status(run, str(IngestionState.FAILED))
                    increment_dead_letter = True
                else:
                    return

        # Counter increment after DB transaction commit
        if increment_dead_letter:
            self._counters.increment_dead_letter()

        _log_outcome("worker_dead_letter", workflow_run_id=run_uuid)
