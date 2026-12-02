"""Integration tests for CIQ Phase 1 persistence layer.

Uses a real isolated PostgreSQL test database (separate from the dev DB) to
verify ORM models, relationships, foreign keys, unique constraints, tenant
isolation, and Unit of Work transactions.

Objects created inside one UnitOfWork block are re-fetched by ID in subsequent
blocks so that no detached-instance references cross session boundaries.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ciq.persistence.models import Base
from ciq.persistence.uow import UnitOfWork

# Use a dedicated test database on the same local PostgreSQL instance.
TEST_DATABASE_URL = "postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/ciq_test"


def _ensure_test_database() -> None:
    """Create ciq_test database if it does not exist."""
    admin_engine = create_engine(
        "postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/ciq",
        isolation_level="AUTOCOMMIT",
    )
    with admin_engine.connect() as conn:
        result = conn.execute(text("SELECT 1 FROM pg_database WHERE datname='ciq_test'"))
        if result.scalar() is None:
            conn.execute(text("CREATE DATABASE ciq_test"))
    admin_engine.dispose()


@pytest.fixture(scope="session")
def test_engine():
    _ensure_test_database()
    engine = create_engine(TEST_DATABASE_URL)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def session(test_engine):
    """Session bound to a connection with an outer transaction.

    Each test gets its own connection and an outer transaction. The session
    joins that transaction via a savepoint, so UnitOfWork.commit() persists
    changes only within the savepoint. Fixture teardown rolls back the outer
    transaction, undoing all test data regardless of commits. This guarantees
    test isolation without relying on unique IDs.
    """
    connection = test_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    yield session
    session.close()
    transaction.rollback()
    connection.close()


def test_insert_and_read_back_user_and_workspace(session: Session) -> None:
    """A workspace, user, and repository can be inserted and read back."""

    user_id = workspace_id = repo_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        user = uow.users.create(
            github_user_id=12345,
            login="testuser",
            avatar_url="https://github.com/avatar.png",
        )
        workspace = uow.workspaces.create(
            installation_id=67890,
            account_login="testorg",
            account_type="Organization",
            status="active",
        )
        uow.workspace_members.add_member(
            workspace_id=workspace.id,
            user_id=user.id,
            role="admin",
        )
        repo = uow.repositories.create(
            workspace_id=workspace.id,
            github_repo_id=55555,
            owner="testorg",
            name="ciq-phase0-spike",
            full_name="testorg/ciq-phase0-spike",
            default_branch="main",
            private=False,
            monitoring_enabled=True,
        )
        uow.commit()
        user_id, workspace_id, repo_id = user.id, workspace.id, repo.id

    # Read back in a fresh UoW sharing the same session.
    with UnitOfWork(session, close_on_exit=False) as uow:
        fetched_user = uow.users.get_by_id(user_id)
        assert fetched_user is not None
        assert fetched_user.login == "testuser"
        assert fetched_user.github_user_id == 12345

        fetched_ws = uow.workspaces.get_by_id(workspace_id)
        assert fetched_ws is not None
        assert fetched_ws.installation_id == 67890
        assert fetched_ws.account_login == "testorg"

        fetched_repo = uow.repositories.get_by_id(workspace_id=workspace_id, repository_id=repo_id)
        assert fetched_repo is not None
        assert fetched_repo.full_name == "testorg/ciq-phase0-spike"
        assert fetched_repo.monitoring_enabled is True


def test_tenant_isolation_rejects_cross_workspace_access(session: Session) -> None:
    """Workspace A cannot read Workspace B's repositories through scoped repos."""

    ws_a_id = ws_b_id = repo_a_id = repo_b_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws_a = uow.workspaces.create(
            installation_id=100,
            account_login="org-a",
            account_type="Organization",
        )
        ws_b = uow.workspaces.create(
            installation_id=200,
            account_login="org-b",
            account_type="Organization",
        )
        repo_a = uow.repositories.create(
            workspace_id=ws_a.id,
            github_repo_id=1,
            owner="org-a",
            name="repo-a",
            full_name="org-a/repo-a",
        )
        repo_b = uow.repositories.create(
            workspace_id=ws_b.id,
            github_repo_id=2,
            owner="org-b",
            name="repo-b",
            full_name="org-b/repo-b",
        )
        uow.commit()
        ws_a_id, ws_b_id = ws_a.id, ws_b.id
        repo_a_id, repo_b_id = repo_a.id, repo_b.id

    # Workspace A can see its own repo.
    with UnitOfWork(session, close_on_exit=False) as uow:
        assert uow.repositories.get_by_id(workspace_id=ws_a_id, repository_id=repo_a_id) is not None

    # Workspace A cannot see Workspace B's repo.
    with UnitOfWork(session, close_on_exit=False) as uow:
        assert uow.repositories.get_by_id(workspace_id=ws_a_id, repository_id=repo_b_id) is None

    # Workspace B can see its own repo.
    with UnitOfWork(session, close_on_exit=False) as uow:
        assert uow.repositories.get_by_id(workspace_id=ws_b_id, repository_id=repo_b_id) is not None


