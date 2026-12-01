/**
 * Typed HTTP contract for Phase 0 CIQ backend endpoints.
 * Only GET /api/health and GET /api/ready exist in Phase 0.
 */

export const PHASE_0_ENDPOINTS = {
  health: '/api/health',
  ready: '/api/ready',
} as const;

export type Phase0EndpointPath =
  (typeof PHASE_0_ENDPOINTS)[keyof typeof PHASE_0_ENDPOINTS];

/** Mirrors the Phase 0 FastAPI response models in src/ciq/api/app.py. */
export interface HealthEndpointResponse {
  status: 'ok';
  app: string;
  version: string;
}

export interface ReadyEndpointResponse {
  status: 'ready' | 'not_ready';
  database: 'ok' | 'unavailable';
  queue: 'ok' | 'unavailable';
}

export type ApiProbeFailureReason =
  | 'unconfigured'
  | 'invalid_base_url'
  | 'network_error'
  | 'http_error'
  | 'invalid_payload';

export type ApiProbeResult<T> =
  | {
      ok: true;
      endpoint: Phase0EndpointPath;
      url: string;
      status: number;
      data: T;
    }
  | {
      ok: false;
      endpoint: Phase0EndpointPath;
      reason: ApiProbeFailureReason;
      message: string;
      url?: string;
      status?: number;
    };

export interface Phase0StatusSnapshot {
  baseUrlConfigured: boolean;
  baseUrlDisplay: string;
  health: ApiProbeResult<HealthEndpointResponse>;
  ready: ApiProbeResult<ReadyEndpointResponse>;
  checkedAt: string;
}
