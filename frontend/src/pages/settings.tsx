import { useState } from "react";
import { Database, KeyRound, RefreshCw, ServerCog, ShieldCheck } from "lucide-react";
import { api, getAuditActor, setAuditActor } from "../api";
import { Button, ErrorState, Field, FormMessage, InlineNotice, LoadingState, PageHeader, Panel, StatusBadge } from "../components/ui";
import { useResource } from "../hooks/useResource";

export function SettingsPage() {
  const { data, loading, error, reload } = useResource(api.settings);
  const [actor, setActor] = useState(getAuditActor());
  const [message, setMessage] = useState("");

  const saveActor = () => {
    setAuditActor(actor);
    setActor(getAuditActor());
    setMessage("Audit actor label saved in this browser.");
  };

  return (
    <>
      <PageHeader
        eyebrow="Runtime configuration"
        title="Settings"
        description="Read-only provider, solver, and database status. Change provider configuration in the backend .env and restart the API; provider switching is not available here."
        actions={<Button variant="secondary" onClick={reload}><RefreshCw className="h-4 w-4" />Refresh status</Button>}
      />
      {loading && <LoadingState label="Checking backend runtime status…" />}
      {error && <ErrorState error={error} retry={reload} />}
      {message && <div className="mb-4"><FormMessage>{message}</FormMessage></div>}
      {data && (
        <div className="space-y-5">
          <div className="grid gap-5 lg:grid-cols-3">
            <Panel title="Language model runtime">
              <div className="mb-4 flex items-center justify-between"><ServerCog className="h-5 w-5 text-brand" /><StatusBadge value={data.llm.initialized ? "initialized" : "not initialized in this request context"} /></div>
              <dl className="space-y-3 text-xs">
                <div className="flex justify-between gap-3"><dt className="text-muted">Selected provider</dt><dd className="font-semibold">{data.llm.provider}</dd></div>
                <div className="flex justify-between gap-3"><dt className="text-muted">Selected model</dt><dd className="break-all text-right font-semibold">{data.llm.model ?? "Not configured"}</dd></div>
                <div className="flex justify-between gap-3"><dt className="text-muted">Request timeout</dt><dd className="font-semibold">{data.llm.timeout_seconds} s</dd></div>
              </dl>
              <p className="mt-4 text-[10px] text-muted">Only the selected provider is initialized. API keys and provider credentials are never returned.</p>
            </Panel>
            <Panel title="Solver configuration">
              <div className="mb-4 flex items-center justify-between"><ServerCog className="h-5 w-5 text-brand" /><StatusBadge value="ready" /></div>
              <dl className="space-y-3 text-xs">
                <div className="flex justify-between gap-3"><dt className="text-muted">Solver</dt><dd className="font-semibold">{data.solver.name}</dd></div>
                <div className="flex justify-between gap-3"><dt className="text-muted">OR-Tools version</dt><dd className="font-semibold">{data.solver.version}</dd></div>
                <div className="flex justify-between gap-3"><dt className="text-muted">Default time limit</dt><dd className="font-semibold">{data.solver.default_time_limit_seconds} s</dd></div>
                <div className="flex justify-between gap-3"><dt className="text-muted">Maximum time limit</dt><dd className="font-semibold">{data.solver.maximum_time_limit_seconds} s</dd></div>
                <div className="flex justify-between gap-3"><dt className="text-muted">Time resolution</dt><dd className="font-semibold">{data.solver.time_resolution_seconds} s</dd></div>
              </dl>
            </Panel>
            <Panel title="Database connection">
              <div className="mb-4 flex items-center justify-between"><Database className="h-5 w-5 text-brand" /><StatusBadge value={data.database.status} /></div>
              <dl className="space-y-3 text-xs">
                <div className="flex justify-between gap-3"><dt className="text-muted">Connection probe</dt><dd className="font-semibold">{data.database.status}</dd></div>
                <div className="flex justify-between gap-3"><dt className="text-muted">Dialect</dt><dd className="font-semibold">{data.database.dialect}</dd></div>
              </dl>
              <p className="mt-4 text-[10px] text-muted">Connection strings and credentials are intentionally not exposed.</p>
            </Panel>
          </div>
          <Panel title="Audit actor label" description="This value is sent as X-Actor for backend mutation audit records. It is not authentication or authorization.">
            <div className="grid gap-4 md:grid-cols-[1fr_auto] md:items-end">
              <Field label="Actor label">
                <input className="input max-w-lg" maxLength={200} value={actor} onChange={(event) => setActor(event.target.value)} />
              </Field>
              <Button variant="secondary" onClick={saveActor}><KeyRound className="h-4 w-4" />Save label locally</Button>
            </div>
            <div className="mt-4"><InlineNotice tone="warning"><ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" />The backend currently accepts a caller-supplied actor label. Do not treat this UI setting as an identity control.</InlineNotice></div>
          </Panel>
        </div>
      )}
    </>
  );
}
