"""Workspace and repository service integration tests (Phase 2).

The GitHub API is mocked; PostgreSQL is real. Every write performed by the
service runs inside the savepoint-isolated transaction of the test, so no
data leaks between tests.
"""

from __future__ import annotations

import httpx
import pytest

from ciq.config import get_settings
from ciq.persistence.uow import UnitOfWork
from ciq.services.workspaces import (
    ROLE_MEMBER,
    STATUS_REMOVED,
    WorkspaceError,
    WorkspaceService,
)

INSTALLATION_ID = 187882769
GITHUB_APP_ID = 6009287

REPO_ONE = {
    "id": 555001,
    "name": "ciq-phase0-spike",
    "full_name": "Vedant-Divate/ciq-phase0-spike",
    "private": False,
    "default_branch": "main",
    "owner": {"login": "Vedant-Divate"},
}
REPO_TWO = {
    "id": 555002,
    "name": "ciq-second",
    "full_name": "Vedant-Divate/ciq-second",
    "private": True,
    "default_branch": "main",
    "owner": {"login": "Vedant-Divate"},
}

INSTALLATION = {
    "id": INSTALLATION_ID,
    "app_id": GITHUB_APP_ID,
    "account": {"login": "Vedant-Divate", "id": 1, "type": "User"},
    "target_type": "User",
    "repository_selection": "selected",
    "permissions": {
        "metadata": "read",
        "actions": "read",
        "contents": "read",
        "pull_requests": "read",
    },
}


def _handler(repositories=None, installations=None, repositories_status=200):
    """Build a mock GitHub handler for the installation flow."""

    repos = [REPO_ONE] if repositories is None else repositories
    installs = [INSTALLATION] if installations is None else installations

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/user/installations":
            return httpx.Response(200, json={"installations": installs})
        if path.endswith("/access_tokens"):
            return httpx.Response(
                201,
                json={"token": "ghs_fake_installation_token", "expires_at": 1893456000},
            )
        if path.startswith("/app/installations/"):
            return httpx.Response(200, json=installs[0] if installs else INSTALLATION)
        if path.startswith("/user/installations/") and path.endswith("/repositories"):
            return httpx.Response(
                200,
                json={"repositories": [{**repo, "permissions": {"admin": True}} for repo in repos]},
            )
        if path == "/installation/repositories":
            if repositories_status != 200:
                return httpx.Response(repositories_status, json={"message": "boom"})
            return httpx.Response(200, json={"repositories": repos})
        return httpx.Response(404, json={"message": "Not Found"})

    return handler


def _create_user(session, github_user_id: int = 4242, login: str = "octocat"):
    with UnitOfWork(session, close_on_exit=False) as uow:
        user = uow.users.create(github_user_id=github_user_id, login=login)
        uow.commit()
        return user.id


@pytest.fixture
def github_app_settings(monkeypatch):
    """Configure the expected GitHub App id for installation verification."""

    settings = get_settings()
    monkeypatch.setattr(settings, "github_app_id", GITHUB_APP_ID)
    return settings


def _service(github_client_factory, handler) -> WorkspaceService:
    return WorkspaceService(github_client_factory(handler))


def test_connect_installation_creates_workspace_membership_and_repositories(
    ciq_session_factory,
    github_client_factory,
    github_app_settings,
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session)
    session.close()

    service = _service(github_client_factory, _handler())
    summary = service.connect_installation(
        user_id=str(user_id),
        access_token="gho_fake_user_token",
        installation_id=INSTALLATION_ID,
    )

    assert summary.installation_id == INSTALLATION_ID
    assert summary.account_login == "Vedant-Divate"
    assert summary.role == ROLE_MEMBER
    assert summary.repository_count == 1
    assert summary.monitored_repository_count == 0

    repositories = service.list_repositories(summary.id)
    assert [repo.github_repo_id for repo in repositories] == [REPO_ONE["id"]]
    assert repositories[0].full_name == "Vedant-Divate/ciq-phase0-spike"


def test_connect_installation_is_idempotent(
    ciq_session_factory,
    github_client_factory,
    github_app_settings,
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session)
    session.close()

    service = _service(github_client_factory, _handler())
    first = service.connect_installation(
        user_id=str(user_id),
        access_token="gho_fake_user_token",
        installation_id=INSTALLATION_ID,
    )
    service.set_monitoring(
        workspace_id=first.id,
        repository_id=service.list_repositories(first.id)[0].id,
        monitoring_enabled=True,
    )

    second = service.connect_installation(
        user_id=str(user_id),
        access_token="gho_fake_user_token",
        installation_id=INSTALLATION_ID,
    )

    assert second.id == first.id
    assert second.monitored_repository_count == 1
    assert len(service.list_workspaces(str(user_id))) == 1


def test_connect_rejects_installation_not_owned_by_the_signed_in_user(
    ciq_session_factory,
    github_client_factory,
    github_app_settings,
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session)
    session.close()

    service = _service(github_client_factory, _handler())

    with pytest.raises(WorkspaceError) as excinfo:
        service.connect_installation(
            user_id=str(user_id),
            access_token="gho_fake_user_token",
            installation_id=999999999,
        )

    assert excinfo.value.code == "INSTALLATION_NOT_ACCESSIBLE"
    assert service.list_workspaces(str(user_id)) == []


