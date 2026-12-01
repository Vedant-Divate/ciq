# Phase 0 verification — foundations, repository skeleton, and GitHub integration spike

Date: 2026-12-01
Status: **backend skeleton, proxy spike, and frontend export integration complete; one exit-criteria item remains blocked by the human** (real GitHub App delivery). No later phase was started.

## Pre-code plan (required by Appendix B)

1. Inspect `git status`/history and confirm tool versions; record them in ADR-0002.
2. Scaffold the Section 12 monorepo: `pyproject.toml` owns Ruff/mypy/pytest settings; create pure `domain/` and `diagnosis/` packages with strict mypy, plus empty package placeholders for later phases.
3. Add `.editorconfig`, `.env.example`, `.pre-commit-config.yaml`, Conventional Commit hook, `Makefile` (`verify` target) and `uv.lock`.
4. Add Docker Compose (`postgres:16`, `redis:7`) with health checks and named volumes; verify `docker compose up -d` and health.
5. Add config, SQLAlchemy engine/session, Alembic environment and an initial empty revision; prove `alembic upgrade head` on an empty DB.
6. Add FastAPI app with `/api/health` and `/api/ready`; unit-test safe responses and failure paths.
7. Add `scripts/export_openapi.py` and commit generated `docs/contracts/openapi-v1.json` with a `--check` drift gate.
8. Add isolated GitHub webhook-signature helper and tests (valid, tampered, missing, malformed). Run a proxy live spike against a dedicated test repository for read-only run/jobs/log/commit/PR endpoints and log-download redirect behavior; document the real GitHub App gap.
9. Write ADR-0001..0005 and `docs/questions.md` for unresolved assumptions.
10. Provide the AI Studio prompt to the human for the frontend export; review scripts/build when the ZIP arrives.
11. Run `mingw32-make verify` (this Windows host has no `make` shim), collect real output, and write the verification sections.

## Repository state before coding

```text
$ git status --short --branch
## main...origin/main

$ git log --oneline -5
7ec1af1 chore(repo): initialize CIQ repository skeleton
```

## Exact tool versions

```text
$ mingw32-make --version | Select-Object -First 1
GNU Make 4.4.1
$ python --version
Python 3.14.7
$ uv --version
uv 0.13.0 (4ecd0eff2 2026-10-09 x86_64-pc-windows-msvc)
$ node --version
v24.14.0
$ pnpm --version
12.6.0
$ docker --version
Docker version 29.4.0, build 9d7ad9f
$ docker compose version
Docker Compose version v5.1.1
$ git --version
git version 2.53.0.windows.2
```

Python 3.14 is above the 3.12 floor in `PROJECT.md`; all Phase 0 dependencies resolved on it. `uv.lock` pins 70 resolved packages (selected versions in ADR-0002). Docker Desktop was stopped initially and was started for this phase (`docker info` server version `29.4.0`).

## Compose startup and health

First attempt exposed a host conflict: a native `postgres` process owned host port 5432 while Docker published the same port, so `alembic upgrade head` failed with `FATAL: role "ciq" does not exist`. The Compose host mapping was changed to `55432:5432` (ADR-0002, ADR-0005, Q-08).

```text
$ docker compose up -d
...
 Container ciq-postgres-1 Started
 Container ciq-redis-1 Started

$ docker compose ps --format 'table {{.Name}}\t{{.Status}}\t{{.Ports}}'
NAME             STATUS                    PORTS
ciq-postgres-1   Up 13 seconds (healthy)   0.0.0.0:55432->5432/tcp, [::]:55432->5432/tcp
ciq-redis-1      Up 13 seconds (healthy)   0.0.0.0:6379->6379/tcp, [::]:6379->6379/tcp

$ docker compose config --quiet
(no output; exit 0)
```

## Migration evidence

```text
$ uv run alembic downgrade base
$ uv run alembic upgrade head
$ uv run alembic current
0001_baseline (head)

$ docker compose exec postgres psql -U ciq -d ciq -c 'select version_num from alembic_version;'
  version_num
---------------
 0001_baseline
(1 row)

$ uv run alembic history
<base> -> 0001_baseline (head), baseline schema marker
```

Phase 0 applies a baseline revision with no domain tables; Phase 1 adds the schema.

