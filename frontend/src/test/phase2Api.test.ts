import {describe, expect, it} from 'vitest';
import {
  buildGithubAuthorizationUrl,
  fetchCurrentUser,
  fetchWorkspaceRepositories,
  PHASE_2_ENDPOINTS,
  setRepositoryMonitoring,
} from '@/src/lib/api';

describe('Phase 2 API client contract', () => {
  it('exposes the documented Phase 2 endpoint paths', () => {
    expect(PHASE_2_ENDPOINTS).toEqual({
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
    });
  });

  it('builds the backend sign-in URL without putting a token in the browser', () => {
    const url = buildGithubAuthorizationUrl({
      baseUrlOverride: 'https://api.ciq.example/',
    });

    expect(url).toBe('https://api.ciq.example/api/auth/github/start');
    expect(url).not.toContain('token');
  });

  it('returns an unconfigured result when no API base URL is set', async () => {
    const result = await fetchCurrentUser({baseUrlOverride: ''});

    expect(result.ok).toBe(false);
    expect(result.errorCode).toBe('unconfigured');
  });

  it('sends the session cookie with the current-user request', async () => {
    const requests: Array<{url: string; credentials?: RequestCredentials}> = [];
    const mockFetch: typeof fetch = async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      requests.push({url, credentials: init?.credentials});
      return new Response(
        JSON.stringify({
          user: {
            user_id: 'user-uuid',
            github_user_id: 42,
            github_login: 'octocat',
            avatar_url: null,
          },
          workspaces: [],
        }),
        {status: 200, headers: {'Content-Type': 'application/json'}},
      );
    };

    const result = await fetchCurrentUser({
      baseUrlOverride: 'https://api.ciq.example',
      fetchImpl: mockFetch,
    });

    expect(result.ok).toBe(true);
    expect(requests[0]?.url).toBe('https://api.ciq.example/api/me');
    expect(requests[0]?.credentials).toBe('include');
    expect(result.data?.user.github_login).toBe('octocat');
  });

  it('scopes repository requests to the workspace path parameter', async () => {
    const requestedUrls: string[] = [];
    const mockFetch: typeof fetch = async (input) => {
      const url = typeof input === 'string' ? input : input.toString();
      requestedUrls.push(url);
      return new Response(JSON.stringify({repositories: []}), {
        status: 200,
        headers: {'Content-Type': 'application/json'},
      });
    };

    await fetchWorkspaceRepositories('workspace-uuid', {
      baseUrlOverride: 'https://api.ciq.example',
      fetchImpl: mockFetch,
    });

    expect(requestedUrls).toEqual([
      'https://api.ciq.example/api/workspaces/workspace-uuid/repositories',
    ]);
  });

  it('sends the monitoring toggle as a PATCH with a JSON body', async () => {
    const calls: Array<{url: string; method?: string; body?: BodyInit | null}> = [];
    const mockFetch: typeof fetch = async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      calls.push({url, method: init?.method, body: init?.body});
      return new Response(
        JSON.stringify({
          id: 'repo-uuid',
          github_repo_id: 1,
          owner: 'octocat',
          name: 'repo',
          full_name: 'octocat/repo',
          default_branch: 'main',
          private: false,
          monitoring_enabled: true,
          last_seen_at: null,
        }),
        {status: 200, headers: {'Content-Type': 'application/json'}},
      );
    };

    const result = await setRepositoryMonitoring(
      'workspace-uuid',
      'repo-uuid',
      true,
      {baseUrlOverride: 'https://api.ciq.example', fetchImpl: mockFetch},
    );

    expect(calls[0]?.method).toBe('PATCH');
    expect(calls[0]?.url).toBe(
      'https://api.ciq.example/api/workspaces/workspace-uuid/repositories/repo-uuid',
    );
    expect(String(calls[0]?.body)).toBe(JSON.stringify({monitoring_enabled: true}));
    expect(result.data?.monitoring_enabled).toBe(true);
  });

  it('surfaces the CIQ error envelope code instead of a raw status', async () => {
    const mockFetch: typeof fetch = async () =>
      new Response(
        JSON.stringify({
          error: {
            code: 'WORKSPACE_NOT_ACCESSIBLE',
            message: 'Workspace not found',
            request_id: 'req_123',
            details: {},
          },
        }),
        {status: 404, headers: {'Content-Type': 'application/json'}},
      );

    const result = await fetchWorkspaceRepositories('other-workspace', {
      baseUrlOverride: 'https://api.ciq.example',
      fetchImpl: mockFetch,
    });

    expect(result.ok).toBe(false);
    expect(result.status).toBe(404);
    expect(result.errorCode).toBe('WORKSPACE_NOT_ACCESSIBLE');
  });
});
