import {getConfiguredApiBaseUrl} from './client';
import {
  installationConnectPath,
  PHASE_2_ENDPOINTS,
  workspaceDisconnectPath,
  workspacePath,
  workspaceRepositoriesPath,
  workspaceRepositoryPath,
  workspaceSyncPath,
  type ApiErrorDetail,
  type ApiErrorEnvelope,
  type ConnectInstallationResponse,
  type DisconnectWorkspaceResponse,
  type GitHubInstallation,
  type InstallationsResponse,
  type LogoutResponse,
  type MeResponse,
  type PermissionScope,
  type PermissionsResponse,
  type Phase2Result,
  type Repository,
  type SyncWorkspaceRepositoriesResponse,
  type UpdateRepositoryMonitoringRequest,
  type WorkspaceRepositoriesResponse,
  type WorkspacesResponse,
  type WorkspaceSummary,
} from './phase2';

export interface Phase2RequestOptions {
  baseUrlOverride?: string;
  signal?: AbortSignal;
  fetchImpl?: typeof fetch;
}

function resolveApiBaseUrl(rawBaseUrl?: string): {
  configured: boolean;
  normalized?: string;
  error?: ApiErrorDetail;
} {
  const value =
    rawBaseUrl !== undefined ? rawBaseUrl.trim() : getConfiguredApiBaseUrl();

  if (!value) {
    return {
      configured: false,
      error: {
        code: 'API_UNCONFIGURED',
        message:
          'VITE_CIQ_API_BASE_URL is not configured. Demo mode uses local synthetic fixtures.',
        request_id: '',
        details: {},
      },
    };
  }

  try {
    const parsed = new URL(value);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return {
        configured: true,
        error: {
          code: 'INVALID_BASE_URL',
          message: 'VITE_CIQ_API_BASE_URL must use http:// or https://.',
          request_id: '',
          details: {},
        },
      };
    }

    return {
      configured: true,
      normalized: parsed.toString().replace(/\/+$/, ''),
    };
  } catch {
    return {
      configured: true,
      error: {
        code: 'INVALID_BASE_URL',
        message: 'VITE_CIQ_API_BASE_URL is not a valid URL.',
        request_id: '',
        details: {},
      },
    };
  }
}

export function getInstallationSetupStartUrl(baseUrlOverride?: string): string | null {
  const resolved = resolveApiBaseUrl(baseUrlOverride);
  if (!resolved.configured || !resolved.normalized) {
    return null;
  }
  return `${resolved.normalized}${PHASE_2_ENDPOINTS.installationSetupStart}`;
}

export function isPhase2ApiConfigured(baseUrlOverride?: string): boolean {
  const value =
    baseUrlOverride !== undefined
      ? baseUrlOverride.trim()
      : getConfiguredApiBaseUrl();
  return value.length > 0;
}

export function getGitHubAuthStartUrl(baseUrlOverride?: string): string | null {
  const resolved = resolveApiBaseUrl(baseUrlOverride);
  if (!resolved.configured || !resolved.normalized) {
    return null;
  }
  return `${resolved.normalized}${PHASE_2_ENDPOINTS.authGitHubStart}`;
}

function isObjectRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isApiErrorEnvelope(value: unknown): value is ApiErrorEnvelope {
  if (!isObjectRecord(value) || !isObjectRecord(value.error)) {
    return false;
  }
  const err = value.error;
  return typeof err.code === 'string' && typeof err.message === 'string';
}

function normalizeErrorEnvelope(
  payload: unknown,
  fallbackStatus: number,
  path: string,
): ApiErrorDetail {
  if (isApiErrorEnvelope(payload)) {
    return {
      code: payload.error.code,
      message: payload.error.message,
      request_id:
        typeof payload.error.request_id === 'string'
          ? payload.error.request_id
          : '',
      details: isObjectRecord(payload.error.details)
        ? payload.error.details
        : {},
    };
  }

  return {
    code: `HTTP_${fallbackStatus}`,
    message: `Request to ${path} failed with HTTP ${fallbackStatus}.`,
    request_id: '',
    details: {},
  };
}

function isPermissionScope(value: unknown): value is PermissionScope {
  if (!isObjectRecord(value)) {
    return false;
  }
  return (
    (value.scope === 'metadata' ||
      value.scope === 'actions' ||
      value.scope === 'contents' ||
      value.scope === 'pull_requests') &&
    value.access === 'read' &&
    typeof value.reason === 'string'
  );
}

function isPermissionsResponse(value: unknown): value is PermissionsResponse {
  if (!isObjectRecord(value)) {
    return false;
  }
  return (
    (value.app_slug === null || typeof value.app_slug === 'string') &&
    Array.isArray(value.scopes) &&
    value.scopes.every(isPermissionScope) &&
    Array.isArray(value.guarantees) &&
    value.guarantees.every((item) => typeof item === 'string')
  );
}

