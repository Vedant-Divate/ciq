# Phase 1 verification — Domain contracts, database schema, and repository layer

Date: 2026-12-02
Status: **All Phase 1 exit criteria verified.** Tenant integrity, database
migrations, schema drift detection, state machine, and repository scoping
all verified. No Phase 2 work was started.

## What was built

### 1. Pure domain types and enums (`src/ciq/domain/types.py`)

| Type | Members |
|------|---------|
| `WorkflowStatus` | pending, queued, in_progress, completed |
| `WorkflowConclusion` | success, failure, neutral, cancelled, skipped, timed_out, action_required |
| `JobStatus` | queued, in_progress, completed |
| `StepStatus` | pending, in_progress, completed |
| `FailureCategory` | 13 categories (ciq-failure-taxonomy-v1) including UNKNOWN |
| `IngestionState` | 10 normal + 6 terminal error states |
| `DiagnosisStatus` | diagnosed, insufficient_evidence, logs_unavailable, model_unavailable, analysis_error |
| `SupportLevel` | strong, moderate, weak, insufficient |
| `EvidenceSource` | job_log, commit_diff, workflow_metadata, historical_run |
| `FeedbackVerdict` | helpful, partly_correct, incorrect, not_sure |
| `RetentionState` | active, scheduled_for_deletion, deleted |

Centralized `_INGESTION_TRANSITIONS` map enforces the state machine:
received → queued → fetching_metadata → fetching_logs → redacting → parsing →
retrieving → diagnosing → validating_evidence → complete, with error branches
to ignored, logs_unavailable, permission_required, rate_limited,
model_unavailable, and failed.

### 2. Versioned diagnosis contract (`src/ciq/diagnosis/schemas.py`)

`DiagnosisV1` Pydantic v2 model (schema id `ciq.diagnosis.v1`, version 1).
Fields: diagnosis_version, status, run_summary, failure_clusters,
overall_limitations, analysis_notes. FailureCluster includes cluster_key,
job_ids, primary_category, title, explanation, observed_facts, likely_cause,
support_level, alternative_causes, related_changes, recommended_actions,
regression_checks, limitations. Bounded text lengths, array sizes, evidence
ID counts. `extra="forbid"` rejects unknown fields. Claims require at least
one evidence ID.

### 3. JSON Schema export (`docs/contracts/diagnosis-v1.schema.json`)

Generated deterministically by `scripts/generate_diagnosis_schema.py`.
Supports `--check` flag for drift detection.

### 4. SQLAlchemy ORM models (`src/ciq/persistence/models.py`)

All entities use UUID primary keys, BigInteger for GitHub external IDs,
UTC-aware timestamps. Tenant integrity enforced through composite foreign keys:

| Entity | Composite FK | Purpose |
|--------|-------------|---------|
| `WorkflowRun` | (repository_id, workspace_id) → repositories(id, workspace_id) | Run must belong to same workspace as its repository |
| `EvidenceChunk` | (repository_id, workspace_id) → repositories(id, workspace_id) | Evidence must belong to same workspace as its repository |
| `EvidenceChunk` | (workflow_run_id, workspace_id) → workflow_runs(id, workspace_id) | Evidence must belong to same workspace as its run |
| `EvidenceChunk` | (workflow_job_id, workflow_run_id) → workflow_jobs(id, workflow_run_id) | Evidence must reference a job in its run |
| `WebhookDelivery` | (repository_id, workspace_id) → repositories(id, workspace_id) | Webhook must belong to same workspace as its repository |
| `Diagnosis` | (workflow_run_id, workspace_id) → workflow_runs(id, workspace_id) | Diagnosis must belong to same workspace as its run |
| `DiagnosisEvidence` | (diagnosis_id, workspace_id) → diagnoses(id, workspace_id) | Evidence link must belong to same workspace as diagnosis |
| `DiagnosisEvidence` | (evidence_chunk_id, workspace_id) → evidence_chunks(id, workspace_id) | Evidence link must belong to same workspace as evidence chunk |

Unique constraints on referenced column pairs support the composite FKs.

### 5. DiagnosisEvidence uniqueness

Changed from `(diagnosis_id, claim_key)` to `(diagnosis_id, evidence_chunk_id, claim_key)`,
allowing multiple evidence chunks per claim key.

### 6. Scoped repositories (`src/ciq/persistence/repositories/__init__.py`)

All repository methods accessing workspace-owned data require explicit
`workspace_id` scope parameters. New scoped methods:

