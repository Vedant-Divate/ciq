/**
 * Typed HTTP contracts for Phase 2 CIQ backend endpoints.
 * Generated strictly from src/ciq/api/contracts.py.
 * Do not add invented endpoints, query parameters, or response fields.
 */

export const PHASE_2_ENDPOINTS = {
  me: '/api/me',
  permissions: '/api/permissions',
  installations: '/api/installations',
  installationSetupStart: '/api/installations/setup/start',
  installationSetupCallback: '/api/installations/setup/callback',
  workspaces: '/api/workspaces',
  authGitHubStart: '/api/auth/github/start',
  authGitHubCallback: '/api/auth/github/callback',
  authLogout: '/api/auth/logout',
} as const;

export function installationConnectPath(installationId: number): string {
  return `/api/installations/${encodeURIComponent(String(installationId))}/connect`;
}

export function workspacePath(workspaceId: string): string {
  return `/api/workspaces/${encodeURIComponent(workspaceId)}`;
}

export function workspaceRepositoriesPath(workspaceId: string): string {
  return `/api/workspaces/${encodeURIComponent(workspaceId)}/repositories`;
}

export function workspaceRepositoryPath(
  workspaceId: string,
  repositoryId: string,
): string {
  return `/api/workspaces/${encodeURIComponent(workspaceId)}/repositories/${encodeURIComponent(repositoryId)}`;
}

export function workspaceSyncPath(workspaceId: string): string {
  return `/api/workspaces/${encodeURIComponent(workspaceId)}/sync`;
}

export function workspaceDisconnectPath(workspaceId: string): string {
  return `/api/workspaces/${encodeURIComponent(workspaceId)}/disconnect`;
}

export type WorkspaceStatus =
  | 'active'
  | 'suspended'
  | 'removed'
  | 'permissions_changed'
  | 'needs_reauth';

export type WorkspaceRole = 'admin' | 'member';

export interface MeUser {
  user_id: string;
  github_user_id: number;
  github_login: string;
  avatar_url: string | null;
}

export interface WorkspaceSummary {
  id: string;
  installation_id: number;
  account_login: string;
  account_type: string;
  status: WorkspaceStatus;
  role: WorkspaceRole;
  repository_count: number;
  monitored_repository_count: number;
}

export interface MeResponse {
  user: MeUser;
  workspaces: WorkspaceSummary[];
}

export type PermissionScopeName =
  | 'metadata'
  | 'actions'
  | 'contents'
  | 'pull_requests';

export interface PermissionScope {
  scope: PermissionScopeName;
  access: 'read';
  reason: string;
}

export interface PermissionsResponse {
  app_slug: string | null;
  scopes: PermissionScope[];
  guarantees: string[];
}

export interface GitHubInstallation {
  installation_id: number;
  account_login: string;
  account_type: string;
  target_type: string;
  app_id: number;
  repository_selection: string;
  permissions: Record<string, string>;
  suspended: boolean;
}

export interface InstallationsResponse {
  installations: GitHubInstallation[];
}

export interface Repository {
  id: string;
  github_repo_id: number;
  owner: string;
  name: string;
  full_name: string;
  default_branch: string | null;
  private: boolean;
  monitoring_enabled: boolean;
  last_seen_at: string | null;
}

export interface ConnectInstallationResponse {
  workspace: WorkspaceSummary;
  repositories: Repository[];
}

export interface WorkspacesResponse {
  workspaces: WorkspaceSummary[];
}

export interface WorkspaceRepositoriesResponse {
  repositories: Repository[];
}

export interface UpdateRepositoryMonitoringRequest {
  monitoring_enabled: boolean;
}

export interface SyncWorkspaceRepositoriesResponse {
  repositories: Repository[];
}

export interface DisconnectWorkspaceResponse {
  workspace_id: string;
  disconnected: boolean;
}

export interface LogoutResponse {
  detail: string;
}

export interface ApiErrorDetail {
  code: string;
  message: string;
  request_id: string;
  details: Record<string, unknown>;
}

export interface ApiErrorEnvelope {
  error: ApiErrorDetail;
}

export type Phase2Result<T> =
  | {
      ok: true;
      status: number;
      data: T;
    }
  | {
      ok: false;
      status?: number;
      error: ApiErrorDetail;
    };
