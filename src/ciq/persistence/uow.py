"""Unit of Work for CIQ Phase 1 persistence.

Provides explicit transaction boundaries and coordinates all scoped
repositories through a single SQLAlchemy session. Usage::

    with UnitOfWork(session) as uow:
        user = uow.users.create(...)
        workspace = uow.workspaces.create(...)
        # commit happens automatically on exit; rollback on exception.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.orm import Session

from ciq.persistence.database import get_session_factory
from ciq.persistence.repositories import (
    AuditEventRepository,
    DiagnosisEvidenceRepository,
    DiagnosisFeedbackRepository,
    DiagnosisRepository,
    EvidenceChunkRepository,
    FailureFingerprintRepository,
    IngestionOutboxRepository,
    RepositoryRepository,
    RetentionStateRepository,
    UserRepository,
    UserTokenRepository,
    WebhookDeliveryRepository,
    WorkflowJobRepository,
    WorkflowRunRepository,
    WorkflowStepRepository,
    WorkspaceMemberRepository,
    WorkspaceRepository,
)


class UnitOfWork:
    """Coordinate repositories within a single transactional session."""

    def __init__(self, session: Session, *, close_on_exit: bool = False) -> None:
        self._session = session
        self._close_on_exit = close_on_exit
        self.users = UserRepository(session)
        self.user_tokens = UserTokenRepository(session)
        self.workspaces = WorkspaceRepository(session)
        self.workspace_members = WorkspaceMemberRepository(session)
        self.repositories = RepositoryRepository(session)
        self.webhook_deliveries = WebhookDeliveryRepository(session)
        self.ingestion_outbox = IngestionOutboxRepository(session)
        self.workflow_runs = WorkflowRunRepository(session)
        self.workflow_jobs = WorkflowJobRepository(session)
        self.workflow_steps = WorkflowStepRepository(session)
        self.evidence_chunks = EvidenceChunkRepository(session)
        self.failure_fingerprints = FailureFingerprintRepository(session)
        self.diagnoses = DiagnosisRepository(session)
        self.diagnosis_evidence = DiagnosisEvidenceRepository(session)
        self.diagnosis_feedback = DiagnosisFeedbackRepository(session)
        self.audit_events = AuditEventRepository(session)
        self.retention_states = RetentionStateRepository(session)

    def commit(self) -> None:
        """Commit the current transaction."""
        self._session.commit()

    @property
    def session(self) -> Session:
        """The underlying SQLAlchemy session.

        Exposed for the rare cases where a service must attach an ORM
        instance directly (for example after a repository lookup).
        """
        return self._session

    def rollback(self) -> None:
        """Roll back the current transaction."""
        self._session.rollback()

    def flush(self) -> None:
        """Flush pending changes to the database without committing."""
        self._session.flush()

    def close(self) -> None:
        """Close the session."""
        self._session.close()

    def __enter__(self) -> UnitOfWork:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if exc_type is not None:
            self.rollback()
        else:
            self.commit()
        if self._close_on_exit:
            self.close()


@contextmanager
def unit_of_work() -> Iterator[UnitOfWork]:
    """Context manager that yields a Unit of Work with a fresh session.

    Commits on success, rolls back on exception, and closes the session
    either way.
    """

    session = get_session_factory()()
    uow = UnitOfWork(session, close_on_exit=True)
    try:
        yield uow
        uow.commit()
    except Exception:
        uow.rollback()
        raise
    finally:
        uow.close()