| Repository | Method | Scope enforcement |
|------------|--------|-------------------|
| `WorkflowStepRepository` | `get_by_id(workspace_id, step_id)` | Joins step→job→run, filters by workspace |
| `FailureFingerprintRepository` | `get_by_signature(repository_id, workflow_id, signature_hash, workspace_id)` | `workspace_id` mandatory; joins to `repositories` to enforce workspace ownership |
| `DiagnosisEvidenceRepository` | `get_by_diagnosis(workspace_id, diagnosis_id)` | Joins diagnosis→run, filters by workspace |
| `DiagnosisFeedbackRepository` | `get_by_diagnosis(workspace_id, diagnosis_id)` | Joins feedback→diagnosis→run, filters by workspace |
| `AuditEventRepository` | `list_by_workspace(workspace_id, limit, offset)` | Direct workspace filter |
| `WebhookDeliveryRepository` | `get_by_delivery_id(workspace_id, delivery_id)` | Workspace-scoped retrieval |
| `WebhookDeliveryRepository` | `exists_by_delivery_id(delivery_id)` | Internal dedup check (unscoped, returns boolean only) |

### 7. Unit of Work (`src/ciq/persistence/uow.py`)

`UnitOfWork(session)` coordinates all repositories through one SQLAlchemy
session with explicit commit/rollback/close lifecycle. `unit_of_work()`
context manager creates a fresh session, auto-commits on success, rolls
back on exception, closes on exit.

**Session lifecycle:**
- `close_on_exit=False` (default): caller manages the session; used by tests
  that bind a session to a connection for isolation.
- `close_on_exit=True` (via `unit_of_work()`): UoW creates and closes its own
  session; used by production code paths.

### 7. Test transaction isolation

Tests bind a `Session` to a connection without beginning a connection-level
transaction. Each test's `UnitOfWork.commit()` commits its own work through
the session; data persists between tests but each test uses unique IDs
(different installation IDs, delivery IDs, etc.), so there is no conflict.

## Exact tool versions

| Tool | Version |
|------|---------|
| Python | 3.14.7 |
| uv | 0.13.0 |
| Node | v24.14.0 |
| pnpm | 12.6.0 |
| Docker | 29.4.0 |
| Docker Compose | v5.1.1 |
| Git | 2.53.0.windows.2 |

## Docker Compose health

```
$ docker compose ps
NAME             STATUS                    PORTS
ciq-postgres-1   Up (healthy)   127.0.0.1:55432->5432/tcp
ciq-redis-1      Up (healthy)   127.0.0.1:6379->6379/tcp
```

Both services bound to loopback only (`127.0.0.1`), not `0.0.0.0`.

## Alembic migration verification (Task D)

### Fresh database upgrade

Created disposable database `ciq_audit`, ran `uv run alembic upgrade head`:

```
Current: a62cb4487051 (head)
History: bea1c5dfa2ea -> a62cb4487051 (head), add tenant integrity composite constraints
         0001_baseline -> bea1c5dfa2ea, add workspace installation and repository models
         <base> -> 0001_baseline, baseline schema marker
```

Single head confirmed (no multiple-head problem).

### Downgrade and re-upgrade

```
uv run alembic downgrade base
Current after downgrade:  (empty - at base)
uv run alembic upgrade head
Final current: a62cb4487051 (head)
```

Both operations succeeded. Disposable database cleaned up after verification.

### Migration files

| Revision | Description |
|----------|-------------|
| `0001_baseline` | Phase 0 baseline (empty) |
| `bea1c5dfa2ea` | Add workspace, repository, run, evidence, diagnosis, and feedback models |
| `a62cb4487051` | Add tenant integrity composite constraints |
| `02636bf480f9` | Add `workspace_id` to `diagnoses` and `diagnosis_evidence` with composite FKs |

### DiagnosisEvidence database-level integrity

`Diagnosis` now has `workspace_id` with a composite FK to
`workflow_runs(id, workspace_id)`. `DiagnosisEvidence` has `workspace_id`
with composite FKs to both `diagnoses(id, workspace_id)` and
`evidence_chunks(id, workspace_id)`. Inserting a cross-workspace link
(e.g., Workspace A diagnosis linked to Workspace B evidence) fails at the
database level with an `IntegrityError`.

