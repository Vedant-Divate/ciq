import {AlertCircle} from 'lucide-react';
import type {ApiErrorDetail} from '@/src/lib/api';

interface ApiErrorBannerProps {
  title?: string;
  error: ApiErrorDetail;
  onRetry?: () => void;
  retryLabel?: string;
  onDismiss?: () => void;
}

export function ApiErrorBanner({
  title = 'Request failed',
  error,
  onRetry,
  retryLabel = 'Retry',
  onDismiss,
}: ApiErrorBannerProps) {
  return (
    <div
      role="alert"
      className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-950"
    >
      <div className="flex items-start gap-3">
        <AlertCircle
          className="mt-0.5 h-4 w-4 text-red-700 shrink-0"
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="font-semibold text-red-950">{title}</h3>
            <span className="font-mono text-xs font-medium text-red-800">
              {error.code}
            </span>
          </div>
          <p className="mt-1 text-sm leading-relaxed text-red-900">
            {error.message}
          </p>
          {error.request_id ? (
            <p className="mt-1 font-mono text-xs text-red-700">
              Request ID: {error.request_id}
            </p>
          ) : null}

          {(onRetry || onDismiss) && (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              {onRetry && (
                <button
                  type="button"
                  onClick={onRetry}
                  className="inline-flex min-h-9 items-center justify-center rounded-md border border-red-300 bg-white px-3 py-1.5 text-xs font-medium text-red-900 transition-colors hover:bg-red-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                >
                  {retryLabel}
                </button>
              )}
              {onDismiss && (
                <button
                  type="button"
                  onClick={onDismiss}
                  className="inline-flex min-h-9 items-center justify-center rounded-md px-3 py-1.5 text-xs font-medium text-red-800 transition-colors hover:bg-red-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 whitespace-nowrap"
                >
                  Dismiss
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
