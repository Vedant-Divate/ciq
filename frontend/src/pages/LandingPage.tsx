import {useState} from 'react';
import {Link} from 'react-router-dom';
import {ArrowRight, GitBranch, ShieldCheck, Terminal} from 'lucide-react';
import {ConnectGitHubDialog} from '@/src/components/ConnectGitHubDialog';
import {DEMO_ATTENTION_RUNS, DEMO_SCENARIO_LABEL} from '@/src/lib/demo';

export function LandingPage() {
  const [isConnectOpen, setIsConnectOpen] = useState(false);
  const previewRun = DEMO_ATTENTION_RUNS[0];

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 flex flex-col">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-md focus:bg-blue-700 focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-white focus:outline-none"
      >
        Skip to main content
      </a>

      {/* Top Bar Contract: Brand wordmark — Nav links — 1 primary action */}
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-8 px-4 py-4 sm:px-6">
          <Link
            to="/"
            className="text-lg font-bold tracking-tight text-slate-900 whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-blue-600 rounded-sm"
          >
            CIQ
          </Link>

          <nav
            aria-label="Primary navigation"
            className="hidden md:flex items-center gap-6 text-sm font-medium text-slate-600"
          >
            <a
              href="#how-it-works"
              className="hover:text-slate-900 hover:underline underline-offset-4 transition-colors whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-blue-600 rounded-sm"
            >
              How it works
            </a>
            <a
              href="#read-only"
              className="hover:text-slate-900 hover:underline underline-offset-4 transition-colors whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-blue-600 rounded-sm"
            >
              Read-only guarantees
            </a>
            <a
              href="#phase-0"
              className="hover:text-slate-900 hover:underline underline-offset-4 transition-colors whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-blue-600 rounded-sm"
            >
              Phase 0 scope
            </a>
            <Link
              to="/signin"
              className="hover:text-slate-900 hover:underline underline-offset-4 transition-colors whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-blue-600 rounded-sm"
            >
              Sign in
            </Link>
          </nav>

          <div className="flex items-center shrink-0">
            <Link
              to="/app"
              className="inline-flex min-h-10 items-center justify-center rounded-lg bg-blue-700 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap shrink-0"
            >
              Open demo
            </Link>
          </div>
        </div>
      </header>

      <main id="main-content" className="flex-1">
        {/* Hero Proposition + Structured Read-Only Specimen */}
        <section className="mx-auto max-w-6xl px-4 py-12 sm:px-6 lg:py-16">
          <div className="grid grid-cols-1 gap-10 lg:grid-cols-12 lg:items-stretch">
            <div className="flex flex-col justify-between gap-6 lg:col-span-6">
              <div>
                <p className="text-xs font-medium text-slate-500">
                  {DEMO_SCENARIO_LABEL} · GitHub Actions investigation shell
                </p>
                <h1
                  className="mt-3 font-bold tracking-tight text-slate-900 text-balance"
                  style={{fontSize: 'clamp(2.25rem, 4vw, 3.25rem)', lineHeight: 1.1}}
                >
                  Understand why your build failed.
                </h1>
                <p className="mt-4 max-w-xl text-base leading-relaxed text-slate-600 sm:text-lg">
                  CIQ inspects failed GitHub Actions workflow runs, extracts the
                  relevant error lines, and groups recurring failure signatures across
                  your repositories—without touching your codebase.
                </p>
              </div>

              <div
                id="read-only"
                className="rounded-lg border border-slate-200 bg-white p-4 sm:p-5"
              >
                <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
                  <ShieldCheck className="h-4 w-4 text-blue-700 shrink-0" aria-hidden="true" />
                  <span>Read-only GitHub App · No auto-fix</span>
                </div>
                <p className="mt-2 text-sm leading-relaxed text-slate-600">
                  CIQ operates strictly read-only. It never modifies repositories,
                  reruns workflows, creates branches or pull requests, executes code,
                  or guarantees a diagnosis.
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-3">
                <Link
                  to="/app"
                  className="inline-flex min-h-11 items-center justify-center gap-2 rounded-lg bg-blue-700 px-5 py-2.5 text-sm font-medium text-white transition-colors hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap shrink-0"
                >
                  <span>Open demo</span>
                  <ArrowRight className="h-4 w-4" aria-hidden="true" />
                </Link>
                <button
                  type="button"
                  onClick={() => setIsConnectOpen(true)}
                  className="inline-flex min-h-11 items-center justify-center rounded-lg border border-slate-300 bg-white px-5 py-2.5 text-sm font-medium text-slate-800 transition-colors hover:bg-slate-100 hover:text-slate-950 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap shrink-0"
                >
                  Connect GitHub
                </button>
              </div>
            </div>

            {/* Structured Developer-Tool Specimen Panel */}
            <div className="lg:col-span-6 flex">
              <div
                aria-label="Synthetic failure investigation preview"
                className="flex w-full flex-col justify-between rounded-xl border border-slate-200 bg-white overflow-hidden"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50 px-4 py-3">
                  <div className="flex items-center gap-2 text-xs font-medium text-slate-900">
                    <Terminal className="h-3.5 w-3.5 text-slate-600 shrink-0" aria-hidden="true" />
                    <span className="font-mono">{previewRun.repository}</span>
                    <span aria-hidden="true" className="text-slate-400">·</span>
                    <span className="font-mono text-slate-600 tabular-nums">
                      {previewRun.workflowFile} #{previewRun.runNumber}
                    </span>
                  </div>
                  <span className="text-xs font-medium text-slate-600">
                    {previewRun.scenarioLabel}
                  </span>
                </div>

                <div className="grid grid-cols-2 gap-x-4 gap-y-3 border-b border-slate-200 px-4 py-3 text-xs sm:grid-cols-4">
                  <div>
                    <dt className="text-slate-500">Branch</dt>
                    <dd className="mt-0.5 flex items-center gap-1 font-mono font-medium text-slate-900">
                      <GitBranch className="h-3 w-3 text-slate-500 shrink-0" aria-hidden="true" />
                      <span className="truncate">{previewRun.branch}</span>
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500">Commit</dt>
                    <dd className="mt-0.5 font-mono font-medium text-slate-900 tabular-nums">
                      {previewRun.commitSha}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500">Failing step</dt>
                    <dd className="mt-0.5 truncate font-medium text-slate-900" title={previewRun.failingStep}>
                      {previewRun.failingStep}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500">Exit code</dt>
                    <dd className="mt-0.5 font-mono font-semibold text-red-700 tabular-nums">
                      {previewRun.exitCode} (Failed)
                    </dd>
                  </div>
                </div>

                <div className="flex-1 bg-slate-950 px-4 py-4 text-slate-100">
                  <div className="mb-2 flex items-center justify-between text-xs text-slate-400">
                    <span>Extracted log excerpt (text only)</span>
                    <span>{previewRun.scenarioLabel}</span>
                  </div>
                  <pre className="overflow-x-auto font-mono text-xs leading-6 text-slate-200">
                    {previewRun.logExcerptLines.map((line, index) => (
                      <div key={index} className="whitespace-pre">
                        {line}
                      </div>
                    ))}
                  </pre>
                </div>

                <div className="border-t border-slate-200 bg-white px-4 py-3 text-xs">
                  <p className="font-medium text-slate-900">
                    Grouped signature:{' '}
                    <span className="font-mono text-red-700">{previewRun.signature}</span>
                  </p>
                  <p className="mt-1 text-slate-600">
                    Read-only log observation only. Diagnosis is not guaranteed.
                  </p>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Mechanism & Phase 0 Boundaries */}
        <section
          id="how-it-works"
          className="border-t border-slate-200 bg-white py-12 sm:py-16"
        >
          <div className="mx-auto max-w-6xl px-4 sm:px-6">
            <div className="max-w-2xl">
              <p className="text-xs font-medium text-slate-500">
                Architecture overview · {DEMO_SCENARIO_LABEL}
              </p>
              <h2 className="mt-2 text-2xl font-bold tracking-tight text-slate-900 text-balance">
                Focused triage without repository write access
              </h2>
            </div>

            <div className="mt-10 grid grid-cols-1 gap-8 border-t border-slate-200 pt-8 md:grid-cols-3">
              <div>
                <h3 className="text-base font-semibold text-slate-900">
                  01. Read-only run ingestion
                </h3>
                <p className="mt-2 text-sm leading-relaxed text-slate-600">
                  Observes failed workflow runs and job logs passively. CIQ never
                  triggers workflow reruns, pushes commits, or opens pull requests.
                </p>
              </div>

              <div>
                <h3 className="text-base font-semibold text-slate-900">
                  02. Failure signature grouping
                </h3>
                <p className="mt-2 text-sm leading-relaxed text-slate-600">
                  Normalizes recurring compiler errors, service connection timeouts,
                  and validation failures so teams can spot repeat breakages quickly.
                </p>
              </div>

              <div id="phase-0">
                <h3 className="text-base font-semibold text-slate-900">
                  03. Honest Phase 0 scope
                </h3>
                <p className="mt-2 text-sm leading-relaxed text-slate-600">
                  This spike renders local synthetic fixtures in the browser. Live
                  GitHub App webhooks, OAuth, and automated log workers are not
                  connected yet.
                </p>
              </div>
            </div>
          </div>
        </section>
      </main>

      <footer className="border-t border-slate-200 bg-slate-50 py-6">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-4 text-xs text-slate-600 sm:px-6">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-slate-900">CIQ</span>
            <span aria-hidden="true">·</span>
            <span>Read-only GitHub Actions failure investigation</span>
            <span aria-hidden="true">·</span>
            <span>{DEMO_SCENARIO_LABEL}</span>
          </div>
          <div className="flex items-center gap-5">
            <a
              href="#read-only"
              className="hover:text-slate-900 hover:underline underline-offset-4 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-blue-600 rounded-sm"
            >
              Read-only notice
            </a>
            <Link
              to="/app"
              className="font-medium text-blue-700 hover:text-blue-800 hover:underline underline-offset-4 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-blue-600 rounded-sm"
            >
              Open demo
            </Link>
          </div>
        </div>
      </footer>

      <ConnectGitHubDialog
        open={isConnectOpen}
        onClose={() => setIsConnectOpen(false)}
      />
    </div>
  );
}
