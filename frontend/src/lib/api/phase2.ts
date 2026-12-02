/**
 * Typed HTTP contract for the CIQ Phase 2 backend (GitHub identity,
 * installation and repository selection).
 *
 * The shapes mirror the FastAPI response models in `src/ciq/api/contracts.py`
 * and the generated `docs/contracts/openapi-v1.json`. The browser never
 * receives a GitHub token: it only talks to the CIQ backend.
 */

export const PHASE_2_ENDPOINTS = {
  githubStart: '/api/auth/github/start',
  githubCallback: '/api/auth/github/callback',
  logout: '/api/auth/logout',
  me: '/api/me',
  permissions: '/api/permissions',
  installations: '/api/installations',
  connectInstallation: '/api/installations/{installation_id}/connect',
  workspaces: '/api/workspaces',
  repositories: '/api/workspaces/{workspace_id}/repositories',
  repository: '/api/workspaces/{workspace_id}/repositories/{repository_id}',
  sync: '/api/workspaces/{workspace_id}/sync',
  disconnect: '/api/workspaces/{workspace_id}/disconnect',
} as const;

export type WorkspaceStatus =
  | 'active'
  | 'suspended'
  | 'removed'
  | 'permissions_changed'
  | 'needs_reauth';

export interface WorkspaceSummary {
  id: string;
  installation_id: number;
  account_login: string;
  account_type: string;
  status: WorkspaceStatus;
  role: 'admin' | 'member';
  repository_count: number;
  monitored_repository_count: number;
}

export interface RepositoryRecord {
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

export interface InstallationRecord {
  installation_id: number;
  account_login: string;
  account_type: string;
  target_type: string;
  app_id: number;
  repository_selection: string;
  permissions: Record<string, string>;
  suspended: boolean;
}

export interface CurrentUser {
  user_id: string;
  github_user_id: number;
  github_login: string;
  avatar_url: string | null;
}

export interface MeResponse {
  user: CurrentUser;
  workspaces: WorkspaceSummary[];
}

export interface PermissionScope {
  scope: string;
  access: string;
  reason: string;
}

export interface PermissionManifest {
  app_slug: string | null;
  scopes: PermissionScope[];
  guarantees: string[];
}

export interface ApiErrorEnvelope {
  error: {
    code: string;
    message: string;
    request_id: string;
    details: Record<string, unknown>;
  };
}

export interface Phase2RequestOptions {
  baseUrlOverride?: string;
  signal?: AbortSignal;
  fetchImpl?: typeof fetch;
}

export interface Phase2Result<T> {
  ok: boolean;
  status: number;
  data: T | null;
  errorCode: string | null;
  errorMessage: string | null;
}
