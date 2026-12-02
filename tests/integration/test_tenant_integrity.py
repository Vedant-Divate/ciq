"""Tenant integrity integration tests for CIQ Phase 1 persistence.

Verifies that cross-workspace data relationships are prevented at both the
database layer (composite foreign keys, unique constraints) and the repository
layer (scoped queries). Uses a real isolated PostgreSQL test database.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ciq.persistence.models import (
    Base,
    DiagnosisEvidence,
    EvidenceChunk,
    WebhookDelivery,
    WorkflowRun,
)
from ciq.persistence.uow import UnitOfWork

TEST_DATABASE_URL = "postgresql+psycopg://ciq:ciq-local-only@127.0.0.1:55432/ciq_test"


def _ensure_test_database() -> None:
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
    connection = test_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    yield session
    session.close()
    transaction.rollback()
    connection.close()


def _make_workspace(uow, installation_id, account_login):
    return uow.workspaces.create(
        installation_id=installation_id,
        account_login=account_login,
        account_type="Organization",
        status="active",
    )


def _make_repo(uow, workspace_id, github_repo_id, owner, name, full_name):
    return uow.repositories.create(
        workspace_id=workspace_id,
        github_repo_id=github_repo_id,
        owner=owner,
        name=name,
        full_name=full_name,
    )


def _make_run(uow, workspace_id, repo_id, github_run_id, run_attempt=1):
    return uow.workflow_runs.create(
        workspace_id=workspace_id,
        repository_id=repo_id,
        github_run_id=github_run_id,
        run_attempt=run_attempt,
        workflow_id=1000,
        workflow_name="CI",
        event="push",
        branch="main",
        head_sha="abc123",
        base_sha=None,
        status="completed",
        conclusion="failure",
        created_at_github=datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC),
        updated_at_github=datetime(2026, 12, 1, 10, 5, 0, tzinfo=UTC),
        html_url="https://github.com/o/r/actions/runs/1",
        ingestion_status="complete",
    )


# ---------------------------------------------------------------------------
# Case 1: Repository access scoping
# ---------------------------------------------------------------------------


def test_workspace_a_retrieves_own_repository(session: Session) -> None:
    ws_id = repo_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws = _make_workspace(uow, 1, "org-a")
        repo = _make_repo(uow, ws.id, 100, "org-a", "repo-a", "org-a/repo-a")
        uow.commit()
        ws_id, repo_id = ws.id, repo.id

    with UnitOfWork(session, close_on_exit=False) as uow:
        fetched = uow.repositories.get_by_id(workspace_id=ws_id, repository_id=repo_id)
        assert fetched is not None
        assert fetched.full_name == "org-a/repo-a"


def test_workspace_a_cannot_retrieve_workspace_b_repository(session: Session) -> None:
    ws_a_id = repo_b_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws_a = _make_workspace(uow, 1, "org-a")
        ws_b = _make_workspace(uow, 2, "org-b")
        repo_b = _make_repo(uow, ws_b.id, 200, "org-b", "repo-b", "org-b/repo-b")
        uow.commit()
        ws_a_id = ws_a.id
        repo_b_id = repo_b.id

    with UnitOfWork(session, close_on_exit=False) as uow:
        assert uow.repositories.get_by_id(workspace_id=ws_a_id, repository_id=repo_b_id) is None


# ---------------------------------------------------------------------------
# Case 2: WorkflowRun cannot reference Repository from another workspace
# ---------------------------------------------------------------------------


def test_workflow_run_rejects_cross_workspace_repository(session: Session) -> None:
    ws_a_id = repo_b_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws_a = _make_workspace(uow, 1, "org-a")
        ws_b = _make_workspace(uow, 2, "org-b")
        repo_b = _make_repo(uow, ws_b.id, 200, "org-b", "repo-b", "org-b/repo-b")
        uow.commit()
        ws_a_id = ws_a.id
        repo_b_id = repo_b.id

    bad_session = Session(bind=session.get_bind())
    try:
        bad_run = WorkflowRun(
            id=uuid.uuid4(),
            workspace_id=ws_a_id,
            repository_id=repo_b_id,
            github_run_id=3000,
            run_attempt=1,
            workflow_id=1000,
            workflow_name="CI",
            event="push",
            branch="main",
            head_sha="abc123",
            base_sha=None,
            status="completed",
            conclusion="failure",
            created_at_github=datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC),
            updated_at_github=datetime(2026, 12, 1, 10, 5, 0, tzinfo=UTC),
            html_url="https://github.com/o/r/actions/runs/3000",
            ingestion_status="complete",
        )
        bad_session.add(bad_run)
        bad_session.commit()
        raise AssertionError("Composite FK should reject cross-workspace run/repository pairing")
    except IntegrityError:
        bad_session.rollback()
    finally:
        bad_session.close()


# ---------------------------------------------------------------------------
# Case 3: EvidenceChunk workspace/run consistency
# ---------------------------------------------------------------------------


def test_evidence_chunk_rejects_cross_workspace_run(session: Session) -> None:
    ws_a_id = run_b_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws_a = _make_workspace(uow, 1, "org-a")
        ws_b = _make_workspace(uow, 2, "org-b")
        repo_b = _make_repo(uow, ws_b.id, 200, "org-b", "repo-b", "org-b/repo-b")
        run_b = _make_run(uow, ws_b.id, repo_b.id, 4000)
        uow.commit()
        ws_a_id = ws_a.id
        run_b_id = run_b.id

    bad_session = Session(bind=session.get_bind())
    try:
        bad_chunk = EvidenceChunk(
            id=uuid.uuid4(),
            workspace_id=ws_a_id,
            repository_id=uuid.uuid4(),
            workflow_run_id=run_b_id,
            source_type="job_log",
            source_ref="ref",
            redacted_text="text",
            content_hash="sha256:abc",
        )
        bad_session.add(bad_chunk)
        bad_session.commit()
        raise AssertionError("Composite FK should reject cross-workspace evidence/run pairing")
    except IntegrityError:
        bad_session.rollback()
    finally:
        bad_session.close()


def test_evidence_chunk_rejects_cross_workspace_job(session: Session) -> None:
    ws_a_id = run_b_id = job_b_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws_a = _make_workspace(uow, 1, "org-a")
        ws_b = _make_workspace(uow, 2, "org-b")
        repo_b = _make_repo(uow, ws_b.id, 200, "org-b", "repo-b", "org-b/repo-b")
        run_b = _make_run(uow, ws_b.id, repo_b.id, 5000)
        job_b = uow.workflow_jobs.create(
            workflow_run_id=run_b.id,
            github_job_id=6000,
            name="test",
            runner_name="ubuntu-latest",
            status="completed",
            conclusion="failure",
            started_at=datetime(2026, 12, 1, 10, 1, 0, tzinfo=UTC),
            completed_at=datetime(2026, 12, 1, 10, 4, 0, tzinfo=UTC),
            log_status="redacted",
        )
        uow.commit()
        ws_a_id = ws_a.id
        run_b_id = run_b.id
        job_b_id = job_b.id

    bad_session = Session(bind=session.get_bind())
    try:
        bad_chunk = EvidenceChunk(
            id=uuid.uuid4(),
            workspace_id=ws_a_id,
            repository_id=uuid.uuid4(),
            workflow_run_id=run_b_id,
            workflow_job_id=job_b_id,
            source_type="job_log",
            source_ref="ref",
            redacted_text="text",
            content_hash="sha256:abc",
        )
        bad_session.add(bad_chunk)
        bad_session.commit()
        raise AssertionError("Composite FK should reject cross-workspace evidence/job pairing")
    except IntegrityError:
        bad_session.rollback()
    finally:
        bad_session.close()


# ---------------------------------------------------------------------------
# Case 4: WebhookDelivery workspace/repository consistency
# ---------------------------------------------------------------------------


def test_webhook_delivery_rejects_cross_workspace_repository(session: Session) -> None:
    ws_a_id = repo_b_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws_a = _make_workspace(uow, 1, "org-a")
        ws_b = _make_workspace(uow, 2, "org-b")
        repo_b = _make_repo(uow, ws_b.id, 200, "org-b", "repo-b", "org-b/repo-b")
        uow.commit()
        ws_a_id = ws_a.id
        repo_b_id = repo_b.id

    bad_session = Session(bind=session.get_bind())
    try:
        bad_delivery = WebhookDelivery(
            id=uuid.uuid4(),
            delivery_id="dv_cross_123",
            workspace_id=ws_a_id,
            repository_id=repo_b_id,
            event_name="workflow_run",
            action="completed",
            payload_sha256="abc",
            status="received",
            received_at=datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC),
        )
        bad_session.add(bad_delivery)
        bad_session.commit()
        raise AssertionError(
            "Composite FK should reject cross-workspace webhook/repository pairing"
        )
    except IntegrityError:
        bad_session.rollback()
    finally:
        bad_session.close()


# ---------------------------------------------------------------------------
# Case 5: DiagnosisEvidence cross-workspace rejection at database level
# ---------------------------------------------------------------------------


def test_diagnosis_evidence_rejects_cross_workspace_at_db_level(session: Session) -> None:
    """Database must reject linking a Workspace A diagnosis to Workspace B evidence."""
    ws_a_id = diag_a_id = evidence_b_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws_a = _make_workspace(uow, 1, "org-a")
        ws_b = _make_workspace(uow, 2, "org-b")
        repo_a = _make_repo(uow, ws_a.id, 100, "org-a", "repo-a", "org-a/repo-a")
        run_a = _make_run(uow, ws_a.id, repo_a.id, 7000)
        diagnosis_a = uow.diagnoses.create(
            workspace_id=ws_a.id,
            workflow_run_id=run_a.id,
            version=1,
            status="diagnosed",
            primary_category="DEPENDENCY",
            support_level="moderate",
            summary="Dep failure",
            structured_output_json={
                "status": "diagnosed",
                "run_summary": "Dep failure",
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
            latency_ms=None,
            token_usage_json=None,
        )
        repo_b = _make_repo(uow, ws_b.id, 200, "org-b", "repo-b", "org-b/repo-b")
        run_b = _make_run(uow, ws_b.id, repo_b.id, 8000)
        evidence_b = uow.evidence_chunks.create(
            workspace_id=ws_b.id,
            repository_id=repo_b.id,
            workflow_run_id=run_b.id,
            source_type="job_log",
            source_ref="ref-b",
            redacted_text="text-b",
            content_hash="sha256:bbb",
        )
        uow.commit()
        ws_a_id = ws_a.id
        diag_a_id = diagnosis_a.id
        evidence_b_id = evidence_b.id

    # DB-level: direct insert of cross-workspace link MUST be rejected.
    bad_session = Session(bind=session.get_bind())
    try:
        bad_link = DiagnosisEvidence(
            id=uuid.uuid4(),
            workspace_id=ws_a_id,  # Workspace A workspace_id
            diagnosis_id=diag_a_id,  # Workspace A diagnosis
            evidence_chunk_id=evidence_b_id,  # Workspace B evidence
            claim_key="claim-1",
            citation_valid=True,
            validation_note="cross-ws",
        )
        bad_session.add(bad_link)
        bad_session.commit()
        raise AssertionError(
            "Composite FK should reject cross-workspace diagnosis/evidence pairing"
        )
    except IntegrityError:
        bad_session.rollback()
    finally:
        bad_session.close()


def test_diagnosis_evidence_allows_multiple_evidence_per_claim(session: Session) -> None:
    """Same-workspace diagnosis can link multiple evidence chunks to one claim."""
    ws_id = diag_id = ev_a_id = ev_b_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws = _make_workspace(uow, 1, "org-a")
        repo = _make_repo(uow, ws.id, 100, "org-a", "repo-a", "org-a/repo-a")
        run = _make_run(uow, ws.id, repo.id, 10000)
        diagnosis = uow.diagnoses.create(
            workspace_id=ws.id,
            workflow_run_id=run.id,
            version=1,
            status="diagnosed",
            primary_category="DEPENDENCY",
            support_level="moderate",
            summary="Dep failure",
            structured_output_json={
                "status": "diagnosed",
                "run_summary": "Dep failure",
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
            latency_ms=None,
            token_usage_json=None,
        )
        ev_a = uow.evidence_chunks.create(
            workspace_id=ws.id,
            repository_id=repo.id,
            workflow_run_id=run.id,
            source_type="job_log",
            source_ref="ref-a",
            redacted_text="text-a",
            content_hash="sha256:aaa",
        )
        ev_b = uow.evidence_chunks.create(
            workspace_id=ws.id,
            repository_id=repo.id,
            workflow_run_id=run.id,
            source_type="job_log",
            source_ref="ref-b",
            redacted_text="text-b",
            content_hash="sha256:bbb",
        )
        uow.diagnosis_evidence.link(
            workspace_id=ws.id,
            diagnosis_id=diagnosis.id,
            evidence_chunk_id=ev_a.id,
            claim_key="dependency-error",
        )
        uow.diagnosis_evidence.link(
            workspace_id=ws.id,
            diagnosis_id=diagnosis.id,
            evidence_chunk_id=ev_b.id,
            claim_key="dependency-error",
        )
        uow.commit()
        ws_id = ws.id
        diag_id = diagnosis.id
        ev_a_id = ev_a.id
        ev_b_id = ev_b.id

    with UnitOfWork(session, close_on_exit=False) as uow:
        links = uow.diagnosis_evidence.get_by_diagnosis(workspace_id=ws_id, diagnosis_id=diag_id)
        claim_keys = [link.claim_key for link in links]
        assert claim_keys.count("dependency-error") == 2
        evidence_ids = {link.evidence_chunk_id for link in links}
        assert evidence_ids == {ev_a_id, ev_b_id}


def test_diagnosis_evidence_rejects_duplicate_reference(session: Session) -> None:
    diag_id = ev_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws = _make_workspace(uow, 1, "org-a")
        repo = _make_repo(uow, ws.id, 100, "org-a", "repo-a", "org-a/repo-a")
        run = _make_run(uow, ws.id, repo.id, 11000)
        diagnosis = uow.diagnoses.create(
            workspace_id=ws.id,
            workflow_run_id=run.id,
            version=1,
            status="diagnosed",
            primary_category="DEPENDENCY",
            support_level="moderate",
            summary="Dep failure",
            structured_output_json={
                "status": "diagnosed",
                "run_summary": "Dep failure",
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
            latency_ms=None,
            token_usage_json=None,
        )
        ev = uow.evidence_chunks.create(
            workspace_id=ws.id,
            repository_id=repo.id,
            workflow_run_id=run.id,
            source_type="job_log",
            source_ref="ref",
            redacted_text="text",
            content_hash="sha256:ccc",
        )
        uow.diagnosis_evidence.link(
            workspace_id=ws.id,
            diagnosis_id=diagnosis.id,
            evidence_chunk_id=ev.id,
            claim_key="dependency-error",
        )
        uow.commit()
        diag_id = diagnosis.id
        ev_id = ev.id

    bad_session = Session(bind=session.get_bind())
    try:
        bad_link = DiagnosisEvidence(
            id=uuid.uuid4(),
            workspace_id=ws.id,  # Same workspace as diagnosis and evidence
            diagnosis_id=diag_id,
            evidence_chunk_id=ev_id,
            claim_key="dependency-error",
            citation_valid=True,
            validation_note="dup",
        )
        bad_session.add(bad_link)
        bad_session.commit()
        raise AssertionError("Unique constraint should reject duplicate reference")
    except IntegrityError:
        bad_session.rollback()
    finally:
        bad_session.close()


# ---------------------------------------------------------------------------
# Case 8: Wrong workspace accesses FailureFingerprint
# ---------------------------------------------------------------------------


def test_failure_fingerprint_rejects_cross_workspace_access(session: Session) -> None:
    ws_a_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws_a = _make_workspace(uow, 1, "org-a")
        ws_b = _make_workspace(uow, 2, "org-b")
        repo_b = _make_repo(uow, ws_b.id, 200, "org-b", "repo-b", "org-b/repo-b")
        uow.failure_fingerprints.create(
            repository_id=repo_b.id,
            workflow_id=2000,
            failure_category="DEPENDENCY",
            normalized_signature="sig",
            signature_hash="hash-b",
        )
        repo_a = _make_repo(uow, ws_a.id, 300, "org-a", "repo-a", "org-a/repo-a")
        uow.commit()
        ws_a_id = ws_a.id

    # Workspace A should not find Workspace B's fingerprint through a
    # workspace-scoped query. The fingerprint belongs to Workspace B's repo.
    with UnitOfWork(session, close_on_exit=False) as uow:
        found = uow.failure_fingerprints.get_by_signature(
            repository_id=repo_a.id,
            workflow_id=2000,
            signature_hash="hash-b",
            workspace_id=ws_a_id,
        )
        assert found is None

    # Workspace B should find its own fingerprint with the correct workspace.
    with UnitOfWork(session, close_on_exit=False) as uow:
        found = uow.failure_fingerprints.get_by_signature(
            repository_id=repo_b.id,
            workflow_id=2000,
            signature_hash="hash-b",
            workspace_id=ws_b.id,
        )
        assert found is not None
        assert found.signature_hash == "hash-b"


# ---------------------------------------------------------------------------
# Case 9: WebhookDelivery workspace-scoped retrieval and dedup
# ---------------------------------------------------------------------------


def test_webhook_delivery_scoped_retrieval(session: Session) -> None:
    """Workspace-scoped get_by_delivery_id only returns deliveries for the
    owning workspace."""
    ws_a_id = ws_b_id = delivery_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws_a = _make_workspace(uow, 1, "org-a")
        ws_b = _make_workspace(uow, 2, "org-b")
        delivery = uow.webhook_deliveries.create(
            workspace_id=ws_a.id,
            delivery_id="dv_test_123",
            repository_id=None,
            event_name="workflow_run",
            action="completed",
            payload_sha256="abc",
            status="received",
            received_at=datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC),
        )
        uow.commit()
        ws_a_id = ws_a.id
        ws_b_id = ws_b.id
        delivery_id = delivery.id

    # Owning workspace can retrieve.
    with UnitOfWork(session, close_on_exit=False) as uow:
        found = uow.webhook_deliveries.get_by_delivery_id(
            workspace_id=ws_a_id, delivery_id="dv_test_123"
        )
        assert found is not None
        assert found.id == delivery_id

    # Other workspace cannot retrieve the same delivery.
    with UnitOfWork(session, close_on_exit=False) as uow:
        assert (
            uow.webhook_deliveries.get_by_delivery_id(
                workspace_id=ws_b_id, delivery_id="dv_test_123"
            )
            is None
        )


def test_webhook_delivery_dedup_exists_by_delivery_id(session: Session) -> None:
    """exists_by_delivery_id returns True only after a delivery is stored."""
    ws_id = None
    with UnitOfWork(session, close_on_exit=False) as uow:
        ws = _make_workspace(uow, 1, "org-a")
        uow.commit()
        ws_id = ws.id

    # Not yet stored.
    with UnitOfWork(session, close_on_exit=False) as uow:
        assert uow.webhook_deliveries.exists_by_delivery_id("dv_new_456") is False

    # Stored.
    with UnitOfWork(session, close_on_exit=False) as uow:
        uow.webhook_deliveries.create(
            workspace_id=ws_id,
            delivery_id="dv_new_456",
            repository_id=None,
            event_name="workflow_run",
            action="completed",
            payload_sha256="abc",
            status="received",
            received_at=datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC),
        )
        uow.commit()

    # Now exists.
    with UnitOfWork(session, close_on_exit=False) as uow:
        assert uow.webhook_deliveries.exists_by_delivery_id("dv_new_456") is True
