"""Workspace and repository services for CIQ Phase 2.

This module owns the CIQ-side use cases of the GitHub App installation flow:

* verifying that a browser-supplied installation id really belongs to the
  signed-in GitHub account (``GET /user/installations``),
* mapping a verified installation to a CIQ workspace,
* synchronising the repositories of an installation into the workspace, and
* toggling per-repository monitoring.

All GitHub identities are numeric GitHub IDs. Owner/login strings coming from
GitHub are display data only and are never used as an authorization key.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote
from uuid import UUID

from ciq.auth.authorization import InstallationSetupStore, get_installation_setup_store
from ciq.config import get_settings
from ciq.domain.types import now_utc
from ciq.integrations.github.client import (
    GitHubClient,
    GitHubClientError,
    GitHubNotFound,
    GitHubTransientError,
    GitHubUnauthorized,
)
from ciq.integrations.github.permissions import (
    InstallationPermissionError,
    validate_installation_permissions,
)
from ciq.persistence.uow import unit_of_work

#: Workspace membership roles. MVP only needs a workspace owner and a member.
ROLE_ADMIN = "admin"
ROLE_MEMBER = "member"

#: Integration status values (PROJECT.md Phase 2, task 6).
STATUS_ACTIVE = "active"
STATUS_SUSPENDED = "suspended"
STATUS_REMOVED = "removed"
STATUS_PERMISSIONS_CHANGED = "permissions_changed"
STATUS_NEEDS_REAUTH = "needs_reauth"


class WorkspaceError(Exception):
    """Raised when a workspace operation cannot be completed."""

    def __init__(
        self,
        message: str,
        status_code: int = 400,
        code: str = "WORKSPACE_ERROR",
        details: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.details = details or {}


@dataclass(frozen=True)
class InstallationIdentity:
    """Verified identity of a GitHub App installation."""

    installation_id: int
    account_login: str
    account_type: str
    target_type: str
    app_id: int
    repository_selection: str
    permissions: dict[str, str]
    account_id: int | None = None
    suspended: bool = False


@dataclass(frozen=True)
class WorkspaceSummary:
    """Workspace as returned to the API."""

    id: str
    installation_id: int
    account_login: str
    account_type: str
    status: str
    role: str
    repository_count: int
    monitored_repository_count: int


@dataclass(frozen=True)
class RepositoryRecord:
    """Repository as returned to the API."""

    id: str
    github_repo_id: int
    owner: str
    name: str
    full_name: str
    default_branch: str | None
    private: bool
    monitoring_enabled: bool
    last_seen_at: datetime | None


def _as_uuid(value: str, *, field: str = "id") -> UUID:
    try:
        return UUID(str(value))
    except (ValueError, AttributeError, TypeError) as exc:
        raise WorkspaceError(
            f"Invalid {field} identifier",
            400,
            "INVALID_IDENTIFIER",
        ) from exc


def _installation_identity(payload: dict) -> InstallationIdentity:
    account = payload.get("account") or {}
    permissions = payload.get("permissions") or {}
    return InstallationIdentity(
        installation_id=int(payload["id"]),
        account_login=str(account.get("login") or ""),
        account_type=str(account.get("type") or "Unknown"),
        target_type=str(payload.get("target_type") or account.get("type") or "Unknown"),
        app_id=int(payload.get("app_id") or 0),
        repository_selection=str(payload.get("repository_selection") or "selected"),
        permissions={str(k): str(v) for k, v in permissions.items()},
        account_id=int(account["id"]) if account.get("id") is not None else None,
        suspended=bool(payload.get("suspended_at")),
    )


def _repository_record(repo) -> RepositoryRecord:
    return RepositoryRecord(
        id=str(repo.id),
        github_repo_id=int(repo.github_repo_id),
        owner=repo.owner,
        name=repo.name,
        full_name=repo.full_name,
        default_branch=repo.default_branch,
        private=bool(repo.private),
        monitoring_enabled=bool(repo.monitoring_enabled),
        last_seen_at=repo.last_seen_at,
    )


class WorkspaceService:
    """Application service for workspaces and repositories."""

    def __init__(
        self,
        github_client: GitHubClient | None = None,
        setup_store: InstallationSetupStore | None = None,
    ) -> None:
        self._github_client = github_client
        self._setup_store = setup_store or get_installation_setup_store()
        self._settings = get_settings()

    def _require_github(self) -> GitHubClient:
        if self._github_client is None:
            raise WorkspaceError(
                "GitHub App is not configured on this server",
                503,
                "GITHUB_NOT_CONFIGURED",
            )
        return self._github_client

    # -- installations ----------------------------------------------------

    def list_installations(self, access_token: str) -> list[InstallationIdentity]:
        """List the GitHub App installations the signed-in user administers."""

        github_client = self._require_github()
        user_client = github_client.user_client(access_token)
        try:
            payloads = user_client.get_user_installations()
        except GitHubUnauthorized as exc:
            raise WorkspaceError(
                "GitHub authorization expired; sign in again",
                401,
                "NEEDS_REAUTH",
            ) from exc
        except GitHubClientError as exc:
            raise WorkspaceError(
                f"GitHub is unavailable: {exc}",
                502,
                "GITHUB_UNAVAILABLE",
            ) from exc
        finally:
            user_client.close()

        installations = [_installation_identity(payload) for payload in payloads]
        installations.sort(key=lambda item: item.account_login.lower())
        return installations

    def _app_installation(self, installation_id: int) -> InstallationIdentity:
        """Fetch the authoritative installation record through the App JWT."""

        github_client = self._require_github()
        try:
            payload = github_client.app_client.get_installation(installation_id)
        except GitHubNotFound as exc:
            raise WorkspaceError(
                "GitHub installation no longer exists",
                404,
                "INSTALLATION_NOT_ACCESSIBLE",
            ) from exc
        except GitHubUnauthorized as exc:
            raise WorkspaceError(
                "GitHub rejected the App credentials",
                403,
                "INSTALLATION_NOT_ACCESSIBLE",
            ) from exc
        except GitHubTransientError as exc:
            raise WorkspaceError(
                f"GitHub is unavailable: {exc}",
                502,
                "GITHUB_UNAVAILABLE",
            ) from exc
        except GitHubClientError as exc:
            raise WorkspaceError(
                f"GitHub is unavailable: {exc}",
                502,
                "GITHUB_UNAVAILABLE",
            ) from exc
        return _installation_identity(payload)

    def verify_installation(
        self,
        access_token: str,
        installation_id: int,
    ) -> InstallationIdentity:
        """Verify user access, App identity and the actual granted permissions.

        The browser-supplied installation id is untrusted. It is accepted only
        when it is accessible to the signed-in user via ``/user/installations``,
        belongs to this App, and the App-side installation record confirms all
        four approved read-only permissions (ADR-0004).
        """

        installations = self.list_installations(access_token)
        match = next(
            (item for item in installations if item.installation_id == installation_id),
            None,
        )
        if match is None:
            raise WorkspaceError(
                "Installation is not accessible with the signed-in GitHub account",
                404,
                "INSTALLATION_NOT_ACCESSIBLE",
            )

        configured_app_id = self._settings.github_app_id
        if configured_app_id and match.app_id != configured_app_id:
            raise WorkspaceError(
                "Installation belongs to a different GitHub App",
                403,
                "INSTALLATION_NOT_ACCESSIBLE",
            )

        identity = self._app_installation(installation_id)
        if configured_app_id and identity.app_id != configured_app_id:
            raise WorkspaceError(
                "Installation belongs to a different GitHub App",
                403,
                "INSTALLATION_NOT_ACCESSIBLE",
            )
        try:
            validate_installation_permissions(identity.permissions)
        except InstallationPermissionError as exc:
            raise WorkspaceError(
                "Installation is missing required read permissions",
                403,
                "PERMISSIONS_INSUFFICIENT",
                details={"missing": exc.missing},
            ) from exc
        return identity

    def verify_administrator_access(self, access_token: str, installation_id: int) -> bool:
        """Return whether the user administers every repository in the install.

        GitHub documents repository-level ``permissions.admin`` on
        ``GET /user/installations/{id}/repositories``. It does not expose an
        installation-level user role on ``GET /user/installations``.
        """

        github_client = self._require_github()
        user_client = github_client.user_client(access_token)
        try:
            repositories = user_client.get_installation_repositories(installation_id)
        except GitHubUnauthorized as exc:
            raise WorkspaceError(
                "GitHub authorization expired; sign in again",
                401,
                "NEEDS_REAUTH",
            ) from exc
        except GitHubClientError as exc:
            raise WorkspaceError(
                f"GitHub is unavailable: {exc}",
                502,
                "GITHUB_UNAVAILABLE",
            ) from exc
        finally:
            user_client.close()

        return bool(repositories) and all(
            bool((repo.get("permissions") or {}).get("admin")) for repo in repositories
        )

    # -- workspaces -------------------------------------------------------

    def connect_installation(
        self,
        *,
        user_id: str,
        access_token: str,
        installation_id: int,
    ) -> WorkspaceSummary:
        """Verify an installation and map it to a CIQ workspace.

        The operation is idempotent: reconnecting the same installation
        returns the same workspace and keeps existing repository selections.
        """
        identity = self.verify_installation(access_token, installation_id)
        user_uuid = _as_uuid(user_id, field="user id")

        with unit_of_work() as uow:
            workspace = uow.workspaces.get_by_installation_id(identity.installation_id)
            if workspace is None:
                workspace = uow.workspaces.create(
                    installation_id=identity.installation_id,
                    account_login=identity.account_login,
                    account_type=identity.account_type,
                    status=STATUS_ACTIVE,
                )
            else:
                workspace.account_login = identity.account_login
                workspace.account_type = identity.account_type
                if workspace.status in {STATUS_REMOVED, STATUS_SUSPENDED}:
                    workspace.status = STATUS_ACTIVE
                    workspace.uninstalled_at = None
                uow.session.add(workspace)
                uow.session.flush()

            member = uow.workspace_members.find_by_user_and_workspace(
                workspace.id,
                user_uuid,
            )
            if member is None:
                # A listing in /user/installations is not proof of
                # administration. Administrator rights require the setup flow.
                uow.workspace_members.add_member(
                    workspace_id=workspace.id,
                    user_id=user_uuid,
                    role=ROLE_MEMBER,
                )
            elif member.revoked_at is not None:
                member.revoked_at = None
                member.role = ROLE_MEMBER
                uow.session.add(member)
                uow.session.flush()

            uow.audit_events.record(
                workspace_id=workspace.id,
                actor_user_id=user_uuid,
                event_type="workspace.connected",
                target_type="workspace",
                target_id=str(workspace.id),
                metadata_json={
                    "installation_id": identity.installation_id,
                    "account_login": identity.account_login,
                    "account_type": identity.account_type,
                    "admin_granted": False,
                },
            )

            workspace_id = workspace.id

        self.sync_repositories(str(workspace_id))
        return self.get_workspace_summary(str(workspace_id), user_id=str(user_uuid))

    def start_installation_setup(self, *, user_id: str) -> tuple[str, str, str]:
        """Create a browser-bound setup state and the GitHub install URL.

        Returns ``(state, browser_nonce, installation_url)``. GitHub documents
        that ``state`` may be added to the installation URL and is preserved
        across the flow; it does not document that the setup callback returns
        ``state``, so the callback also accepts a user+nonce lookup.
        """

        slug = self._settings.github_app_slug
        if not slug:
            raise WorkspaceError(
                "GitHub App slug is not configured",
                500,
                "GITHUB_NOT_CONFIGURED",
            )
        nonce = secrets.token_urlsafe(32)
        state = self._setup_store.create(user_id=user_id, browser_nonce=nonce)
        url = (
            f"https://github.com/apps/{quote(slug, safe='')}/installations/new"
            f"?state={quote(state, safe='')}"
        )
        return state, nonce, url

    def initialize_from_setup(
        self,
        *,
        user_id: str,
        github_user_id: int,
        access_token: str,
        installation_id: int,
        browser_nonce: str | None,
        state: str | None = None,
    ) -> WorkspaceSummary:
        """Initialize a workspace only after setup and admin proof succeed.

        The setup callback's ``installation_id`` is untrusted. Admin authority
        is proved either by owning a personal installation account or by the
        documented repository-level ``permissions.admin`` flags returned for
        the signed-in user. A plain listing in ``/user/installations`` never
        grants ``ROLE_ADMIN``.
        """

        record = self._setup_store.get(
            state,
            user_id=user_id,
            browser_nonce=browser_nonce,
        )
        if record is None:
            raise WorkspaceError(
                "Invalid, expired or replayed installation setup state",
                400,
                "INVALID_SETUP_STATE",
            )

        identity = self.verify_installation(access_token, installation_id)
        owned_personal_account = (
            identity.account_type.lower() in {"user", "individual"}
            and identity.account_id == github_user_id
        )
        admin_proof = "account_owner"
        if not owned_personal_account:
            if not self.verify_administrator_access(access_token, installation_id):
                raise WorkspaceError(
                    "User does not administer the installation's repositories",
                    403,
                    "INSTALLATION_ADMIN_REQUIRED",
                )
            admin_proof = "repository_admin"

        # Consume only after every authorization check succeeded.
        self._setup_store.consume(record.state)

        user_uuid = _as_uuid(user_id, field="user id")
        with unit_of_work() as uow:
            workspace = uow.workspaces.get_by_installation_id(identity.installation_id)
            if workspace is None:
                workspace = uow.workspaces.create(
                    installation_id=identity.installation_id,
                    account_login=identity.account_login,
                    account_type=identity.account_type,
                    status=STATUS_ACTIVE,
                )
            else:
                workspace.account_login = identity.account_login
                workspace.account_type = identity.account_type
                if workspace.status in {STATUS_REMOVED, STATUS_SUSPENDED}:
                    workspace.status = STATUS_ACTIVE
                    workspace.uninstalled_at = None
                uow.session.add(workspace)
                uow.session.flush()

            other_admin = any(
                member.user_id != user_uuid
                and member.revoked_at is None
                and member.role == ROLE_ADMIN
                for member in uow.workspace_members.list_for_workspace(workspace.id)
            )
            granted_admin = not other_admin
            member = uow.workspace_members.find_by_user_and_workspace(workspace.id, user_uuid)
            if member is None:
                uow.workspace_members.add_member(
                    workspace_id=workspace.id,
                    user_id=user_uuid,
                    role=ROLE_ADMIN if granted_admin else ROLE_MEMBER,
                )
            else:
                member.revoked_at = None
                if granted_admin:
                    member.role = ROLE_ADMIN
                uow.session.add(member)
                uow.session.flush()

            uow.audit_events.record(
                workspace_id=workspace.id,
                actor_user_id=user_uuid,
                event_type="workspace.initialized_by_setup",
                target_type="workspace",
                target_id=str(workspace.id),
                metadata_json={
                    "installation_id": identity.installation_id,
                    "admin_proof": admin_proof,
                    "admin_granted": granted_admin,
                },
            )
            workspace_id = workspace.id

        self.sync_repositories(str(workspace_id))
        return self.get_workspace_summary(str(workspace_id), user_id=str(user_uuid))

    def list_workspaces(self, user_id: str) -> list[WorkspaceSummary]:
        """List the workspaces the user is an active member of."""

        user_uuid = _as_uuid(user_id, field="user id")
        with unit_of_work() as uow:
            summaries: list[WorkspaceSummary] = []
            for workspace in uow.workspaces.list_for_user(user_uuid):
                member = uow.workspace_members.find_by_user_and_workspace(
                    workspace.id,
                    user_uuid,
                )
                if member is None:
                    continue
                summaries.append(self._build_summary(uow, workspace.id, member.role))
            return summaries

    def get_workspace_summary(self, workspace_id: str, user_id: str) -> WorkspaceSummary:
        """Return the workspace summary for a member of that workspace."""

        workspace_uuid = _as_uuid(workspace_id, field="workspace id")
        user_uuid = _as_uuid(user_id, field="user id")
        with unit_of_work() as uow:
            member = uow.workspace_members.find_by_user_and_workspace(workspace_uuid, user_uuid)
            if member is None or member.revoked_at is not None:
                raise WorkspaceError(
                    "Workspace not found",
                    404,
                    "WORKSPACE_NOT_ACCESSIBLE",
                )
            return self._build_summary(uow, workspace_uuid, member.role)

    def _build_summary(self, uow, workspace_id: UUID, role: str) -> WorkspaceSummary:
        workspace = uow.workspaces.get_by_id(workspace_id)
        if workspace is None:
            raise WorkspaceError("Workspace not found", 404, "WORKSPACE_NOT_ACCESSIBLE")
        repositories = uow.repositories.list_by_workspace(workspace.id)
        return WorkspaceSummary(
            id=str(workspace.id),
            installation_id=int(workspace.installation_id),
            account_login=workspace.account_login,
            account_type=workspace.account_type,
            status=workspace.status,
            role=role,
            repository_count=len(repositories),
            monitored_repository_count=sum(1 for repo in repositories if repo.monitoring_enabled),
        )

    # -- repositories -----------------------------------------------------

    def sync_repositories(self, workspace_id: str) -> list[RepositoryRecord]:
        """Synchronise the repositories of a workspace from GitHub.

        The installation token is minted just-in-time and never persisted.
        A transient GitHub failure aborts the sync before any row is
        changed, so monitoring selections are never dropped because of a
        network error.
        """
        workspace_uuid = _as_uuid(workspace_id, field="workspace id")
        with unit_of_work() as uow:
            workspace = uow.workspaces.get_by_id(workspace_uuid)
            if workspace is None:
                raise WorkspaceError("Workspace not found", 404, "WORKSPACE_NOT_ACCESSIBLE")
            installation_id = int(workspace.installation_id)

        try:
            github_repositories = self._require_github().app_client.get_installation_repositories(
                installation_id
            )
        except GitHubNotFound as exc:
            raise WorkspaceError(
                "GitHub installation no longer exists",
                404,
                "INSTALLATION_REMOVED",
            ) from exc
        except GitHubUnauthorized as exc:
            raise WorkspaceError(
                "GitHub rejected the installation credentials",
                403,
                "INSTALLATION_NOT_ACCESSIBLE",
            ) from exc
        except GitHubTransientError as exc:
            raise WorkspaceError(
                f"GitHub is unavailable: {exc}",
                502,
                "GITHUB_UNAVAILABLE",
            ) from exc
        except GitHubClientError as exc:
            raise WorkspaceError(
                f"GitHub is unavailable: {exc}",
                502,
                "GITHUB_UNAVAILABLE",
            ) from exc

        github_repo_ids: set[int] = set()
        with unit_of_work() as uow:
            for payload in github_repositories:
                github_repo_id = int(payload["id"])
                github_repo_ids.add(github_repo_id)
                owner = (payload.get("owner") or {}).get("login") or ""
                uow.repositories.upsert_from_github(
                    workspace_id=workspace_uuid,
                    github_repo_id=github_repo_id,
                    owner=owner,
                    name=str(payload.get("name") or ""),
                    full_name=str(payload.get("full_name") or ""),
                    default_branch=payload.get("default_branch"),
                    private=bool(payload.get("private", False)),
                )
            disabled = uow.repositories.disable_monitoring_except(
                workspace_id=workspace_uuid,
                github_repo_ids=github_repo_ids,
            )
            uow.audit_events.record(
                workspace_id=workspace_uuid,
                actor_user_id=None,
                event_type="workspace.repositories_synced",
                target_type="workspace",
                target_id=str(workspace_uuid),
                metadata_json={
                    "repository_count": len(github_repo_ids),
                    "monitoring_disabled": disabled,
                },
            )
            records = [
                _repository_record(repo)
                for repo in uow.repositories.list_by_workspace(workspace_uuid)
            ]

        return records

    def list_repositories(self, workspace_id: str) -> list[RepositoryRecord]:
        workspace_uuid = _as_uuid(workspace_id, field="workspace id")
        with unit_of_work() as uow:
            return [
                _repository_record(repo)
                for repo in uow.repositories.list_by_workspace(workspace_uuid)
            ]

    def set_monitoring(
        self,
        *,
        workspace_id: str,
        repository_id: str,
        monitoring_enabled: bool,
    ) -> RepositoryRecord:
        """Enable or disable monitoring for one repository of a workspace."""

        workspace_uuid = _as_uuid(workspace_id, field="workspace id")
        repository_uuid = _as_uuid(repository_id, field="repository id")
        with unit_of_work() as uow:
            repo = uow.repositories.set_monitoring(
                workspace_id=workspace_uuid,
                repository_id=repository_uuid,
                monitoring_enabled=monitoring_enabled,
            )
            if repo is None:
                raise WorkspaceError(
                    "Repository not found",
                    404,
                    "REPOSITORY_NOT_ACCESSIBLE",
                )
            uow.audit_events.record(
                workspace_id=workspace_uuid,
                actor_user_id=None,
                event_type="repository.monitoring_changed",
                target_type="repository",
                target_id=str(repo.id),
                metadata_json={"monitoring_enabled": monitoring_enabled},
            )
            return _repository_record(repo)

    # -- disconnect -------------------------------------------------------

    def disconnect(self, *, workspace_id: str, user_id: str) -> None:
        """Disconnect a CIQ user from a workspace.

        This revokes the CIQ-side membership only. It does not uninstall the
        GitHub App; uninstalling the App is handled by the GitHub
        installation webhook.
        """

        workspace_uuid = _as_uuid(workspace_id, field="workspace id")
        user_uuid = _as_uuid(user_id, field="user id")
        with unit_of_work() as uow:
            member = uow.workspace_members.find_by_user_and_workspace(workspace_uuid, user_uuid)
            if member is None or member.revoked_at is not None:
                raise WorkspaceError(
                    "Workspace not found",
                    404,
                    "WORKSPACE_NOT_ACCESSIBLE",
                )
            uow.workspace_members.revoke(workspace_id=workspace_uuid, user_id=user_uuid)
            remaining = [
                item
                for item in uow.workspace_members.list_for_workspace(workspace_uuid)
                if item.revoked_at is None and item.user_id != user_uuid
            ]
            uow.audit_events.record(
                workspace_id=workspace_uuid,
                actor_user_id=user_uuid,
                event_type="workspace.disconnected",
                target_type="workspace",
                target_id=str(workspace_uuid),
                metadata_json={},
            )
            if not remaining:
                uow.workspaces.update_status(
                    workspace_id=workspace_uuid,
                    status=STATUS_REMOVED,
                    uninstalled_at=now_utc(),
                )

    # -- installation lifecycle -------------------------------------------

    def find_workspace_id_by_installation(self, installation_id: int) -> str | None:
        """Return the workspace id of an installation, or ``None``."""

        with unit_of_work() as uow:
            workspace = uow.workspaces.get_by_installation_id(installation_id)
            return str(workspace.id) if workspace is not None else None

    def apply_installation_status(
        self,
        *,
        installation_id: int,
        status: str,
        revoked: bool = False,
    ) -> str | None:
        """Apply a GitHub installation lifecycle change to the workspace.

        Returns the affected workspace id, or ``None`` when the installation
        is unknown to CIQ.
        """

        with unit_of_work() as uow:
            workspace = uow.workspaces.get_by_installation_id(installation_id)
            if workspace is None:
                return None
            uow.workspaces.update_status(
                workspace_id=workspace.id,
                status=status,
                uninstalled_at=now_utc() if status == STATUS_REMOVED else workspace.uninstalled_at,
            )
            if revoked:
                uow.workspace_members.revoke_all_for_workspace(workspace_id=workspace.id)
                uow.repositories.disable_monitoring_except(
                    workspace_id=workspace.id,
                    github_repo_ids=set(),
                )
            uow.audit_events.record(
                workspace_id=workspace.id,
                actor_user_id=None,
                event_type="installation.status_changed",
                target_type="installation",
                target_id=str(installation_id),
                metadata_json={"status": status, "revoked": revoked},
            )
            return str(workspace.id)