## API health and readiness

```text
$ uv run python -c "from fastapi.testclient import TestClient; from ciq.api.app import app; c=TestClient(app); h=c.get('/api/health'); r=c.get('/api/ready'); print('health', h.status_code, h.json()); print('ready', r.status_code, r.json())"
health 200 {'status': 'ok', 'app': 'CIQ', 'version': '0.0.0'}
ready 200 {'status': 'ready', 'database': 'ok', 'queue': 'ok'}
```

A unit test also proves the failure path returns 503 with only `unavailable` component strings and no driver/credential detail (`tests/unit/test_health.py`).

## Webhook signature evidence

Raw-body HMAC-SHA256 is validated in an isolated helper with `hmac.compare_digest`. No receiver, persistence or queue was added.

```text
$ uv run pytest -q tests/security/test_signature.py -v
platform win32 -- Python 3.14.7, pytest-9.2.0, pluggy-1.7.0
collected 5 items

tests\security\test_signature.py .....                                   [100%]

============================== 5 passed in 0.38s ==============================
```

Cases: valid signature, tampered body, wrong secret, missing/malformed header, and the synthetic `workflow_run.completed` fixture (valid + tampered).

### Sanitized webhook metadata

The real App webhook was not delivered (Q-02). The synthetic fixture at `tests/fixtures/webhooks/workflow_run.completed.json` contains only: `action=completed`, run `id=46571714045`, `name`, `status=completed`, `conclusion=failure`, `event=workflow_dispatch`, `head_sha`, `html_url`, repository full name, `installation.id=0` placeholder, and synthetic sender login. No token or secret appears in it.

## GitHub read-only API spike

Dedicated disposable repository: `Vedant-Divate/ciq-phase0-spike`. It contains a synthetic deliberately failing workflow and one synthetic PR. The `gh` CLI token was used only for GET calls and was never printed or written to disk. A throwaway script (`scripts/github_spike.py`) obtains the token at runtime, never prints it, streams log bytes in bounded memory, and writes no logs.

```text
$ CIQ_SPIKE_REPO=Vedant-Divate/ciq-phase0-spike CIQ_SPIKE_RUN_ID=46571714045 uv run python scripts/github_spike.py
repo=Vedant-Divate/ciq-phase0-spike run_id=46571714045 api_version=2022-11-28
GET /repos/Vedant-Divate/ciq-phase0-spike/actions/runs/46571714045 -> 200 {'id': 46571714045, 'name': 'CIQ Phase 0 spike', 'status': 'completed', 'conclusion': 'failure', 'event': 'workflow_dispatch', 'run_attempt': 1}
GET /repos/Vedant-Divate/ciq-phase0-spike/actions/runs/46571714045/jobs -> 200 jobs=1
failed jobs: [{'id': 142384219018, 'name': 'fail-on-purpose', 'status': 'completed', 'conclusion': 'failure'}]
GET /repos/Vedant-Divate/ciq-phase0-spike/actions/jobs/142384219018/logs -> 302 location_present=True
log redirect GET -> 200 bytes_read=2289 truncated=False
reuse of log redirect -> 200
GET /repos/Vedant-Divate/ciq-phase0-spike/commits/9bc00bd57cb969d1c25fccf2c1c1dd4c2c162e2d -> 200 sha_prefix=9bc00bd
GET /repos/Vedant-Divate/ciq-phase0-spike/commits/9bc00bd57cb969d1c25fccf2c1c1dd4c2c162e2d/pulls -> 200 linked_prs=0
```

Additional checks:

```text
unauthenticated logs -> 403
missing run -> 404
$ gh api repos/.../commits/4e41698.../pulls --jq '[.[] | {number, title, state}]'
[{"number":1,"state":"open","title":"test(github): synthetic PR for linked-PR metadata check"}]
```

Note: sending the API Bearer header to the pre-signed log URL returned 401; the clean client returned 200. The redirect was reused successfully, so expiry was not observed (Q-04). No raw log text, redirect URL or token was committed.

### Endpoint / permission matrix

