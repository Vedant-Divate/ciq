"""Scoped repository classes for CIQ Phase 1 persistence.

Each repository owns SQLAlchemy queries for a single entity family. Methods
that access workspace-owned data require explicit `workspace_id` scope
parameters so tenant isolation is enforced at the repository layer, not merely
in callers.
"""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ciq.persistence.models import (
    AuditEvent,
    Diagnosis,
    DiagnosisEvidence,
    DiagnosisFeedback,
    EvidenceChunk,
    FailureFingerprint,
    IngestionOutbox,
    Repository,
    RetentionStateModel,
    User,
    UserToken,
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


class UserTokenRepository:
    """Repository for encrypted OAuth tokens.

    Only ciphertext is stored. The plaintext access/refresh token never
    reaches the database, a log line or an API response.
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_user(self, *, user_id: UUID, provider: str = "github") -> UserToken | None:
        stmt = select(UserToken).where(
            UserToken.user_id == user_id,
            UserToken.provider == provider,
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def get_for_update(self, *, user_id: UUID, provider: str = "github") -> UserToken | None:
        """Lock the token row so concurrent refreshes cannot reuse a token."""

        stmt = (
            select(UserToken)
            .where(
                UserToken.user_id == user_id,
                UserToken.provider == provider,
            )
            .with_for_update()
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def update_tokens(
        self,
        token: UserToken,
        *,
        access_token_encrypted: str,
        refresh_token_encrypted: str,
        expires_at,
        refresh_token_expires_at=None,
        scopes: str | None = None,
        key_version: str,
    ) -> UserToken:
        """Persist a rotated token pair on an already locked row."""

        from ciq.domain.types import now_utc

        token.access_token_encrypted = access_token_encrypted
        token.refresh_token_encrypted = refresh_token_encrypted
        token.expires_at = expires_at
        token.refresh_token_expires_at = refresh_token_expires_at
        token.scopes = scopes
        token.key_version = key_version
        token.updated_at = now_utc()
        self._session.add(token)
        self._session.flush()
        return token

    def upsert(
        self,
        *,
        user_id: UUID,
        provider: str,
        access_token_encrypted: str,
        refresh_token_encrypted: str | None,
        expires_at=None,
        refresh_token_expires_at=None,
        scopes: str | None = None,
        key_version: str = "v1",
    ) -> UserToken:
        from ciq.domain.types import now_utc

        token = self.get_by_user(user_id=user_id, provider=provider)
        now = now_utc()
        if token is None:
            token = UserToken(
                user_id=user_id,
                provider=provider,
                access_token_encrypted=access_token_encrypted,
                refresh_token_encrypted=refresh_token_encrypted,
                expires_at=expires_at,
                refresh_token_expires_at=refresh_token_expires_at,
                scopes=scopes,
                key_version=key_version,
            )
        else:
            token.access_token_encrypted = access_token_encrypted
            token.refresh_token_encrypted = refresh_token_encrypted
            token.expires_at = expires_at
            token.refresh_token_expires_at = refresh_token_expires_at
            token.scopes = scopes
            token.key_version = key_version
            token.updated_at = now
        self._session.add(token)
        self._session.flush()
        return token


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

    def list_for_user(self, user_id: UUID) -> list[Workspace]:
        """List workspaces the user is an active member of."""

        stmt = (
            select(Workspace)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(
                WorkspaceMember.user_id == user_id,
                WorkspaceMember.revoked_at.is_(None),
            )
            .order_by(Workspace.created_at)
        )
        return list(self._session.execute(stmt).scalars())

    def update_status(
        self,
        *,
        workspace_id: UUID,
        status: str,
        uninstalled_at=None,
    ) -> Workspace:
        """Update the integration status of a workspace."""

        workspace = self.get_by_id(workspace_id)
        if workspace is None:
            raise LookupError(f"Workspace {workspace_id} not found")
        workspace.status = status
        workspace.uninstalled_at = uninstalled_at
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

    def list_for_user(self, user_id: UUID) -> list[WorkspaceMember]:
        """List active memberships of a user across all workspaces."""

        stmt = select(WorkspaceMember).where(
            WorkspaceMember.user_id == user_id,
            WorkspaceMember.revoked_at.is_(None),
        )
        return list(self._session.execute(stmt).scalars())

    def list_for_workspace(self, workspace_id: UUID) -> list[WorkspaceMember]:
        stmt = select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id)
        return list(self._session.execute(stmt).scalars())

    def revoke(self, *, workspace_id: UUID, user_id: UUID, revoked_at=None) -> bool:
        """Revoke one membership. Returns True when a row was updated."""

        from ciq.domain.types import now_utc

        member = self.find_by_user_and_workspace(workspace_id, user_id)
        if member is None:
            return False
        member.revoked_at = revoked_at or now_utc()
        self._session.add(member)
        self._session.flush()
        return True

    def revoke_all_for_workspace(self, *, workspace_id: UUID, revoked_at=None) -> int:
        """Revoke every membership of a workspace. Returns the number revoked."""

        from ciq.domain.types import now_utc

        members = [
            member for member in self.list_for_workspace(workspace_id) if member.revoked_at is None
        ]
        timestamp = revoked_at or now_utc()
        for member in members:
            member.revoked_at = timestamp
            self._session.add(member)
        self._session.flush()
        return len(members)


class RepositoryRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, *, workspace_id: UUID, repository_id: UUID) -> Repository | None:
        stmt = select(Repository).where(
            Repository.id == repository_id,
            Repository.workspace_id == workspace_id,
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def get_by_id_for_update(self, *, workspace_id: UUID, repository_id: UUID) -> Repository | None:
        """Lock one scoped repository row to serialize webhook receipts."""

        stmt = (
            select(Repository)
            .where(
                Repository.id == repository_id,
                Repository.workspace_id == workspace_id,
            )
            .with_for_update()
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def get_by_github_id(self, *, workspace_id: UUID, github_repo_id: int) -> Repository | None:
        stmt = select(Repository).where(
            Repository.workspace_id == workspace_id,
            Repository.github_repo_id == github_repo_id,
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def get_by_github_id_for_update(
        self, *, workspace_id: UUID, github_repo_id: int
    ) -> Repository | None:
        stmt = (
            select(Repository)
            .where(
                Repository.workspace_id == workspace_id,
                Repository.github_repo_id == github_repo_id,
            )
            .with_for_update()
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

    def list_by_workspace(self, workspace_id: UUID) -> list[Repository]:
        stmt = (
            select(Repository)
            .where(Repository.workspace_id == workspace_id)
            .order_by(Repository.full_name)
        )
        return list(self._session.execute(stmt).scalars())

    def upsert_from_github(
        self,
        *,
        workspace_id: UUID,
        github_repo_id: int,
        owner: str,
        name: str,
        full_name: str,
        default_branch: str | None = None,
        private: bool = False,
    ) -> tuple[Repository, bool]:
        """Insert or refresh a repository from GitHub metadata.

        Returns ``(repository, created)``. Existing rows keep their
        ``monitoring_enabled`` flag: a sync must never silently enable or
        disable monitoring for the user.
        """
        from ciq.domain.types import now_utc

        repo = self.get_by_github_id(workspace_id=workspace_id, github_repo_id=github_repo_id)
        if repo is None:
            repo = self.create(
                workspace_id=workspace_id,
                github_repo_id=github_repo_id,
                owner=owner,
                name=name,
                full_name=full_name,
                default_branch=default_branch,
                private=private,
            )
            created = True
        else:
            repo.owner = owner
            repo.name = name
            repo.full_name = full_name
            repo.default_branch = default_branch
            repo.private = private
            repo.last_seen_at = now_utc()
            self._session.add(repo)
            self._session.flush()
            created = False
        return repo, created

    def set_monitoring(
        self,
        *,
        workspace_id: UUID,
        repository_id: UUID,
        monitoring_enabled: bool,
    ) -> Repository | None:
        repo = self.get_by_id(workspace_id=workspace_id, repository_id=repository_id)
        if repo is None:
            return None
        repo.monitoring_enabled = monitoring_enabled
        self._session.add(repo)
        self._session.flush()
        return repo

    def disable_monitoring_except(
        self,
        *,
        workspace_id: UUID,
        github_repo_ids: set[int],
    ) -> int:
        """Disable monitoring for repositories that are no longer installed.

        Rows are never deleted here: the repository record stays for audit and
        retention purposes, only the monitoring flag is cleared.
        """
        repos = self.list_by_workspace(workspace_id)
        changed = 0
        for repo in repos:
            if repo.github_repo_id in github_repo_ids:
                continue
            if repo.monitoring_enabled:
                repo.monitoring_enabled = False
                self._session.add(repo)
                changed += 1
        if changed:
            self._session.flush()
        return changed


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

    def get_by_delivery_id_any(self, delivery_id: str) -> WebhookDelivery | None:
        """Return a delivery for internal dedup only.

        Deduplication is globally unique in GitHub, so this lookup is used
        before tenant routing to decide whether work already exists. Callers
        must not expose this row through a tenant-scoped API.
        """

        stmt = select(WebhookDelivery).where(WebhookDelivery.delivery_id == delivery_id)
        return self._session.execute(stmt).scalar_one_or_none()

    def get_by_id_for_update(
        self, *, workspace_id: UUID, delivery_pk: UUID
    ) -> WebhookDelivery | None:
        stmt = (
            select(WebhookDelivery)
            .where(
                WebhookDelivery.id == delivery_pk,
                WebhookDelivery.workspace_id == workspace_id,
            )
            .with_for_update()
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def create_if_absent(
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
    ) -> tuple[WebhookDelivery, bool]:
        """Insert a delivery without raising on a concurrent duplicate."""

        from ciq.domain.types import now_utc

        inserted_id = self._session.execute(
            insert(WebhookDelivery)
            .values(
                id=uuid.uuid4(),
                delivery_id=delivery_id,
                workspace_id=workspace_id,
                repository_id=repository_id,
                event_name=event_name,
                action=action,
                payload_sha256=payload_sha256,
                status=status,
                processed_at=None,
                received_at=received_at or now_utc(),
                error_code=error_code,
            )
            .on_conflict_do_nothing(index_elements=["delivery_id"])
            .returning(WebhookDelivery.id)
        ).scalar_one_or_none()
        if inserted_id is None:
            existing = self.get_by_delivery_id_any(delivery_id)
            if existing is None:  # pragma: no cover - constraint race guard
                raise RuntimeError("Webhook delivery insert conflicted without a row")
            return existing, False
        row = self._session.get(WebhookDelivery, inserted_id)
        if row is None:  # pragma: no cover - same transaction guard
            raise RuntimeError("Inserted webhook delivery could not be reloaded")
        return row, True

    def update_status(
        self,
        delivery: WebhookDelivery,
        *,
        status: str,
        error_code: str | None = None,
        processed_at=None,
    ) -> WebhookDelivery:
        from ciq.domain.types import now_utc

        delivery.status = status
        delivery.error_code = error_code
        if processed_at is not None:
            delivery.processed_at = processed_at
        elif status in {"processed", "dead_letter"}:
            delivery.processed_at = now_utc()
        self._session.add(delivery)
        self._session.flush()
        return delivery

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

    def get_by_id_for_update(self, *, workspace_id: UUID, run_id: UUID) -> WorkflowRun | None:
        stmt = (
            select(WorkflowRun)
            .where(
                WorkflowRun.id == run_id,
                WorkflowRun.workspace_id == workspace_id,
            )
            .with_for_update()
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def create_if_absent(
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
    ) -> tuple[WorkflowRun, bool]:
        """Insert one run attempt without raising on a concurrent duplicate."""

        inserted_id = self._session.execute(
            insert(WorkflowRun)
            .values(
                id=uuid.uuid4(),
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
            .on_conflict_do_nothing(
                index_elements=["repository_id", "github_run_id", "run_attempt"]
            )
            .returning(WorkflowRun.id)
        ).scalar_one_or_none()
        if inserted_id is None:
            existing = self.get_by_github_run(
                workspace_id=workspace_id,
                github_run_id=github_run_id,
                run_attempt=run_attempt,
            )
            if existing is None:  # pragma: no cover - constraint race guard
                raise RuntimeError("Workflow run insert conflicted without a row")
            return existing, False
        row = self._session.get(WorkflowRun, inserted_id)
        if row is None:  # pragma: no cover - same transaction guard
            raise RuntimeError("Inserted workflow run could not be reloaded")
        return row, True

    def update_ingestion_status(self, run: WorkflowRun, ingestion_status: str) -> WorkflowRun:
        run.ingestion_status = ingestion_status
        self._session.add(run)
        self._session.flush()
        return run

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


class IngestionOutboxRepository:
    """Durable dispatch-intent rows for accepted workflow runs."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_if_absent(
        self,
        *,
        workspace_id: UUID,
        repository_id: UUID,
        workflow_run_id: UUID,
        webhook_delivery_id: UUID,
    ) -> tuple[IngestionOutbox, bool]:
        inserted_id = self._session.execute(
            insert(IngestionOutbox)
            .values(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                repository_id=repository_id,
                workflow_run_id=workflow_run_id,
                webhook_delivery_id=webhook_delivery_id,
                status="pending",
                job_id=None,
                dispatch_attempts=0,
                dispatch_lease_token=None,
                dispatch_lease_expires_at=None,
                processing_attempts=0,
                last_error_code=None,
                next_attempt_at=None,
            )
            .on_conflict_do_nothing(index_elements=["workflow_run_id"])
            .returning(IngestionOutbox.id)
        ).scalar_one_or_none()
        if inserted_id is None:
            existing = self.get_by_workflow_run_id(
                workspace_id=workspace_id, workflow_run_id=workflow_run_id
            )
            if existing is None:  # pragma: no cover - constraint race guard
                raise RuntimeError("Outbox insert conflicted without a row")
            return existing, False
        row = self._session.get(IngestionOutbox, inserted_id)
        if row is None:  # pragma: no cover - same transaction guard
            raise RuntimeError("Inserted outbox row could not be reloaded")
        return row, True

    def get_by_workflow_run_id(
        self, *, workspace_id: UUID, workflow_run_id: UUID
    ) -> IngestionOutbox | None:
        stmt = select(IngestionOutbox).where(
            IngestionOutbox.workflow_run_id == workflow_run_id,
            IngestionOutbox.workspace_id == workspace_id,
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def get_by_webhook_delivery_id(
        self, *, workspace_id: UUID, webhook_delivery_id: UUID
    ) -> IngestionOutbox | None:
        stmt = select(IngestionOutbox).where(
            IngestionOutbox.webhook_delivery_id == webhook_delivery_id,
            IngestionOutbox.workspace_id == workspace_id,
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def get_by_id_for_update(
        self, *, workspace_id: UUID, outbox_id: UUID
    ) -> IngestionOutbox | None:
        stmt = (
            select(IngestionOutbox)
            .where(
                IngestionOutbox.id == outbox_id,
                IngestionOutbox.workspace_id == workspace_id,
            )
            .with_for_update()
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def get_by_workflow_run_for_update(
        self, *, workspace_id: UUID, workflow_run_id: UUID
    ) -> IngestionOutbox | None:
        stmt = (
            select(IngestionOutbox)
            .where(
                IngestionOutbox.workflow_run_id == workflow_run_id,
                IngestionOutbox.workspace_id == workspace_id,
            )
            .with_for_update()
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def list_pending(self, *, now, limit: int = 50) -> list[IngestionOutbox]:
        stmt = (
            select(IngestionOutbox)
            .where(
                (
                    (IngestionOutbox.status == "pending")
                    & (
                        (IngestionOutbox.next_attempt_at.is_(None))
                        | (IngestionOutbox.next_attempt_at <= now)
                    )
                )
                | (
                    (IngestionOutbox.status == "dispatching")
                    & (IngestionOutbox.dispatch_lease_expires_at <= now)
                ),
            )
            .order_by(IngestionOutbox.created_at, IngestionOutbox.id)
            .limit(limit)
        )
        return list(self._session.execute(stmt).scalars())

    def list_due_for_update(
        self,
        *,
        now,
        limit: int = 50,
        workspace_id: UUID | None = None,
        outbox_id: UUID | None = None,
    ) -> list[IngestionOutbox]:
        """Lock due dispatch rows, skipping rows another dispatcher claimed."""

        conditions = [
            (
                (IngestionOutbox.status == "pending")
                & (
                    (IngestionOutbox.next_attempt_at.is_(None))
                    | (IngestionOutbox.next_attempt_at <= now)
                )
            )
            | (
                (IngestionOutbox.status == "dispatching")
                & (IngestionOutbox.dispatch_lease_expires_at <= now)
            )
        ]
        if workspace_id is not None:
            conditions.append(IngestionOutbox.workspace_id == workspace_id)
        if outbox_id is not None:
            conditions.append(IngestionOutbox.id == outbox_id)
        stmt = (
            select(IngestionOutbox)
            .where(*conditions)
            .order_by(IngestionOutbox.created_at, IngestionOutbox.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list(self._session.execute(stmt).scalars())

    def list_queued_for_update(self, *, now, limit: int = 50) -> list[IngestionOutbox]:
        """Lock queued rows whose reconciliation lease is absent or expired."""

        stmt = (
            select(IngestionOutbox)
            .where(
                IngestionOutbox.status == "queued",
                (IngestionOutbox.dispatch_lease_token.is_(None))
                | (IngestionOutbox.dispatch_lease_expires_at <= now),
            )
            .order_by(IngestionOutbox.created_at, IngestionOutbox.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list(self._session.execute(stmt).scalars())

    def get_by_id(self, *, workspace_id: UUID, outbox_id: UUID) -> IngestionOutbox | None:
        stmt = select(IngestionOutbox).where(
            IngestionOutbox.id == outbox_id,
            IngestionOutbox.workspace_id == workspace_id,
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def mark_queued(self, row: IngestionOutbox, *, job_id: str, attempts: int) -> IngestionOutbox:
        from ciq.domain.types import now_utc

        row.status = "queued"
        row.job_id = job_id
        row.dispatch_attempts = attempts
        row.dispatch_lease_token = None
        row.dispatch_lease_expires_at = None
        row.last_error_code = None
        row.next_attempt_at = None
        row.updated_at = now_utc()
        self._session.add(row)
        self._session.flush()
        return row

    def mark_dispatch_failed(
        self,
        row: IngestionOutbox,
        *,
        attempts: int,
        error_code: str,
        next_attempt_at=None,
        dead_letter: bool = False,
    ) -> IngestionOutbox:
        from ciq.domain.types import now_utc

        row.status = "dead_letter" if dead_letter else "pending"
        row.dispatch_attempts = attempts
        row.dispatch_lease_token = None
        row.dispatch_lease_expires_at = None
        row.last_error_code = error_code
        row.next_attempt_at = None if dead_letter else next_attempt_at
        row.updated_at = now_utc()
        self._session.add(row)
        self._session.flush()
        return row

    def record_processing_attempt(self, row: IngestionOutbox) -> IngestionOutbox:
        from ciq.domain.types import now_utc

        row.processing_attempts += 1
        row.dispatch_lease_token = None
        row.dispatch_lease_expires_at = None
        row.updated_at = now_utc()
        self._session.add(row)
        self._session.flush()
        return row

    def mark_dead_letter(
        self, row: IngestionOutbox, *, error_code: str = "WORKER_FAILED"
    ) -> IngestionOutbox:
        from ciq.domain.types import now_utc

        row.status = "dead_letter"
        row.dispatch_lease_token = None
        row.dispatch_lease_expires_at = None
        row.last_error_code = error_code
        row.next_attempt_at = None
        row.updated_at = now_utc()
        self._session.add(row)
        self._session.flush()
        return row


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
