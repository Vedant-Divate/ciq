/**
 * Phase 2 API client: GitHub sign-in, workspaces and repository selection.
 *
 * Every request is made against the CIQ backend only. The GitHub App
 * authorization itself happens through a backend redirect, so no GitHub
 * credential is ever present in the browser.
 */

import {getConfiguredApiBaseUrl} from './client';
import {
  PHASE_2_ENDPOINTS,
  type ApiErrorEnvelope,
  type MeResponse,
  type PermissionManifest,
  type Phase2RequestOptions,
  type Phase2Result,
  type RepositoryRecord,
} from './phase2';

function resolveBaseUrl(rawBaseUrl: string | undefined): string | null {
  const trimmed = rawBaseUrl?.trim() ?? '';
  if (!trimmed) {
    return null;
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return null;
    }
    return parsed.toString().replace(/\/+$/, '');
  } catch {
    return null;
  }
}

function baseUrlFor(options?: Phase2RequestOptions): string | null {
  const raw =
    options?.baseUrlOverride !== undefined
      ? options.baseUrlOverride
      : getConfiguredApiBaseUrl();
  return resolveBaseUrl(raw);
}

async function requestJson<T>(
  path: string,
  init: RequestInit,
  options?: Phase2RequestOptions,
): Promise<Phase2Result<T>> {
  const baseUrl = baseUrlFor(options);
  if (!baseUrl) {
    return {
      ok: false,
      status: 0,
      data: null,
      errorCode: 'unconfigured',
      errorMessage:
        'VITE_CIQ_API_BASE_URL is not set. Running on bundled synthetic fixtures.',
    };
  }

  const fetcher = options?.fetchImpl ?? fetch;
  try {
    const response = await fetcher(`${baseUrl}${path}`, {
      ...init,
      credentials: 'include',
      headers: {
        Accept: 'application/json',
        ...(init.body ? {'Content-Type': 'application/json'} : {}),
        ...init.headers,
      },
      signal: options?.signal,
    });

    const text = await response.text();
    let payload: unknown = null;
    if (text) {
      try {
        payload = JSON.parse(text);
      } catch {
        payload = null;
      }
    }

    if (!response.ok) {
      const envelope = payload as ApiErrorEnvelope | null;
      return {
        ok: false,
        status: response.status,
        data: null,
        errorCode: envelope?.error?.code ?? `http_${response.status}`,
        errorMessage:
          envelope?.error?.message ??
          `Backend returned HTTP ${response.status} from ${path}.`,
      };
    }

    return {
      ok: true,
      status: response.status,
      data: payload as T,
      errorCode: null,
      errorMessage: null,
    };
  } catch (error) {
    const message =
      error instanceof Error && error.name === 'AbortError'
        ? `Request to ${path} was cancelled.`
        : `Unable to reach ${path} (network or CORS unavailable).`;
    return {
      ok: false,
      status: 0,
      data: null,
      errorCode: 'network_error',
      errorMessage: message,
    };
  }
}

/** Build the backend URL that starts the GitHub App user authorization. */
export function buildGithubAuthorizationUrl(
  options?: Phase2RequestOptions & {redirectTo?: string},
): string | null {
  const baseUrl = baseUrlFor(options);
  if (!baseUrl) {
    return null;
  }
  const params = new URLSearchParams();
  if (options?.redirectTo) {
    params.set('redirect_to', options.redirectTo);
  }
  const query = params.toString();
  return `${baseUrl}${PHASE_2_ENDPOINTS.githubStart}${query ? `?${query}` : ''}`;
}

export async function fetchCurrentUser(
  options?: Phase2RequestOptions,
): Promise<Phase2Result<MeResponse>> {
  return requestJson<MeResponse>(
    PHASE_2_ENDPOINTS.me,
    {method: 'GET'},
    options,
  );
}

export async function fetchPermissionManifest(
  options?: Phase2RequestOptions,
): Promise<Phase2Result<PermissionManifest>> {
  return requestJson<PermissionManifest>(
    PHASE_2_ENDPOINTS.permissions,
    {method: 'GET'},
    options,
  );
}

export async function fetchWorkspaceRepositories(
  workspaceId: string,
  options?: Phase2RequestOptions,
): Promise<Phase2Result<{repositories: RepositoryRecord[]}>> {
  return requestJson<{repositories: RepositoryRecord[]}>(
    PHASE_2_ENDPOINTS.repositories.replace('{workspace_id}', workspaceId),
    {method: 'GET'},
    options,
  );
}

export async function setRepositoryMonitoring(
  workspaceId: string,
  repositoryId: string,
  monitoringEnabled: boolean,
  options?: Phase2RequestOptions,
): Promise<Phase2Result<RepositoryRecord>> {
  const path = PHASE_2_ENDPOINTS.repository
    .replace('{workspace_id}', workspaceId)
    .replace('{repository_id}', repositoryId);
  return requestJson<RepositoryRecord>(
    path,
    {
      method: 'PATCH',
      body: JSON.stringify({monitoring_enabled: monitoringEnabled}),
    },
    options,
  );
}