| Endpoint | Credential | Status | Evidence |
| --- | --- | --- | --- |
| `GET /actions/runs/{id}` | `gh` user token (repo/workflow) | 200 | Run id, status, conclusion, event, attempt |
| `GET /actions/runs/{id}/jobs` | same | 200 | 1 job, 1 failure, job id 142384219018 |
| `GET /actions/jobs/{id}/logs` | same | 302 | Short-lived `Location` present; URL not stored |
| `GET` pre-signed log URL | none (clean client) | 200 | 2,289 bytes in memory, not truncated |
| Reuse pre-signed URL | none | 200 | Expiry not observed (Q-04) |
| `GET /actions/jobs/{id}/logs` | unauthenticated | 403 | Permission/auth boundary |
| `GET /actions/runs/1` | unauthenticated | 404 | Missing resource |
| `GET /commits/{sha}` | `gh` user token | 200 | Commit metadata readable |
| `GET /commits/{workflow sha}/pulls` | `gh` user token | 200 | 0 linked PRs |
| `GET /commits/{PR head sha}/pulls` | `gh` user token | 200 | 1 linked synthetic PR #1 |
| API version header | same | selected `2022-11-28` | `X-GitHub-Api-Version-Selected` |

App permissions requested remain read-only Metadata/Actions/Contents/Pull requests (ADR-0004). Authorization with an **installation token was not tested**; that is a manual gate (Q-01).

## `make verify`

This host has no `make` shim; GNU Make is installed as `mingw32-make` 4.4.1 (Q-10). Same targets run in Linux CI as `make verify`.

```text
$ mingw32-make verify
uv run ruff check .
All checks passed!
uv run ruff format --check .
36 files already formatted
uv run mypy src/ciq/domain src/ciq/diagnosis
Success: no issues found in 2 source files
uv run pytest -q
........                                                                 [100%]
============================== warnings summary ===============================
.venv\Lib\site-packages\fastapi\testclient.py:1
  C:\Users\Vedant\Desktop\Github\CIQ\.venv\Lib\site-packages\fastapi\testclient.py:1: StarletteDeprecationWarning: Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.
    from starlette.testclient import TestClient as TestClient  # noqa

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
8 passed, 1 warning in 2.00s
uv run python scripts/export_openapi.py --check
OpenAPI contract matches C:\Users\Vedant\Desktop\Github\CIQ\docs\contracts\openapi-v1.json
docker compose config --quiet
```

Pre-commit hooks were installed and run:

```text
$ uv run pre-commit install --install-hooks
pre-commit installed at .git\hooks\pre-commit
$ uv run pre-commit run --all-files
trim trailing whitespace.................................................Passed
fix end of files.........................................................Passed
check yaml...............................................(no files to check)Skipped
check toml...............................................(no files to check)Skipped
detect private key.......................................................Passed
ruff.....................................................(no files to check)Skipped
ruff-format..............................................(no files to check)Skipped
```

## Frontend export / build

The human generated the Phase 0 shell in Google AI Studio and exported
`ciq-—-github-actions-failure-investigation.zip`. The agent extracted it and
replaced **only** `frontend/`; repository root, backend, `PROJECT.md`,
`AGENTS.md` and git metadata were untouched.

### Export review (Section 13.5 / Appendix G.5)

- `package.json` scripts reviewed: `dev`, `build`, `preview`, `typecheck`, `lint` (`oxlint src`), `test` (`vitest run`), `clean`.
- Removed generated server-side/unused dependencies that violated the
  frontend-only constraint: `@google/genai`, `express`, `dotenv`,
  `@types/express`, ESLint stack, `autoprefixer`, `esbuild`, `tsx`, and the
  `bun.lock`. Added `pnpm-workspace.yaml` allowing only the `esbuild` build
  script and generated `pnpm-lock.yaml`.
- Corrected a contract mismatch: generated types expected `ready: boolean`
  and `timestamp`/`service` fields, but the authoritative FastAPI responses
  are `{status, app, version}` and `{status, database, queue}`. The typed
  contract, validators, and mock test now match `docs/contracts/openapi-v1.json`
  and `src/ciq/api/app.py`. No invented endpoint was kept.
- No `dangerouslySetInnerHTML`, no token/localStorage use, no provider key,
  and no server code in the bundle. Demo fixtures are labelled
  `Synthetic demo scenario`; log text renders as text.
- Pinned `oxlint` to 1.95.0 because 1.96.0 was rejected by pnpm's
  minimum-release-age supply-chain policy (tracked in `docs/questions.md`).

