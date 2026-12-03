import type {
  GitHubInstallation,
  MeResponse,
  PermissionsResponse,
  Repository,
  WorkspaceSummary,
} from '@/src/lib/api';

export const DEMO_PHASE2_PERMISSIONS: PermissionsResponse = {
  app_slug: 'ciq-read-only-demo',
  scopes: [
    {
      scope: 'metadata',
      access: 'read',
      reason:
        'List repositories and default branches exposed by the GitHub App installation.',
    },
    {
      scope: 'actions',
      access: 'read',
      reason:
        'Read failed workflow run metadata, job steps, and text logs after failures occur.',
    },
    {
      scope: 'contents',
      access: 'read',
      reason:
        'Inspect workflow definitions and referenced source paths without write access.',
    },
    {
      scope: 'pull_requests',
      access: 'read',
      reason:
        'Read pull request metadata linked to failed runs without posting comments or reviews.',
    },
  ],
  guarantees: [
    'CIQ never writes to repositories or modifies repository settings.',
    'CIQ never reruns workflows or triggers GitHub Actions jobs.',
    'CIQ never creates branches, commits, or pull requests.',
    'CIQ never executes repository code.',
  ],
};

export const DEMO_PHASE2_WORKSPACE_ID = '11111111-1111-4111-8111-111111111111';
export const DEMO_PHASE2_SANDBOX_WORKSPACE_ID =
  '22222222-2222-4222-8222-222222222222';

export const DEMO_PHASE2_INITIAL_WORKSPACES: WorkspaceSummary[] = [
  {
    id: DEMO_PHASE2_WORKSPACE_ID,
    installation_id: 501204,
    account_login: 'acme-platform-demo',
    account_type: 'Organization',
    status: 'active',
    role: 'admin',
    repository_count: 4,
    monitored_repository_count: 3,
  },
];

export const DEMO_PHASE2_ME: MeResponse = {
  user: {
    user_id: '00000000-0000-4000-8000-000000000001',
    github_user_id: 1048576,
    github_login: 'demo-maintainer',
    avatar_url: null,
  },
  workspaces: DEMO_PHASE2_INITIAL_WORKSPACES,
};

export const DEMO_PHASE2_INSTALLATIONS: GitHubInstallation[] = [
  {
    installation_id: 501204,
    account_login: 'acme-platform-demo',
    account_type: 'Organization',
    target_type: 'Organization',
    app_id: 901122,
    repository_selection: 'selected',
    permissions: {
      metadata: 'read',
      actions: 'read',
      contents: 'read',
      pull_requests: 'read',
    },
    suspended: false,
  },
  {
    installation_id: 501299,
    account_login: 'acme-sandbox-demo',
    account_type: 'Organization',
    target_type: 'Organization',
    app_id: 901122,
    repository_selection: 'selected',
    permissions: {
      metadata: 'read',
      actions: 'read',
    },
    suspended: false,
  },
];

export const DEMO_PHASE2_INITIAL_REPOSITORIES: Record<string, Repository[]> = {
  [DEMO_PHASE2_WORKSPACE_ID]: [
    {
      id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1',
      github_repo_id: 7001001,
      owner: 'acme-platform-demo',
      name: 'checkout-service',
      full_name: 'acme-platform-demo/checkout-service',
      default_branch: 'main',
      private: true,
      monitoring_enabled: true,
      last_seen_at: '2026-12-02T20:42:00Z',
    },
    {
      id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2',
      github_repo_id: 7001002,
      owner: 'acme-platform-demo',
      name: 'billing-worker',
      full_name: 'acme-platform-demo/billing-worker',
      default_branch: 'main',
      private: true,
      monitoring_enabled: true,
      last_seen_at: '2026-12-02T20:15:00Z',
    },
    {
      id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa3',
      github_repo_id: 7001003,
      owner: 'acme-platform-demo',
      name: 'web-console',
      full_name: 'acme-platform-demo/web-console',
      default_branch: 'main',
      private: false,
      monitoring_enabled: true,
      last_seen_at: '2026-12-02T19:50:00Z',
    },
    {
      id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa4',
      github_repo_id: 7001004,
      owner: 'acme-platform-demo',
      name: 'legacy-docs',
      full_name: 'acme-platform-demo/legacy-docs',
      default_branch: null,
      private: false,
      monitoring_enabled: false,
      last_seen_at: null,
    },
  ],
  [DEMO_PHASE2_SANDBOX_WORKSPACE_ID]: [
    {
      id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1',
      github_repo_id: 8002001,
      owner: 'acme-sandbox-demo',
      name: 'api-smoke',
      full_name: 'acme-sandbox-demo/api-smoke',
      default_branch: 'main',
      private: true,
      monitoring_enabled: false,
      last_seen_at: '2026-12-02T18:10:00Z',
    },
    {
      id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2',
      github_repo_id: 8002002,
      owner: 'acme-sandbox-demo',
      name: 'docs-site',
      full_name: 'acme-sandbox-demo/docs-site',
      default_branch: 'main',
      private: false,
      monitoring_enabled: false,
      last_seen_at: null,
    },
  ],
};