def test_connect_rejects_installation_of_another_github_app(
    ciq_session_factory,
    github_client_factory,
    github_app_settings,
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session)
    session.close()

    other_app = {**INSTALLATION, "app_id": 123456}
    service = _service(github_client_factory, _handler(installations=[other_app]))

    with pytest.raises(WorkspaceError) as excinfo:
        service.connect_installation(
            user_id=str(user_id),
            access_token="gho_fake_user_token",
            installation_id=INSTALLATION_ID,
        )

    assert excinfo.value.code == "INSTALLATION_NOT_ACCESSIBLE"


def test_sync_preserves_monitoring_selection_and_keeps_removed_repositories(
    ciq_session_factory,
    github_client_factory,
    github_app_settings,
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session)
    session.close()

    service = _service(github_client_factory, _handler(repositories=[REPO_ONE, REPO_TWO]))
    summary = service.connect_installation(
        user_id=str(user_id),
        access_token="gho_fake_user_token",
        installation_id=INSTALLATION_ID,
    )
    repositories = service.list_repositories(summary.id)
    enabled = next(repo for repo in repositories if repo.github_repo_id == REPO_ONE["id"])
    service.set_monitoring(
        workspace_id=summary.id,
        repository_id=enabled.id,
        monitoring_enabled=True,
    )

    # The user removes one repository from the GitHub App installation.
    service = _service(github_client_factory, _handler(repositories=[REPO_ONE]))
    synced = service.sync_repositories(summary.id)

    by_github_id = {repo.github_repo_id: repo for repo in synced}
    assert by_github_id[REPO_ONE["id"]].monitoring_enabled is True
    assert by_github_id[REPO_TWO["id"]].monitoring_enabled is False
    assert len(synced) == 2


def test_failed_sync_keeps_existing_repository_rows(
    ciq_session_factory,
    github_client_factory,
    github_app_settings,
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session)
    session.close()

    service = _service(github_client_factory, _handler(repositories=[REPO_ONE]))
    summary = service.connect_installation(
        user_id=str(user_id),
        access_token="gho_fake_user_token",
        installation_id=INSTALLATION_ID,
    )
    repository = service.list_repositories(summary.id)[0]
    service.set_monitoring(
        workspace_id=summary.id,
        repository_id=repository.id,
        monitoring_enabled=True,
    )

    failing = _service(github_client_factory, _handler(repositories_status=500))
    with pytest.raises(WorkspaceError) as excinfo:
        failing.sync_repositories(summary.id)

    assert excinfo.value.code == "GITHUB_UNAVAILABLE"
    unchanged = service.list_repositories(summary.id)
    assert len(unchanged) == 1
    assert unchanged[0].monitoring_enabled is True


def test_monitoring_toggle_is_scoped_to_the_workspace(
    ciq_session_factory,
    github_client_factory,
    github_app_settings,
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session)
    other_user_id = _create_user(session, github_user_id=777, login="other-user")
    session.close()

    service = _service(github_client_factory, _handler(repositories=[REPO_ONE]))
    first = service.connect_installation(
        user_id=str(user_id),
        access_token="gho_fake_user_token",
        installation_id=INSTALLATION_ID,
    )
    repository = service.list_repositories(first.id)[0]

    with pytest.raises(WorkspaceError) as excinfo:
        service.set_monitoring(
            workspace_id=first.id,
            repository_id="00000000-0000-0000-0000-000000000000",
            monitoring_enabled=True,
        )

    assert excinfo.value.code == "REPOSITORY_NOT_ACCESSIBLE"
    assert repository.github_repo_id == REPO_ONE["id"]
    assert other_user_id != user_id


def test_disconnect_revokes_the_membership(
    ciq_session_factory,
    github_client_factory,
    github_app_settings,
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session)
    session.close()

    service = _service(github_client_factory, _handler())
    summary = service.connect_installation(
        user_id=str(user_id),
        access_token="gho_fake_user_token",
        installation_id=INSTALLATION_ID,
    )

    service.disconnect(workspace_id=summary.id, user_id=str(user_id))

    assert service.list_workspaces(str(user_id)) == []
    with pytest.raises(WorkspaceError) as excinfo:
        service.get_workspace_summary(summary.id, user_id=str(user_id))
    assert excinfo.value.code == "WORKSPACE_NOT_ACCESSIBLE"


def test_installation_status_change_disables_monitoring_and_revokes_access(
    ciq_session_factory,
    github_client_factory,
    github_app_settings,
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session)
    session.close()

    service = _service(github_client_factory, _handler())
    summary = service.connect_installation(
        user_id=str(user_id),
        access_token="gho_fake_user_token",
        installation_id=INSTALLATION_ID,
    )
    repository = service.list_repositories(summary.id)[0]
    service.set_monitoring(
        workspace_id=summary.id,
        repository_id=repository.id,
        monitoring_enabled=True,
    )

    workspace_id = service.apply_installation_status(
        installation_id=INSTALLATION_ID,
        status=STATUS_REMOVED,
        revoked=True,
    )

    assert workspace_id == summary.id
    assert service.list_workspaces(str(user_id)) == []
    assert service.list_repositories(summary.id)[0].monitoring_enabled is False
