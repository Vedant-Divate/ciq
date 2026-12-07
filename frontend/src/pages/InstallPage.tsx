import {useCallback, useEffect, useState} from 'react';
import {Link} from 'react-router-dom';
import {ArrowRight, ShieldCheck} from 'lucide-react';
import {ApiErrorBanner} from '@/src/components/ApiErrorBanner';
import {Phase2Layout} from '@/src/components/Phase2Layout';
import {
  fetchPermissions,
  getInstallationSetupStartUrl,
  isPhase2ApiConfigured,
  type ApiErrorDetail,
  type PermissionsResponse,
} from '@/src/lib/api';
import {DEMO_PHASE2_PERMISSIONS, DEMO_SCENARIO_LABEL} from '@/src/lib/demo';

export function InstallPage() {
  const apiConfigured = isPhase2ApiConfigured();
  const [permissions, setPermissions] = useState<PermissionsResponse | null>(
    apiConfigured ? null : DEMO_PHASE2_PERMISSIONS,
  );
  const [loading, setLoading] = useState<boolean>(apiConfigured);
  const [error, setError] = useState<ApiErrorDetail | null>(null);

  const loadPermissions = useCallback(async () => {
    if (!apiConfigured) {
      setPermissions(DEMO_PHASE2_PERMISSIONS);
      setLoading(false);
      setError(null);
      return;
    }

    setLoading(true);
    setError(null);
    const result = await fetchPermissions();
    if (result.ok) {
      setPermissions(result.data);
      setError(null);
    } else {
      setPermissions(null);
      setError(result.error);
    }
    setLoading(false);
  }, [apiConfigured]);

  useEffect(() => {
    void loadPermissions();
  }, [loadPermissions]);

  // The backend owns the browser-bound setup state and nonce. A plain anchor
  // lets the browser follow the 302 to GitHub while keeping the HttpOnly cookie.
  const setupStartUrl = apiConfigured ? getInstallationSetupStartUrl() : null;

  return (
    <Phase2Layout>
      <div className="mx-auto max-w-3xl space-y-6">
        <div>
          <p className="text-xs font-medium text-slate-500">
            GitHub App installation {!apiConfigured ? `· ${DEMO_SCENARIO_LABEL}` : ''}
          </p>
          <h1 className="mt-2 text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
            Install the CIQ GitHub App on GitHub
          </h1>
          <p className="mt-2 text-sm leading-relaxed text-slate-600">
            Start the secure setup from CIQ: the backend creates a single-use,
            browser-bound state and redirects you to GitHub. After you install
            the CIQ GitHub App and choose repositories, GitHub returns to CIQ,
            which verifies your authority before granting workspace
            administrator access.
          </p>
        </div>

        {/* Mandatory Read-Only & Non-Execution Guarantee */}
        <section
          aria-labelledby="install-guarantees-heading"
          className="rounded-xl border border-slate-200 bg-white p-5 sm:p-6"
        >
          <div className="flex items-center gap-2">
            <ShieldCheck
              className="h-5 w-5 text-blue-700 shrink-0"
              aria-hidden="true"
            />
            <h2
              id="install-guarantees-heading"
              className="text-base font-semibold text-slate-900"
            >
              Read-only boundaries
            </h2>
          </div>

          <p className="mt-2.5 text-sm leading-relaxed text-slate-700">
            CIQ never writes to repositories, reruns workflows, creates branches or
            PRs, or executes repository code.
          </p>

          <div className="mt-5 grid grid-cols-1 gap-4 border-t border-slate-200 pt-5 sm:grid-cols-3">
            <div>
              <h3 className="text-xs font-semibold text-slate-900">
                01. Install on GitHub
              </h3>
              <p className="mt-1 text-xs leading-relaxed text-slate-600">
                Select an organization or user account on GitHub and grant
                read-only access to all or selected repositories.
              </p>
            </div>
            <div>
              <h3 className="text-xs font-semibold text-slate-900">
                02. Return through secure callback
              </h3>
              <p className="mt-1 text-xs leading-relaxed text-slate-600">
                CIQ verifies the installation, your administrator authority and
                the required read permissions before creating your workspace.
              </p>
            </div>
            <div>
              <h3 className="text-xs font-semibold text-slate-900">
                03. Choose repositories
              </h3>
              <p className="mt-1 text-xs leading-relaxed text-slate-600">
                Enable or disable monitoring per repository at any time without
                changing any GitHub workflow files.
              </p>
            </div>
          </div>
        </section>

        {/* Permissions Summary from GET /api/permissions */}
        <section
          aria-labelledby="install-scopes-heading"
          className="rounded-xl border border-slate-200 bg-white p-5 sm:p-6"
        >
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2
              id="install-scopes-heading"
              className="text-sm font-semibold text-slate-900"
            >
              Scopes requested during installation
            </h2>
            {permissions?.app_slug ? (
              <span className="font-mono text-xs text-slate-600">
                {permissions.app_slug}
              </span>
            ) : null}
          </div>

          <div className="mt-4">
            {loading ? (
              <div aria-busy="true" className="space-y-2.5">
                <div className="h-10 animate-pulse rounded bg-slate-100" />
                <div className="h-10 animate-pulse rounded bg-slate-100" />
              </div>
            ) : error ? (
              <ApiErrorBanner
                title="Could not verify app permissions"
                error={error}
                onRetry={() => void loadPermissions()}
              />
            ) : permissions ? (
              <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200">
                {permissions.scopes.map((scope) => (
                  <li
                    key={scope.scope}
                    className="flex flex-col gap-1 px-4 py-3 sm:flex-row sm:items-baseline sm:justify-between sm:gap-4"
                  >
                    <div className="flex items-center gap-2 shrink-0">
                      <span className="font-mono text-xs font-semibold text-slate-900">
                        {scope.scope}
                      </span>
                      <span aria-hidden="true" className="text-slate-400">
                        ·
                      </span>
                      <span className="font-mono text-xs font-medium text-blue-800">
                        {scope.access}
                      </span>
                    </div>
                    <p className="text-xs text-slate-600 sm:text-right">
                      {scope.reason}
                    </p>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        </section>

        {/* Actions */}
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-5">
          <Link
            to="/signin"
            className="inline-flex min-h-10 items-center justify-center rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 transition-colors hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
          >
            Back to sign-in
          </Link>

          <div className="flex flex-wrap items-center gap-3">
            {setupStartUrl ? (
              <a
                href={setupStartUrl}
                className="inline-flex min-h-10 items-center justify-center gap-2 rounded-lg bg-blue-700 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
              >
                <span>Set up CIQ as administrator</span>
                <ShieldCheck className="h-4 w-4" aria-hidden="true" />
              </a>
            ) : !apiConfigured ? (
              <span className="text-xs text-slate-500">
                {DEMO_SCENARIO_LABEL}: external GitHub install disabled offline
              </span>
            ) : null}

            <Link
              to="/onboarding"
              className="inline-flex min-h-10 items-center justify-center gap-2 rounded-lg bg-blue-700 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
            >
              <span>Continue to onboarding</span>
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </Link>
          </div>
        </div>
      </div>
    </Phase2Layout>
  );
}
