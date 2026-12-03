"""Installation administrator and permission validation tests.

Covers the Phase 2 review findings: a listed installation is not proof of
administration, the setup state is single-use/browser-bound, and all four
approved read-only permissions must be granted on the real installation.
"""

from __future__ import annotations

import time
from uuid import UUID

import httpx
import pytest

from ciq.auth.authorization import InstallationSetupStore
from ciq.config import get_settings
from ciq.persistence.uow import UnitOfWork
from ciq.services.workspaces import (
    ROLE_ADMIN,
    ROLE_MEMBER,
    WorkspaceError,
    WorkspaceService,
)

INSTALLATION_ID = 187882769
FOREIGN_INSTALLATION_ID = 999999999
APP_ID = 6009287
OWNER_GITHUB_ID = 4242
OTHER_GITHUB_ID = 7777

ALL_PERMISSIONS = {
    "metadata": "read",
    "actions": "read",
    "contents": "read",
    "pull_requests": "read",
}

REPO = {
    "id": 555001,
    "name": "ciq-phase0-spike",
    "full_name": "Vedant-Divate/ciq-phase0-spike",
    "private": False,
    "default_branch": "main",
    "owner": {"login": "Vedant-Divate"},
}


def _installation(
    *,
    installation_id: int = INSTALLATION_ID,
    app_id: int = APP_ID,
    account_type: str = "User",
    account_id: int = OWNER_GITHUB_ID,
    permissions: dict[str, str] | None = None,
) -> dict:
    return {
        "id": installation_id,
        "app_id": app_id,
        "account": {"login": "Vedant-Divate", "id": account_id, "type": account_type},
        "target_type": account_type,
        "repository_selection": "selected",
        "permissions": dict(ALL_PERMISSIONS if permissions is None else permissions),
    }


def _handler(
    *,
    user_installations: list[dict] | None = None,
    app_installation: dict | None = None,
    repo_admin: bool = True,
):
    installs = [_installation()] if user_installations is None else user_installations
    app_install = _installation() if app_installation is None else app_installation

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/access_tokens"):
            return httpx.Response(
                201,
                json={"token": "ghs_fake_installation_token", "expires_at": 1893456000},
            )
        if path == "/user/installations":
            return httpx.Response(200, json={"installations": installs})
        if path.startswith("/app/installations/"):
            return httpx.Response(200, json=app_install)
        if path.startswith("/user/installations/") and path.endswith("/repositories"):
            return httpx.Response(
                200,
                json={
                    "repositories": [{**REPO, "permissions": {"admin": repo_admin, "push": True}}]
                },
            )
        if path == "/installation/repositories":
            return httpx.Response(200, json={"repositories": [REPO]})
        return httpx.Response(404, json={"message": "Not Found"})

    return handler


@pytest.fixture
def setup_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "github_app_id", APP_ID)
    monkeypatch.setattr(settings, "github_app_slug", "ciq-phase0-dev")
    return settings


def _service(github_client_factory, handler, ttl: float = 600) -> WorkspaceService:
    return WorkspaceService(
        github_client_factory(handler),
        setup_store=InstallationSetupStore(ttl_seconds=ttl),
    )


def _create_user(session, github_user_id: int):
    with UnitOfWork(session, close_on_exit=False) as uow:
        user = uow.users.create(github_user_id=github_user_id, login=f"user-{github_user_id}")
        uow.commit()
        return str(user.id)


def _memberships(session, workspace_id: str) -> dict[str, str]:
    from uuid import UUID

    with UnitOfWork(session, close_on_exit=False) as uow:
        return {
            str(member.user_id): member.role
            for member in uow.workspace_members.list_for_workspace(UUID(workspace_id))
            if member.revoked_at is None
        }


def _setup(service: WorkspaceService, user_id: str) -> tuple[str, str]:
    state, nonce, _ = service.start_installation_setup(user_id=user_id)
    return state, nonce


def test_connect_from_listing_never_grants_admin(
    ciq_session_factory, github_client_factory, setup_settings
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session, OWNER_GITHUB_ID)
    session.close()

    service = _service(github_client_factory, _handler())
    summary = service.connect_installation(
        user_id=user_id,
        access_token="gho_fake",
        installation_id=INSTALLATION_ID,
    )

    assert summary.role == ROLE_MEMBER
    session = ciq_session_factory()
    assert _memberships(session, summary.id) == {user_id: ROLE_MEMBER}
    session.close()


def test_authorized_setup_initializes_workspace_as_admin(
    ciq_session_factory, github_client_factory, setup_settings
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session, OWNER_GITHUB_ID)
    session.close()

    service = _service(github_client_factory, _handler())
    state, nonce = _setup(service, user_id)
    summary = service.initialize_from_setup(
        user_id=user_id,
        github_user_id=OWNER_GITHUB_ID,
        access_token="gho_fake",
        installation_id=INSTALLATION_ID,
        browser_nonce=nonce,
        state=state,
    )

    assert summary.role == ROLE_ADMIN
    session = ciq_session_factory()
    assert _memberships(session, summary.id) == {user_id: ROLE_ADMIN}
    session.close()


