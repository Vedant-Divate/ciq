import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import type {
  GitHubInstallation,
  MeResponse,
  Repository,
  WorkspaceSummary,
} from '@/src/lib/api';
import {
  DEMO_PHASE2_INITIAL_REPOSITORIES,
  DEMO_PHASE2_INITIAL_WORKSPACES,
  DEMO_PHASE2_INSTALLATIONS,
  DEMO_PHASE2_ME,
  DEMO_PHASE2_SANDBOX_WORKSPACE_ID,
  DEMO_PHASE2_WORKSPACE_ID,
} from './phase2Fixtures';

interface DemoPhase2ContextValue {
  me: MeResponse;
  installations: GitHubInstallation[];
  getRepositories: (workspaceId: string) => Repository[] | null;
  getWorkspace: (workspaceId: string) => WorkspaceSummary | null;
  connectDemoInstallation: (
    installationId: number,
  ) => {workspace: WorkspaceSummary; repositories: Repository[]} | null;
  toggleDemoRepository: (
    workspaceId: string,
    repositoryId: string,
    monitoringEnabled: boolean,
  ) => Repository | null;
  syncDemoWorkspace: (workspaceId: string) => Repository[] | null;
  disconnectDemoWorkspace: (workspaceId: string) => boolean;
  clearWorkspacesForEmptyPreview: () => void;
  resetDemoFixtures: () => void;
}

const DemoPhase2Context = createContext<DemoPhase2ContextValue | null>(null);

function cloneInitialRepos(): Record<string, Repository[]> {
  return Object.fromEntries(
    Object.entries(DEMO_PHASE2_INITIAL_REPOSITORIES).map(([wsId, repos]) => [
      wsId,
      repos.map((repo) => ({...repo})),
    ]),
  );
}

function cloneInitialWorkspaces(): WorkspaceSummary[] {
  return DEMO_PHASE2_INITIAL_WORKSPACES.map((ws) => ({...ws}));
}

export function DemoPhase2Provider({children}: {children: ReactNode}) {
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>(
    cloneInitialWorkspaces,
  );
  const [reposByWorkspace, setReposByWorkspace] = useState<
    Record<string, Repository[]>
  >(cloneInitialRepos);

  const me: MeResponse = useMemo(
    () => ({
      user: DEMO_PHASE2_ME.user,
      workspaces,
    }),
    [workspaces],
  );

  const getRepositories = useCallback(
    (workspaceId: string): Repository[] | null => {
      return reposByWorkspace[workspaceId] ?? null;
    },
    [reposByWorkspace],
  );

  const getWorkspace = useCallback(
    (workspaceId: string): WorkspaceSummary | null => {
      return workspaces.find((ws) => ws.id === workspaceId) ?? null;
    },
    [workspaces],
  );

  const connectDemoInstallation = useCallback(
    (installationId: number) => {
      const installation = DEMO_PHASE2_INSTALLATIONS.find(
        (inst) => inst.installation_id === installationId,
      );
      if (!installation) {
        return null;
      }

      const existing = workspaces.find(
        (ws) => ws.installation_id === installationId,
      );
      if (existing) {
        return {
          workspace: existing,
          repositories: reposByWorkspace[existing.id] ?? [],
        };
      }

      const targetWorkspaceId =
        installationId === 501204
          ? DEMO_PHASE2_WORKSPACE_ID
          : DEMO_PHASE2_SANDBOX_WORKSPACE_ID;

      const seededRepos =
        reposByWorkspace[targetWorkspaceId] ??
        DEMO_PHASE2_INITIAL_REPOSITORIES[targetWorkspaceId]?.map((r) => ({
          ...r,
        })) ??
        [];

      const newWorkspace: WorkspaceSummary = {
        id: targetWorkspaceId,
        installation_id: installation.installation_id,
        account_login: installation.account_login,
        account_type: installation.account_type,
        status: installation.suspended ? 'suspended' : 'active',
        role: 'admin',
        repository_count: seededRepos.length,
        monitored_repository_count: seededRepos.filter(
          (repo) => repo.monitoring_enabled,
        ).length,
      };

      setWorkspaces((prev) => [...prev, newWorkspace]);
      setReposByWorkspace((prev) => ({
        ...prev,
        [targetWorkspaceId]: seededRepos,
      }));

      return {
        workspace: newWorkspace,
        repositories: seededRepos,
      };
    },
    [reposByWorkspace, workspaces],
  );

  const toggleDemoRepository = useCallback(
    (
      workspaceId: string,
      repositoryId: string,
      monitoringEnabled: boolean,
    ): Repository | null => {
      const currentList = reposByWorkspace[workspaceId];
      if (!currentList) {
        return null;
      }
      const target = currentList.find((repo) => repo.id === repositoryId);
      if (!target) {
        return null;
      }
      const updatedRepo: Repository = {
        ...target,
        monitoring_enabled: monitoringEnabled,
      };
      const nextList = currentList.map((repo) =>
        repo.id === repositoryId ? updatedRepo : repo,
      );
      const monitoredCount = nextList.filter(
        (repo) => repo.monitoring_enabled,
      ).length;

      setReposByWorkspace((prev) => ({
        ...prev,
        [workspaceId]: nextList,
      }));
      setWorkspaces((prev) =>
        prev.map((ws) =>
          ws.id === workspaceId
            ? {
                ...ws,
                repository_count: nextList.length,
                monitored_repository_count: monitoredCount,
              }
            : ws,
        ),
      );
      return updatedRepo;
    },
    [reposByWorkspace],
  );

  const syncDemoWorkspace = useCallback(
    (workspaceId: string): Repository[] | null => {
      const currentList = reposByWorkspace[workspaceId];
      if (!currentList) {
        return null;
      }
      const syncedAt = new Date().toISOString();
      const nextList = currentList.map((repo) => ({
        ...repo,
        last_seen_at: syncedAt,
      }));
      setReposByWorkspace((prev) => ({
        ...prev,
        [workspaceId]: nextList,
      }));
      return nextList;
    },
    [reposByWorkspace],
  );

  const disconnectDemoWorkspace = useCallback((workspaceId: string): boolean => {
    setWorkspaces((prev) => prev.filter((ws) => ws.id !== workspaceId));
    return true;
  }, []);

  const clearWorkspacesForEmptyPreview = useCallback(() => {
    setWorkspaces([]);
  }, []);

  const resetDemoFixtures = useCallback(() => {
    setWorkspaces(cloneInitialWorkspaces());
    setReposByWorkspace(cloneInitialRepos());
  }, []);

  const value = useMemo<DemoPhase2ContextValue>(
    () => ({
      me,
      installations: DEMO_PHASE2_INSTALLATIONS,
      getRepositories,
      getWorkspace,
      connectDemoInstallation,
      toggleDemoRepository,
      syncDemoWorkspace,
      disconnectDemoWorkspace,
      clearWorkspacesForEmptyPreview,
      resetDemoFixtures,
    }),
    [
      clearWorkspacesForEmptyPreview,
      connectDemoInstallation,
      disconnectDemoWorkspace,
      getRepositories,
      getWorkspace,
      me,
      resetDemoFixtures,
      syncDemoWorkspace,
      toggleDemoRepository,
    ],
  );

  return (
    <DemoPhase2Context.Provider value={value}>
      {children}
    </DemoPhase2Context.Provider>
  );
}

export function useDemoPhase2(): DemoPhase2ContextValue {
  const ctx = useContext(DemoPhase2Context);
  if (!ctx) {
    throw new Error('useDemoPhase2 must be used inside DemoPhase2Provider.');
  }
  return ctx;
}