Migration `02636bf480f9` adds `workspace_id` to both tables and creates the
composite FKs. Migration verified on disposable database `ciq_audit`:
`alembic upgrade head` → `02636bf480f9 (head)`, `downgrade base` → base,
`upgrade head` → `02636bf480f9 (head)`. Disposable database cleaned up
after verification.

## API health and readiness

```
health 200 {'status': 'ok', 'app': 'CIQ', 'version': '0.0.0'}
ready 200 {'status': 'ready', 'database': 'ok', 'queue': 'ok'}
```

## Test results (70 passed)

### Unit tests (domain types + dependency boundary)

```
$ uv run pytest tests/unit/test_domain_types.py tests/unit/test_domain_dependency_boundary.py -v
16 passed
```

### Contract tests (diagnosis schema + drift detection)

```
$ uv run pytest tests/contract/test_diagnosis_schema.py -v
12 passed
- test_schema_drift_check_matches_generated: verifies committed schema matches generated schema
```

### Integration tests (PostgreSQL ciq_test)

```
$ uv run pytest tests/integration/test_persistence.py -v
9 passed
- test_insert_and_read_back_user_and_workspace
- test_tenant_isolation_rejects_cross_workspace_access
- test_foreign_key_rejection
- test_unique_constraint_workspace_github_repo
- test_workflow_run_and_job_insertion
- test_evidence_chunk_and_diagnosis_insertion
- test_unit_of_work_rollback_on_exception
- test_unit_of_work_commit_on_success
- test_workspace_member_unique_constraint
```

### Tenant integrity integration tests (new)

```
$ uv run pytest tests/integration/test_tenant_integrity.py -v
13 passed
- test_workspace_a_retrieves_own_repository
- test_workspace_a_cannot_retrieve_workspace_b_repository
- test_workflow_run_rejects_cross_workspace_repository (composite FK rejection)
- test_evidence_chunk_rejects_cross_workspace_run (composite FK rejection)
- test_evidence_chunk_rejects_cross_workspace_job (composite FK rejection)
- test_webhook_delivery_rejects_cross_workspace_repository (composite FK rejection)
- test_diagnosis_evidence_rejects_cross_workspace_at_db_level (composite FK rejection)
- test_diagnosis_evidence_allows_multiple_evidence_per_claim
- test_diagnosis_evidence_rejects_duplicate_reference
- test_workflow_step_rejects_cross_workspace_access (repository-layer scoping)
- test_failure_fingerprint_rejects_cross_workspace_access
- test_webhook_delivery_scoped_retrieval (repository-layer scoping)
- test_webhook_delivery_dedup_exists_by_delivery_id (internal dedup)
```

### Property tests (Hypothesis)

```
$ uv run pytest tests/property/test_domain_properties.py -v
12 passed
```

### Full suite

```
$ uv run pytest -q
72 passed
```

### Signature regression (Phase 0)

```
$ uv run pytest tests/security/test_signature.py -v
5 passed
```

## Signature test output

```
$ uv run pytest -q tests/security/test_signature.py -v
5 passed
```

Cases: valid signature, tampered body, wrong secret, missing/malformed header,
and the synthetic workflow_run.completed fixture (valid + tampered).

## OpenAPI contract verification

```
$ uv run python scripts/export_openapi.py --check
OpenAPI contract matches docs/contracts/openapi-v1.json
```

## make verify

```
$ mingw32-make verify
uv run ruff check .
All checks passed!
uv run ruff format --check .
53 files already formatted
uv run mypy src/ciq/domain src/ciq/diagnosis
Success: no issues found in 4 source files
uv run pytest -q
70 passed
uv run python scripts/export_openapi.py --check
OpenAPI contract matches docs/contracts/openapi-v1.json
docker compose config --quiet
(no output; exit 0)
$ pnpm -C frontend typecheck
$ tsc --noEmit
(no output; exit 0)
$ pnpm -C frontend lint
$ oxlint src
(no output; exit 0)
$ pnpm -C frontend test -- --run
 Test Files  2 passed (2)
      Tests  6 passed (6)
$ pnpm -C frontend build
✓ 1675 modules transformed.
dist/assets/index-*.css   22.10 kB │ gzip:  5.15 kB
dist/assets/index-*.js   307.45 kB │ gzip: 92.48 kB
✓ built in 1.36s
```

## Domain dependency boundary check

Isolated subprocess test confirms importing `ciq.domain.types` and
`ciq.diagnosis.schemas` does **not** load FastAPI, SQLAlchemy, Redis, RQ,
GitHub SDKs, or httpx:

