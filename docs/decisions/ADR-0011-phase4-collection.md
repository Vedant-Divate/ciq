# ADR-0011: Phase 4 bounded metadata and log collection

- Status: accepted
- Date: 2027-01-01
- Phase: 4
- Owners: CIQ project (human-directed agent build)

## Context

Phase 3 (ADR-0010) durably accepts `workflow_run.completed` webhooks and
dispatches a worker job that claims the run to `fetching_metadata`
(Q-21). Phase 4 (PROJECT.md §8.2, §14 Phase 4) must fetch workflow-run and
job metadata and eligible job logs through the read-only GitHub App,
process them under strict size/archive limits, redact secrets before
persistence, segment by step, and store bounded evidence excerpts — never
persisting raw archives or signed download URLs, and never downloading
successful-run logs by default. The Phase 1 schema already contains
`workflow_jobs`, `workflow_steps`, and `evidence_chunks` (unused until
now); `GitHubAppClient` mints installation tokens but has no Actions
endpoints.

## Decision

- **Collection service** (`services/collection.py`) orchestrates one
  claimed run: short PostgreSQL transactions only at state boundaries
  (never held across HTTP), GitHub I/O outside transactions, and one
  transaction per job's evidence replacement. The RQ task first claims
  via the existing Phase 3 path (now resumable from any in-progress
  collection state), then runs collection in the same job so RQ's
  bounded retry policy covers transient failures; claiming and every
  later step are idempotent, so a retry re-fetches and atomically
  replaces that job's steps/evidence instead of duplicating.
- **State transitions** follow the existing domain machine:
  `fetching_metadata → fetching_logs → redacting → parsing`. `parsing`
  is the Phase 4 completion state (metadata stored, logs processed into
  redacted evidence); Phase 5 owns signal parsing from there. Terminal
  branches: `permission_required` (GitHub 401/403), `logs_unavailable`
  (all eligible job logs missing/malformed/oversized), `failed` via the
  existing dead-letter callback after bounded RQ retries. Rate limits
  and transient 5xx/timeouts raise into RQ retry and never mark a
  terminal state.
- **Conclusion policy** (PROJECT.md §8.2 + Phase 4 task 2): metadata is
  fetched and stored for every claimed run, but logs are downloaded
  only when the run conclusion is `failure`, `timed_out`, or
  `action_required` **and** the job conclusion is one of those three.
  Successful runs — and cancelled/skipped/neutral runs — never trigger
  a log download; skipped jobs are recorded as `skipped_policy`.
- **GitHub client** (`integrations/github`, extended `GitHubAppClient`
  plus pure response parsers): owner/repo/run/job identifiers come from
  validated database rows (never webhook fields), are format-checked
  and URL-quoted; pagination is constructed by CIQ (`per_page`/`page`)
  rather than following `Link` URLs; metadata/jobs responses are read
  with a hard streaming byte cap; the log endpoint is called with
  redirects disabled, the returned signed URL is validated (HTTPS, or
  loopback HTTP for local test servers), is never logged or persisted,
  and is downloaded immediately without the `Authorization` header
  under a streaming byte cap. Rate-limit responses (429, or 403 with
  `Retry-After` / `x-ratelimit-remaining: 0`) surface `Retry-After`.
  The installation token is minted per collection job, kept in memory,
  and never persisted.
- **Archive safety** (`ingestion/logs.py`): archives are processed
  entirely in memory from bounded bytes — never extracted to disk and
  never executed. Member count, per-member and total decompressed
  sizes, compression ratio, duplicate names, absolute/`..` paths,
  symlink entries, and nested archives are rejected; non-text members
  are skipped. Text is decoded UTF-8 with replacement; steps are
  segmented from the archive's job/step member layout (falling back to
  one unsegmented segment), preserving original line numbers.
- **Redaction** (`ingestion/redaction.py`) runs before persistence:
  PEM blocks removed whole; GitHub/cloud/Google token patterns,
  bearer tokens, credential assignments, URL credentials, and
  secret-named query parameters replaced with `[REDACTED...]`. Only
  per-rule counts are kept as an audit summary. Evidence chunks carry
  stable source references built from validated IDs, a SHA-256 content
  hash, a `truncated` flag, and `expires_at` (retention, default
  90 days). Raw archive bytes, raw lines, signed URLs, and tokens are
  never persisted or logged.
- **Schema**: two additive, reversible columns only —
  `evidence_chunks.truncated` and `workflow_jobs.log_error_code`
  (fixed codes only). No existing Phase 3 data is changed.
- **Observability**: a separate fixed-key Redis counter hash
  (`ciq:collection:counters`) — attempts, metadata/log success and
  failure, policy skips, retryable/permanent errors, partial outcomes.
  No repository, branch, run, or log-derived labels. Counters are
  best-effort exactly like Phase 3 ingestion counters.
- **Retrieval**: two workspace-scoped read endpoints
  (`GET /api/workspaces/{id}/runs/{run_id}` and
  `.../runs/{run_id}/evidence[/{evidence_id}]`) expose stored metadata
  and redacted evidence only, under the Phase 2 session/membership
  checks; cross-workspace IDs return 404.

## Consequences

- A worker crash mid-collection leaves the run in `fetching_metadata`,
  `fetching_logs`, or `parsing` with only fully committed per-job data
  visible; the RQ retry (or a redelivery of the same job) resumes and
  replaces job data atomically. Nothing is marked collected before its
  transaction commits.
- Rate limiting delays collection through RQ's existing bounded
  exponential backoff rather than in-worker sleeps.
- On Windows `SimpleWorker` provides no enforced job timeout (ADR-0010);
  all downloads/parsing are internally byte- and time-bounded by
  settings, and realistic long-running verification uses the Linux
  Docker (`SpawnWorker`) worker.
- `parsing` is a waiting state, not "diagnosis complete"; Phase 5 owns
  taxonomy/fingerprints from there.

## Verification

Unit tests cover response parsing/error mapping, redirect validation,
archive adversarial fixtures (traversal, bombs, duplicates, nested,
oversized, malformed, empty), redaction (seeded fake secrets, PEM,
idempotence), segmentation/line mapping, and the conclusion policy.
Integration tests exercise the real PostgreSQL + Redis/RQ flow with a
fake GitHub client (success, skip, partial, unavailable, permission,
rate-limit retry, duplicate/concurrent collection, crash-before-persist,
tenant isolation, evidence deletion), plus the POSIX `SpawnWorker`
test against a local HTTP GitHub stub. Hosted Linux verification runs
on the `phase-4` branch.
