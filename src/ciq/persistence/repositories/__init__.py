"""Scoped repository classes for CIQ Phase 1 persistence.

Each repository owns SQLAlchemy queries for a single entity family. Methods
that access workspace-owned data require explicit `workspace_id` scope
parameters so tenant isolation is enforced at the repository layer, not merely
in callers.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from ciq.persistence.models import (
    AuditEvent,
    Diagnosis,
    DiagnosisEvidence,
    DiagnosisFeedback,
    EvidenceChunk,
    FailureFingerprint,
    Repository,
    RetentionStateModel,
    User,
    WebhookDelivery,
    WorkflowJob,
    WorkflowRun,
    WorkflowStep,
    Workspace,
    WorkspaceMember,
)


class UserRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, user_id: UUID) -> User | None:
        return self._session.get(User, user_id)

    def get_by_github_id(self, github_user_id: int) -> User | None:
        stmt = select(User).where(User.github_user_id == github_user_id)
        return self._session.execute(stmt).scalar_one_or_none()

    def create(
        self,
        *,
        github_user_id: int,
        login: str,
        avatar_url: str | None = None,
    ) -> User:
        user = User(
            github_user_id=github_user_id,
            login=login,
            avatar_url=avatar_url,
        )
        self._session.add(user)
        self._session.flush()
        return user

    def update_last_login(self, user: User) -> None:
        from ciq.domain.types import now_utc

        user.last_login_at = now_utc()
        self._session.add(user)
        self._session.flush()


class WorkspaceRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, workspace_id: UUID) -> Workspace | None:
        return self._session.get(Workspace, workspace_id)

    def get_by_installation_id(self, installation_id: int) -> Workspace | None:
        stmt = select(Workspace).where(Workspace.installation_id == installation_id)
        return self._session.execute(stmt).scalar_one_or_none()

    def create(
        self,
        *,
        installation_id: int,
        account_login: str,
        account_type: str,
        status: str = "active",
    ) -> Workspace:
        workspace = Workspace(
            installation_id=installation_id,
            account_login=account_login,
            account_type=account_type,
            status=status,
        )
        self._session.add(workspace)
        self._session.flush()
        return workspace


class WorkspaceMemberRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add_member(
        self,
        *,
        workspace_id: UUID,
        user_id: UUID,
        role: str,
    ) -> WorkspaceMember:
        member = WorkspaceMember(
            workspace_id=workspace_id,
            user_id=user_id,
            role=role,
        )
        self._session.add(member)
        self._session.flush()
        return member

    def find_by_user_and_workspace(
        self, workspace_id: UUID, user_id: UUID
    ) -> WorkspaceMember | None:
        stmt = select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
        )
        return self._session.execute(stmt).scalar_one_or_none()


class RepositoryRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, *, workspace_id: UUID, repository_id: UUID) -> Repository | None:
        stmt = select(Repository).where(
            Repository.id == repository_id,
            Repository.workspace_id == workspace_id,
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def get_by_github_id(self, *, workspace_id: UUID, github_repo_id: int) -> Repository | None:
        stmt = select(Repository).where(
            Repository.workspace_id == workspace_id,
            Repository.github_repo_id == github_repo_id,
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def create(
        self,
        *,
        workspace_id: UUID,
        github_repo_id: int,
        owner: str,
        name: str,
        full_name: str,
        default_branch: str | None = None,
        private: bool = False,
        monitoring_enabled: bool = False,
    ) -> Repository:
        repo = Repository(
            workspace_id=workspace_id,
            github_repo_id=github_repo_id,
            owner=owner,
            name=name,
            full_name=full_name,
            default_branch=default_branch,
            private=private,
            monitoring_enabled=monitoring_enabled,
        )
        self._session.add(repo)
        self._session.flush()
        return repo


class WebhookDeliveryRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def exists_by_delivery_id(self, delivery_id: str) -> bool:
        """Internal dedup check: returns True if a delivery ID already exists.

        This operation is intentionally unscoped: webhook deduplication happens
        before repository/workspace routing is known. It returns only a boolean
        and never exposes the full tenant-owned record.
        """
        stmt = select(WebhookDelivery.id).where(WebhookDelivery.delivery_id == delivery_id)
        return self._session.execute(stmt).scalar_one_or_none() is not None

    def get_by_delivery_id(self, *, workspace_id: UUID, delivery_id: str) -> WebhookDelivery | None:
        stmt = select(WebhookDelivery).where(
            WebhookDelivery.delivery_id == delivery_id,
            WebhookDelivery.workspace_id == workspace_id,
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def create(
        self,
        *,
        workspace_id: UUID,
        delivery_id: str,
        repository_id: UUID | None,
        event_name: str,
        action: str,
        payload_sha256: str,
        status: str = "received",
        error_code: str | None = None,
        received_at=None,
    ) -> WebhookDelivery:
        from ciq.domain.types import now_utc

        delivery = WebhookDelivery(
            delivery_id=delivery_id,
            workspace_id=workspace_id,
            repository_id=repository_id,
            event_name=event_name,
            action=action,
            payload_sha256=payload_sha256,
            status=status,
            received_at=received_at or now_utc(),
            error_code=error_code,
        )
        self._session.add(delivery)
        self._session.flush()
        return delivery


class WorkflowRunRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, *, workspace_id: UUID, run_id: UUID) -> WorkflowRun | None:
        stmt = select(WorkflowRun).where(
            WorkflowRun.id == run_id,
            WorkflowRun.workspace_id == workspace_id,
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def get_by_github_run(
        self, *, workspace_id: UUID, github_run_id: int, run_attempt: int
    ) -> WorkflowRun | None:
        stmt = select(WorkflowRun).where(
            WorkflowRun.workspace_id == workspace_id,
            WorkflowRun.github_run_id == github_run_id,
            WorkflowRun.run_attempt == run_attempt,
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def create(
        self,
        *,
        workspace_id: UUID,
        repository_id: UUID,
        github_run_id: int,
        run_attempt: int,
        workflow_id: int,
        workflow_name: str,
        event: str,
        branch: str,
        head_sha: str,
        base_sha: str | None,
        status: str,
        conclusion: str | None,
        created_at_github,
        updated_at_github,
        html_url: str,
        ingestion_status: str,
    ) -> WorkflowRun:
        run = WorkflowRun(
            workspace_id=workspace_id,
            repository_id=repository_id,
            github_run_id=github_run_id,
            run_attempt=run_attempt,
            workflow_id=workflow_id,
            workflow_name=workflow_name,
            event=event,
            branch=branch,
            head_sha=head_sha,
            base_sha=base_sha,
            status=status,
            conclusion=conclusion,
            created_at_github=created_at_github,
            updated_at_github=updated_at_github,
            html_url=html_url,
            ingestion_status=ingestion_status,
        )
        self._session.add(run)
        self._session.flush()
        return run

    def list_by_workspace(
        self,
        *,
        workspace_id: UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> list[WorkflowRun]:
        stmt = (
            select(WorkflowRun)
            .where(WorkflowRun.workspace_id == workspace_id)
            .order_by(WorkflowRun.created_at_github.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.execute(stmt).scalars())


class WorkflowJobRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, *, workspace_id: UUID, job_id: UUID) -> WorkflowJob | None:
        stmt = (
            select(WorkflowJob)
            .join(WorkflowRun, WorkflowJob.workflow_run_id == WorkflowRun.id)
            .where(
                WorkflowJob.id == job_id,
                WorkflowRun.workspace_id == workspace_id,
            )
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def create(
        self,
        *,
        workflow_run_id: UUID,
        github_job_id: int,
        name: str,
        runner_name: str | None,
        status: str,
        conclusion: str | None,
        started_at=None,
        completed_at=None,
        failed_step_name: str | None = None,
        log_status: str = "not_downloaded",
    ) -> WorkflowJob:
        job = WorkflowJob(
            workflow_run_id=workflow_run_id,
            github_job_id=github_job_id,
            name=name,
            runner_name=runner_name,
            status=status,
            conclusion=conclusion,
            started_at=started_at,
            completed_at=completed_at,
            failed_step_name=failed_step_name,
            log_status=log_status,
        )
        self._session.add(job)
        self._session.flush()
        return job


class WorkflowStepRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, *, workspace_id: UUID, step_id: UUID) -> WorkflowStep | None:
        stmt = (
            select(WorkflowStep)
            .join(WorkflowJob, WorkflowStep.workflow_job_id == WorkflowJob.id)
            .join(WorkflowRun, WorkflowJob.workflow_run_id == WorkflowRun.id)
            .where(
                WorkflowStep.id == step_id,
                WorkflowRun.workspace_id == workspace_id,
            )
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def create(
        self,
        *,
        workflow_job_id: UUID,
        step_number: int,
        name: str,
        status: str,
        conclusion: str | None,
        started_at=None,
        completed_at=None,
    ) -> WorkflowStep:
        step = WorkflowStep(
            workflow_job_id=workflow_job_id,
            step_number=step_number,
            name=name,
            status=status,
            conclusion=conclusion,
            started_at=started_at,
            completed_at=completed_at,
        )
        self._session.add(step)
        self._session.flush()
        return step


class EvidenceChunkRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, *, workspace_id: UUID, evidence_id: UUID) -> EvidenceChunk | None:
        stmt = select(EvidenceChunk).where(
            EvidenceChunk.id == evidence_id,
            EvidenceChunk.workspace_id == workspace_id,
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def create(
        self,
        *,
        workspace_id: UUID,
        repository_id: UUID,
        workflow_run_id: UUID,
        source_type: str,
        source_ref: str,
        redacted_text: str,
        content_hash: str,
        workflow_job_id: UUID | None = None,
        step_number: int | None = None,
        line_start: int | None = None,
        line_end: int | None = None,
        expires_at=None,
    ) -> EvidenceChunk:
        chunk = EvidenceChunk(
            workspace_id=workspace_id,
            repository_id=repository_id,
            workflow_run_id=workflow_run_id,
            workflow_job_id=workflow_job_id,
            step_number=step_number,
            source_type=source_type,
            source_ref=source_ref,
            line_start=line_start,
            line_end=line_end,
            redacted_text=redacted_text,
            content_hash=content_hash,
            expires_at=expires_at,
        )
        self._session.add(chunk)
        self._session.flush()
        return chunk


class FailureFingerprintRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_signature(
        self,
        *,
        repository_id: UUID,
        workflow_id: int,
        signature_hash: str,
        workspace_id: UUID,
    ) -> FailureFingerprint | None:
        stmt = select(FailureFingerprint).where(
            FailureFingerprint.repository_id == repository_id,
            FailureFingerprint.workflow_id == workflow_id,
            FailureFingerprint.signature_hash == signature_hash,
            FailureFingerprint.repository_id.in_(
                select(Repository.id).where(Repository.workspace_id == workspace_id)
            ),
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def create(
        self,
        *,
        repository_id: UUID,
        workflow_id: int,
        failure_category: str,
        normalized_signature: str,
        signature_hash: str,
    ) -> FailureFingerprint:
        fp = FailureFingerprint(
            repository_id=repository_id,
            workflow_id=workflow_id,
            failure_category=failure_category,
            normalized_signature=normalized_signature,
            signature_hash=signature_hash,
        )
        self._session.add(fp)
        self._session.flush()
        return fp


class DiagnosisRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, *, workspace_id: UUID, diagnosis_id: UUID) -> Diagnosis | None:
        stmt = (
            select(Diagnosis)
            .join(WorkflowRun, Diagnosis.workflow_run_id == WorkflowRun.id)
            .where(
                Diagnosis.id == diagnosis_id,
                WorkflowRun.workspace_id == workspace_id,
            )
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def create(
        self,
        *,
        workspace_id: UUID,
        workflow_run_id: UUID,
        version: int,
        status: str,
        primary_category: str | None,
        support_level: str | None,
        summary: str,
        structured_output_json: dict[str, Any],
        provider: str,
        model: str | None,
        prompt_version: str | None,
        retrieval_config_version: str | None,
        latency_ms: int | None,
        token_usage_json: dict[str, Any] | None,
    ) -> Diagnosis:
        diagnosis = Diagnosis(
            workspace_id=workspace_id,
            workflow_run_id=workflow_run_id,
            version=version,
            status=status,
            primary_category=primary_category,
            support_level=support_level,
            summary=summary,
            structured_output_json=structured_output_json,
            provider=provider,
            model=model,
            prompt_version=prompt_version,
            retrieval_config_version=retrieval_config_version,
            latency_ms=latency_ms,
            token_usage_json=token_usage_json,
        )
        self._session.add(diagnosis)
        self._session.flush()
        return diagnosis


class DiagnosisEvidenceRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_diagnosis(
        self, *, workspace_id: UUID, diagnosis_id: UUID
    ) -> list[DiagnosisEvidence]:
        stmt = select(DiagnosisEvidence).where(
            DiagnosisEvidence.diagnosis_id == diagnosis_id,
            DiagnosisEvidence.workspace_id == workspace_id,
        )
        return list(self._session.execute(stmt).scalars())

    def link(
        self,
        *,
        workspace_id: UUID,
        diagnosis_id: UUID,
        evidence_chunk_id: UUID,
        claim_key: str,
        citation_valid: bool = True,
        validation_note: str | None = None,
    ) -> DiagnosisEvidence:
        link = DiagnosisEvidence(
            workspace_id=workspace_id,
            diagnosis_id=diagnosis_id,
            evidence_chunk_id=evidence_chunk_id,
            claim_key=claim_key,
            citation_valid=citation_valid,
            validation_note=validation_note,
        )
        self._session.add(link)
        self._session.flush()
        return link


class DiagnosisFeedbackRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_diagnosis(
        self, *, workspace_id: UUID, diagnosis_id: UUID
    ) -> list[DiagnosisFeedback]:
        stmt = (
            select(DiagnosisFeedback)
            .join(Diagnosis, DiagnosisFeedback.diagnosis_id == Diagnosis.id)
            .join(WorkflowRun, Diagnosis.workflow_run_id == WorkflowRun.id)
            .where(
                DiagnosisFeedback.diagnosis_id == diagnosis_id,
                WorkflowRun.workspace_id == workspace_id,
            )
        )
        return list(self._session.execute(stmt).scalars())

    def create(
        self,
        *,
        diagnosis_id: UUID,
        user_id: UUID,
        verdict: str,
        corrected_category: str | None = None,
        comment: str | None = None,
    ) -> DiagnosisFeedback:
        feedback = DiagnosisFeedback(
            diagnosis_id=diagnosis_id,
            user_id=user_id,
            verdict=verdict,
            corrected_category=corrected_category,
            comment=comment,
        )
        self._session.add(feedback)
        self._session.flush()
        return feedback


class AuditEventRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_by_workspace(
        self, *, workspace_id: UUID, limit: int = 50, offset: int = 0
    ) -> list[AuditEvent]:
        stmt = (
            select(AuditEvent)
            .where(AuditEvent.workspace_id == workspace_id)
            .order_by(AuditEvent.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.execute(stmt).scalars())

    def record(
        self,
        *,
        workspace_id: UUID,
        actor_user_id: UUID | None,
        event_type: str,
        target_type: str,
        target_id: str | None,
        metadata_json: dict[str, Any] | None = None,
    ) -> AuditEvent:
        event = AuditEvent(
            workspace_id=workspace_id,
            actor_user_id=actor_user_id,
            event_type=event_type,
            target_type=target_type,
            target_id=target_id,
            metadata_json=metadata_json,
        )
        self._session.add(event)
        self._session.flush()
        return event


class RetentionStateRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_workspace(self, workspace_id: UUID) -> RetentionStateModel | None:
        stmt = select(RetentionStateModel).where(RetentionStateModel.workspace_id == workspace_id)
        return self._session.execute(stmt).scalar_one_or_none()

    def set_state(
        self,
        *,
        workspace_id: UUID,
        state: str,
        scheduled_deletion_at=None,
    ) -> RetentionStateModel:
        from ciq.domain.types import now_utc

        existing = self.get_by_workspace(workspace_id)
        if existing:
            existing.state = state
            existing.scheduled_deletion_at = scheduled_deletion_at
            existing.updated_at = now_utc()
            self._session.add(existing)
            self._session.flush()
            return existing

        record = RetentionStateModel(
            workspace_id=workspace_id,
            state=state,
            scheduled_deletion_at=scheduled_deletion_at,
            updated_at=now_utc(),
        )
        self._session.add(record)
        self._session.flush()
        return record
