import {useCallback, useEffect, useState} from 'react';
import {Link, useNavigate} from 'react-router-dom';
import {ArrowRight, Lock, ShieldCheck} from 'lucide-react';
import {ApiErrorBanner} from '@/src/components/ApiErrorBanner';
import {Phase2Layout} from '@/src/components/Phase2Layout';
import {
  fetchPermissions,
  getGitHubAuthStartUrl,
  isPhase2ApiConfigured,
  type ApiErrorDetail,
  type PermissionsResponse,
} from '@/src/lib/api';
import {DEMO_PHASE2_PERMISSIONS, DEMO_SCENARIO_LABEL} from '@/src/lib/demo';

export function SignInPage() {
  const navigate = useNavigate();
  const apiConfigured = isPhase2ApiConfigured();
  const githubAuthStartUrl = getGitHubAuthStartUrl();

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

  const canContinueLive =
    apiConfigured &&
    !loading &&
    error === null &&
    permissions !== null &&
    githubAuthStartUrl !== null;

  return (
    <Phase2Layout>
      <div className="mx-auto max-w-2xl space-y-6">
        <div>
          <p className="text-xs font-medium text-slate-500">
            GitHub App sign-in {!apiConfigured ? `· ${DEMO_SCENARIO_LABEL}` : ''}
          </p>
          <h1 className="mt-2 text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
            Sign in to CIQ with GitHub
          </h1>
          <p className="mt-2 text-sm leading-relaxed text-slate-600">
            Review the exact read-only permissions CIQ requests before continuing
            to GitHub. Authentication uses a backend{' '}
            <span className="font-mono text-xs">HttpOnly</span> session cookie—CIQ
            never asks for a personal access token, GitHub App private key, or OAuth
            client secret in the browser.
          </p>
        </div>

        {/* Exact Read-Only Permissions from GET /api/permissions */}
        <section
          aria-labelledby="permissions-heading"
          className="rounded-xl border border-slate-200 bg-white overflow-hidden"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50 px-5 py-3.5">
            <div className="flex items-center gap-2">
              <ShieldCheck
                className="h-4 w-4 text-blue-700 shrink-0"
                aria-hidden="true"
              />
              <h2
                id="permissions-heading"
                className="text-sm font-semibold text-slate-900"
              >
                Read-only GitHub App permissions
              </h2>
            </div>
            {permissions?.app_slug ? (
              <span className="font-mono text-xs text-slate-600">
                App: {permissions.app_slug}
              </span>
            ) : null}
          </div>

          <div className="p-5">
            {loading ? (
              <div
                aria-busy="true"
                aria-label="Loading GitHub App permissions"
                className="space-y-3"
              >
                <div className="h-4 w-2/3 animate-pulse rounded bg-slate-200" />
                <div className="h-14 w-full animate-pulse rounded bg-slate-100" />
                <div className="h-14 w-full animate-pulse rounded bg-slate-100" />
                <div className="h-14 w-full animate-pulse rounded bg-slate-100" />
              </div>
            ) : error ? (
              <ApiErrorBanner
                title="Unable to load read-only permissions"
                error={error}
                onRetry={() => void loadPermissions()}
              />
            ) : permissions ? (
              <div className="space-y-5">
                <div>
                  <h3 className="text-xs font-semibold text-slate-700">
                    Requested scopes
                  </h3>
                  <ul className="mt-2.5 divide-y divide-slate-200 rounded-lg border border-slate-200">
                    {permissions.scopes.map((item) => (
                      <li
                        key={item.scope}
                        className="flex flex-col gap-1 px-4 py-3 sm:flex-row sm:items-baseline sm:justify-between sm:gap-4"
                      >
                        <div className="flex items-center gap-2 shrink-0">
                          <span className="font-mono text-xs font-semibold text-slate-900">
                            {item.scope}
                          </span>
                          <span aria-hidden="true" className="text-slate-400">
                            ·
                          </span>
                          <span className="font-mono text-xs font-medium text-blue-800">
                            {item.access}
                          </span>
                        </div>
                        <p className="text-xs leading-relaxed text-slate-600 sm:text-right">
                          {item.reason}
                        </p>
                      </li>
                    ))}
                  </ul>
                </div>

                {permissions.guarantees.length > 0 && (
                  <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
                    <h3 className="text-xs font-semibold text-slate-900">
                      Read-only guarantees
                    </h3>
                    <ul className="mt-2 space-y-1.5 text-xs leading-relaxed text-slate-700">
                      {permissions.guarantees.map((guarantee, index) => (
                        <li key={index} className="flex items-start gap-2">
                          <span aria-hidden="true" className="text-slate-400">
                            ·
                          </span>
                          <span>{guarantee}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            ) : null}
          </div>
        </section>

        {/* Action Footer */}
        <section
          aria-label="Sign-in action"
          className="rounded-xl border border-slate-200 bg-white p-5"
        >
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-2.5 text-xs text-slate-600">
              <Lock className="mt-0.5 h-4 w-4 text-slate-500 shrink-0" aria-hidden="true" />
              <div>
                <p className="font-medium text-slate-900">
                  Top-level GitHub OAuth redirect
                </p>
                <p className="mt-0.5 leading-relaxed">
                  {apiConfigured
                    ? 'Navigates this browser window to the backend GitHub sign-in endpoint.'
                    : `In ${DEMO_SCENARIO_LABEL.toLowerCase()}, opens the synthetic onboarding flow without external OAuth.`}
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-3 shrink-0">
              {apiConfigured ? (
                canContinueLive ? (
                  <a
                    href={githubAuthStartUrl}
                    target="_top"
                    className="inline-flex min-h-11 items-center justify-center gap-2 rounded-lg bg-blue-700 px-5 py-2.5 text-sm font-medium text-white transition-colors hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap shrink-0"
                  >
                    <span>Continue with GitHub</span>
                    <ArrowRight className="h-4 w-4" aria-hidden="true" />
                  </a>
                ) : (
                  <button
                    type="button"
                    disabled
                    aria-disabled="true"
                    className="inline-flex min-h-11 items-center justify-center gap-2 rounded-lg bg-slate-300 px-5 py-2.5 text-sm font-medium text-slate-600 cursor-not-allowed whitespace-nowrap shrink-0"
                  >
                    <span>Continue with GitHub</span>
                    <ArrowRight className="h-4 w-4" aria-hidden="true" />
                  </button>
                )
              ) : (
                <button
                  type="button"
                  onClick={() => navigate('/onboarding')}
                  className="inline-flex min-h-11 items-center justify-center gap-2 rounded-lg bg-blue-700 px-5 py-2.5 text-sm font-medium text-white transition-colors hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap shrink-0"
                >
                  <span>Continue with GitHub</span>
                  <ArrowRight className="h-4 w-4" aria-hidden="true" />
                </button>
              )}
            </div>
          </div>

          <div className="mt-4 border-t border-slate-200 pt-3 flex flex-wrap items-center justify-between gap-3 text-xs text-slate-600">
            <span>Need to install the GitHub App on an organization first?</span>
            <Link
              to="/install"
              className="font-medium text-blue-700 hover:text-blue-800 hover:underline underline-offset-4 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 rounded-sm"
            >
              Read installation guide
            </Link>
          </div>
        </section>
      </div>
    </Phase2Layout>
  );
}
