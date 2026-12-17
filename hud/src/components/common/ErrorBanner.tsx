interface ErrorBannerProps {
  message: string | null;
  onDismiss: () => void;
}

/** The one place a failure is shown. */
export function ErrorBanner({ message, onDismiss }: ErrorBannerProps) {
  if (!message) return null;
  return (
    <div
      role="alert"
      className="flex items-start justify-between gap-3 rounded border border-rose-700 bg-rose-950/60 px-3 py-2 text-sm text-rose-200"
    >
      <span>{message}</span>
      <button
        type="button"
        onClick={onDismiss}
        className="text-rose-300 hover:text-rose-100"
        aria-label="dismiss"
      >
        ×
      </button>
    </div>
  );
}