def test_spoofed_installation_id_is_rejected(
    ciq_session_factory, github_client_factory, setup_settings
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session, OWNER_GITHUB_ID)
    session.close()

    service = _service(github_client_factory, _handler())
    state, nonce = _setup(service, user_id)
    with pytest.raises(WorkspaceError) as excinfo:
        service.initialize_from_setup(
            user_id=user_id,
            github_user_id=OWNER_GITHUB_ID,
            access_token="gho_fake",
            installation_id=FOREIGN_INSTALLATION_ID,
            browser_nonce=nonce,
            state=state,
        )

    assert excinfo.value.code == "INSTALLATION_NOT_ACCESSIBLE"
    session = ciq_session_factory()
    with UnitOfWork(session, close_on_exit=False) as uow:
        assert uow.workspaces.list_for_user(UUID(user_id)) == []
    session.close()


def test_foreign_app_id_is_rejected(
    ciq_session_factory, github_client_factory, setup_settings
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session, OWNER_GITHUB_ID)
    session.close()

    foreign = _installation(app_id=123456)
    service = _service(
        github_client_factory,
        _handler(user_installations=[foreign], app_installation=foreign),
    )
    state, nonce = _setup(service, user_id)
    with pytest.raises(WorkspaceError) as excinfo:
        service.initialize_from_setup(
            user_id=user_id,
            github_user_id=OWNER_GITHUB_ID,
            access_token="gho_fake",
            installation_id=INSTALLATION_ID,
            browser_nonce=nonce,
            state=state,
        )

    assert excinfo.value.code == "INSTALLATION_NOT_ACCESSIBLE"


def test_read_level_access_without_admin_proof_cannot_initialize(
    ciq_session_factory, github_client_factory, setup_settings
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session, OTHER_GITHUB_ID)
    session.close()

    org_installation = _installation(account_type="Organization", account_id=999)
    service = _service(
        github_client_factory,
        _handler(
            user_installations=[org_installation],
            app_installation=org_installation,
            repo_admin=False,
        ),
    )
    state, nonce = _setup(service, user_id)
    with pytest.raises(WorkspaceError) as excinfo:
        service.initialize_from_setup(
            user_id=user_id,
            github_user_id=OTHER_GITHUB_ID,
            access_token="gho_fake",
            installation_id=INSTALLATION_ID,
            browser_nonce=nonce,
            state=state,
        )

    assert excinfo.value.code == "INSTALLATION_ADMIN_REQUIRED"


def test_non_admin_user_cannot_initialize_even_with_valid_state(
    ciq_session_factory, github_client_factory, setup_settings
) -> None:
    session = ciq_session_factory()
    owner_id = _create_user(session, OWNER_GITHUB_ID)
    other_id = _create_user(session, OTHER_GITHUB_ID)
    session.close()

    service = _service(github_client_factory, _handler())
    state, nonce = _setup(service, owner_id)
    with pytest.raises(WorkspaceError) as excinfo:
        service.initialize_from_setup(
            user_id=other_id,
            github_user_id=OTHER_GITHUB_ID,
            access_token="gho_fake",
            installation_id=INSTALLATION_ID,
            browser_nonce=nonce,
            state=state,
        )

    assert excinfo.value.code == "INVALID_SETUP_STATE"


def test_replayed_and_duplicate_setup_state_are_rejected(
    ciq_session_factory, github_client_factory, setup_settings
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session, OWNER_GITHUB_ID)
    session.close()

    service = _service(github_client_factory, _handler())
    state, nonce = _setup(service, user_id)
    kwargs = {
        "user_id": user_id,
        "github_user_id": OWNER_GITHUB_ID,
        "access_token": "gho_fake",
        "installation_id": INSTALLATION_ID,
        "browser_nonce": nonce,
        "state": state,
    }
    service.initialize_from_setup(**kwargs)
    for _ in range(2):
        with pytest.raises(WorkspaceError) as excinfo:
            service.initialize_from_setup(**kwargs)
        assert excinfo.value.code == "INVALID_SETUP_STATE"


def test_expired_setup_state_is_rejected(
    ciq_session_factory, github_client_factory, setup_settings
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session, OWNER_GITHUB_ID)
    session.close()

    service = _service(github_client_factory, _handler(), ttl=0)
    state, nonce = _setup(service, user_id)
    time.sleep(0.01)
    with pytest.raises(WorkspaceError) as excinfo:
        service.initialize_from_setup(
            user_id=user_id,
            github_user_id=OWNER_GITHUB_ID,
            access_token="gho_fake",
            installation_id=INSTALLATION_ID,
            browser_nonce=nonce,
            state=state,
        )

    assert excinfo.value.code == "INVALID_SETUP_STATE"


