import {useCallback, useEffect, useRef, useState} from 'react';
import {Link, useLocation, useNavigate} from 'react-router-dom';
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  FolderGit2,
  LogOut,
  Plus,
  RefreshCw,
  User,
} from 'lucide-react';
import {ApiErrorBanner} from '@/src/components/ApiErrorBanner';
import {Phase2Layout} from '@/src/components/Phase2Layout';
import {
  connectInstallation,
  fetchInstallations,
  fetchMe,
  getInstallationSetupStartUrl,
  isPhase2ApiConfigured,
  logout,
  type ApiErrorDetail,
  type GitHubInstallation,
  type MeResponse,
  type WorkspaceStatus,
} from '@/src/lib/api';
import {DEMO_SCENARIO_LABEL, useDemoPhase2} from '@/src/lib/demo';

function formatWorkspaceStatus(status: WorkspaceStatus): {
  label: string;
  toneClass: string;
} {
  switch (status) {
    case 'active':
      return {label: 'Active', toneClass: 'text-emerald-800'};
    case 'suspended':
      return {label: 'Suspended', toneClass: 'text-amber-800'};
    case 'removed':
      return {label: 'Removed', toneClass: 'text-red-700'};
    case 'permissions_changed':
      return {label: 'Permissions changed', toneClass: 'text-amber-800'};
    case 'needs_reauth':
      return {label: 'Needs re-auth', toneClass: 'text-red-700'};
  }
}

