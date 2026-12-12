import type { ButtonHTMLAttributes, PropsWithChildren, ReactNode } from "react";
import { AlertCircle, CheckCircle2, LoaderCircle, RefreshCw } from "lucide-react";
import type { ApiError } from "../api";

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow?: string;
  title: string;
  description?: string;
  actions?: ReactNode;
}) {
  return (
    <header className="mb-7 flex flex-wrap items-end justify-between gap-4">
      <div>
        {eyebrow && <p className="eyebrow">{eyebrow}</p>}
        <h1 className="page-title">{title}</h1>
        {description && <p className="mt-2 max-w-3xl text-sm text-muted">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}

export function Panel({
  title,
  description,
  action,
  children,
  className = "",
}: PropsWithChildren<{
  title?: string;
  description?: string;
  action?: ReactNode;
  className?: string;
}>) {
  return (
    <section className={`panel ${className}`}>
      {(title || description || action) && (
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div>
            {title && <h2 className="text-sm font-semibold text-ink">{title}</h2>}
            {description && <p className="mt-1 text-xs text-muted">{description}</p>}
          </div>
          {action}
        </div>
      )}
      {children}
    </section>
  );
}

export function Button({
  children,
  variant = "primary",
  className = "",
  ...props
}: PropsWithChildren<ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "danger" | "ghost";
}>) {
  return (
    <button
      className={`button button-${variant} ${className}`}
      {...props}
    >
      {children}
    </button>
  );
}

export function LoadingState({ label = "Loading data…" }: { label?: string }) {
  return (
    <div className="state-box" role="status">
      <LoaderCircle className="h-5 w-5 animate-spin text-brand" aria-hidden="true" />
      <span>{label}</span>
    </div>
  );
}

export function ErrorState({
  error,
  retry,
}: {
  error: Error | ApiError;
  retry?: () => void;
}) {
  const apiError = error as ApiError;
  const details = apiError.details;
  return (
    <div className="alert alert-error" role="alert">
      <AlertCircle className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <p className="font-semibold">{error.message}</p>
        {apiError.code && <p className="mt-1 text-xs opacity-80">Error: {apiError.code}</p>}
        {details !== undefined && details !== null && (
          <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap text-xs">
            {typeof details === "string" ? details : JSON.stringify(details, null, 2)}
          </pre>
        )}
      </div>
      {retry && (
        <Button variant="secondary" onClick={retry}>
          <RefreshCw className="h-4 w-4" aria-hidden="true" />
          Retry
        </Button>
      )}
    </div>
  );
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty-state">
      <div className="mb-2 rounded-full bg-slate-100 p-3 text-slate-500">
        <CheckCircle2 className="h-5 w-5" aria-hidden="true" />
      </div>
      <p className="font-semibold text-ink">{title}</p>
      {description && <p className="mt-1 max-w-md text-sm text-muted">{description}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function StatusBadge({ value }: { value: string | null | undefined }) {
  const status = (value ?? "unknown").toLowerCase().replaceAll("_", " ");
  const tone =
    /^(approved|completed|valid|connected|available|succeeded)$/.test(status)
      ? "success"
      : /awaiting|proposed|running|busy|planned|draft/.test(status)
        ? "warning"
        : /failed|invalid|infeasible|rejected|unavailable|cancelled/.test(status)
          ? "danger"
          : "neutral";
  return <span className={`status-badge status-${tone}`}>{status}</span>;
}

export function MetricCard({
  label,
  value,
  hint,
  icon,
}: {
  label: string;
  value: ReactNode;
  hint?: string;
  icon?: ReactNode;
}) {
  return (
    <div className="metric-card">
      <div className="flex items-start justify-between gap-3">
        <p className="text-xs font-semibold uppercase tracking-wide text-muted">{label}</p>
        {icon && <span className="text-brand">{icon}</span>}
      </div>
      <p className="mt-3 text-2xl font-semibold tracking-tight text-ink">{value}</p>
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </div>
  );
}

export function InlineNotice({
  children,
  tone = "info",
}: PropsWithChildren<{ tone?: "info" | "success" | "warning" | "error" }>) {
  return <div className={`inline-notice notice-${tone}`}>{children}</div>;
}

export function Field({
  label,
  hint,
  children,
  className = "",
}: PropsWithChildren<{ label: string; hint?: string; className?: string }>) {
  return (
    <label className={`field ${className}`}>
      <span className="field-label">{label}</span>
      {children}
      {hint && <span className="field-hint">{hint}</span>}
    </label>
  );
}

export function TableEmpty({ colSpan, text }: { colSpan: number; text: string }) {
  return (
    <tr>
      <td className="px-4 py-10 text-center text-sm text-muted" colSpan={colSpan}>
        {text}
      </td>
    </tr>
  );
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.valueOf())
    ? value
    : date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function formatHours(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  return `${(seconds / 3600).toFixed(1)} h`;
}

export function FormMessage({
  children,
  tone = "success",
}: PropsWithChildren<{ tone?: "success" | "error" }>) {
  if (!children) return null;
  return (
    <p className={`form-message ${tone === "error" ? "text-rose" : "text-teal"}`} role="status">
      {children}
    </p>
  );
}
