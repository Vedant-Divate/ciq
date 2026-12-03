import {useState, type ReactNode} from 'react';
import {Link, useLocation} from 'react-router-dom';
import {Menu, ShieldCheck, X} from 'lucide-react';
import {isPhase2ApiConfigured} from '@/src/lib/api';
import {DEMO_SCENARIO_LABEL} from '@/src/lib/demo';

interface Phase2LayoutProps {
  children: ReactNode;
  headerAction?: ReactNode;
}

const NAV_ITEMS = [
  {to: '/signin', label: 'Sign in'},
  {to: '/install', label: 'Install'},
  {to: '/onboarding', label: 'Onboarding'},
  {to: '/app', label: 'Workspace demo'},
] as const;

export function Phase2Layout({children, headerAction}: Phase2LayoutProps) {
  const location = useLocation();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const apiConfigured = isPhase2ApiConfigured();

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 flex flex-col">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-md focus:bg-blue-700 focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-white focus:outline-none"
      >
        Skip to main content
      </a>

      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-4 px-4 py-4 sm:gap-8 sm:px-6">
          <Link
            to="/"
            className="text-lg font-bold tracking-tight text-slate-900 whitespace-nowrap shrink-0 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-blue-600 rounded-sm"
          >
            CIQ
          </Link>

          <nav
            aria-label="Primary navigation"
            className="hidden md:flex items-center gap-6 text-sm font-medium text-slate-600"
          >
            {NAV_ITEMS.map((item) => {
              const isCurrent = location.pathname === item.to;
              return (
                <Link
                  key={item.to}
                  to={item.to}
                  aria-current={isCurrent ? 'page' : undefined}
                  className={`transition-colors whitespace-nowrap shrink-0 hover:text-slate-900 hover:underline underline-offset-4 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-blue-600 rounded-sm ${
                    isCurrent ? 'font-semibold text-slate-900 underline' : ''
                  }`}
                >
                  {item.label}
                </Link>
              );
            })}
          </nav>

          <div className="flex items-center gap-2 shrink-0">
            {headerAction ?? (
              <Link
                to="/app"
                className="inline-flex min-h-10 items-center justify-center rounded-lg bg-blue-700 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap shrink-0"
              >
                Open demo
              </Link>
            )}
            <button
              type="button"
              onClick={() => setMobileMenuOpen((open) => !open)}
              aria-expanded={mobileMenuOpen}
              aria-label={mobileMenuOpen ? 'Close navigation menu' : 'Open navigation menu'}
              className="inline-flex min-h-10 min-w-10 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-700 hover:bg-slate-100 md:hidden focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
            >
              {mobileMenuOpen ? (
                <X className="h-4 w-4" aria-hidden="true" />
              ) : (
                <Menu className="h-4 w-4" aria-hidden="true" />
              )}
            </button>
          </div>
        </div>

        {mobileMenuOpen && (
          <nav
            aria-label="Mobile navigation"
            className="border-t border-slate-200 bg-white px-4 py-3 md:hidden"
          >
            <div className="flex flex-col gap-1">
              {NAV_ITEMS.map((item) => {
                const isCurrent = location.pathname === item.to;
                return (
                  <Link
                    key={item.to}
                    to={item.to}
                    onClick={() => setMobileMenuOpen(false)}
                    aria-current={isCurrent ? 'page' : undefined}
                    className={`inline-flex min-h-10 items-center rounded-md px-3 py-2 text-sm font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 ${
                      isCurrent
                        ? 'bg-slate-100 text-slate-900'
                        : 'text-slate-700 hover:bg-slate-50 hover:text-slate-900'
                    }`}
                  >
                    {item.label}
                  </Link>
                );
              })}
            </div>
          </nav>
        )}
      </header>

      <main id="main-content" className="mx-auto w-full max-w-5xl flex-1 px-4 py-8 sm:px-6">
        {!apiConfigured && (
          <div className="mb-6 rounded-lg border border-slate-200 bg-white p-4">
            <div className="flex items-start gap-3">
              <ShieldCheck
                className="mt-0.5 h-4 w-4 text-blue-700 shrink-0"
                aria-hidden="true"
              />
              <p className="text-xs leading-relaxed text-slate-700 sm:text-sm">
                <span className="font-semibold text-slate-900">
                  {DEMO_SCENARIO_LABEL}.
                </span>{' '}
                <span className="font-mono text-xs">VITE_CIQ_API_BASE_URL</span> is
                empty, so this screen renders local synthetic fixtures from{' '}
                <span className="font-mono text-xs">src/lib/demo/</span> without
                contacting a backend.
              </p>
            </div>
          </div>
        )}

        {children}
      </main>

      <footer className="border-t border-slate-200 bg-white py-6">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-4 px-4 text-xs text-slate-600 sm:px-6">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-slate-900">CIQ</span>
            <span aria-hidden="true">·</span>
            <span>
              Read-only GitHub App · Never writes to repositories, reruns workflows,
              creates branches/PRs, or executes repository code
            </span>
          </div>
          {!apiConfigured && <span>{DEMO_SCENARIO_LABEL}</span>}
        </div>
      </footer>
    </div>
  );
}