def test_cross_browser_setup_state_is_rejected(
    ciq_session_factory, github_client_factory, setup_settings
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session, OWNER_GITHUB_ID)
    session.close()

    service = _service(github_client_factory, _handler())
    state, _ = _setup(service, user_id)
    with pytest.raises(WorkspaceError) as excinfo:
        service.initialize_from_setup(
            user_id=user_id,
            github_user_id=OWNER_GITHUB_ID,
            access_token="gho_fake",
            installation_id=INSTALLATION_ID,
            browser_nonce="attacker-nonce",
            state=state,
        )

    assert excinfo.value.code == "INVALID_SETUP_STATE"


def test_existing_owner_and_membership_are_preserved(
    ciq_session_factory, github_client_factory, setup_settings
) -> None:
    session = ciq_session_factory()
    owner_id = _create_user(session, OWNER_GITHUB_ID)
    other_id = _create_user(session, OTHER_GITHUB_ID)
    session.close()

    service = _service(github_client_factory, _handler())
    state, nonce = _setup(service, owner_id)
    first = service.initialize_from_setup(
        user_id=owner_id,
        github_user_id=OWNER_GITHUB_ID,
        access_token="gho_fake",
        installation_id=INSTALLATION_ID,
        browser_nonce=nonce,
        state=state,
    )
    second_state, second_nonce = _setup(service, other_id)
    second = service.initialize_from_setup(
        user_id=other_id,
        github_user_id=OWNER_GITHUB_ID,
        access_token="gho_fake",
        installation_id=INSTALLATION_ID,
        browser_nonce=second_nonce,
        state=second_state,
    )

    assert first.id == second.id
    assert second.role == ROLE_MEMBER
    session = ciq_session_factory()
    assert _memberships(session, first.id) == {owner_id: ROLE_ADMIN, other_id: ROLE_MEMBER}
    session.close()


@pytest.mark.parametrize(
    "missing",
    ["metadata", "actions", "contents", "pull_requests"],
)
def test_missing_required_permission_blocks_connect(
    ciq_session_factory, github_client_factory, setup_settings, missing: str
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session, OWNER_GITHUB_ID)
    session.close()

    permissions = dict(ALL_PERMISSIONS)
    permissions.pop(missing)
    installation = _installation(permissions=permissions)
    service = _service(
        github_client_factory,
        _handler(user_installations=[installation], app_installation=installation),
    )
    with pytest.raises(WorkspaceError) as excinfo:
        service.connect_installation(
            user_id=user_id,
            access_token="gho_fake",
            installation_id=INSTALLATION_ID,
        )

    assert excinfo.value.code == "PERMISSIONS_INSUFFICIENT"
    assert any(item["scope"] == missing for item in excinfo.value.details["missing"])
    session = ciq_session_factory()
    with UnitOfWork(session, close_on_exit=False) as uow:
        assert uow.workspaces.list_for_user(UUID(user_id)) == []
    session.close()


def test_incorrect_access_level_blocks_connect(
    ciq_session_factory, github_client_factory, setup_settings
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session, OWNER_GITHUB_ID)
    session.close()

    installation = _installation(permissions={**ALL_PERMISSIONS, "actions": "write"})
    service = _service(
        github_client_factory,
        _handler(user_installations=[installation], app_installation=installation),
    )
    with pytest.raises(WorkspaceError) as excinfo:
        service.connect_installation(
            user_id=user_id,
            access_token="gho_fake",
            installation_id=INSTALLATION_ID,
        )

    assert excinfo.value.code == "PERMISSIONS_INSUFFICIENT"


def test_foreign_app_with_insufficient_permissions_is_rejected(
    ciq_session_factory, github_client_factory, setup_settings
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session, OWNER_GITHUB_ID)
    session.close()

    foreign = _installation(app_id=123456, permissions={"metadata": "read"})
    service = _service(
        github_client_factory,
        _handler(user_installations=[foreign], app_installation=foreign),
    )
    with pytest.raises(WorkspaceError) as excinfo:
        service.connect_installation(
            user_id=user_id,
            access_token="gho_fake",
            installation_id=INSTALLATION_ID,
        )

    assert excinfo.value.code == "INSTALLATION_NOT_ACCESSIBLE"


def test_all_four_permissions_allow_connect(
    ciq_session_factory, github_client_factory, setup_settings
) -> None:
    session = ciq_session_factory()
    user_id = _create_user(session, OWNER_GITHUB_ID)
    session.close()

    service = _service(github_client_factory, _handler())
    summary = service.connect_installation(
        user_id=user_id,
        access_token="gho_fake",
        installation_id=INSTALLATION_ID,
    )

    assert summary.role == ROLE_MEMBER
