# Local Webhook Testing Guide

This guide explains how to test the CIQ GitHub webhook endpoint locally using a tunnel/forwarder and the GitHub App test delivery.

## Prerequisites

- Docker and Docker Compose installed
- A GitHub App configured with the CIQ webhook URL
- The CIQ webhook secret configured in `.env`
- PostgreSQL and Redis running via Docker Compose

## 1. Start Local Services

```bash
# Start PostgreSQL and Redis
docker compose up -d

# Verify services are healthy
docker compose ps
```

Expected output:
```
NAME            STATUS          PORTS
ciq-postgres-1  Up (healthy)    55432:5432
ciq-redis-1     Up (healthy)    6379:6379
```

## 2. Apply Database Migrations

```bash
# Apply all migrations to the local database
uv run alembic upgrade head
```

## 3. Seed a Test Workspace and Repository

You need an active workspace with a mapped repository. You can either:

### Option A: Use the existing test setup (if available)

If you previously ran Phase 0/2 setup, you may already have:
- Installation ID: `187882769`
- Repository ID: `555001`
- Workspace mapped and active

### Option B: Create via API (requires GitHub OAuth)

1. Start the API:
   ```bash
   uv run uvicorn ciq.api.app:app --host 127.0.0.1 --port 8000
   ```
2. Complete GitHub OAuth flow at `http://localhost:8000/api/auth/github/start`
3. Select installation and enable monitoring for a test repository
4. Note the workspace ID and repository ID from the API response

### Option C: Direct database seeding (for quick testing)

```python
# Run a quick seed script
uv run python -c "
from ciq.persistence.uow import unit_of_work
from ciq.persistence.models import Workspace, Repository

with unit_of_work() as uow:
    ws = uow.workspaces.create(
        installation_id=187882769,
        account_login='your-github-login',
        account_type='User',
        status='active',
    )
    repo = uow.repositories.create(
        workspace_id=ws.id,
        github_repo_id=555001,
        owner='your-github-login',
        name='test-repo',
        full_name='your-github-login/test-repo',
        monitoring_enabled=True,
    )
    uow.commit()
    print(f'Workspace: {ws.id}, Repository: {repo.id}')
"
```

## 4. Configure Webhook Secret

Create `.env` with your webhook secret (never commit this file):

```bash
# .env
CIQ_GITHUB_WEBHOOK_SECRET=your-webhook-secret-from-github-app-settings
CIQ_DATABASE_URL=postgresql+psycopg://ciq:ciq-local-only@localhost:55432/ciq
CIQ_REDIS_URL=redis://localhost:6379/0
```

## 5. Start the CIQ API

```bash
# Terminal 1: Start the FastAPI application
uv run uvicorn ciq.api.app:app --host 127.0.0.1 --port 8000
```

The API will be available at `http://localhost:8000`.

## 6. Start the Tunnel/Forwarder

You need a public HTTPS URL that forwards to your local API. Options:

### Option A: smee.io (used in Phase 0)

1. Go to https://smee.io/new
2. Create a new channel
3. Set the GitHub App webhook URL to: `https://smee.io/YOUR_CHANNEL_ID`
4. Start the smee client:
   ```bash
   npx smee-client -u https://smee.io/YOUR_CHANNEL_ID -t http://localhost:8000/api/webhooks/github
   ```

### Option B: ngrok

```bash
ngrok http 8000
# Use the https URL shown (e.g., https://abc123.ngrok.io/api/webhooks/github)
```

### Option C: cloudflared

```bash
cloudflared tunnel --url http://localhost:8000
```

## 7. Configure GitHub App Webhook