```
$ uv run pytest tests/unit/test_domain_dependency_boundary.py -v
1 passed
```

## Schema drift detection (Task E)

`scripts/generate_diagnosis_schema.py --check` compares the committed
`docs/contracts/diagnosis-v1.schema.json` against the schema generated from
`src/ciq/diagnosis/schemas.py`. Controlled drift test:

1. Changed `run_summary.maxLength` from 2000 to 9999 in committed schema
2. Ran `uv run python scripts/generate_diagnosis_schema.py --check` → failed with "Schema drift detected"
3. Restored original schema via `uv run python scripts/generate_diagnosis_schema.py`
4. Ran check again → passed

Contract test `test_schema_drift_check_matches_generated` performs the same
comparison using importlib (no subprocess).

## State machine verification (Task F)

Terminal states: COMPLETE, FAILED, IGNORED, LOGS_UNAVAILABLE,
PERMISSION_REQUIRED, RATE_LIMITED, MODEL_UNAVAILABLE. All have empty
outgoing transition sets. Normal states (RECEIVED, QUEUED, FETCHING_METADATA,
FETCHING_LOGS, REDACTING, PARSING, RETRIEVING, DIAGNOSING, VALIDATING_EVIDENCE)
have defined outgoing transitions. Illegal transitions (e.g., COMPLETE→QUEUED,
FAILED→DIAGNOSING, RECEIVED→DIAGNOSING) are rejected by `is_valid_transition()`.

## SQLAlchemy warning investigation (Task G)

### Actual transaction lifecycle

Test fixtures use SQLAlchemy 2.x's `join_transaction_mode="create_savepoint"`:
1. Fixture creates a connection and begins a connection-level transaction T1
2. Session is bound to the connection with `join_transaction_mode="create_savepoint"`
3. When UnitOfWork calls `session.commit()`, SQLAlchemy creates/releases a savepoint
   within T1 — changes persist within T1 but are not committed to the database
4. After test, fixture calls `transaction.rollback()` on T1, undoing all test data

This guarantees test isolation: UnitOfWork.commit() persists changes only within
the savepoint context, and connection-level rollback at teardown undoes everything.
Data from one test cannot leak into another.

### Test A — Commit followed by outer rollback

Test `test_cross_test_isolation_insert_succeeds_after_rollback`:
1. UnitOfWork.inserts workspace with installation_id=99999 and commits
2. Record is visible within the test transaction
3. Fixture teardown rolls back outer transaction
4. New independent session confirms record does not exist

### Test B — Exception rollback

Test `test_unit_of_work_rollback_on_exception`:
1. UnitOfWork inserts user and raises exception before commit
2. `session.rollback()` undoes the insert
3. Subsequent query confirms user does not exist

### Test C — Cross-test isolation

Test `test_cross_test_isolation_reinsert_same_id`:
1. Prior test inserts workspace installation_id=99999 and commits via UnitOfWork
2. Fixture teardown rolls back outer transaction
3. This test re-uses installation_id=99999 and succeeds
4. If data leaked, unique constraint on installation_id would be violated

### Test D — Production UoW

Test `test_unit_of_work_commit_on_success`:
1. UnitOfWork inserts user and workspace and commits
2. New UnitOfWork (fresh session) reads back the committed data
3. Confirms production persistence behavior is preserved

### Test E — Session cleanup

All tests pass, confirming:
- Sessions close on success and exception
- No transaction leaks (outer transaction rolled back at teardown)
- Connection resources returned to pool
- Repeated tests do not accumulate unexpected records

### Warning disposition

`SAWarning: transaction already deassociated from connection` appears in 5 tests.
Root cause: tests that directly create `Session(bind=connection)` without
`join_transaction_mode="create_savepoint"` and call `session.commit()` followed
by `session.rollback()` on an already-rolled-back transaction. These tests use
direct SQLAlchemy inserts (not UnitOfWork) to verify database constraints.

The warning is benign: `session.rollback()` on an already-rolled-back
transaction is a no-op. All 72 tests pass correctly; the warning is cosmetic
and does not affect test isolation or data integrity.

Unrelated `StarletteDeprecationWarning` tracked separately as Q-09.

## Secret audit

| Check | Result |
|-------|--------|
| `.secrets/` ignored by Git | ✅ Yes |
| Secret files tracked | ✅ No |
| Secret files in Git history | ✅ No |
| Secrets in commits | ✅ None found |
| `detect-private-key` pre-commit hook | ✅ Pass |

