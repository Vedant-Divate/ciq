import {describe, expect, it} from 'vitest';
import {
  checkPhase0BackendStatus,
  fetchHealthStatus,
  fetchReadyStatus,
  PHASE_0_ENDPOINTS,
} from '@/src/lib/api';

describe('Phase 0 API client contract', () => {
  it('exposes only /api/health and /api/ready endpoints', () => {
    expect(PHASE_0_ENDPOINTS).toEqual({
      health: '/api/health',
      ready: '/api/ready',
    });
  });

  it('returns unconfigured state cleanly when VITE_CIQ_API_BASE_URL is empty', async () => {
    const health = await fetchHealthStatus({baseUrlOverride: ''});
    const ready = await fetchReadyStatus({baseUrlOverride: ''});

    expect(health.ok).toBe(false);
    if (!health.ok) {
      expect(health.reason).toBe('unconfigured');
      expect(health.endpoint).toBe('/api/health');
    }

    expect(ready.ok).toBe(false);
    if (!ready.ok) {
      expect(ready.reason).toBe('unconfigured');
      expect(ready.endpoint).toBe('/api/ready');
    }
  });

  it('rejects non-http(s) base URLs without making network requests', async () => {
    const result = await fetchHealthStatus({baseUrlOverride: 'ftp://example.com'});
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.reason).toBe('invalid_base_url');
    }
  });

  it('calls GET /api/health and GET /api/ready when base URL is configured', async () => {
    const requestedUrls: string[] = [];
    const mockFetch: typeof fetch = async (input) => {
      const url = typeof input === 'string' ? input : input.toString();
      requestedUrls.push(url);
      if (url.endsWith('/api/health')) {
        return new Response(
          JSON.stringify({status: 'ok', app: 'CIQ', version: '0.0.0'}),
          {
            status: 200,
            headers: {'Content-Type': 'application/json'},
          },
        );
      }
      return new Response(
        JSON.stringify({status: 'ready', database: 'ok', queue: 'ok'}),
        {
        status: 200,
        headers: {'Content-Type': 'application/json'},
      });
    };

    const snapshot = await checkPhase0BackendStatus({
      baseUrlOverride: 'https://api.ciq.example/',
      fetchImpl: mockFetch,
    });

    expect(requestedUrls).toEqual([
      'https://api.ciq.example/api/health',
      'https://api.ciq.example/api/ready',
    ]);
    expect(snapshot.baseUrlConfigured).toBe(true);
    expect(snapshot.health.ok).toBe(true);
    expect(snapshot.ready.ok).toBe(true);
  });
});
