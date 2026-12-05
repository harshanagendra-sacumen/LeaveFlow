interface AlertBannerProps {
  kind: "error" | "success" | "info";
  message: string;
  onDismiss?: () => void;
  actionLabel?: string;
}

export function AlertBanner({
  kind,
  message,
  onDismiss,
  actionLabel = "Dismiss",
}: AlertBannerProps) {
  const cls =
    kind === "error"
      ? "alert-error"
      : kind === "success"
        ? "alert-success"
        : "alert-info";

  return (
    <div
      className={cls}
      role={kind === "error" ? "alert" : "status"}
    >
      <span>{message}</span>
      {onDismiss && (
        <button
          type="button"
          className="btn-link"
          onClick={onDismiss}
        >
          {actionLabel}
        </button>
      )}
    </div>
  );
}