def test_foreign_key_rejection(session: Session) -> None:
    """Invalid foreign keys fail at the database level."""

    # Ensure at least one workspace exists so the DB is not empty.
    with UnitOfWork(session, close_on_exit=False) as uow:
        uow.workspaces.create(
            installation_id=300,
            account_login="org-fk",
            account_type="Organization",
        )
        uow.commit()

    # Try to create a repository with a non-existent workspace_id.
    import uuid

    from ciq.persistence.models import Repository

    bad_session = Session(bind=session.get_bind())
    try:
        bad_repo = Repository(
            id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),  # non-existent workspace
            github_repo_id=999,
            owner="org",
            name="repo",
            full_name="org/repo",
        )
        bad_session.add(bad_repo)
        bad_session.commit()
        raise AssertionError("Foreign key violation should have raised IntegrityError")
    except IntegrityError:
        bad_session.rollback()
    finally:
        bad_session.close()


def test_unique_constraint_workspace_github_repo(session: Session) -> None:
    """Workspace + GitHub repo ID must be unique."""

    ws_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws = uow.workspaces.create(
            installation_id=400,
            account_login="org-unique",
            account_type="Organization",
        )
        uow.repositories.create(
            workspace_id=ws.id,
            github_repo_id=777,
            owner="org",
            name="repo",
            full_name="org/repo",
        )
        uow.commit()
        ws_id = ws.id

    # Duplicate workspace + github_repo_id should fail.
    with UnitOfWork(session, close_on_exit=False) as uow:
        try:
            uow.repositories.create(
                workspace_id=ws_id,
                github_repo_id=777,  # duplicate
                owner="org",
                name="repo-dup",
                full_name="org/repo-dup",
            )
            uow.commit()
            raise AssertionError("Unique constraint should have raised IntegrityError")
        except IntegrityError:
            uow.rollback()


