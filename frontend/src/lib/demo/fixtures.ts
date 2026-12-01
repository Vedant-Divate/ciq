export const DEMO_SCENARIO_LABEL = 'Synthetic demo scenario' as const;

export interface DemoSummaryCardData {
  id: 'processed' | 'failed' | 'pending' | 'signatures';
  label: string;
  value: number;
  detail: string;
  scenarioLabel: typeof DEMO_SCENARIO_LABEL;
}

export type DemoAnalysisState = 'Analysis ready' | 'Pending analysis';

export type DemoFailureCategory =
  | 'Service dependency'
  | 'Type error'
  | 'Configuration'
  | 'Unclassified';

export interface DemoAttentionRun {
  id: string;
  scenarioLabel: typeof DEMO_SCENARIO_LABEL;
  repository: string;
  workflowFile: string;
  runNumber: number;
  branch: string;
  commitSha: string;
  failingStep: string;
  analysisState: DemoAnalysisState;
  failureCategory: DemoFailureCategory;
  signature: string;
  observedAtLabel: string;
  durationLabel: string;
  exitCode: number;
  observationSummary: string;
  logExcerptLines: string[];
}

export type DemoMonitoringState = 'Monitored' | 'Paused';

export interface DemoRepositoryRecord {
  id: string;
  scenarioLabel: typeof DEMO_SCENARIO_LABEL;
  fullName: string;
  defaultBranch: string;
  monitoringState: DemoMonitoringState;
  workflowsWatched: number;
  recentFailedRuns: number;
  lastSyncedLabel: string;
  scopeNote: string;
}

export const DEMO_WORKSPACE_ORG = 'acme-platform-demo';

export const DEMO_SUMMARY_CARDS: DemoSummaryCardData[] = [
  {
    id: 'processed',
    label: 'Processed runs',
    value: 128,
    detail: '14-day synthetic window',
    scenarioLabel: DEMO_SCENARIO_LABEL,
  },
  {
    id: 'failed',
    label: 'Failed runs',
    value: 19,
    detail: '14.8% of synthetic runs',
    scenarioLabel: DEMO_SCENARIO_LABEL,
  },
  {
    id: 'pending',
    label: 'Pending analyses',
    value: 3,
    detail: 'Awaiting parser pass',
    scenarioLabel: DEMO_SCENARIO_LABEL,
  },
  {
    id: 'signatures',
    label: 'Recurring signatures',
    value: 5,
    detail: 'Grouped across 4 workflows',
    scenarioLabel: DEMO_SCENARIO_LABEL,
  },
];