export function OnboardingPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const apiConfigured = isPhase2ApiConfigured();
  const setupStartUrl = apiConfigured ? getInstallationSetupStartUrl() : null;
  const setupComplete =
    new URLSearchParams(location.search).get('setup') === 'complete';
  const demo = useDemoPhase2();
  const installationsSectionRef = useRef<HTMLElement>(null);

  const [meData, setMeData] = useState<MeResponse | null>(
    apiConfigured ? null : demo.me,
  );
  const [installations, setInstallations] = useState<GitHubInstallation[]>(
    apiConfigured ? [] : demo.installations,
  );

  const [loadingMe, setLoadingMe] = useState<boolean>(apiConfigured);
  const [loadingInstallations, setLoadingInstallations] =
    useState<boolean>(apiConfigured);

  const [meError, setMeError] = useState<ApiErrorDetail | null>(null);
  const [installationsError, setInstallationsError] =
    useState<ApiErrorDetail | null>(null);
  const [actionError, setActionError] = useState<ApiErrorDetail | null>(null);

  const [connectingInstallationId, setConnectingInstallationId] = useState<
    number | null
  >(null);
  const [loggingOut, setLoggingOut] = useState<boolean>(false);
  const [avatarFailed, setAvatarFailed] = useState<boolean>(false);

  const loadLiveOnboarding = useCallback(async () => {
    if (!apiConfigured) {
      return;
    }

    setLoadingMe(true);
    setLoadingInstallations(true);
    setMeError(null);
    setInstallationsError(null);

    const [meResult, installationsResult] = await Promise.all([
      fetchMe(),
      fetchInstallations(),
    ]);

    if (meResult.ok) {
      setMeData(meResult.data);
      setMeError(null);
    } else {
      setMeData(null);
      setMeError(meResult.error);
    }
    setLoadingMe(false);

    if (installationsResult.ok) {
      setInstallations(installationsResult.data.installations);
      setInstallationsError(null);
    } else {
      setInstallations([]);
      setInstallationsError(installationsResult.error);
    }
    setLoadingInstallations(false);
  }, [apiConfigured]);

  const reloadInstallationsOnly = useCallback(async () => {
    if (!apiConfigured) {
      return;
    }
    setLoadingInstallations(true);
    setInstallationsError(null);
    const result = await fetchInstallations();
    if (result.ok) {
      setInstallations(result.data.installations);
    } else {
      setInstallationsError(result.error);
    }
    setLoadingInstallations(false);
  }, [apiConfigured]);

  useEffect(() => {
    if (setupComplete && apiConfigured) {
      // The setup callback returns here after a full page navigation. Always
      // reload live /api/me so the actual workspace is displayed.
      void loadLiveOnboarding();
    }
  }, [setupComplete, apiConfigured, loadLiveOnboarding]);

  useEffect(() => {
    if (apiConfigured) {
      void loadLiveOnboarding();
    } else {
      setMeData(demo.me);
      setInstallations(demo.installations);
      setLoadingMe(false);
      setLoadingInstallations(false);
      setMeError(null);
      setInstallationsError(null);
    }
  }, [apiConfigured, demo.installations, demo.me, loadLiveOnboarding]);

  async function handleConnectInstallation(installationId: number) {
    setActionError(null);
    setConnectingInstallationId(installationId);

    if (!apiConfigured) {
      const connected = demo.connectDemoInstallation(installationId);
      setConnectingInstallationId(null);
      if (connected) {
        navigate(`/workspaces/${encodeURIComponent(connected.workspace.id)}/repositories`);
      }
      return;
    }

    const result = await connectInstallation(installationId);
    setConnectingInstallationId(null);

    if (!result.ok) {
      setActionError(result.error);
      return;
    }

    navigate(
      `/workspaces/${encodeURIComponent(result.data.workspace.id)}/repositories`,
    );
  }

  async function handleLogout() {
    setActionError(null);
    if (!apiConfigured) {
      navigate('/signin');
      return;
    }
    setLoggingOut(true);
    const result = await logout();
    setLoggingOut(false);
    if (!result.ok) {
      setActionError(result.error);
      return;
    }
    navigate('/signin');
  }

  function handleFocusInstallations() {
    installationsSectionRef.current?.scrollIntoView({behavior: 'smooth'});
  }

  const activeMe = apiConfigured ? meData : demo.me;
  const activeInstallations = apiConfigured ? installations : demo.installations;

  const logoutAction = activeMe ? (
    <button
      type="button"
      onClick={() => void handleLogout()}
      disabled={loggingOut}
      className="inline-flex min-h-10 items-center justify-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 transition-colors hover:bg-slate-50 disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap shrink-0"
    >
      <LogOut className="h-4 w-4" aria-hidden="true" />
      <span>{loggingOut ? 'Signing out…' : 'Sign out'}</span>
    </button>
  ) : undefined;

  return (
    <Phase2Layout headerAction={logoutAction}>
      <div className="space-y-8">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-xs font-medium text-slate-500">
              Onboarding {!apiConfigured ? `· ${DEMO_SCENARIO_LABEL}` : ''}
            </p>
            <h1 className="mt-2 text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
              Account and workspaces
            </h1>
            <p className="mt-1 text-sm text-slate-600">
              Connect a read-only GitHub App installation and select repositories to
              monitor.
            </p>
          </div>

          {!apiConfigured && (
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={demo.clearWorkspacesForEmptyPreview}
                className="inline-flex min-h-9 items-center rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
              >
                Preview empty state
              </button>
              <button
                type="button"
                onClick={demo.resetDemoFixtures}
                className="inline-flex min-h-9 items-center rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
              >
                Reset demo data
              </button>
            </div>
          )}
        </div>

        {actionError && (
          <ApiErrorBanner
            title="Action could not be completed"
            error={actionError}
            onDismiss={() => setActionError(null)}
          />
        )}

        {setupComplete && !loadingMe && (
          <div
            role="status"
            className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900"
          >
            <span className="font-semibold">Setup complete.</span> Live workspace
            data below was reloaded from GET /api/me. Select a workspace's
            repositories to continue.
          </div>
        )}

        {/* GET /api/me: User & Workspace Summaries */}
        {loadingMe ? (
          <section
            aria-busy="true"
            aria-label="Loading account and workspaces"
            className="space-y-4"
          >
            <div className="h-20 animate-pulse rounded-xl border border-slate-200 bg-white" />
            <div className="h-40 animate-pulse rounded-xl border border-slate-200 bg-white" />
          </section>
        ) : meError ? (
          <div className="space-y-4">
            <ApiErrorBanner
              title="Unable to load current user and workspaces"
              error={meError}
              onRetry={() => void loadLiveOnboarding()}
            />
            <div className="rounded-xl border border-slate-200 bg-white p-5 flex flex-wrap items-center justify-between gap-4">
              <p className="text-sm text-slate-700">
                If your session expired or you have not signed in yet, continue with
                GitHub to establish a read-only session.
              </p>
              <Link
                to="/signin"
                className="inline-flex min-h-10 items-center justify-center gap-2 rounded-lg bg-blue-700 px-4 py-2 text-sm font-medium text-white hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
              >
                <span>Go to sign-in</span>
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Link>
            </div>
          </div>
        ) : activeMe ? (
          <>
            {/* User Card */}
            <section
              aria-labelledby="user-summary-heading"
              className="rounded-xl border border-slate-200 bg-white p-5"
            >
              <h2 id="user-summary-heading" className="sr-only">
                Signed-in GitHub user
              </h2>
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="flex items-center gap-3.5 min-w-0">
                  {activeMe.user.avatar_url && !avatarFailed ? (
                    <img
                      src={activeMe.user.avatar_url}
                      alt={`${activeMe.user.github_login} avatar`}
                      referrerPolicy="no-referrer"
                      onError={() => setAvatarFailed(true)}
                      className="h-11 w-11 rounded-full border border-slate-200 object-cover shrink-0"
                    />
                  ) : (
                    <div
                      aria-hidden="true"
                      className="flex h-11 w-11 items-center justify-center rounded-full border border-slate-200 bg-slate-100 text-slate-600 shrink-0"
                    >
                      <User className="h-5 w-5" />
                    </div>
                  )}
                  <div className="min-w-0">
                    <p className="text-xs text-slate-500">
                      Signed in via GitHub{' '}
                      {!apiConfigured ? `· ${DEMO_SCENARIO_LABEL}` : ''}
                    </p>
                    <p className="mt-0.5 font-mono text-base font-semibold text-slate-900 truncate">
                      @{activeMe.user.github_login}
                    </p>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-4 text-xs text-slate-600">
                  <div>
                    <span className="text-slate-500">GitHub User ID</span>
                    <p className="font-mono font-medium text-slate-900 tabular-nums">
                      {activeMe.user.github_user_id}
                    </p>
                  </div>
                  <div>
                    <span className="text-slate-500">Workspaces</span>
                    <p className="font-mono font-medium text-slate-900 tabular-nums">
                      {activeMe.workspaces.length}
                    </p>
                  </div>
                </div>
              </div>
            </section>

            {/* Workspaces Section */}
            <section aria-labelledby="workspaces-heading" className="space-y-4">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <div>
                  <h2
                    id="workspaces-heading"
                    className="text-base font-semibold text-slate-900"
                  >
                    Connected workspaces
                  </h2>
                  <p className="mt-0.5 text-xs text-slate-600">
                    Each workspace corresponds to a connected GitHub App installation.
                  </p>
                </div>
                {apiConfigured && (
                  <button
                    type="button"
                    onClick={() => void loadLiveOnboarding()}
                    className="inline-flex min-h-9 items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
                  >
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Refresh</span>
                  </button>
                )}
              </div>

              {activeMe.workspaces.length === 0 ? (
                <div className="rounded-xl border border-slate-200 bg-white p-6 sm:p-8">
                  <div className="max-w-xl">
                    <h3 className="text-base font-semibold text-slate-900">
                      No workspaces connected yet
                    </h3>
                    <p className="mt-2 text-sm leading-relaxed text-slate-600">
                      Connect a GitHub App installation below to create a read-only
                      workspace and select which repositories CIQ should monitor. If
                      you have not installed the GitHub App yet, install it on GitHub
                      first.
                    </p>
                    <div className="mt-5 flex flex-wrap items-center gap-3">
                      <button
                        type="button"
                        onClick={handleFocusInstallations}
                        className="inline-flex min-h-10 items-center justify-center gap-2 rounded-lg bg-blue-700 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                      >
                        <span>Connect an installation</span>
                        <ArrowRight className="h-4 w-4" aria-hidden="true" />
                      </button>
                      <Link
                        to="/install"
                        className="inline-flex min-h-10 items-center justify-center rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 transition-colors hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                      >
                        Install GitHub App
                      </Link>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  {activeMe.workspaces.map((ws) => {
                    const statusDisplay = formatWorkspaceStatus(ws.status);
                    const needsAttention = ws.status !== 'active';
                    return (
                      <div
                        key={ws.id}
                        className="flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-5"
                      >
                        <div>
                          <div className="flex items-start justify-between gap-3">
                            <div className="min-w-0">
                              <p className="text-xs text-slate-500">
                                {ws.account_type} · Role: {ws.role} · Installation{' '}
                                <span className="font-mono tabular-nums">
                                  #{ws.installation_id}
                                </span>
                              </p>
                              <h3 className="mt-1 font-mono text-base font-semibold text-slate-900 truncate">
                                {ws.account_login}
                              </h3>
                            </div>
                            <span
                              className={`inline-flex items-center gap-1 text-xs font-medium whitespace-nowrap ${statusDisplay.toneClass}`}
                            >
                              {needsAttention ? (
                                <AlertTriangle
                                  className="h-3.5 w-3.5 shrink-0"
                                  aria-hidden="true"
                                />
                              ) : (
                                <CheckCircle2
                                  className="h-3.5 w-3.5 shrink-0"
                                  aria-hidden="true"
                                />
                              )}
                              <span>{statusDisplay.label}</span>
                            </span>
                          </div>

                          <dl className="mt-4 grid grid-cols-2 gap-4 border-t border-slate-200 pt-4 text-xs">
                            <div>
                              <dt className="text-slate-500">Repositories</dt>
                              <dd className="mt-0.5 font-mono text-lg font-semibold text-slate-900 tabular-nums">
                                {ws.repository_count}
                              </dd>
                            </div>
                            <div>
                              <dt className="text-slate-500">Monitored</dt>
                              <dd className="mt-0.5 font-mono text-lg font-semibold text-slate-900 tabular-nums">
                                {ws.monitored_repository_count}
                              </dd>
                            </div>
                          </dl>
                        </div>

                        <div className="mt-5 flex items-center justify-between gap-3 border-t border-slate-200 pt-4">
                          <span className="text-xs text-slate-500">
                            {!apiConfigured ? DEMO_SCENARIO_LABEL : 'Read-only access'}
                          </span>
                          <Link
                            to={`/workspaces/${encodeURIComponent(ws.id)}/repositories`}
                            className="inline-flex min-h-10 items-center justify-center gap-1.5 rounded-lg bg-blue-700 px-4 py-2 text-xs font-medium text-white transition-colors hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                          >
                            <FolderGit2 className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>Select repositories</span>
                          </Link>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          </>
        ) : null}

        {/* Available GitHub App Installations */}
        <section
          ref={installationsSectionRef}
          aria-labelledby="installations-heading"
          className="space-y-4"
        >
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <div>
              <h2
                id="installations-heading"
                className="text-base font-semibold text-slate-900"
              >
                Available GitHub App installations
              </h2>
              <p className="mt-0.5 text-xs text-slate-600">
                Use secure setup to become the workspace administrator. Plain
                connect only adds the installation as a member.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              {setupStartUrl && (
                <a
                  href={setupStartUrl}
                  className="inline-flex min-h-10 items-center justify-center gap-1.5 rounded-lg bg-blue-700 px-4 py-2 text-xs font-medium text-white transition-colors hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Start secure setup as administrator</span>
                </a>
              )}
              <Link
                to="/install"
                className="text-xs font-medium text-blue-700 hover:text-blue-800 hover:underline underline-offset-4 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 rounded-sm"
              >
                How installation works
              </Link>
            </div>
          </div>

          {loadingInstallations ? (
            <div
              aria-busy="true"
              aria-label="Loading GitHub App installations"
              className="h-32 animate-pulse rounded-xl border border-slate-200 bg-white"
            />
          ) : installationsError ? (
            <ApiErrorBanner
              title="Unable to load GitHub App installations"
              error={installationsError}
              onRetry={() => void reloadInstallationsOnly()}
            />
          ) : activeInstallations.length === 0 ? (
            <div className="rounded-xl border border-slate-200 bg-white p-6">
              <p className="text-sm font-medium text-slate-900">
                No GitHub App installations found for this account.
              </p>
              <p className="mt-1 text-xs leading-relaxed text-slate-600">
                Install the CIQ GitHub App on GitHub first, then return here to
                connect it.
              </p>
              <div className="mt-4">
                <Link
                  to="/install"
                  className="inline-flex min-h-10 items-center justify-center rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-800 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
                >
                  Open install guide
                </Link>
              </div>
            </div>
          ) : (
            <div className="divide-y divide-slate-200 rounded-xl border border-slate-200 bg-white overflow-hidden">
              {activeInstallations.map((inst) => {
                const connectedWorkspace = activeMe?.workspaces.find(
                  (ws) => ws.installation_id === inst.installation_id,
                );
                const isConnecting =
                  connectingInstallationId === inst.installation_id;
                const permissionPairs = Object.entries(inst.permissions);

                return (
                  <div
                    key={inst.installation_id}
                    className="flex flex-col gap-4 p-5 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-sm font-semibold text-slate-900">
                          {inst.account_login}
                        </span>
                        <span aria-hidden="true" className="text-slate-400">
                          ·
                        </span>
                        <span className="text-xs text-slate-600">
                          {inst.account_type}
                        </span>
                        <span aria-hidden="true" className="text-slate-400">
                          ·
                        </span>
                        <span className="font-mono text-xs text-slate-500 tabular-nums">
                          ID {inst.installation_id}
                        </span>
                        {inst.suspended && (
                          <>
                            <span aria-hidden="true" className="text-slate-400">
                              ·
                            </span>
                            <span className="text-xs font-medium text-amber-800">
                              Suspended
                            </span>
                          </>
                        )}
                      </div>
                      <p className="text-xs text-slate-600">
                        Repository selection:{' '}
                        <span className="font-mono">{inst.repository_selection}</span>
                        {permissionPairs.length > 0 ? (
                          <>
                            {' '}
                            · Permissions:{' '}
                            <span className="font-mono">
                              {permissionPairs
                                .map(([scope, access]) => `${scope}:${access}`)
                                .join(', ')}
                            </span>
                          </>
                        ) : null}
                      </p>
                    </div>

                    <div className="flex items-center gap-3 shrink-0">
                      {connectedWorkspace ? (
                        <Link
                          to={`/workspaces/${encodeURIComponent(connectedWorkspace.id)}/repositories`}
                          className="inline-flex min-h-10 items-center justify-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-800 transition-colors hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                        >
                          <span>Open repositories</span>
                          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                        </Link>
                      ) : (
                        <button
                          type="button"
                          onClick={() =>
                            void handleConnectInstallation(inst.installation_id)
                          }
                          disabled={isConnecting || inst.suspended}
                          className="inline-flex min-h-10 items-center justify-center gap-1.5 rounded-lg bg-blue-700 px-4 py-2 text-xs font-medium text-white transition-colors hover:bg-blue-800 disabled:cursor-not-allowed disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                        >
                          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>
                            {isConnecting
                              ? 'Connecting…'
                              : 'Connect as member'}
                          </span>
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </div>
    </Phase2Layout>
  );
}