def test_workflow_run_and_job_insertion(session: Session) -> None:
    """Workflow runs, jobs, and steps can be inserted and read back."""

    run_id = job_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws = uow.workspaces.create(
            installation_id=500,
            account_login="org-run",
            account_type="Organization",
        )
        repo = uow.repositories.create(
            workspace_id=ws.id,
            github_repo_id=888,
            owner="org",
            name="repo",
            full_name="org/repo",
        )
        run = uow.workflow_runs.create(
            workspace_id=ws.id,
            repository_id=repo.id,
            github_run_id=111111,
            run_attempt=1,
            workflow_id=222222,
            workflow_name="CI",
            event="workflow_dispatch",
            branch="main",
            head_sha="abc123def456",
            base_sha=None,
            status="completed",
            conclusion="failure",
            created_at_github=datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC),
            updated_at_github=datetime(2026, 12, 1, 10, 5, 0, tzinfo=UTC),
            html_url="https://github.com/org/repo/actions/runs/111111",
            ingestion_status="complete",
        )
        job = uow.workflow_jobs.create(
            workflow_run_id=run.id,
            github_job_id=333333,
            name="test",
            runner_name="ubuntu-latest",
            status="completed",
            conclusion="failure",
            started_at=datetime(2026, 12, 1, 10, 1, 0, tzinfo=UTC),
            completed_at=datetime(2026, 12, 1, 10, 4, 0, tzinfo=UTC),
            failed_step_name="install",
            log_status="redacted",
        )
        uow.workflow_steps.create(
            workflow_job_id=job.id,
            step_number=1,
            name="Install dependencies",
            status="completed",
            conclusion="failure",
            started_at=datetime(2026, 12, 1, 10, 1, 0, tzinfo=UTC),
            completed_at=datetime(2026, 12, 1, 10, 3, 0, tzinfo=UTC),
        )
        uow.commit()
        run_id, job_id = run.id, job.id

    with UnitOfWork(session, close_on_exit=False) as uow:
        fetched_run = uow.workflow_runs.get_by_id(workspace_id=ws.id, run_id=run_id)
        assert fetched_run is not None
        assert fetched_run.github_run_id == 111111
        assert fetched_run.conclusion == "failure"

        fetched_job = uow.workflow_jobs.get_by_id(workspace_id=ws.id, job_id=job_id)
        assert fetched_job is not None
        assert fetched_job.github_job_id == 333333


def test_evidence_chunk_and_diagnosis_insertion(session: Session) -> None:
    """Evidence chunks, diagnoses, diagnosis evidence, and feedback insert correctly."""

    diag_id = evidence_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws = uow.workspaces.create(
            installation_id=600,
            account_login="org-evidence",
            account_type="Organization",
        )
        repo = uow.repositories.create(
            workspace_id=ws.id,
            github_repo_id=999,
            owner="org",
            name="repo",
            full_name="org/repo",
        )
        run = uow.workflow_runs.create(
            workspace_id=ws.id,
            repository_id=repo.id,
            github_run_id=222222,
            run_attempt=1,
            workflow_id=333333,
            workflow_name="CI",
            event="push",
            branch="main",
            head_sha="def456abc789",
            base_sha=None,
            status="completed",
            conclusion="failure",
            created_at_github=datetime(2026, 12, 1, 11, 0, 0, tzinfo=UTC),
            updated_at_github=datetime(2026, 12, 1, 11, 5, 0, tzinfo=UTC),
            html_url="https://github.com/org/repo/actions/runs/222222",
            ingestion_status="complete",
        )
        evidence = uow.evidence_chunks.create(
            workspace_id=ws.id,
            repository_id=repo.id,
            workflow_run_id=run.id,
            source_type="job_log",
            source_ref="github://org/repo/actions/runs/222222/jobs/444444#step-2-lines-10-20",
            redacted_text="ERROR: Could not resolve dependency",
            content_hash="sha256:abcd1234",
            workflow_job_id=None,
            step_number=2,
            line_start=10,
            line_end=20,
        )
        diagnosis = uow.diagnoses.create(
            workspace_id=ws.id,
            workflow_run_id=run.id,
            version=1,
            status="diagnosed",
            primary_category="DEPENDENCY",
            support_level="moderate",
            summary="Dependency version cannot be resolved",
            structured_output_json={
                "status": "diagnosed",
                "run_summary": "Dependency install failed.",
                "failure_clusters": [],
                "overall_limitations": [],
                "analysis_notes": {
                    "retrieval_config": "hybrid-v1",
                    "corpus_scope": "same_repository",
                },
            },
            provider="mock",
            model=None,
            prompt_version="v1",
            retrieval_config_version="v1",
            latency_ms=100,
            token_usage_json=None,
        )
        uow.diagnosis_evidence.link(
            workspace_id=ws.id,
            diagnosis_id=diagnosis.id,
            evidence_chunk_id=evidence.id,
            claim_key="dependency-error",
            citation_valid=True,
            validation_note="Valid citation to job log",
        )
        uow.commit()
        diag_id, evidence_id = diagnosis.id, evidence.id

    with UnitOfWork(session, close_on_exit=False) as uow:
        fetched_diag = uow.diagnoses.get_by_id(workspace_id=ws.id, diagnosis_id=diag_id)
        assert fetched_diag is not None
        assert fetched_diag.status == "diagnosed"
        assert fetched_diag.primary_category == "DEPENDENCY"

        fetched_evidence = uow.evidence_chunks.get_by_id(
            workspace_id=ws.id, evidence_id=evidence_id
        )
        assert fetched_evidence is not None
        assert fetched_evidence.redacted_text == "ERROR: Could not resolve dependency"