In your GitHub App settings (https://github.com/settings/apps/YOUR_APP_NAME):

1. **Webhook URL**: Set to your tunnel URL (e.g., `https://smee.io/YOUR_CHANNEL_ID`)
2. **Webhook Secret**: Copy this to your `.env` as `CIQ_GITHUB_WEBHOOK_SECRET`
3. **Events**: Subscribe to `Workflow runs` (select `workflow_run`)
4. **Save changes**

## 8. Test with Simulator (Synthetic Payload)

```bash
# Send a synthetic signed webhook
uv run python scripts/simulate_workflow_webhook.py \
    --installation-id 187882769 \
    --repository-id 555001 \
    --run-id 987654321 \
    --conclusion failure
```

Expected response:
```json
{
  "status": "queued",
  "event": "workflow_run",
  "action": "completed",
  "reason": null,
  "workflow_run_id": "uuid-here",
  "webhook_delivery_id": "uuid-here"
}
```

## 9. Test with Real GitHub App Delivery

### Option A: Redeliver an existing delivery (recommended)

1. In GitHub App settings → Advanced → Recent Deliveries
2. Find a `workflow_run.completed` delivery for your test repository
3. Click **Redeliver**
4. Check smee.io/ngrok logs to see the delivery arrive
5. Verify API response and database state

### Option B: Trigger a real workflow run

1. Push a commit to your test repository that triggers a workflow
2. Wait for the workflow to complete (failure or success)
3. GitHub will deliver the webhook automatically

## 10. Verify End-to-End Processing

### Check API Response

The webhook endpoint should return `202 Accepted` with `status: "queued"`.

### Check Database State

```bash
# Query the database for the seeded workspace
uv run python -c "
from uuid import UUID
from sqlalchemy import select
from ciq.persistence.uow import unit_of_work
from ciq.persistence.models import WebhookDelivery, WorkflowRun, IngestionOutbox

workspace_id = UUID('...')  # use the workspace ID from seeding

with unit_of_work() as uow:
    print('=== Webhook Deliveries ===')
    for d in uow.session.execute(
        select(WebhookDelivery).where(WebhookDelivery.workspace_id == workspace_id)
    ).scalars():
        print(f'  {d.delivery_id}: {d.status} ({d.error_code})')

    print('=== Workflow Runs ===')
    for r in uow.session.execute(
        select(WorkflowRun).where(WorkflowRun.workspace_id == workspace_id)
    ).scalars():
        print(f'  {r.id}: {r.ingestion_status} (GH run {r.github_run_id} attempt {r.run_attempt})')

    print('=== Outbox ===')
    for o in uow.session.execute(
        select(IngestionOutbox).where(IngestionOutbox.workspace_id == workspace_id)
    ).scalars():
        print(f'  {o.id}: {o.status} (attempts: {o.dispatch_attempts})')
"
```

Expected state after successful ingestion:
- `WebhookDelivery`: status = `queued`
- `WorkflowRun`: ingestion_status = `queued`
- `IngestionOutbox`: status = `queued`, dispatch_attempts = 1

### Check Redis/RQ Queue

```bash
# Check Redis queue
uv run python -c "
from redis import Redis
from rq import Queue

redis = Redis.from_url('redis://localhost:6379/0')
queue = Queue('ciq-workflow-ingestion', connection=redis)
print(f'Queue count: {queue.count}')
for job in queue.jobs:
    print(f'  Job: {job.id}, Status: {job.get_status()}, Args: {job.args}')
"
```

### Start Worker and Verify Claim

POSIX `SpawnWorker` is the verified process-isolated execution path for CIQ.
On Windows, `uv run python -m ciq.workers.worker` selects `SimpleWorker`, which
executes jobs in-process without process-enforced death-penalty timeouts and is
**not** recommended for Phase 4 or longer-running jobs.

#### Recommended on Windows (and Phase 4): Linux Worker Container

Start the optional `worker` Compose profile alongside `postgres` and `redis`
while keeping the API and frontend running locally on Windows:

```bash
# Build and start postgres, redis, and the Linux SpawnWorker container
docker compose --profile worker up -d --build

# Check worker status and logs
docker compose --profile worker ps
docker compose --profile worker logs -f worker

# Stop and remove only the worker container (keeps postgres and redis running)
docker compose --profile worker stop worker
docker compose --profile worker rm -f worker
```

The `worker` container runs `uv run --no-sync python -m ciq.workers.worker` on
Debian Linux (`SpawnWorker`), waits for `postgres` and `redis` health checks,
and connects to the same database and Redis DB (`postgres:5432` and
`redis:6379/0`) as the host API. It does not run migrations on startup; continue
running `mingw32-make migrate` from the host as usual.

#### Native Host Worker (POSIX, or Windows for lightweight local dev only)

```bash
# Terminal 2: Start the worker (includes recovery loop)
uv run python -m ciq.workers.worker
```

The worker should:
1. Start the scheduler
2. Begin the recovery loop (logs every 5 seconds)
3. Claim the queued job and transition to `fetching_metadata`

Expected worker logs:
```
INFO outbox_scheduler_started queue=ciq-workflow-ingestion
INFO outbox_recovery attempted=0 queued=0 failed=0 dead_letter=0
INFO worker_claimed workflow_run_id=...
```

#### POSIX `SpawnWorker` Runtime Smoke Test

To verify `SpawnWorker` execution on Linux from a Windows host using the
Compose network:

```powershell
docker run --rm --network ciq_default -v "${PWD}:/app" -w /app `
  -e UV_PROJECT_ENVIRONMENT=/tmp/ciq-venv -e UV_PYTHON=3.12 `
  -e CIQ_TEST_ADMIN_DATABASE_URL=postgresql+psycopg://ciq:ciq-local-only@postgres:5432/ciq `
  -e CIQ_TEST_DATABASE_URL=postgresql+psycopg://ciq:ciq-local-only@postgres:5432/ciq_test `
  -e CIQ_TEST_REDIS_URL=redis://redis:6379/15 `
  ghcr.io/astral-sh/uv:0.6-python3.12-bookworm-slim `
  bash -lc 'uv sync --frozen --no-progress && uv run --no-sync pytest tests/integration/test_workflow_webhook_ingestion.py -k test_posix_spawn_worker_executes_in_child_process -v -s'
```

### Check Final State

After worker claim:
- `WebhookDelivery`: status = `processing`
- `WorkflowRun`: ingestion_status = `fetching_metadata`
- `IngestionOutbox`: status = `processing`, processing_attempts = 1

## 11. Clean Up

```bash
# Stop worker (Ctrl+C in worker terminal)
# Stop API (Ctrl+C in API terminal)
# Stop tunnel/forwarder
# Stop Docker services
docker compose down
```

## Troubleshooting

| Issue | Solution |
|-------|----------|
| `connection timeout expired` | Ensure Docker services are running: `docker compose ps` |
| `INVALID_SIGNATURE` | Check webhook secret matches GitHub App settings exactly |
| `UNKNOWN_INSTALLATION` | Verify workspace exists with correct installation_id |
| `UNKNOWN_REPOSITORY` | Verify repository exists in workspace with correct github_repo_id |
| `MONITORING_DISABLED` | Enable monitoring on the repository via API or DB |
| Queue count stays 0 | Check Redis connection; verify worker is running |
| Job stuck in `queued` | Start worker: `uv run python -m ciq.workers.worker` |

## Observability Counters

You can inspect the aggregate ingestion counters:

```bash
uv run python -c "
from ciq.services.observability import get_ingestion_counters
counters = get_ingestion_counters()
print(counters.get_all())
counters.close()
"
```

Counters track: `received`, `valid`, `rejected`, `duplicate`, `queued`, `retrying`, `dead_letter`.

Counter semantics:
- `received`: every request reaching the webhook receiver, including rejected ones
- `valid`: signed and structurally valid webhooks (HMAC + JSON + field validation all pass)
- `rejected`: invalid signature, oversized body, malformed payload
- `duplicate`: duplicate delivery ID or duplicate (repository, run, attempt)
- `queued`: successful effective queue dispatch to Redis/RQ (immediate + recovery)
- `retrying`: dispatch attempt that failed with retry state durably persisted
- `dead_letter`: durable transition into terminal dead-letter state

API and worker processes each create their own `IngestionCounters` Redis client
against the same shared Redis hash (`ciq:webhook:counters`). Counters are
best-effort: Redis failures are swallowed and never break ingestion or worker
processing. Owned Redis connections should be closed via `counters.close()`.

Counters reset when Redis is cleared/restarted. No metrics endpoint or dashboard
is exposed.
