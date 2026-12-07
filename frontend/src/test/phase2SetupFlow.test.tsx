import {render, screen, waitFor} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {afterEach, describe, expect, it, vi} from 'vitest';
import {AppRoutes} from '@/src/App';

function renderAt(initialEntry: string) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

const ME_WITH_MEMBER = {
  user: {
    user_id: 'u-1',
    github_user_id: 101,
    github_login: 'live-user',
    avatar_url: null,
  },
  workspaces: [
    {
      id: 'ws-1',
      installation_id: 900,
      account_login: 'live-account',
      account_type: 'User',
      status: 'active',
      role: 'member',
      repository_count: 1,
      monitored_repository_count: 0,
    },
  ],
};

describe('Phase 2 secure installation setup integration', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
  });

  it('starts installation through /api/installations/setup/start, not a direct GitHub URL', async () => {
    vi.stubEnv('VITE_CIQ_API_BASE_URL', 'https://api.ciq.test');
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify({app_slug: 'ciq-readonly', scopes: [], guarantees: []}),
        {status: 200, headers: {'Content-Type': 'application/json'}},
      ),
    );

    renderAt('/install');

    await waitFor(() => {
      expect(screen.getByText('ciq-readonly')).toBeInTheDocument();
    });

    const cta = screen.getByRole('link', {
      name: /set up ciq as administrator/i,
    });
    expect(cta).toHaveAttribute(
      'href',
      'https://api.ciq.test/api/installations/setup/start',
    );
    expect(cta).not.toHaveAttribute('target', '_blank');
    expect(document.body.innerHTML).not.toMatch(/github\.com\/apps\//);
  });

  it('keeps demo mode offline with no setup link or secret material', () => {
    renderAt('/install');

    expect(
      screen.queryByRole('link', {name: /set up ciq as administrator/i}),
    ).not.toBeInTheDocument();
    expect(screen.getByText(/external github install disabled offline/i)).toBeInTheDocument();
    expect(document.body.innerHTML).not.toMatch(/gho_|ghs_|ciq_setup|client_secret/);
  });

  it('reloads /api/me after setup return and shows the real workspace role', async () => {
    vi.stubEnv('VITE_CIQ_API_BASE_URL', 'https://api.ciq.test');
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.endsWith('/api/me')) {
        return new Response(JSON.stringify(ME_WITH_MEMBER), {
          status: 200,
          headers: {'Content-Type': 'application/json'},
        });
      }
      return new Response(JSON.stringify({installations: []}), {
        status: 200,
        headers: {'Content-Type': 'application/json'},
      });
    });

    renderAt('/onboarding?setup=complete');

    await waitFor(() => {
      expect(screen.getByText(/setup complete/i)).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(screen.getByText(/Role: member/)).toBeInTheDocument();
    });

    expect(
      fetchSpy.mock.calls.filter((call) => String(call[0]).endsWith('/api/me')).length,
    ).toBeGreaterThan(0);
    expect(screen.queryByText(/Role: admin/)).not.toBeInTheDocument();
    expect(document.body.innerHTML).not.toMatch(/gho_|ghs_|ciq_setup|client_secret/);
  });

  it('surfaces API errors after setup return', async () => {
    vi.stubEnv('VITE_CIQ_API_BASE_URL', 'https://api.ciq.test');
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.endsWith('/api/me')) {
        return new Response(
          JSON.stringify({
            error: {
              code: 'NEEDS_REAUTH',
              message: 'GitHub authorization expired; sign in again',
              request_id: 'req_setup_1',
              details: {},
            },
          }),
          {status: 401, headers: {'Content-Type': 'application/json'}},
        );
      }
      return new Response(JSON.stringify({installations: []}), {status: 200});
    });

    renderAt('/onboarding?setup=complete');

    await waitFor(() => {
      expect(screen.getByText('NEEDS_REAUTH')).toBeInTheDocument();
    });
    expect(
      screen.getByText('GitHub authorization expired; sign in again'),
    ).toBeInTheDocument();
  });
});