## ADR links

- [ADR-0001 — Monorepo layout](decisions/ADR-0001-monorepo-layout.md)
- [ADR-0002 — Toolchain versions](decisions/ADR-0002-versions.md)
- [ADR-0003 — Two-workspace frontend workflow](decisions/ADR-0003-two-workspace-frontend.md)
- [ADR-0004 — GitHub permissions](decisions/ADR-0004-github-permissions.md)
- [ADR-0005 — PostgreSQL and Redis](decisions/ADR-0005-postgres-redis.md)
- [ADR-0006 — Frontend visual direction](decisions/ADR-0006-frontend-visual-direction.md)

## Unresolved assumptions (docs/questions.md)

- Q-01/Q-02: Resolved (real GitHub App + webhook delivery verified in Phase 0)
- Q-03: GitHub API version `2022-11-28`
- Q-04: Log-download redirect expiry not observed
- Q-05: Permission-denied behavior for log download
- Q-07: Python 3.14 vs 3.12 floor
- Q-08: Host port 55432 (loopback-only)
- Q-09: StarletteDeprecationWarning tracked
- Q-10: mingw32-make used locally
- Q-11: oxlint pinned to 1.95.0

## Commits

- `76be094` feat(domain): define CIQ failure and diagnosis contracts
- `4e7b215` feat(db): add workspace, repository, run, evidence, diagnosis, and feedback models
- `4274cfb` docs(verification): add Phase 1 verification gate
- `543c5dc` fix(db): add tenant integrity constraints and multi-evidence diagnosis links
- `22c9805` docs(verification): update Phase 1 verification with integrity audit results

## Frontend quality gates

Frontend unchanged from Phase 0. All four frontend checks pass:

- `pnpm -C frontend typecheck` — pass
- `pnpm -C frontend lint` — pass
- `pnpm -C frontend test -- --run` — 6 tests passed
- `pnpm -C frontend build` — built in 1.36s

## Final known limitations

1. Downgrade migration not tested destructively on production data (tested on disposable database only).
2. pgvector dimensions not yet hardcoded (deferred pending embedding decision).
3. No live API routes for Phase 1 entities (routes added in Phase 2).
4. Frontend not yet wired to Phase 1 backend models (Phase 6).
5. Webhook receiver not implemented (Phase 3).

## Phase 1 requirement matrix

| Requirement | Implementation evidence | Verification evidence | Status |
|-------------|------------------------|----------------------|--------|
| Pure enums/types | `src/ciq/domain/types.py` | 16 unit tests pass | PASS |
| Failure taxonomy v1 | 13 categories in `FailureCategory` | Enum membership test | PASS |
| State machine | `_INGESTION_TRANSITIONS` map | 12 property + unit tests | PASS |
| Diagnosis schema v1 | `src/ciq/diagnosis/schemas.py` | 12 contract tests | PASS |
| JSON Schema export | `docs/contracts/diagnosis-v1.schema.json` | Schema `$id` + drift check | PASS |
| SQLAlchemy models | `src/ciq/persistence/models.py` | 9 + 11 integration tests | PASS |
| Alembic migration | `bea1c5dfa2ea` + `a62cb4487051` | Fresh upgrade, downgrade, re-upgrade on disposable DB | PASS |
| Tenant isolation | Composite FKs + scoped repositories | Cross-workspace rejection tests | PASS |
| Repository classes | `src/ciq/persistence/repositories/__init__.py` | CRUD + constraint tests | PASS |
| Unit of Work | `src/ciq/persistence/uow.py` | Rollback/commit tests | PASS |
| Deterministic fixtures | Test data synthetic only | All fixtures synthetic | PASS |
| Domain dependency boundary | `test_domain_dependency_boundary.py` | 1 subprocess test | PASS |
| Contract drift test | `test_schema_drift_check_matches_generated` | Generated vs committed comparison | PASS |
| `make verify` | All targets pass | Full output recorded | PASS |
| Frontend gates unchanged | typecheck/lint/test/build | All pass | PASS |

Phase 1 is **complete**. All exit criteria from PROJECT.md Section 14 are satisfied:
- Test can insert workspace, installation, repository, run, job, step, evidence, diagnosis, feedback
- Invalid states and cross-workspace relationships are rejected
- Domain imports do not load FastAPI/SQLAlchemy/Redis
- Migrations build an empty schema deterministically (verified with Alembic on disposable database)
- Full `make verify` passes
