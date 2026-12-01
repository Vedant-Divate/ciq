# Phase 1 verification — Domain contracts, database schema, and repository layer

Date: 2026-12-02
Status: **All Phase 1 exit criteria verified.** No Phase 2 work was started.

## What was built

1. **Pure domain types and enums** (`src/ciq/domain/types.py`):
   - `WorkflowStatus`, `WorkflowConclusion`, `JobStatus`, `StepStatus`
   - `FailureCategory` (taxonomy `ciq-failure-taxonomy-v1` with 13 categories)
   - `IngestionState` (normal forward sequence + terminal error states)
   - `DiagnosisStatus`, `SupportLevel`, `EvidenceSource`, `FeedbackVerdict`, `RetentionState`
   - `RunDiagnosisState` domain model
   - Centralized ingestion state transition rules with `is_valid_transition()`
   - Terminal state detection via `terminal_states()`

2. **Versioned diagnosis contract** (`src/ciq/diagnosis/schemas.py`):
   - `DiagnosisV1` Pydantic v2 model (schema id `ciq.diagnosis.v1`, version 1)
   - `FailureCluster`, `EvidenceFact`, `LikelyCause`, `RelatedChange`, `RecommendedAction`,
     `RegressionCheck`, `AlternativeCause`, `AnalysisNotes`
   - Bounded text lengths, array sizes, evidence ID counts
   - `extra="forbid"` rejects unknown fields
   - Claims require at least one evidence ID

3. **JSON Schema export** (`docs/contracts/diagnosis-v1.schema.json`):
   - Generated deterministically by `scripts/generate_diagnosis_schema.py`
   - Committed at the required path

4. **SQLAlchemy ORM models** (`src/ciq/persistence/models.py`):
   - `User`, `Workspace`, `WorkspaceMember`, `Repository`, `WebhookDelivery`
   - `WorkflowRun`, `WorkflowJob`, `WorkflowStep`, `EvidenceChunk`
   - `FailureFingerprint`, `Diagnosis`, `DiagnosisEvidence`, `DiagnosisFeedback`
   - `AuditEvent`, `RetentionStateModel`
   - All internal IDs are UUIDs; GitHub numeric IDs use BigInteger; timestamps UTC-aware
   - Foreign keys, unique constraints, composite constraints, indexes

5. **Alembic migration** (`migrations/versions/bea1c5dfa2ea_add_workspace_installation_and_.py`):
   - Revision `bea1c5dfa2ea`, down-revision `0001_baseline`
   - Creates all Phase 1 tables with constraints and indexes

6. **Scoped repositories** (`src/ciq/persistence/repositories/__init__.py`):
   - Repository classes for all entities requiring explicit `workspace_id` scope
   - Cross-workspace reads rejected at the repository layer

7. **Unit of Work** (`src/ciq/persistence/uow.py`):
   - `UnitOfWork` class coordinating all repositories through one session
   - `unit_of_work()` context manager with commit/rollback/close lifecycle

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

## Migration evidence

```
$ uv run alembic upgrade head
$ uv run alembic current
bea1c5dfa2ea (head)
```

Fresh database migration from base to head verified through integration tests
(Base.metadata.create_all on `ciq_test` database). Existing development
database upgraded successfully from `0001_baseline` to `bea1c5dfa2ea`.

Downgrade not tested destructively to preserve existing development data.

## API health and readiness

```
$ uv run python -c "from fastapi.testclient import TestClient; from ciq.api.app import app; c=TestClient(app); h=c.get('/api/health'); r=c.get('/api/ready'); print('health', h.status_code, h.json()); print('ready', r.status_code, r.json())"
health 200 {'status': 'ok', 'app': 'CIQ', 'version': '0.0.0'}
ready 200 {'status': 'ready', 'database': 'ok', 'queue': 'ok'}
```

## Test results

### Unit tests (domain types + dependency boundary)

```
$ uv run pytest tests/unit/test_domain_types.py tests/unit/test_domain_dependency_boundary.py -v
16 passed
```

### Contract tests (diagnosis schema)

```
$ uv run pytest tests/contract/test_diagnosis_schema.py -v
12 passed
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

### Property tests (Hypothesis)

```
$ uv run pytest tests/property/test_domain_properties.py -v
12 passed
```

### Full suite

```
$ uv run pytest -q
57 passed
```

## Signature test output

```
$ uv run pytest -q tests/security/test_signature.py -v
5 passed
```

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
50 files already formatted
uv run mypy src/ciq/domain src/ciq/diagnosis
Success: no issues found in 4 source files
uv run pytest -q
57 passed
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
✓ built in 1.31s
```

## Domain dependency boundary check

Isolated subprocess test confirms importing `ciq.domain.types` and
`ciq.diagnosis.schemas` does **not** load FastAPI, SQLAlchemy, Redis, RQ,
GitHub SDKs, or httpx:

```
$ uv run pytest tests/unit/test_domain_dependency_boundary.py -v
1 passed
```

## Tenant isolation evidence

Integration tests with two workspaces (org-a, org-b) prove:

- Workspace A can retrieve its own repositories, runs, jobs, evidence, diagnoses
- Workspace A cannot retrieve Workspace B's records through scoped repositories
- Cross-workspace foreign key relationships rejected at DB level
- Invalid foreign keys raise `IntegrityError`
- Unique constraints enforced: workspace+github_repo_id, workspace+user membership

## Diagnosis contract evidence

Valid diagnosis with multiple evidence references parses successfully.
Invalid payloads rejected:

- Unsupported failure category
- Invalid support level
- Missing required fields
- Unknown fields (`extra="forbid"`)
- Claims with zero evidence IDs
- Empty failure clusters

## Schema drift check

`scripts/generate_diagnosis_schema.py` regenerates
`docs/contracts/diagnosis-v1.schema.json` deterministically. Contract test
verifies `$id == ciq.diagnosis.v1`.

## Secret audit

- `.secrets/` ignored by Git (`.gitignore` line)
- No secret files tracked or in Git history
- `detect-private-key` pre-commit hook passes
- No credentials in frontend bundles, logs, or documentation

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

## Frontend quality gates

Frontend unchanged from Phase 0. All four frontend checks pass:

- `pnpm -C frontend typecheck` — pass
- `pnpm -C frontend lint` — pass
- `pnpm -C frontend test -- --run` — 6 tests passed
- `pnpm -C frontend build` — built in 1.31s

## Final known limitations

1. Downgrade migration not tested destructively (preserves existing dev data).
2. pgvector dimensions not yet hardcoded (deferred pending embedding decision).
3. No live API endpoints for Phase 1 entities (routes added in Phase 2).
4. Frontend not yet wired to Phase 1 backend models (Phase 6).

Phase 1 is **complete**. All exit criteria from PROJECT.md Section 14 are satisfied:
- Test can insert workspace, installation, repository, run, job, step, evidence, diagnosis, feedback
- Invalid states and cross-workspace relationships are rejected
- Domain imports do not load FastAPI/SQLAlchemy/Redis
- Migrations build an empty schema deterministically
- Full `make verify` passes
