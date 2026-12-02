"""Pydantic v2 request/response contracts for the CIQ API.

These models are the public API surface for Phase 2 (GitHub identity,
installation and repository selection). The generated OpenAPI document in
``docs/contracts/openapi-v1.json`` is derived from them, and the frontend
must not invent fields or endpoints.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class UserSummary(BaseModel):
    """The signed-in CIQ user."""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    github_user_id: int
    github_login: str
    avatar_url: str | None = None


class WorkspaceSummaryResponse(BaseModel):
    """A CIQ workspace (one GitHub App installation)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    installation_id: int
    account_login: str
    account_type: str
    status: str = Field(
        description="active | suspended | removed | permissions_changed | needs_reauth"
    )
    role: str = Field(description="admin | member")
    repository_count: int
    monitored_repository_count: int


class RepositoryResponse(BaseModel):
    """An installed repository inside a workspace."""

    model_config = ConfigDict(extra="forbid")

    id: str
    github_repo_id: int
    owner: str
    name: str
    full_name: str
    default_branch: str | None = None
    private: bool
    monitoring_enabled: bool
    last_seen_at: datetime | None = None


class InstallationResponse(BaseModel):
    """A GitHub App installation the signed-in user can administer."""

    model_config = ConfigDict(extra="forbid")

    installation_id: int
    account_login: str
    account_type: str
    target_type: str
    app_id: int
    repository_selection: str
    permissions: dict[str, str]
    suspended: bool


class MeResponse(BaseModel):
    """Response of ``GET /api/me``."""

    model_config = ConfigDict(extra="forbid")

    user: UserSummary
    workspaces: list[WorkspaceSummaryResponse]


class WorkspaceListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspaces: list[WorkspaceSummaryResponse]


class RepositoryListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repositories: list[RepositoryResponse]


class InstallationListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    installations: list[InstallationResponse]


class ConnectInstallationResponse(BaseModel):
    """Result of connecting a verified installation to a CIQ workspace."""

    model_config = ConfigDict(extra="forbid")

    workspace: WorkspaceSummaryResponse
    repositories: list[RepositoryResponse]


class MonitoringUpdateRequest(BaseModel):
    """Request body for enabling/disable monitoring of one repository."""

    model_config = ConfigDict(extra="forbid")

    monitoring_enabled: bool


class DisconnectResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: str
    disconnected: bool


class PermissionScope(BaseModel):
    """One read-only permission CIQ requests, and why it is needed."""

    model_config = ConfigDict(extra="forbid")

    scope: str
    access: str
    reason: str


class PermissionManifestResponse(BaseModel):
    """The exact read scopes shown to the user before installation."""

    model_config = ConfigDict(extra="forbid")

    app_slug: str | None = None
    scopes: list[PermissionScope]
    guarantees: list[str]