function isWorkspaceSummary(value: unknown): value is WorkspaceSummary {
  if (!isObjectRecord(value)) {
    return false;
  }
  const validStatus =
    value.status === 'active' ||
    value.status === 'suspended' ||
    value.status === 'removed' ||
    value.status === 'permissions_changed' ||
    value.status === 'needs_reauth';
  const validRole = value.role === 'admin' || value.role === 'member';
  return (
    typeof value.id === 'string' &&
    typeof value.installation_id === 'number' &&
    typeof value.account_login === 'string' &&
    typeof value.account_type === 'string' &&
    validStatus &&
    validRole &&
    typeof value.repository_count === 'number' &&
    typeof value.monitored_repository_count === 'number'
  );
}

function isMeResponse(value: unknown): value is MeResponse {
  if (!isObjectRecord(value) || !isObjectRecord(value.user)) {
    return false;
  }
  const user = value.user;
  const userValid =
    typeof user.user_id === 'string' &&
    typeof user.github_user_id === 'number' &&
    typeof user.github_login === 'string' &&
    (user.avatar_url === null || typeof user.avatar_url === 'string');

  return (
    userValid &&
    Array.isArray(value.workspaces) &&
    value.workspaces.every(isWorkspaceSummary)
  );
}

function isGitHubInstallation(value: unknown): value is GitHubInstallation {
  if (!isObjectRecord(value) || !isObjectRecord(value.permissions)) {
    return false;
  }
  const permissionsValid = Object.values(value.permissions).every(
    (item) => typeof item === 'string',
  );
  return (
    typeof value.installation_id === 'number' &&
    typeof value.account_login === 'string' &&
    typeof value.account_type === 'string' &&
    typeof value.target_type === 'string' &&
    typeof value.app_id === 'number' &&
    typeof value.repository_selection === 'string' &&
    permissionsValid &&
    typeof value.suspended === 'boolean'
  );
}

function isInstallationsResponse(value: unknown): value is InstallationsResponse {
  if (!isObjectRecord(value)) {
    return false;
  }
  return (
    Array.isArray(value.installations) &&
    value.installations.every(isGitHubInstallation)
  );
}

function isRepository(value: unknown): value is Repository {
  if (!isObjectRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    typeof value.github_repo_id === 'number' &&
    typeof value.owner === 'string' &&
    typeof value.name === 'string' &&
    typeof value.full_name === 'string' &&
    (value.default_branch === null || typeof value.default_branch === 'string') &&
    typeof value.private === 'boolean' &&
    typeof value.monitoring_enabled === 'boolean' &&
    (value.last_seen_at === null || typeof value.last_seen_at === 'string')
  );
}

function isConnectInstallationResponse(
  value: unknown,
): value is ConnectInstallationResponse {
  if (!isObjectRecord(value)) {
    return false;
  }
  return (
    isWorkspaceSummary(value.workspace) &&
    Array.isArray(value.repositories) &&
    value.repositories.every(isRepository)
  );
}

function isWorkspacesResponse(value: unknown): value is WorkspacesResponse {
  if (!isObjectRecord(value)) {
    return false;
  }
  return (
    Array.isArray(value.workspaces) &&
    value.workspaces.every(isWorkspaceSummary)
  );
}

function isWorkspaceRepositoriesResponse(
  value: unknown,
): value is WorkspaceRepositoriesResponse {
  if (!isObjectRecord(value)) {
    return false;
  }
  return (
    Array.isArray(value.repositories) &&
    value.repositories.every(isRepository)
  );
}

function isDisconnectWorkspaceResponse(
  value: unknown,
): value is DisconnectWorkspaceResponse {
  if (!isObjectRecord(value)) {
    return false;
  }
  return (
    typeof value.workspace_id === 'string' &&
    typeof value.disconnected === 'boolean'
  );
}

function isLogoutResponse(value: unknown): value is LogoutResponse {
  if (!isObjectRecord(value)) {
    return false;
  }
  return typeof value.detail === 'string';
}

