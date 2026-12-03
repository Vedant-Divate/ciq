import {useCallback, useEffect, useMemo, useState} from 'react';
import {Link, useNavigate, useParams} from 'react-router-dom';
import {
  ArrowLeft,
  CheckCircle2,
  GitBranch,
  Lock,
  RefreshCw,
  Search,
  Unplug,
} from 'lucide-react';
import {ApiErrorBanner} from '@/src/components/ApiErrorBanner';
import {Phase2Layout} from '@/src/components/Phase2Layout';
import {
  disconnectWorkspace,
  fetchWorkspace,
  fetchWorkspaceRepositories,
  isPhase2ApiConfigured,
  syncWorkspaceRepositories,
  updateRepositoryMonitoring,
  type ApiErrorDetail,
  type Repository,
  type WorkspaceSummary,
} from '@/src/lib/api';
import {DEMO_SCENARIO_LABEL, useDemoPhase2} from '@/src/lib/demo';

type RepoMonitoringFilter = 'All' | 'Monitored' | 'Unmonitored';

export function RepositoriesPage() {
  const {workspaceId = ''} = useParams<{workspaceId: string}>();
  const navigate = useNavigate();
  const apiConfigured = isPhase2ApiConfigured();
  const demo = useDemoPhase2();

  const [workspace, setWorkspace] = useState<WorkspaceSummary | null>(null);
  const [repositories, setRepositories] = useState<Repository[]>([]);
  const [loading, setLoading] = useState<boolean>(true);

  const [workspaceError, setWorkspaceError] = useState<ApiErrorDetail | null>(
    null,
  );
  const [reposError, setReposError] = useState<ApiErrorDetail | null>(null);
  const [actionError, setActionError] = useState<ApiErrorDetail | null>(null);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);

  const [updatingRepoIds, setUpdatingRepoIds] = useState<Record<string, boolean>>(
    {},
  );
  const [syncing, setSyncing] = useState<boolean>(false);
  const [confirmingDisconnect, setConfirmingDisconnect] =
    useState<boolean>(false);
  const [disconnecting, setDisconnecting] = useState<boolean>(false);

  const [searchQuery, setSearchQuery] = useState<string>('');
  const [monitoringFilter, setMonitoringFilter] =
    useState<RepoMonitoringFilter>('All');

  const loadWorkspaceData = useCallback(async () => {
    if (!workspaceId) {
      setLoading(false);
      return;
    }

    if (!apiConfigured) {
      const demoWs = demo.getWorkspace(workspaceId);
      const demoRepos = demo.getRepositories(workspaceId);
      setWorkspace(demoWs);
      setRepositories(demoRepos ?? []);
      setWorkspaceError(
        demoWs
          ? null
          : {
              code: 'WORKSPACE_NOT_FOUND',
              message: 'Synthetic workspace was not found or was disconnected.',
              request_id: '',
              details: {},
            },
      );
      setReposError(null);
      setLoading(false);
      return;
    }

    setLoading(true);
    setWorkspaceError(null);
    setReposError(null);

    const [wsResult, reposResult] = await Promise.all([
      fetchWorkspace(workspaceId),
      fetchWorkspaceRepositories(workspaceId),
    ]);

    if (wsResult.ok) {
      setWorkspace(wsResult.data);
    } else {
      setWorkspace(null);
      setWorkspaceError(wsResult.error);
    }

    if (reposResult.ok) {
      setRepositories(reposResult.data.repositories);
    } else {
      setRepositories([]);
      setReposError(reposResult.error);
    }

    setLoading(false);
  }, [apiConfigured, demo, workspaceId]);

  useEffect(() => {
    void loadWorkspaceData();
  }, [loadWorkspaceData]);

  async function handleToggleMonitoring(repo: Repository) {
    if (!workspaceId || updatingRepoIds[repo.id]) {
      return;
    }

    const nextEnabled = !repo.monitoring_enabled;
    setActionError(null);
    setStatusNotice(null);
    setUpdatingRepoIds((prev) => ({...prev, [repo.id]: true}));

    if (!apiConfigured) {
      const updated = demo.toggleDemoRepository(
        workspaceId,
        repo.id,
        nextEnabled,
      );
      setUpdatingRepoIds((prev) => ({...prev, [repo.id]: false}));
      if (updated) {
        setRepositories((prev) =>
          prev.map((item) => (item.id === repo.id ? updated : item)),
        );
        const updatedWs = demo.getWorkspace(workspaceId);
        if (updatedWs) {
          setWorkspace(updatedWs);
        }
        setStatusNotice(
          `${updated.full_name} monitoring ${updated.monitoring_enabled ? 'enabled' : 'disabled'}.`,
        );
      }
      return;
    }

    const result = await updateRepositoryMonitoring(workspaceId, repo.id, {
      monitoring_enabled: nextEnabled,
    });
    setUpdatingRepoIds((prev) => ({...prev, [repo.id]: false}));

    if (!result.ok) {
      setActionError(result.error);
      return;
    }

    setRepositories((prev) => {
      const nextList = prev.map((item) =>
        item.id === repo.id ? result.data : item,
      );
      const monitoredCount = nextList.filter(
        (item) => item.monitoring_enabled,
      ).length;
      setWorkspace((currentWs) =>
        currentWs
          ? {
              ...currentWs,
              repository_count: nextList.length,
              monitored_repository_count: monitoredCount,
            }
          : currentWs,
      );
      return nextList;
    });
    setStatusNotice(
      `${result.data.full_name} monitoring ${result.data.monitoring_enabled ? 'enabled' : 'disabled'}.`,
    );
  }

  async function handleSyncRepositories() {
    if (!workspaceId || syncing) {
      return;
    }

    setActionError(null);
    setStatusNotice(null);
    setSyncing(true);

    if (!apiConfigured) {
      const synced = demo.syncDemoWorkspace(workspaceId);
      setSyncing(false);
      if (synced) {
        setRepositories(synced);
        setStatusNotice(`Synced ${synced.length} repositories.`);
      }
      return;
    }

    const result = await syncWorkspaceRepositories(workspaceId);
    setSyncing(false);

    if (!result.ok) {
      setActionError(result.error);
      return;
    }

    const nextRepos = result.data.repositories;
    setRepositories(nextRepos);
    setReposError(null);
    setWorkspace((currentWs) =>
      currentWs
        ? {
            ...currentWs,
            repository_count: nextRepos.length,
            monitored_repository_count: nextRepos.filter(
              (r) => r.monitoring_enabled,
            ).length,
          }
        : currentWs,
    );
    setStatusNotice(`Synced ${nextRepos.length} repositories.`);
  }

  async function handleDisconnectWorkspace() {
    if (!workspaceId || disconnecting) {
      return;
    }

    setActionError(null);
    setStatusNotice(null);
    setDisconnecting(true);

    if (!apiConfigured) {
      demo.disconnectDemoWorkspace(workspaceId);
      setDisconnecting(false);
      navigate('/onboarding');
      return;
    }

    const result = await disconnectWorkspace(workspaceId);
    setDisconnecting(false);

    if (!result.ok) {
      setActionError(result.error);
      return;
    }

    if (result.data.disconnected) {
      navigate('/onboarding');
    }
  }

  const filteredRepositories = useMemo(() => {
    const query = searchQuery.trim().toLowerCase();
    return repositories.filter((repo) => {
      if (monitoringFilter === 'Monitored' && !repo.monitoring_enabled) {
        return false;
      }
      if (monitoringFilter === 'Unmonitored' && repo.monitoring_enabled) {
        return false;
      }
      if (!query) {
        return true;
      }
      return (
        repo.full_name.toLowerCase().includes(query) ||
        (repo.default_branch?.toLowerCase().includes(query) ?? false)
      );
    });
  }, [monitoringFilter, repositories, searchQuery]);

  const monitoredCount = repositories.filter(
    (repo) => repo.monitoring_enabled,
  ).length;

  return (
    <Phase2Layout>
      <div className="space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Link
            to="/onboarding"
            className="inline-flex min-h-9 items-center gap-1.5 text-xs font-medium text-slate-600 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 rounded-sm"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Back to onboarding</span>
          </Link>
          {!apiConfigured && (
            <span className="text-xs text-slate-500">{DEMO_SCENARIO_LABEL}</span>
          )}
        </div>

        {/* Workspace Header + Sync & Disconnect Controls */}
        <section
          aria-labelledby="repo-selection-heading"
          className="rounded-xl border border-slate-200 bg-white p-5"
        >
          <div className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
            <div className="min-w-0">
              <p className="text-xs text-slate-500">
                Repository selection{' '}
                {workspace
                  ? `· ${workspace.account_type} · ${workspace.status}`
                  : ''}
              </p>
              <h1
                id="repo-selection-heading"
                className="mt-1 font-mono text-xl font-bold tracking-tight text-slate-900 sm:text-2xl truncate"
              >
                {workspace ? workspace.account_login : `Workspace ${workspaceId}`}
              </h1>
              <p className="mt-1 text-xs text-slate-600">
                <span className="font-mono font-medium text-slate-900 tabular-nums">
                  {monitoredCount}
                </span>{' '}
                of{' '}
                <span className="font-mono font-medium text-slate-900 tabular-nums">
                  {repositories.length}
                </span>{' '}
                repositories monitored · Read-only GitHub App access
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2.5 shrink-0">
              <button
                type="button"
                onClick={() => void handleSyncRepositories()}
                disabled={syncing || loading}
                className="inline-flex min-h-10 items-center justify-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-800 transition-colors hover:bg-slate-50 disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${syncing ? 'animate-spin' : ''}`}
                  aria-hidden="true"
                />
                <span>{syncing ? 'Syncing…' : 'Sync repositories'}</span>
              </button>

              {!confirmingDisconnect ? (
                <button
                  type="button"
                  onClick={() => setConfirmingDisconnect(true)}
                  disabled={disconnecting || loading}
                  className="inline-flex min-h-10 items-center justify-center gap-2 rounded-lg border border-red-300 bg-white px-4 py-2 text-xs font-medium text-red-700 transition-colors hover:bg-red-50 disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                >
                  <Unplug className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Disconnect workspace</span>
                </button>
              ) : (
                <div className="flex flex-wrap items-center gap-2 rounded-lg border border-red-200 bg-red-50 px-3 py-1.5">
                  <span className="text-xs font-medium text-red-900">
                    Disconnect workspace?
                  </span>
                  <button
                    type="button"
                    onClick={() => void handleDisconnectWorkspace()}
                    disabled={disconnecting}
                    className="inline-flex min-h-8 items-center rounded-md bg-red-700 px-3 py-1 text-xs font-medium text-white hover:bg-red-800 disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                  >
                    {disconnecting ? 'Disconnecting…' : 'Confirm disconnect'}
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmingDisconnect(false)}
                    disabled={disconnecting}
                    className="inline-flex min-h-8 items-center rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                  >
                    Cancel
                  </button>
                </div>
              )}
            </div>
          </div>
        </section>

        {workspaceError && (
          <ApiErrorBanner
            title="Workspace summary unavailable"
            error={workspaceError}
            onRetry={() => void loadWorkspaceData()}
          />
        )}

        {actionError && (
          <ApiErrorBanner
            title="Repository action failed"
            error={actionError}
            onDismiss={() => setActionError(null)}
          />
        )}

        {statusNotice && (
          <div
            role="status"
            aria-live="polite"
            className="flex items-center justify-between gap-3 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-medium text-emerald-950"
          >
            <div className="flex items-center gap-2">
              <CheckCircle2
                className="h-4 w-4 text-emerald-700 shrink-0"
                aria-hidden="true"
              />
              <span>{statusNotice}</span>
            </div>
            <button
              type="button"
              onClick={() => setStatusNotice(null)}
              className="text-emerald-800 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 rounded-sm"
            >
              Dismiss
            </button>
          </div>
        )}

        {/* Filter Bar */}
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="relative">
            <label htmlFor="workspace-repo-search" className="sr-only">
              Filter repositories
            </label>
            <Search
              className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-400"
              aria-hidden="true"
            />
            <input
              id="workspace-repo-search"
              type="search"
              value={searchQuery}
              onChange={(event) => setSearchQuery(event.target.value)}
              placeholder="Filter by repository or branch"
              className="min-h-10 w-full rounded-lg border border-slate-300 bg-white py-2 pr-3 pl-9 text-sm text-slate-900 placeholder:text-slate-400 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 sm:w-72"
            />
          </div>

          <div
            role="group"
            aria-label="Filter repositories by monitoring status"
            className="inline-flex rounded-lg border border-slate-200 bg-slate-100 p-1 self-start sm:self-auto"
          >
            {(['All', 'Monitored', 'Unmonitored'] as const).map((option) => {
              const active = monitoringFilter === option;
              return (
                <button
                  key={option}
                  type="button"
                  onClick={() => setMonitoringFilter(option)}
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

        {/* Repository List */}
        {loading ? (
          <div
            aria-busy="true"
            aria-label="Loading workspace repositories"
            className="space-y-3"
          >
            <div className="h-16 animate-pulse rounded-xl border border-slate-200 bg-white" />
            <div className="h-16 animate-pulse rounded-xl border border-slate-200 bg-white" />
            <div className="h-16 animate-pulse rounded-xl border border-slate-200 bg-white" />
          </div>
        ) : reposError ? (
          <ApiErrorBanner
            title="Unable to load workspace repositories"
            error={reposError}
            onRetry={() => void loadWorkspaceData()}
          />
        ) : repositories.length === 0 ? (
          <div className="rounded-xl border border-slate-200 bg-white p-8 text-center">
            <p className="text-sm font-semibold text-slate-900">
              No repositories found in this workspace.
            </p>
            <p className="mt-1 text-xs leading-relaxed text-slate-600">
              Sync repositories to fetch the latest list from the GitHub App
              installation, or adjust repository access in GitHub.
            </p>
            <button
              type="button"
              onClick={() => void handleSyncRepositories()}
              disabled={syncing}
              className="mt-4 inline-flex min-h-10 items-center justify-center gap-2 rounded-lg bg-blue-700 px-4 py-2 text-xs font-medium text-white hover:bg-blue-800 disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${syncing ? 'animate-spin' : ''}`}
                aria-hidden="true"
              />
              <span>{syncing ? 'Syncing…' : 'Sync repositories'}</span>
            </button>
          </div>
        ) : filteredRepositories.length === 0 ? (
          <div className="rounded-xl border border-slate-200 bg-white p-8 text-center">
            <p className="text-sm font-medium text-slate-900">
              No repositories match the current filter.
            </p>
            <button
              type="button"
              onClick={() => {
                setSearchQuery('');
                setMonitoringFilter('All');
              }}
              className="mt-3 inline-flex min-h-9 items-center rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
            >
              Clear filters
            </button>
          </div>
        ) : (
          <ul
            aria-label="Workspace repositories"
            className="divide-y divide-slate-200 rounded-xl border border-slate-200 bg-white overflow-hidden"
          >
            {filteredRepositories.map((repo) => {
              const isSaving = Boolean(updatingRepoIds[repo.id]);
              return (
                <li
                  key={repo.id}
                  className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between sm:px-5"
                >
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-sm font-semibold text-slate-900 break-all">
                        {repo.full_name}
                      </span>
                      {repo.private ? (
                        <span className="inline-flex items-center gap-1 text-xs text-slate-600">
                          <Lock className="h-3 w-3" aria-hidden="true" />
                          <span>Private</span>
                        </span>
                      ) : (
                        <span className="text-xs text-slate-500">Public</span>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-600">
                      <span className="inline-flex items-center gap-1 font-mono">
                        <GitBranch
                          className="h-3 w-3 text-slate-400"
                          aria-hidden="true"
                        />
                        <span>{repo.default_branch ?? 'No default branch'}</span>
                      </span>
                      <span aria-hidden="true" className="text-slate-400">
                        ·
                      </span>
                      <span className="font-mono tabular-nums">
                        {repo.last_seen_at
                          ? `Last seen ${repo.last_seen_at}`
                          : 'Never synced'}
                      </span>
                    </div>
                  </div>

                  <div className="flex items-center justify-between gap-3 sm:justify-end shrink-0">
                    <span className="text-xs font-medium text-slate-700">
                      {isSaving
                        ? 'Saving…'
                        : repo.monitoring_enabled
                          ? 'Monitored'
                          : 'Not monitored'}
                    </span>

                    <button
                      type="button"
                      role="switch"
                      aria-checked={repo.monitoring_enabled}
                      aria-label={`Monitor ${repo.full_name}`}
                      disabled={isSaving}
                      onClick={() => void handleToggleMonitoring(repo)}
                      className={`relative inline-flex h-7 w-12 shrink-0 cursor-pointer items-center rounded-full border border-transparent transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:cursor-not-allowed disabled:opacity-60 ${
                        repo.monitoring_enabled ? 'bg-blue-700' : 'bg-slate-300'
                      }`}
                    >
                      <span
                        aria-hidden="true"
                        className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-xs transition-transform ${
                          repo.monitoring_enabled
                            ? 'translate-x-6'
                            : 'translate-x-1'
                        }`}
                      />
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </Phase2Layout>
  );
}
