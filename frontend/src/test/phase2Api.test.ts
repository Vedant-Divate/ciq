import {describe, expect, it} from 'vitest';
import {
  connectInstallation,
  disconnectWorkspace,
  fetchInstallations,
  fetchMe,
  fetchPermissions,
  fetchWorkspace,
  fetchWorkspaceRepositories,
  fetchWorkspaces,
  getGitHubAuthStartUrl,
  logout,
  PHASE_2_ENDPOINTS,
  syncWorkspaceRepositories,
  updateRepositoryMonitoring,
} from '@/src/lib/api';

describe('Phase 2 API client contract', () => {
  it('computes top-level GitHub auth start URL from base URL', () => {
    expect(getGitHubAuthStartUrl('https://ciq-api.example.com/')).toBe(
      'https://ciq-api.example.com/api/auth/github/start',
    );
    expect(getGitHubAuthStartUrl('')).toBeNull();
  });

  it('sends credentials: include on every Phase 2 request and matches exact endpoints', async () => {
    const calls: Array<{url: string; method: string; credentials?: string; body?: string}> = [];

    const mockFetch: typeof fetch = async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      calls.push({
        url,
        method: init?.method ?? 'GET',
        credentials: init?.credentials,
        body: typeof init?.body === 'string' ? init.body : undefined,
      });

      if (url.endsWith(PHASE_2_ENDPOINTS.permissions)) {
        return new Response(
          JSON.stringify({
            app_slug: 'ciq-app',
            scopes: [{scope: 'actions', access: 'read', reason: 'Read logs'}],
            guarantees: ['Read-only'],
          }),
          {status: 200},
        );
      }
      if (url.endsWith(PHASE_2_ENDPOINTS.me)) {
        return new Response(
          JSON.stringify({
            user: {
              user_id: 'u-1',
              github_user_id: 42,
              github_login: 'octocat',
              avatar_url: null,
            },
            workspaces: [],
          }),
          {status: 200},
        );
      }
      if (url.endsWith(PHASE_2_ENDPOINTS.installations)) {
        return new Response(JSON.stringify({installations: []}), {status: 200});
      }
      if (url.endsWith('/api/installations/77/connect')) {
        return new Response(
          JSON.stringify({
            workspace: {
              id: 'ws-1',
              installation_id: 77,
              account_login: 'acme',
              account_type: 'Organization',
              status: 'active',
              role: 'admin',
              repository_count: 1,
              monitored_repository_count: 0,
            },
            repositories: [],
          }),
          {status: 200},
        );
      }
      if (url.endsWith(PHASE_2_ENDPOINTS.workspaces)) {
        return new Response(JSON.stringify({workspaces: []}), {status: 200});
      }
      if (url.endsWith('/api/workspaces/ws-1')) {
        return new Response(
          JSON.stringify({
            id: 'ws-1',
            installation_id: 77,
            account_login: 'acme',
            account_type: 'Organization',
            status: 'active',
            role: 'admin',
            repository_count: 1,
            monitored_repository_count: 1,
          }),
          {status: 200},
        );
      }
      if (url.endsWith('/api/workspaces/ws-1/repositories')) {
        return new Response(JSON.stringify({repositories: []}), {status: 200});
      }
      if (url.endsWith('/api/workspaces/ws-1/repositories/repo-1')) {
        return new Response(
          JSON.stringify({
            id: 'repo-1',
            github_repo_id: 99,
            owner: 'acme',
            name: 'api',
            full_name: 'acme/api',
            default_branch: 'main',
            private: true,
            monitoring_enabled: true,
            last_seen_at: null,
          }),
          {status: 200},
        );
      }
      if (url.endsWith('/api/workspaces/ws-1/sync')) {
        return new Response(JSON.stringify({repositories: []}), {status: 200});
      }
      if (url.endsWith('/api/workspaces/ws-1/disconnect')) {
        return new Response(
          JSON.stringify({workspace_id: 'ws-1', disconnected: true}),
          {status: 200},
        );
      }
      if (url.endsWith(PHASE_2_ENDPOINTS.authLogout)) {
        return new Response(JSON.stringify({detail: 'logged out'}), {status: 200});
      }
      return new Response('{}', {status: 404});
    };

    const opts = {baseUrlOverride: 'https://api.ciq.test', fetchImpl: mockFetch};

    expect((await fetchPermissions(opts)).ok).toBe(true);
    expect((await fetchMe(opts)).ok).toBe(true);
    expect((await fetchInstallations(opts)).ok).toBe(true);
    expect((await connectInstallation(77, opts)).ok).toBe(true);
    expect((await fetchWorkspaces(opts)).ok).toBe(true);
    expect((await fetchWorkspace('ws-1', opts)).ok).toBe(true);
    expect((await fetchWorkspaceRepositories('ws-1', opts)).ok).toBe(true);
    expect(
      (
        await updateRepositoryMonitoring(
          'ws-1',
          'repo-1',
          {monitoring_enabled: true},
          opts,
        )
      ).ok,
    ).toBe(true);
    expect((await syncWorkspaceRepositories('ws-1', opts)).ok).toBe(true);
    expect((await disconnectWorkspace('ws-1', opts)).ok).toBe(true);
    expect((await logout(opts)).ok).toBe(true);

    expect(calls).toHaveLength(11);
    for (const call of calls) {
      expect(call.credentials).toBe('include');
    }

    const patchCall = calls.find((c) => c.method === 'PATCH');
    expect(patchCall?.url).toBe(
      'https://api.ciq.test/api/workspaces/ws-1/repositories/repo-1',
    );
    expect(patchCall?.body).toBe(JSON.stringify({monitoring_enabled: true}));
  });

  it('surfaces error.code and error.message from backend error envelope', async () => {
    const mockFetch: typeof fetch = async () =>
      new Response(
        JSON.stringify({
          error: {
            code: 'AUTH_REQUIRED',
            message: 'Session cookie is missing or expired.',
            request_id: 'req_abc123',
            details: {},
          },
        }),
        {status: 401, headers: {'Content-Type': 'application/json'}},
      );

    const res = await fetchMe({
      baseUrlOverride: 'https://api.ciq.test',
      fetchImpl: mockFetch,
    });

    expect(res.ok).toBe(false);
    if (!res.ok) {
      expect(res.status).toBe(401);
      expect(res.error.code).toBe('AUTH_REQUIRED');
      expect(res.error.message).toBe('Session cookie is missing or expired.');
      expect(res.error.request_id).toBe('req_abc123');
    }
  });
});
