import {useEffect, useMemo, useRef} from 'react';
import {Link} from 'react-router-dom';
import {ShieldCheck, X} from 'lucide-react';
import {buildGithubAuthorizationUrl} from '@/src/lib/api';

interface ConnectGitHubDialogProps {
  open: boolean;
  onClose: () => void;
}

export function ConnectGitHubDialog({open, onClose}: ConnectGitHubDialogProps) {
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const authorizationUrl = useMemo(() => buildGithubAuthorizationUrl(), []);

  useEffect(() => {
    if (!open) {
      return;
    }

    closeButtonRef.current?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose();
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [open, onClose]);

  if (!open) {
    return null;
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/40 p-4"
      role="presentation"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="connect-github-title"
        aria-describedby="connect-github-description"
        className="w-full max-w-lg rounded-xl border border-slate-200 bg-white p-6 text-slate-900 shadow-lg"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4 border-b border-slate-200 pb-4">
          <div>
            <p className="text-xs font-medium text-slate-500">
              GitHub App · read-only permissions
            </p>
            <h2
              id="connect-github-title"
              className="mt-1 text-lg font-semibold tracking-tight text-slate-900"
            >
              Connect GitHub App
            </h2>
          </div>
          <button
            ref={closeButtonRef}
            type="button"
            onClick={onClose}
            aria-label="Close GitHub connection dialog"
            className="inline-flex min-h-10 min-w-10 items-center justify-center rounded-lg border border-slate-200 text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div id="connect-github-description" className="mt-4 space-y-4 text-sm text-slate-600">
          <p className="leading-relaxed">
            Sign-in runs on the CIQ backend. The browser only receives an
            opaque, HttpOnly session cookie — never a GitHub token, App private
            key or installation token.
          </p>

          <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
              <ShieldCheck className="h-4 w-4 text-blue-700" aria-hidden="true" />
              <span>Requested read-only permission model</span>
            </div>
            <ul className="mt-2.5 space-y-1.5 text-xs text-slate-600">
              <li>
                <span className="font-mono font-medium text-slate-800">actions:read</span>{' '}
                — Read workflow run metadata and job logs after a failure.
              </li>
              <li>
                <span className="font-mono font-medium text-slate-800">metadata:read</span>{' '}
                — List repositories selected during installation.
              </li>
              <li>
                <span className="font-mono font-medium text-slate-800">contents:read</span>{' '}
                — Read commit metadata and selected changed-file context.
              </li>
              <li>
                <span className="font-mono font-medium text-slate-800">
                  pull_requests:read
                </span>{' '}
                — Read linked pull request titles and numbers.
              </li>
              <li>
                Never modifies repositories, reruns workflows, creates branches or
                PRs, executes code, or guarantees a diagnosis.
              </li>
            </ul>
          </div>

          {!authorizationUrl ? (
            <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
              Live sign-in needs a reachable CIQ backend. Set{' '}
              <span className="font-mono">VITE_CIQ_API_BASE_URL</span> to enable it;
              the bundled synthetic demo stays available without credentials.
            </p>
          ) : null}
        </div>

        <div className="mt-6 flex flex-wrap items-center justify-end gap-3 border-t border-slate-200 pt-4">
          <button
            type="button"
            onClick={onClose}
            className="inline-flex min-h-10 items-center justify-center rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap shrink-0"
          >
            Close
          </button>
          <Link
            to="/app"
            onClick={onClose}
            className="inline-flex min-h-10 items-center justify-center rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap shrink-0"
          >
            Open demo
          </Link>
          {authorizationUrl ? (
            <a
              href={authorizationUrl}
              onClick={onClose}
              className="inline-flex min-h-10 items-center justify-center rounded-lg bg-[#171717] px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-black focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap shrink-0"
            >
              Continue to GitHub
            </a>
          ) : null}
        </div>
      </div>
    </div>
  );
}