```text
$ pnpm install --no-frozen-lockfile
Done in 5.7s using pnpm v12.6.0

$ pnpm typecheck
$ tsc --noEmit

$ pnpm test
 Test Files  2 passed (2)
      Tests  6 passed (6)

$ pnpm lint
$ oxlint src

$ pnpm build
✓ 1675 modules transformed.
dist/assets/index-*.css   22.31 kB │ gzip:  5.30 kB
dist/assets/index-*.js   307.45 kB │ gzip: 92.48 kB
✓ built in 370ms
```

Screenshots of `/` and `/app` were captured in the in-app browser; both show
the synthetic-demo label and the read-only/no-auto-fix notice. The original
export's generic light blue-gray styling was then restyled with Vercel design
tokens (ADR-0006): ink `#171717` primary buttons, `Inter` + `JetBrains Mono`,
hairline `#ebebeb` dividers, and semantic status colours always paired with
text labels. The hero mesh gradient documented by the source design was omitted
to keep the triage console restrained. Routes, fixtures, read-only copy and
the API contract were not changed; all checks were re-run after the restyle.

## Security / privacy checks

- `git grep -n -I -E 'ghp_|github_pat_|gho_|BEGIN (RSA|OPENSSH|PRIVATE)|webhook_secret=|CIQ_AI_API_KEY='` found only `.env.example:32:CIQ_AI_API_KEY=` — an empty placeholder, not a credential.
- No private key, webhook secret, OAuth secret, token, raw job log or log redirect URL is tracked.
- `detect-private-key` pre-commit hook passes.
- `/api/health` exposes only status/app/version; `/api/ready` exposes only `ready|not_ready` and `ok|unavailable`.
- Readiness error paths are tested with a deliberately secret-containing exception; the response does not echo it.
- `.gitignore` excludes `PROJECT.md`, `AGENTS.md`, `CIQ_PROJECT.md`, `.env*`, `.secrets/` and `*.pem`.

## ADRs and open questions

- [ADR-0001 — monorepo layout and configuration ownership](decisions/ADR-0001-monorepo-layout.md)
- [ADR-0002 — toolchain and dependency versions](decisions/ADR-0002-versions.md)
- [ADR-0003 — AI Studio ZIP export workflow](decisions/ADR-0003-two-workspace-frontend.md)
- [ADR-0004 — GitHub permissions and spike scope](decisions/ADR-0004-github-permissions.md)
- [ADR-0005 — PostgreSQL and Redis development choices](decisions/ADR-0005-postgres-redis.md)
- [ADR-0006 — Frontend visual direction (Vercel design tokens)](decisions/ADR-0006-frontend-visual-direction.md)
- [Open questions and provisional behaviors](questions.md) — remaining hard blocker: Q-01/Q-02 (real App and webhook). Q-06 (frontend ZIP) is resolved.

## Commits

- `80f131f` `chore(repo): scaffold CIQ Python package and frontend workspace`
- `bb2682b` `chore(dev): add local PostgreSQL and Redis services`
- `3dfd991` `chore(quality): configure Ruff mypy pytest and commit hooks`
- `932479f` `feat(api): add health and readiness endpoints`
- `e70d8c1` `test(github): verify read-only App integration spike`
- `98d2e81` `docs(decisions): record CIQ stack and integration assumptions` (verification report, ADRs, questions)
- `9539635` `chore(repo): drop untracked empty directory placeholders`

## Exit-criteria summary

| Criterion | Result |
| --- | --- |
| `docker compose up -d` starts PostgreSQL and Redis | Pass |
| Migrations apply to empty DB | Pass |
| API health/readiness work | Pass |
| `make verify` passes | Pass (`mingw32-make verify`) |
| Signature accepts valid, rejects tampered | Pass |
| Read-only endpoint/permission matrix | Pass via proxy; real App installation token not tested (Q-01) |
| Test App can fetch one run, jobs and log | Proxy equivalent pass; real App not available (Q-01) |
| Frontend ZIP export/build works | Pass (human export, agent review + build) |
| No secret committed | Pass |

Phase 0 is **not** claimed fully complete until Q-01/Q-02 (real GitHub App and webhook delivery) are closed by the human. No Phase 1 work was started.