export const DEMO_ATTENTION_RUNS: DemoAttentionRun[] = [
  {
    id: 'demo-run-4812',
    scenarioLabel: DEMO_SCENARIO_LABEL,
    repository: 'acme-platform/checkout-service',
    workflowFile: 'ci.yml',
    runNumber: 4812,
    branch: 'main',
    commitSha: 'a4f91c2',
    failingStep: 'Run unit & contract tests',
    analysisState: 'Analysis ready',
    failureCategory: 'Service dependency',
    signature: 'ECONNREFUSED 127.0.0.1:5432 in integration-setup',
    observedAtLabel: '14m ago',
    durationLabel: '3m 42s',
    exitCode: 1,
    observationSummary:
      'Observed repeated TCP connection failures on port 5432 immediately after test runner startup. This pattern matches 3 prior synthetic runs in ci.yml.',
    logExcerptLines: [
      '2026-11-30T19:41:02.114Z [step: Run unit & contract tests] Starting integration suite...',
      '2026-11-30T19:41:03.409Z [db-pool] Connecting to postgres://127.0.0.1:5432/checkout_test',
      '2026-11-30T19:41:05.412Z Error: connect ECONNREFUSED 127.0.0.1:5432',
      '2026-11-30T19:41:05.413Z     at TCPConnectWrap.afterConnect [as oncomplete] (node:net:1607:16)',
      '2026-11-30T19:41:05.489Z Process completed with exit code 1.',
    ],
  },
  {
    id: 'demo-run-1904',
    scenarioLabel: DEMO_SCENARIO_LABEL,
    repository: 'acme-platform/billing-worker',
    workflowFile: 'release-check.yml',
    runNumber: 1904,
    branch: 'chore/node-22',
    commitSha: '9e20b17',
    failingStep: 'Typecheck & bundle',
    analysisState: 'Analysis ready',
    failureCategory: 'Type error',
    signature: "TS2345: Argument of type 'InvoiceDraft' is not assignable",
    observedAtLabel: '42m ago',
    durationLabel: '1m 58s',
    exitCode: 2,
    observationSummary:
      'TypeScript compiler exited with code 2 in src/ledger/finalize.ts due to a missing currencyPrecision property on InvoiceDraft.',
    logExcerptLines: [
      '2026-11-30T19:14:11.004Z > tsc --noEmit',
      '2026-11-30T19:14:14.882Z src/ledger/finalize.ts(84,21): error TS2345:',
      "2026-11-30T19:14:14.883Z   Argument of type 'InvoiceDraft' is not assignable to parameter of type 'FinalizedInvoiceInput'.",
      "2026-11-30T19:14:14.883Z   Property 'currencyPrecision' is missing in type 'InvoiceDraft'.",
      '2026-11-30T19:14:14.910Z Process completed with exit code 2.',
    ],
  },
  {
    id: 'demo-run-8731',
    scenarioLabel: DEMO_SCENARIO_LABEL,
    repository: 'acme-platform/web-console',
    workflowFile: 'e2e-smoke.yml',
    runNumber: 8731,
    branch: 'feat/billing-table',
    commitSha: '3c81d44',
    failingStep: 'Playwright smoke suite',
    analysisState: 'Pending analysis',
    failureCategory: 'Unclassified',
    signature: 'Pending log parser pass',
    observedAtLabel: '1h ago',
    durationLabel: '6m 11s',
    exitCode: 1,
    observationSummary:
      'Synthetic run is marked as pending analysis. In Phase 0, no background parser worker is running to classify pending logs.',
    logExcerptLines: [
      '2026-11-30T18:52:19.201Z [step: Playwright smoke suite] Running 14 tests using 2 workers',
      '2026-11-30T18:57:44.018Z [worker 1] Timeout of 30000ms exceeded waiting for selector [data-testid="invoice-row"]',
      '2026-11-30T18:57:44.512Z 1 failed, 13 passed (5.4m)',
      '2026-11-30T18:57:44.600Z Process completed with exit code 1.',
    ],
  },
  {
    id: 'demo-run-612',
    scenarioLabel: DEMO_SCENARIO_LABEL,
    repository: 'acme-platform/infra-modules',
    workflowFile: 'terraform-plan.yml',
    runNumber: 612,
    branch: 'infra/vpc-peering',
    commitSha: '7b12e09',
    failingStep: 'terraform validate',
    analysisState: 'Analysis ready',
    failureCategory: 'Configuration',
    signature: 'Unsupported attribute "subnet_ids" on module.net',
    observedAtLabel: '3h ago',
    durationLabel: '0m 49s',
    exitCode: 1,
    observationSummary:
      'Validation failed in environments/staging/main.tf line 38 where module.net outputs private_subnet_ids instead of subnet_ids.',
    logExcerptLines: [
      '2026-11-30T16:48:04.100Z [step: terraform validate] Validating module graph...',
      '2026-11-30T16:48:05.220Z Error: Unsupported attribute',
      '2026-11-30T16:48:05.221Z   on environments/staging/main.tf line 38, in resource "aws_vpc_endpoint" "s3":',
      '2026-11-30T16:48:05.221Z   38:   subnet_ids = module.net.subnet_ids',
      '2026-11-30T16:48:05.222Z This object does not have an attribute named "subnet_ids".',
    ],
  },
  {
    id: 'demo-run-4809',
    scenarioLabel: DEMO_SCENARIO_LABEL,
    repository: 'acme-platform/checkout-service',
    workflowFile: 'ci.yml',
    runNumber: 4809,
    branch: 'fix/cart-rounding',
    commitSha: '1d04fa8',
    failingStep: 'Run unit & contract tests',
    analysisState: 'Pending analysis',
    failureCategory: 'Unclassified',
    signature: 'Pending log parser pass',
    observedAtLabel: '5h ago',
    durationLabel: '3m 19s',
    exitCode: 1,
    observationSummary:
      'Synthetic run queued for classification. Read-only log excerpt shown below for local shell verification.',
    logExcerptLines: [
      '2026-11-30T14:51:09.002Z [step: Run unit & contract tests] Executing vitest run',
      '2026-11-30T14:51:15.441Z FAIL src/cart/totals.test.ts > rounds half-even tax cents',
      '2026-11-30T14:51:15.442Z AssertionError: expected 1999 to be 2000',
      '2026-11-30T14:51:15.610Z Process completed with exit code 1.',
    ],
  },
];

export const DEMO_REPOSITORIES: DemoRepositoryRecord[] = [
  {
    id: 'repo-checkout-service',
    scenarioLabel: DEMO_SCENARIO_LABEL,
    fullName: 'acme-platform/checkout-service',
    defaultBranch: 'main',
    monitoringState: 'Monitored',
    workflowsWatched: 2,
    recentFailedRuns: 7,
    lastSyncedLabel: '14m ago',
    scopeNote: 'actions:read, metadata:read',
  },
  {
    id: 'repo-billing-worker',
    scenarioLabel: DEMO_SCENARIO_LABEL,
    fullName: 'acme-platform/billing-worker',
    defaultBranch: 'main',
    monitoringState: 'Monitored',
    workflowsWatched: 1,
    recentFailedRuns: 4,
    lastSyncedLabel: '42m ago',
    scopeNote: 'actions:read, metadata:read',
  },
  {
    id: 'repo-web-console',
    scenarioLabel: DEMO_SCENARIO_LABEL,
    fullName: 'acme-platform/web-console',
    defaultBranch: 'main',
    monitoringState: 'Monitored',
    workflowsWatched: 3,
    recentFailedRuns: 5,
    lastSyncedLabel: '1h ago',
    scopeNote: 'actions:read, metadata:read',
  },
  {
    id: 'repo-infra-modules',
    scenarioLabel: DEMO_SCENARIO_LABEL,
    fullName: 'acme-platform/infra-modules',
    defaultBranch: 'main',
    monitoringState: 'Monitored',
    workflowsWatched: 2,
    recentFailedRuns: 3,
    lastSyncedLabel: '3h ago',
    scopeNote: 'actions:read, metadata:read',
  },
  {
    id: 'repo-legacy-docs',
    scenarioLabel: DEMO_SCENARIO_LABEL,
    fullName: 'acme-platform/legacy-docs',
    defaultBranch: 'main',
    monitoringState: 'Paused',
    workflowsWatched: 0,
    recentFailedRuns: 0,
    lastSyncedLabel: 'Paused',
    scopeNote: 'Paused in synthetic fixture',
  },
];