async function requestPhase2<T>(
  path: string,
  method: 'GET' | 'POST' | 'PATCH',
  validate: (payload: unknown) => payload is T,
  options?: Phase2RequestOptions & {body?: unknown},
): Promise<Phase2Result<T>> {
  const resolved = resolveApiBaseUrl(options?.baseUrlOverride);
  if (!resolved.configured || resolved.error || !resolved.normalized) {
    return {
      ok: false,
      error: resolved.error ?? {
        code: 'API_UNCONFIGURED',
        message: 'API base URL is not configured.',
        request_id: '',
        details: {},
      },
    };
  }

  const url = `${resolved.normalized}${path}`;
  const fetcher = options?.fetchImpl ?? fetch;

  const headers: Record<string, string> = {
    Accept: 'application/json',
  };
  if (options?.body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }

  try {
    const response = await fetcher(url, {
      method,
      credentials: 'include',
      headers,
      body:
        options?.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: options?.signal,
    });

    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }

    if (!response.ok) {
      return {
        ok: false,
        status: response.status,
        error: normalizeErrorEnvelope(payload, response.status, path),
      };
    }

    if (!validate(payload)) {
      return {
        ok: false,
        status: response.status,
        error: {
          code: 'INVALID_RESPONSE',
          message: `Response from ${path} did not match the expected contract.`,
          request_id: '',
          details: {},
        },
      };
    }

    return {
      ok: true,
      status: response.status,
      data: payload,
    };
  } catch (err) {
    const isAbort = err instanceof Error && err.name === 'AbortError';
    return {
      ok: false,
      error: {
        code: isAbort ? 'REQUEST_ABORTED' : 'NETWORK_ERROR',
        message: isAbort
          ? `Request to ${path} was cancelled.`
          : `Unable to reach ${path}. Check network connectivity and CORS credentials settings.`,
        request_id: '',
        details: {},
      },
    };
  }
}

export async function fetchPermissions(
  options?: Phase2RequestOptions,
): Promise<Phase2Result<PermissionsResponse>> {
  return requestPhase2(
    PHASE_2_ENDPOINTS.permissions,
    'GET',
    isPermissionsResponse,
    options,
  );
}

export async function fetchMe(
  options?: Phase2RequestOptions,
): Promise<Phase2Result<MeResponse>> {
  return requestPhase2(PHASE_2_ENDPOINTS.me, 'GET', isMeResponse, options);
}

export async function fetchInstallations(
  options?: Phase2RequestOptions,
): Promise<Phase2Result<InstallationsResponse>> {
  return requestPhase2(
    PHASE_2_ENDPOINTS.installations,
    'GET',
    isInstallationsResponse,
    options,
  );
}

export async function connectInstallation(
  installationId: number,
  options?: Phase2RequestOptions,
): Promise<Phase2Result<ConnectInstallationResponse>> {
  return requestPhase2(
    installationConnectPath(installationId),
    'POST',
    isConnectInstallationResponse,
    options,
  );
}

export async function fetchWorkspaces(
  options?: Phase2RequestOptions,
): Promise<Phase2Result<WorkspacesResponse>> {
  return requestPhase2(
    PHASE_2_ENDPOINTS.workspaces,
    'GET',
    isWorkspacesResponse,
    options,
  );
}

export async function fetchWorkspace(
  workspaceId: string,
  options?: Phase2RequestOptions,
): Promise<Phase2Result<WorkspaceSummary>> {
  return requestPhase2(
    workspacePath(workspaceId),
    'GET',
    isWorkspaceSummary,
    options,
  );
}

export async function fetchWorkspaceRepositories(
  workspaceId: string,
  options?: Phase2RequestOptions,
): Promise<Phase2Result<WorkspaceRepositoriesResponse>> {
  return requestPhase2(
    workspaceRepositoriesPath(workspaceId),
    'GET',
    isWorkspaceRepositoriesResponse,
    options,
  );
}

export async function updateRepositoryMonitoring(
  workspaceId: string,
  repositoryId: string,
  body: UpdateRepositoryMonitoringRequest,
  options?: Phase2RequestOptions,
): Promise<Phase2Result<Repository>> {
  return requestPhase2(
    workspaceRepositoryPath(workspaceId, repositoryId),
    'PATCH',
    isRepository,
    {
      ...options,
      body,
    },
  );
}

export async function syncWorkspaceRepositories(
  workspaceId: string,
  options?: Phase2RequestOptions,
): Promise<Phase2Result<SyncWorkspaceRepositoriesResponse>> {
  return requestPhase2(
    workspaceSyncPath(workspaceId),
    'POST',
    isWorkspaceRepositoriesResponse,
    options,
  );
}

export async function disconnectWorkspace(
  workspaceId: string,
  options?: Phase2RequestOptions,
): Promise<Phase2Result<DisconnectWorkspaceResponse>> {
  return requestPhase2(
    workspaceDisconnectPath(workspaceId),
    'POST',
    isDisconnectWorkspaceResponse,
    options,
  );
}

export async function logout(
  options?: Phase2RequestOptions,
): Promise<Phase2Result<LogoutResponse>> {
  return requestPhase2(
    PHASE_2_ENDPOINTS.authLogout,
    'POST',
    isLogoutResponse,
    options,
  );
}
