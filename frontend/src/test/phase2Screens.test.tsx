import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {afterEach, describe, expect, it, vi} from 'vitest';
import {AppRoutes} from '@/src/App';
import {DEMO_PHASE2_WORKSPACE_ID} from '@/src/lib/demo';

function renderAt(initialEntry: string) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

describe('CIQ Phase 2 screens', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
  });

  it('renders Sign-in with exact GET /api/permissions text and top-level /api/auth/github/start link', async () => {
    vi.stubEnv('VITE_CIQ_API_BASE_URL', 'https://api.ciq.test');
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify({
          app_slug: 'ciq-readonly',
          scopes: [
            {
              scope: 'actions',
              access: 'read',
              reason: 'Inspect failed GitHub Actions workflow logs.',
            },
          ],
          guarantees: [
            'Never modifies repositories or pushes commits.',
            'Never reruns workflows.',
          ],
        }),
        {status: 200, headers: {'Content-Type': 'application/json'}},
      ),
    );

    renderAt('/signin');

    await waitFor(() => {
      expect(
        screen.getByText('Inspect failed GitHub Actions workflow logs.'),
      ).toBeInTheDocument();
    });

    expect(
      screen.getByText('Never modifies repositories or pushes commits.'),
    ).toBeInTheDocument();
    expect(screen.getByText('App: ciq-readonly')).toBeInTheDocument();

    const continueLink = screen.getByRole('link', {
      name: /continue with github/i,
    });
    expect(continueLink).toHaveAttribute(
      'href',
      'https://api.ciq.test/api/auth/github/start',
    );
    expect(continueLink).toHaveAttribute('target', '_top');

    // Never asks for tokens/keys/secrets in inputs
    expect(screen.queryByLabelText(/token|secret|private key/i)).not.toBeInTheDocument();
    expect(fetchSpy).toHaveBeenCalledWith(
      'https://api.ciq.test/api/permissions',
      expect.objectContaining({credentials: 'include'}),
    );
  });

  it('renders Install screen explaining GitHub App install and strict non-write guarantees', () => {
    renderAt('/install');

    expect(
      screen.getByRole('heading', {
        level: 1,
        name: /install the ciq github app on github/i,
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        /ciq never writes to repositories, reruns workflows, creates branches or prs, or executes repository code/i,
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('link', {name: /continue to onboarding/i}),
    ).toHaveAttribute('href', '/onboarding');
  });

  it('renders Onboarding in demo mode with GET /api/me shape and empty state directing to connect an installation', () => {
    renderAt('/onboarding');

    expect(screen.getByText('@demo-maintainer')).toBeInTheDocument();
    expect(screen.getAllByText('acme-platform-demo').length).toBeGreaterThanOrEqual(1);

    fireEvent.click(screen.getByRole('button', {name: /preview empty state/i}));
    expect(screen.getByText(/no workspaces connected yet/i)).toBeInTheDocument();
    expect(
      screen.getByRole('button', {name: /connect an installation/i}),
    ).toBeInTheDocument();
  });

  it('surfaces partial error envelope on Onboarding when /api/installations fails while /api/me succeeds', async () => {
    vi.stubEnv('VITE_CIQ_API_BASE_URL', 'https://api.ciq.test');
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.endsWith('/api/me')) {
        return new Response(
          JSON.stringify({
            user: {
              user_id: 'u-1',
              github_user_id: 101,
              github_login: 'live-user',
              avatar_url: null,
            },
            workspaces: [],
          }),
          {status: 200},
        );
      }
      return new Response(
        JSON.stringify({
          error: {
            code: 'GITHUB_UPSTREAM_TIMEOUT',
            message: 'GitHub installations endpoint timed out.',
            request_id: 'req_inst_99',
            details: {},
          },
        }),
        {status: 502},
      );
    });

    renderAt('/onboarding');

    await waitFor(() => {
      expect(screen.getByText('@live-user')).toBeInTheDocument();
    });
    expect(screen.getByText(/no workspaces connected yet/i)).toBeInTheDocument();
    expect(screen.getByText('GITHUB_UPSTREAM_TIMEOUT')).toBeInTheDocument();
    expect(
      screen.getByText('GitHub installations endpoint timed out.'),
    ).toBeInTheDocument();
  });

  it('supports Repository selection live PATCH toggle, POST sync, and POST disconnect', async () => {
    vi.stubEnv('VITE_CIQ_API_BASE_URL', 'https://api.ciq.test');
    const calls: Array<{url: string; method: string; body?: string}> = [];

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString();
      const method = init?.method ?? 'GET';
      calls.push({
        url,
        method,
        body: typeof init?.body === 'string' ? init.body : undefined,
      });

      if (url.endsWith('/api/workspaces/ws-123') && method === 'GET') {
        return new Response(
          JSON.stringify({
            id: 'ws-123',
            installation_id: 900,
            account_login: 'acme-live',
            account_type: 'Organization',
            status: 'active',
            role: 'admin',
            repository_count: 1,
            monitored_repository_count: 0,
          }),
          {status: 200},
        );
      }
      if (
        url.endsWith('/api/workspaces/ws-123/repositories') &&
        method === 'GET'
      ) {
        return new Response(
          JSON.stringify({
            repositories: [
              {
                id: 'repo-1',
                github_repo_id: 555,
                owner: 'acme-live',
                name: 'core',
                full_name: 'acme-live/core',
                default_branch: 'main',
                private: true,
                monitoring_enabled: false,
                last_seen_at: null,
              },
            ],
          }),
          {status: 200},
        );
      }
      if (
        url.endsWith('/api/workspaces/ws-123/repositories/repo-1') &&
        method === 'PATCH'
      ) {
        return new Response(
          JSON.stringify({
            id: 'repo-1',
            github_repo_id: 555,
            owner: 'acme-live',
            name: 'core',
            full_name: 'acme-live/core',
            default_branch: 'main',
            private: true,
            monitoring_enabled: true,
            last_seen_at: '2026-12-02T21:00:00Z',
          }),
          {status: 200},
        );
      }
      if (url.endsWith('/api/workspaces/ws-123/sync') && method === 'POST') {
        return new Response(
          JSON.stringify({
            repositories: [
              {
                id: 'repo-1',
                github_repo_id: 555,
                owner: 'acme-live',
                name: 'core',
                full_name: 'acme-live/core',
                default_branch: 'main',
                private: true,
                monitoring_enabled: true,
                last_seen_at: '2026-12-02T21:05:00Z',
              },
            ],
          }),
          {status: 200},
        );
      }
      if (
        url.endsWith('/api/workspaces/ws-123/disconnect') &&
        method === 'POST'
      ) {
        return new Response(
          JSON.stringify({workspace_id: 'ws-123', disconnected: true}),
          {status: 200},
        );
      }
      if (url.endsWith('/api/me')) {
        return new Response(
          JSON.stringify({
            user: {
              user_id: 'u-1',
              github_user_id: 1,
              github_login: 'acme-admin',
              avatar_url: null,
            },
            workspaces: [],
          }),
          {status: 200},
        );
      }
      if (url.endsWith('/api/installations')) {
        return new Response(JSON.stringify({installations: []}), {status: 200});
      }
      return new Response('{}', {status: 404});
    });

    renderAt('/workspaces/ws-123/repositories');

    const toggle = await screen.findByRole('switch', {
      name: /monitor acme-live\/core/i,
    });
    expect(toggle).toHaveAttribute('aria-checked', 'false');

    fireEvent.click(toggle);
    await waitFor(() => {
      expect(toggle).toHaveAttribute('aria-checked', 'true');
    });

    fireEvent.click(screen.getByRole('button', {name: /sync repositories/i}));
    await waitFor(() => {
      expect(screen.getByText('Synced 1 repositories.')).toBeInTheDocument();
    });

    fireEvent.click(
      screen.getByRole('button', {name: /disconnect workspace/i}),
    );
    fireEvent.click(screen.getByRole('button', {name: /confirm disconnect/i}));

    await waitFor(() => {
      expect(
        screen.getByRole('heading', {level: 1, name: /account and workspaces/i}),
      ).toBeInTheDocument();
    });

    const patchCall = calls.find((c) => c.method === 'PATCH');
    expect(patchCall?.body).toBe(JSON.stringify({monitoring_enabled: true}));
    expect(
      calls.some(
        (c) =>
          c.method === 'POST' &&
          c.url.endsWith('/api/workspaces/ws-123/sync'),
      ),
    ).toBe(true);
    expect(
      calls.some(
        (c) =>
          c.method === 'POST' &&
          c.url.endsWith('/api/workspaces/ws-123/disconnect'),
      ),
    ).toBe(true);
  });

  it('works offline in demo mode on Repository selection screen', async () => {
    renderAt(`/workspaces/${DEMO_PHASE2_WORKSPACE_ID}/repositories`);

    const toggle = await screen.findByRole('switch', {
      name: /monitor acme-platform-demo\/checkout-service/i,
    });
    expect(toggle).toHaveAttribute('aria-checked', 'true');

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-checked', 'false');
  });
});