def test_unit_of_work_rollback_on_exception(session: Session) -> None:
    """When an exception occurs inside a UoW, all changes are rolled back."""

    import pytest

    user_id = None
    with pytest.raises(ValueError, match="simulated failure"):  # noqa: SIM117 - intentional nesting
        with UnitOfWork(session, close_on_exit=False) as uow:
            user = uow.users.create(
                github_user_id=77777,
                login="rollbackuser",
            )
            user_id = user.id
            raise ValueError("simulated failure")

    # The user should NOT exist after rollback.
    with UnitOfWork(session, close_on_exit=False) as uow:
        assert uow.users.get_by_id(user_id) is None


def test_unit_of_work_commit_on_success(session: Session) -> None:
    """When no exception occurs, changes are committed."""

    user_id = ws_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        user = uow.users.create(
            github_user_id=88888,
            login="commituser",
        )
        ws = uow.workspaces.create(
            installation_id=99999,
            account_login="org-commit",
            account_type="Organization",
        )
        uow.workspace_members.add_member(
            workspace_id=ws.id,
            user_id=user.id,
            role="member",
        )
        user_id, ws_id = user.id, ws.id

    with UnitOfWork(session, close_on_exit=False) as uow:
        assert uow.users.get_by_id(user_id) is not None
        member = uow.workspace_members.find_by_user_and_workspace(ws_id, user_id)
        assert member is not None
        assert member.role == "member"


def test_workspace_member_unique_constraint(session: Session) -> None:
    """Workspace + user membership must be unique."""

    ws_id = user_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        user = uow.users.create(github_user_id=11111, login="uniqueuser")
        ws = uow.workspaces.create(
            installation_id=11111,
            account_login="org-member",
            account_type="Organization",
        )
        uow.workspace_members.add_member(workspace_id=ws.id, user_id=user.id, role="admin")
        uow.commit()
        ws_id, user_id = ws.id, user.id

    # Duplicate membership should fail.
    with UnitOfWork(session, close_on_exit=False) as uow:
        try:
            uow.workspace_members.add_member(workspace_id=ws_id, user_id=user_id, role="member")
            uow.commit()
            raise AssertionError("Unique constraint should have raised IntegrityError")
        except IntegrityError:
            uow.rollback()


def test_cross_test_isolation_insert_succeeds_after_rollback(session: Session) -> None:
    """Proves data committed in prior test does not leak into this test.

    The previous test inserts workspace installation_id=99999 and commits via
    UnitOfWork. Fixture teardown rolls back outer transaction, removing all
    data. This test re-uses installation_id=99999 and should succeed. If data
    leaked, unique constraint on installation_id would be violated.
    """
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws = uow.workspaces.create(
            installation_id=99999,
            account_login="isolation-test-org",
            account_type="Organization",
        )
        uow.commit()
        assert ws.id is not None


def test_cross_test_isolation_reinsert_same_id(session: Session) -> None:
    """Proves data from prior test was fully rolled back.

    Reuses installation_id=99999 which was inserted and committed in previous
    test. If prior test's data leaked, this insert would violate unique
    constraint on installation_id. Success proves fixture teardown fully undoes
    all changes from prior tests.
    """
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws = uow.workspaces.create(
            installation_id=99999,
            account_login="isolation-test-org-2",
            account_type="Organization",
        )
        uow.commit()
        assert ws.id is not None
