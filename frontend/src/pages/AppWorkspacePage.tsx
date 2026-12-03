import {useMemo, useState} from 'react';
import {Link} from 'react-router-dom';
import {
  Activity,
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  Clock,
  Eye,
  GitBranch,
  PauseCircle,
  RefreshCw,
  Search,
  ShieldCheck,
  Terminal,
  X,
} from 'lucide-react';
import {
  checkPhase0BackendStatus,
  getConfiguredApiBaseUrl,
  type Phase0StatusSnapshot,
} from '@/src/lib/api';
import {
  DEMO_ATTENTION_RUNS,
  DEMO_REPOSITORIES,
  DEMO_SCENARIO_LABEL,
  DEMO_SUMMARY_CARDS,
  DEMO_WORKSPACE_ORG,
  type DemoAnalysisState,
  type DemoAttentionRun,
  type DemoMonitoringState,
  type DemoRepositoryRecord,
} from '@/src/lib/demo';

type RunFilter = 'All' | DemoAnalysisState;
type RepoFilter = 'All' | DemoMonitoringState;

export function AppWorkspacePage() {
  const [searchQuery, setSearchQuery] = useState('');
  const [runFilter, setRunFilter] = useState<RunFilter>('All');
  const [selectedRunId, setSelectedRunId] = useState<string | null>(
    DEMO_ATTENTION_RUNS[0]?.id ?? null,
  );

  const [repoFilter, setRepoFilter] = useState<RepoFilter>('All');
  const [selectedRepoId, setSelectedRepoId] = useState<string | null>(null);

  const [apiStatus, setApiStatus] = useState<Phase0StatusSnapshot | null>(null);
  const [isCheckingApi, setIsCheckingApi] = useState(false);

  const configuredBaseUrl = getConfiguredApiBaseUrl();

  const filteredRuns = useMemo(() => {
    const query = searchQuery.trim().toLowerCase();
    return DEMO_ATTENTION_RUNS.filter((run) => {
      const matchesStatus =
        runFilter === 'All' || run.analysisState === runFilter;
      if (!matchesStatus) {
        return false;
      }
      if (!query) {
        return true;
      }
      return (
        run.repository.toLowerCase().includes(query) ||
        run.workflowFile.toLowerCase().includes(query) ||
        run.signature.toLowerCase().includes(query) ||
        run.branch.toLowerCase().includes(query) ||
        String(run.runNumber).includes(query)
      );
    });
  }, [runFilter, searchQuery]);

  const selectedRun: DemoAttentionRun | null = useMemo(() => {
    if (!selectedRunId) {
      return null;
    }
    return DEMO_ATTENTION_RUNS.find((run) => run.id === selectedRunId) ?? null;
  }, [selectedRunId]);

  const filteredRepositories = useMemo(() => {
    return DEMO_REPOSITORIES.filter((repo) => {
      if (repoFilter === 'All') {
        return true;
      }
      return repo.monitoringState === repoFilter;
    });
  }, [repoFilter]);

  const selectedRepo: DemoRepositoryRecord | null = useMemo(() => {
    if (!selectedRepoId) {
      return null;
    }
    return DEMO_REPOSITORIES.find((repo) => repo.id === selectedRepoId) ?? null;
  }, [selectedRepoId]);

  async function handleCheckApiStatus() {
    setIsCheckingApi(true);
    try {
      const snapshot = await checkPhase0BackendStatus();
      setApiStatus(snapshot);
    } finally {
      setIsCheckingApi(false);
    }
  }

  function handleResetRunFilters() {
    setSearchQuery('');
    setRunFilter('All');
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 flex flex-col lg:flex-row">
      <a
        href="#workspace-main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-md focus:bg-blue-700 focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-white focus:outline-none"
      >
        Skip to workspace content
      </a>

      {/* Desktop Sidebar / Mobile Compact Workspace Bar */}
      <aside
        aria-label="Workspace navigation"
        className="border-b border-slate-200 bg-white lg:w-64 lg:shrink-0 lg:border-r lg:border-b-0"
      >
        <div className="flex flex-col justify-between p-4 sm:px-6 lg:h-full lg:p-5">
          <div>
            <div className="flex items-center justify-between gap-4 lg:block">
              <Link
                to="/"
                className="text-lg font-bold tracking-tight text-slate-900 whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-blue-600 rounded-sm"
              >
                CIQ
              </Link>
              <Link
                to="/"
                className="inline-flex min-h-10 items-center gap-1.5 text-xs font-medium text-slate-600 hover:text-slate-900 lg:hidden whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 rounded-sm"
              >
                <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Landing</span>
              </Link>
            </div>

            <div className="mt-3 border-t border-slate-200 pt-3">
              <p className="text-xs font-medium text-slate-500">Workspace</p>
              <p className="mt-0.5 font-mono text-sm font-medium text-slate-900 truncate">
                {DEMO_WORKSPACE_ORG}
              </p>
              <p className="mt-0.5 text-xs text-slate-600">{DEMO_SCENARIO_LABEL}</p>
            </div>

            <nav aria-label="Workspace sections" className="mt-4 flex flex-wrap gap-1 lg:mt-6 lg:flex-col">
              <a
                href="#summary-heading"
                className="inline-flex min-h-10 items-center rounded-md bg-slate-100 px-3 py-2 text-sm font-medium text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
              >
                Overview
              </a>
              <a
                href="#attention-heading"
                className="inline-flex min-h-10 items-center rounded-md px-3 py-2 text-sm font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
              >
                Needs attention
              </a>
              <a
                href="#repos-heading"
                className="inline-flex min-h-10 items-center rounded-md px-3 py-2 text-sm font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
              >
                Repositories
              </a>
              <a
                href="#api-heading"
                className="inline-flex min-h-10 items-center rounded-md px-3 py-2 text-sm font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
              >
                Backend status
              </a>
            </nav>

            <div className="mt-5 border-t border-slate-200 pt-4">
              <p className="px-3 text-xs font-medium text-slate-500">
                GitHub App setup
              </p>
              <nav aria-label="Account and setup" className="mt-2 flex flex-wrap gap-1 lg:flex-col">
                <Link
                  to="/signin"
                  className="inline-flex min-h-10 items-center rounded-md px-3 py-2 text-sm font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                >
                  Sign in
                </Link>
                <Link
                  to="/install"
                  className="inline-flex min-h-10 items-center rounded-md px-3 py-2 text-sm font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                >
                  Install app
                </Link>
                <Link
                  to="/onboarding"
                  className="inline-flex min-h-10 items-center rounded-md px-3 py-2 text-sm font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                >
                  Onboarding
                </Link>
              </nav>
            </div>
          </div>

          <div className="hidden lg:block border-t border-slate-200 pt-4">
            <Link
              to="/"
              className="inline-flex min-h-10 w-full items-center gap-2 rounded-md px-3 py-2 text-sm font-medium text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
            >
              <ArrowLeft className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>Back to landing</span>
            </Link>
          </div>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="border-b border-slate-200 bg-white">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-4 py-4 sm:px-6">
            <div className="min-w-0">
              <p className="text-xs text-slate-500">
                Workspace / <span className="font-mono text-slate-700">{DEMO_WORKSPACE_ORG}</span> ·{' '}
                <span>{DEMO_SCENARIO_LABEL}</span>
              </p>
              <h1 className="mt-1 text-xl font-bold tracking-tight text-slate-900 sm:text-2xl">
                Failure investigation overview
              </h1>
            </div>

            <div className="flex items-center gap-3 shrink-0">
              <button
                type="button"
                onClick={handleCheckApiStatus}
                disabled={isCheckingApi}
                className="inline-flex min-h-10 items-center justify-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 transition-colors hover:bg-slate-50 disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap shrink-0"
              >
                <RefreshCw
                  className={`h-4 w-4 ${isCheckingApi ? 'animate-spin' : ''}`}
                  aria-hidden="true"
                />
                <span>{isCheckingApi ? 'Checking API…' : 'Check API readiness'}</span>
              </button>
            </div>
          </div>
        </header>

        <main
          id="workspace-main"
          className="mx-auto w-full max-w-6xl flex-1 space-y-8 px-4 py-6 sm:px-6 sm:py-8"
        >
          {/* Explicit Synthetic Demo & Read-Only Guardrail Notice */}
          <div className="rounded-lg border border-slate-200 bg-white p-4">
            <div className="flex items-start gap-3">
              <ShieldCheck
                className="mt-0.5 h-4 w-4 text-blue-700 shrink-0"
                aria-hidden="true"
              />
              <div className="text-sm leading-relaxed text-slate-700">
                <span className="font-semibold text-slate-900">
                  {DEMO_SCENARIO_LABEL} · Read-only workspace shell.
                </span>{' '}
                All metrics, workflow runs, log lines, and repositories below are local
                synthetic fixtures in <span className="font-mono text-xs">src/lib/demo/</span>.
                CIQ never modifies repositories, reruns workflows, creates branches or
                PRs, executes code, or guarantees a diagnosis.
              </div>
            </div>
          </div>

          {/* 1. Summary Cards */}
          <section aria-labelledby="summary-heading">
            <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
              <h2
                id="summary-heading"
                className="text-base font-semibold text-slate-900"
              >
                Summary
              </h2>
              <span className="text-xs text-slate-500">{DEMO_SCENARIO_LABEL}</span>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
              {DEMO_SUMMARY_CARDS.map((card) => (
                <div
                  key={card.id}
                  className="rounded-lg border border-slate-200 bg-white p-5"
                >
                  <p className="text-sm font-medium text-slate-600">{card.label}</p>
                  <p className="mt-2 font-mono text-3xl font-semibold tracking-tight text-slate-900 tabular-nums">
                    {card.value}
                  </p>
                  <p className="mt-2 text-xs text-slate-500">
                    {card.detail} · {card.scenarioLabel}
                  </p>
                </div>
              ))}
            </div>
          </section>

          {/* 2. Needs Attention Table + Read-Only Inspection Panel */}
          <section aria-labelledby="attention-heading" className="space-y-4">
            <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
              <div>
                <h2
                  id="attention-heading"
                  className="text-base font-semibold text-slate-900"
                >
                  Needs attention
                </h2>
                <p className="mt-1 text-xs text-slate-600">
                  {DEMO_SCENARIO_LABEL} · Select a run to inspect extracted log context
                </p>
              </div>

              <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
                <div className="relative">
                  <label htmlFor="run-search" className="sr-only">
                    Filter needs attention runs
                  </label>
                  <Search
                    className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-400"
                    aria-hidden="true"
                  />
                  <input
                    id="run-search"
                    type="search"
                    value={searchQuery}
                    onChange={(event) => setSearchQuery(event.target.value)}
                    placeholder="Filter repo, branch, or signature"
                    className="min-h-10 w-full rounded-lg border border-slate-300 bg-white py-2 pr-3 pl-9 text-sm text-slate-900 placeholder:text-slate-400 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 sm:w-64"
                  />
                </div>

                <div
                  role="group"
                  aria-label="Filter runs by analysis state"
                  className="inline-flex rounded-lg border border-slate-200 bg-slate-100 p-1"
                >
                  {(['All', 'Analysis ready', 'Pending analysis'] as const).map(
                    (option) => {
                      const active = runFilter === option;
                      return (
                        <button
                          key={option}
                          type="button"
                          onClick={() => setRunFilter(option)}
                          aria-pressed={active}
                          className={`min-h-8 rounded-md px-3 py-1 text-xs font-medium transition-colors whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 ${
                            active
                              ? 'bg-white text-slate-900 shadow-xs'
                              : 'text-slate-600 hover:text-slate-900'
                          }`}
                        >
                          {option}
                        </button>
                      );
                    },
                  )}
                </div>
              </div>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white overflow-hidden">
              {filteredRuns.length === 0 ? (
                <div className="px-6 py-10 text-center">
                  <p className="text-sm font-medium text-slate-900">
                    No synthetic runs match the current filter.
                  </p>
                  <p className="mt-1 text-xs text-slate-600">
                    {DEMO_SCENARIO_LABEL} · Adjust your search query or reset filters to
                    view sample records.
                  </p>
                  <button
                    type="button"
                    onClick={handleResetRunFilters}
                    className="mt-4 inline-flex min-h-10 items-center justify-center rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-800 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
                  >
                    Clear filters
                  </button>
                </div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[760px] border-collapse text-left text-sm">
                    <thead>
                      <tr className="border-b border-slate-200 bg-slate-50 text-xs font-medium text-slate-600">
                        <th scope="col" className="px-4 py-3">
                          Repository &amp; workflow
                        </th>
                        <th scope="col" className="px-4 py-3">
                          Branch &amp; commit
                        </th>
                        <th scope="col" className="px-4 py-3">
                          Failing step &amp; signature
                        </th>
                        <th scope="col" className="px-4 py-3">
                          Analysis state
                        </th>
                        <th scope="col" className="px-4 py-3 text-right">
                          Observed
                        </th>
                        <th scope="col" className="px-4 py-3 text-right">
                          Inspect
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200">
                      {filteredRuns.map((run) => {
                        const isSelected = selectedRun?.id === run.id;
                        const isReady = run.analysisState === 'Analysis ready';
                        return (
                          <tr
                            key={run.id}
                            className={`transition-colors ${
                              isSelected ? 'bg-blue-50/50' : 'hover:bg-slate-50'
                            }`}
                          >
                            <td className="px-4 py-3 align-top">
                              <div className="font-mono text-xs font-medium text-slate-900">
                                {run.repository}
                              </div>
                              <div className="mt-0.5 text-xs text-slate-500">
                                <span className="font-mono">{run.workflowFile}</span> ·{' '}
                                <span className="font-mono tabular-nums">
                                  #{run.runNumber}
                                </span>{' '}
                                · {run.scenarioLabel}
                              </div>
                            </td>
                            <td className="px-4 py-3 align-top">
                              <div className="flex items-center gap-1 font-mono text-xs text-slate-800">
                                <GitBranch
                                  className="h-3 w-3 text-slate-400 shrink-0"
                                  aria-hidden="true"
                                />
                                <span>{run.branch}</span>
                              </div>
                              <div className="mt-0.5 font-mono text-xs text-slate-500 tabular-nums">
                                {run.commitSha}
                              </div>
                            </td>
                            <td className="px-4 py-3 align-top max-w-xs">
                              <div className="text-xs font-medium text-slate-900">
                                {run.failingStep}
                              </div>
                              <div
                                className="mt-0.5 truncate font-mono text-xs text-slate-600"
                                title={run.signature}
                              >
                                {run.signature}
                              </div>
                            </td>
                            <td className="px-4 py-3 align-top whitespace-nowrap">
                              <div
                                className={`inline-flex items-center gap-1.5 text-xs font-medium ${
                                  isReady ? 'text-blue-800' : 'text-amber-800'
                                }`}
                              >
                                {isReady ? (
                                  <CheckCircle2
                                    className="h-3.5 w-3.5 shrink-0"
                                    aria-hidden="true"
                                  />
                                ) : (
                                  <Clock
                                    className="h-3.5 w-3.5 shrink-0"
                                    aria-hidden="true"
                                  />
                                )}
                                <span>{run.analysisState}</span>
                              </div>
                              <div className="mt-0.5 text-xs text-slate-500">
                                {run.failureCategory}
                              </div>
                            </td>
                            <td className="px-4 py-3 align-top text-right font-mono text-xs text-slate-600 tabular-nums whitespace-nowrap">
                              <div>{run.observedAtLabel}</div>
                              <div className="mt-0.5 text-slate-500">
                                {run.durationLabel}
                              </div>
                            </td>
                            <td className="px-4 py-3 align-top text-right whitespace-nowrap">
                              <button
                                type="button"
                                onClick={() =>
                                  setSelectedRunId(isSelected ? null : run.id)
                                }
                                aria-expanded={isSelected}
                                className="inline-flex min-h-9 items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 transition-colors hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                              >
                                <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                                <span>{isSelected ? 'Hide' : 'Inspect'}</span>
                              </button>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            {/* Read-only Run Inspection Detail Panel */}
            <div
              aria-live="polite"
              className="rounded-lg border border-slate-200 bg-white overflow-hidden"
            >
              {selectedRun ? (
                <div>
                  <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-slate-50 px-4 py-3">
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <Terminal
                        className="h-4 w-4 text-slate-600 shrink-0"
                        aria-hidden="true"
                      />
                      <span className="font-semibold text-slate-900">
                        Read-only run inspection
                      </span>
                      <span aria-hidden="true" className="text-slate-400">·</span>
                      <span className="font-mono text-slate-800">
                        {selectedRun.repository} #{selectedRun.runNumber}
                      </span>
                      <span aria-hidden="true" className="text-slate-400">·</span>
                      <span className="text-slate-600">
                        {selectedRun.scenarioLabel}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={() => setSelectedRunId(null)}
                      aria-label="Close run inspection"
                      className="inline-flex min-h-9 items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
                    >
                      <X className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Close</span>
                    </button>
                  </div>

                  <div className="space-y-4 p-4 sm:p-5">
                    <div className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-4">
                      <div>
                        <span className="text-slate-500">Failing step</span>
                        <p className="mt-0.5 font-medium text-slate-900">
                          {selectedRun.failingStep}
                        </p>
                      </div>
                      <div>
                        <span className="text-slate-500">Signature</span>
                        <p className="mt-0.5 font-mono font-medium text-red-700 break-words">
                          {selectedRun.signature}
                        </p>
                      </div>
                      <div>
                        <span className="text-slate-500">Exit code</span>
                        <p className="mt-0.5 font-mono font-medium text-slate-900 tabular-nums">
                          {selectedRun.exitCode}
                        </p>
                      </div>
                      <div>
                        <span className="text-slate-500">Scenario</span>
                        <p className="mt-0.5 font-medium text-slate-900">
                          {selectedRun.scenarioLabel}
                        </p>
                      </div>
                    </div>

                    <p className="text-sm leading-relaxed text-slate-700">
                      {selectedRun.observationSummary}
                    </p>

                    <div className="rounded-lg border border-slate-200 bg-slate-950 p-4 text-slate-100">
                      <p className="mb-2 text-xs text-slate-400">
                        Synthetic log excerpt (rendered strictly as text)
                      </p>
                      <pre className="overflow-x-auto font-mono text-xs leading-6 text-slate-200">
                        {selectedRun.logExcerptLines.map((line, index) => (
                          <div key={index} className="whitespace-pre">
                            {line}
                          </div>
                        ))}
                      </pre>
                    </div>

                    <p className="text-xs text-slate-500">
                      Read-only observation only. CIQ does not modify repositories,
                      rerun workflows, create branches/PRs, execute code, or guarantee
                      a diagnosis.
                    </p>
                  </div>
                </div>
              ) : (
                <div className="p-5 text-sm text-slate-600">
                  <p className="font-medium text-slate-900">
                    No run selected · {DEMO_SCENARIO_LABEL}
                  </p>
                  <p className="mt-1 text-xs leading-relaxed text-slate-600">
                    Select any row in &ldquo;Needs attention&rdquo; to inspect its
                    synthetic failure signature and text log excerpt. Full multi-job
                    step trees and commit diff views are not implemented in Phase 0.
                  </p>
                </div>
              )}
            </div>
          </section>

          {/* 3. Repository List with Monitoring State */}
          <section aria-labelledby="repos-heading" className="space-y-4">
            <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
              <div>
                <h2
                  id="repos-heading"
                  className="text-base font-semibold text-slate-900"
                >
                  Repositories
                </h2>
                <p className="mt-1 text-xs text-slate-600">
                  {DEMO_SCENARIO_LABEL} · Read-only monitoring inventory
                </p>
              </div>

              <div
                role="group"
                aria-label="Filter repositories by monitoring state"
                className="inline-flex rounded-lg border border-slate-200 bg-slate-100 p-1 self-start sm:self-auto"
              >
                {(['All', 'Monitored', 'Paused'] as const).map((option) => {
                  const active = repoFilter === option;
                  return (
                    <button
                      key={option}
                      type="button"
                      onClick={() => setRepoFilter(option)}
                      aria-pressed={active}
                      className={`min-h-8 rounded-md px-3 py-1 text-xs font-medium transition-colors whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 ${
                        active
                          ? 'bg-white text-slate-900 shadow-xs'
                          : 'text-slate-600 hover:text-slate-900'
                      }`}
                    >
                      {option}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full min-w-[640px] border-collapse text-left text-sm">
                  <thead>
                    <tr className="border-b border-slate-200 bg-slate-50 text-xs font-medium text-slate-600">
                      <th scope="col" className="px-4 py-3">
                        Repository
                      </th>
                      <th scope="col" className="px-4 py-3">
                        Default branch
                      </th>
                      <th scope="col" className="px-4 py-3 text-right">
                        Workflows watched
                      </th>
                      <th scope="col" className="px-4 py-3 text-right">
                        Recent failed runs
                      </th>
                      <th scope="col" className="px-4 py-3">
                        Monitoring state
                      </th>
                      <th scope="col" className="px-4 py-3 text-right">
                        Scope
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200">
                    {filteredRepositories.map((repo) => {
                      const isMonitored = repo.monitoringState === 'Monitored';
                      const isRepoSelected = selectedRepo?.id === repo.id;
                      return (
                        <tr key={repo.id} className="hover:bg-slate-50">
                          <td className="px-4 py-3">
                            <div className="font-mono text-xs font-medium text-slate-900">
                              {repo.fullName}
                            </div>
                            <div className="mt-0.5 text-xs text-slate-500">
                              {repo.scenarioLabel} · Last sync {repo.lastSyncedLabel}
                            </div>
                          </td>
                          <td className="px-4 py-3 font-mono text-xs text-slate-700">
                            {repo.defaultBranch}
                          </td>
                          <td className="px-4 py-3 text-right font-mono text-xs text-slate-800 tabular-nums">
                            {repo.workflowsWatched}
                          </td>
                          <td className="px-4 py-3 text-right font-mono text-xs text-slate-800 tabular-nums">
                            {repo.recentFailedRuns}
                          </td>
                          <td className="px-4 py-3 whitespace-nowrap">
                            <span
                              className={`inline-flex items-center gap-1.5 text-xs font-medium ${
                                isMonitored ? 'text-emerald-800' : 'text-slate-600'
                              }`}
                            >
                              {isMonitored ? (
                                <CheckCircle2
                                  className="h-3.5 w-3.5 shrink-0"
                                  aria-hidden="true"
                                />
                              ) : (
                                <PauseCircle
                                  className="h-3.5 w-3.5 shrink-0"
                                  aria-hidden="true"
                                />
                              )}
                              <span>{repo.monitoringState}</span>
                            </span>
                          </td>
                          <td className="px-4 py-3 text-right whitespace-nowrap">
                            <button
                              type="button"
                              onClick={() =>
                                setSelectedRepoId(isRepoSelected ? null : repo.id)
                              }
                              aria-expanded={isRepoSelected}
                              className="inline-flex min-h-9 items-center rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
                            >
                              {isRepoSelected ? 'Hide scope' : 'View scope'}
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {selectedRepo && (
                <div className="border-t border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-700">
                  <span className="font-mono font-semibold text-slate-900">
                    {selectedRepo.fullName}
                  </span>{' '}
                  ({selectedRepo.scenarioLabel}) — Permissions:{' '}
                  <span className="font-mono">{selectedRepo.scopeNote}</span>.
                  Repository monitoring rules and webhook toggles are not implemented
                  in Phase 0.
                </div>
              )}
            </div>
          </section>

          {/* 4. Phase 0 Backend Contract Panel (/api/health & /api/ready only) */}
          <section aria-labelledby="api-heading" className="space-y-3">
            <div>
              <h2
                id="api-heading"
                className="text-base font-semibold text-slate-900"
              >
                Phase 0 backend contract
              </h2>
              <p className="mt-1 text-xs text-slate-600">
                Uses <span className="font-mono">VITE_CIQ_API_BASE_URL</span> with{' '}
                <span className="font-mono">GET /api/health</span> and{' '}
                <span className="font-mono">GET /api/ready</span> only.
              </p>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-4 sm:p-5">
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="text-xs text-slate-600">
                  <p className="font-medium text-slate-900">
                    Configured API base URL
                  </p>
                  <p className="mt-1 font-mono text-slate-700">
                    {configuredBaseUrl || 'Unset — operating offline on synthetic fixtures'}
                  </p>
                </div>

                <button
                  type="button"
                  onClick={handleCheckApiStatus}
                  disabled={isCheckingApi}
                  className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                >
                  <Activity className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>
                    {isCheckingApi
                      ? 'Probing endpoints…'
                      : 'Probe /api/health & /api/ready'}
                  </span>
                </button>
              </div>

              {apiStatus ? (
                <div className="mt-4 grid grid-cols-1 gap-3 border-t border-slate-200 pt-4 sm:grid-cols-2">
                  {[apiStatus.health, apiStatus.ready].map((result) => (
                    <div
                      key={result.endpoint}
                      className="rounded-md border border-slate-200 bg-slate-50 p-3 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono font-semibold text-slate-900">
                          GET {result.endpoint}
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 font-medium ${
                            result.ok ? 'text-emerald-800' : 'text-amber-800'
                          }`}
                        >
                          {result.ok ? (
                            <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                          ) : (
                            <AlertCircle className="h-3.5 w-3.5" aria-hidden="true" />
                          )}
                          <span>
                            {result.ok ? `HTTP ${result.status}` : result.reason}
                          </span>
                        </span>
                      </div>
                      <p className="mt-1.5 text-slate-600">
                        {result.ok
                          ? JSON.stringify(result.data)
                          : result.message}
                      </p>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="mt-4 border-t border-slate-200 pt-3 text-xs text-slate-500">
                  No backend probe executed yet. Click &ldquo;Probe /api/health &amp;
                  /api/ready&rdquo; to verify optional backend connectivity.
                </p>
              )}
            </div>
          </section>
        </main>
      </div>
    </div>
  );
}
