import {
  PHASE_0_ENDPOINTS,
  type ApiProbeResult,
  type HealthEndpointResponse,
  type Phase0EndpointPath,
  type Phase0StatusSnapshot,
  type ReadyEndpointResponse,
} from './contracts';

function normalizeApiBaseUrl(rawBaseUrl: string | undefined): {
  configured: boolean;
  normalized?: string;
  error?: string;
} {
  const trimmed = rawBaseUrl?.trim() ?? '';
  if (!trimmed) {
    return {configured: false};
  }

  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return {
        configured: true,
        error: 'VITE_CIQ_API_BASE_URL must use http:// or https://.',
      };
    }
    return {
      configured: true,
      normalized: parsed.toString().replace(/\/+$/, ''),
    };
  } catch {
    return {
      configured: true,
      error: 'VITE_CIQ_API_BASE_URL is not a valid URL.',
    };
  }
}

export function getConfiguredApiBaseUrl(): string {
  return import.meta.env.VITE_CIQ_API_BASE_URL?.trim() ?? '';
}

function isHealthPayload(value: unknown): value is HealthEndpointResponse {
  if (typeof value !== 'object' || value === null) {
    return false;
  }
  const candidate = value as Record<string, unknown>;
  return (
    candidate.status === 'ok' &&
    typeof candidate.app === 'string' &&
    typeof candidate.version === 'string'
  );
}

function isReadyPayload(value: unknown): value is ReadyEndpointResponse {
  if (typeof value !== 'object' || value === null) {
    return false;
  }
  const candidate = value as Record<string, unknown>;
  return (
    (candidate.status === 'ready' || candidate.status === 'not_ready') &&
    (candidate.database === 'ok' || candidate.database === 'unavailable') &&
    (candidate.queue === 'ok' || candidate.queue === 'unavailable')
  );
}

async function fetchPhase0Endpoint<T>(
  endpoint: Phase0EndpointPath,
  validate: (payload: unknown) => payload is T,
  options?: {
    baseUrlOverride?: string;
    signal?: AbortSignal;
    fetchImpl?: typeof fetch;
  },
): Promise<ApiProbeResult<T>> {
  const rawBaseUrl =
    options?.baseUrlOverride !== undefined
      ? options.baseUrlOverride
      : getConfiguredApiBaseUrl();

  const resolvedBase = normalizeApiBaseUrl(rawBaseUrl);

  if (!resolvedBase.configured) {
    return {
      ok: false,
      endpoint,
      reason: 'unconfigured',
      message:
        'VITE_CIQ_API_BASE_URL is not set. Running purely on local synthetic fixtures in src/lib/demo/.',
    };
  }

  if (resolvedBase.error || !resolvedBase.normalized) {
    return {
      ok: false,
      endpoint,
      reason: 'invalid_base_url',
      message: resolvedBase.error ?? 'Invalid API base URL configuration.',
    };
  }

  const url = `${resolvedBase.normalized}${endpoint}`;
  const fetcher = options?.fetchImpl ?? fetch;

  try {
    const response = await fetcher(url, {
      method: 'GET',
      headers: {
        Accept: 'application/json',
      },
      signal: options?.signal,
    });

    if (!response.ok) {
      return {
        ok: false,
        endpoint,
        reason: 'http_error',
        status: response.status,
        url,
        message: `Backend returned HTTP ${response.status} from ${endpoint}.`,
      };
    }

    const payload: unknown = await response.json();
    if (!validate(payload)) {
      return {
        ok: false,
        endpoint,
        reason: 'invalid_payload',
        status: response.status,
        url,
        message: `Response from ${endpoint} did not match the Phase 0 contract.`,
      };
    }

    return {
      ok: true,
      endpoint,
      url,
      status: response.status,
      data: payload,
    };
  } catch (error) {
    const message =
      error instanceof Error && error.name === 'AbortError'
        ? `Request to ${endpoint} was cancelled.`
        : `Unable to reach ${endpoint} (network or CORS unavailable).`;

    return {
      ok: false,
      endpoint,
      reason: 'network_error',
      url,
      message,
    };
  }
}

export async function fetchHealthStatus(options?: {
  baseUrlOverride?: string;
  signal?: AbortSignal;
  fetchImpl?: typeof fetch;
}): Promise<ApiProbeResult<HealthEndpointResponse>> {
  return fetchPhase0Endpoint(
    PHASE_0_ENDPOINTS.health,
    isHealthPayload,
    options,
  );
}

export async function fetchReadyStatus(options?: {
  baseUrlOverride?: string;
  signal?: AbortSignal;
  fetchImpl?: typeof fetch;
}): Promise<ApiProbeResult<ReadyEndpointResponse>> {
  return fetchPhase0Endpoint(
    PHASE_0_ENDPOINTS.ready,
    isReadyPayload,
    options,
  );
}

export async function checkPhase0BackendStatus(options?: {
  baseUrlOverride?: string;
  signal?: AbortSignal;
  fetchImpl?: typeof fetch;
}): Promise<Phase0StatusSnapshot> {
  const rawBaseUrl =
    options?.baseUrlOverride !== undefined
      ? options.baseUrlOverride
      : getConfiguredApiBaseUrl();
  const normalized = normalizeApiBaseUrl(rawBaseUrl);

  const [health, ready] = await Promise.all([
    fetchHealthStatus(options),
    fetchReadyStatus(options),
  ]);

  return {
    baseUrlConfigured: normalized.configured,
    baseUrlDisplay: normalized.configured
      ? rawBaseUrl
      : 'Not configured (VITE_CIQ_API_BASE_URL is empty)',
    health,
    ready,
    checkedAt: new Date().toISOString(),
  };
}
