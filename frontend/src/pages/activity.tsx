import { useCallback, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Activity, Search } from "lucide-react";
import { api, rememberedWorkflows } from "../api";
import { Button, EmptyState, ErrorState, Field, formatDate, LoadingState, PageHeader, Panel, StatusBadge } from "../components/ui";
import { useResource } from "../hooks/useResource";
import type { WorkflowNodeLog, WorkflowRun } from "../types";

async function loadRuns(): Promise<WorkflowRun[]> {
  const results = await Promise.allSettled(rememberedWorkflows().map((id) => api.workflows.get(id)));
  return results.flatMap((result) => result.status === "fulfilled" ? [result.value] : []);
}

export function AgentActivityPage() {
  const [searchParams] = useSearchParams();
  const [runId, setRunId] = useState(searchParams.get("run") ?? "");
  const [lookup, setLookup] = useState(searchParams.get("run") ?? "");
  const runs = useResource(loadRuns);
  const loadDetails = useCallback(async () => {
    if (!runId) return null;
    const [run, logs] = await Promise.all([api.workflows.get(runId), api.workflows.logs(runId)]);
    return { run, logs };
  }, [runId]);
  const details = useResource<{ run: WorkflowRun; logs: WorkflowNodeLog[] } | null>(loadDetails);

  return (
    <>
      <PageHeader
        eyebrow="Workflow audit"
        title="Agent activity"
        description="Inspect persisted workflow state, node status, model metadata, human checkpoints, and sanitized input/output references."
      />
      <div className="grid gap-5 xl:grid-cols-[0.75fr_1.25fr]">
        <Panel title="Workflow runs" description="Only runs started in this browser are listed automatically; use a run ID for other records.">
          <form className="flex gap-2" onSubmit={(event) => { event.preventDefault(); setRunId(lookup.trim()); }}>
            <Field label="Workflow run ID" className="flex-1"><input className="input font-mono" value={lookup} onChange={(event) => setLookup(event.target.value)} placeholder="UUID" /></Field>
            <Button className="mt-auto" type="submit"><Search className="h-4 w-4" />Load</Button>
          </form>
          {runs.loading && <LoadingState label="Loading recent workflows…" />}
          {runs.error && <ErrorState error={runs.error} retry={runs.reload} />}
          <div className="mt-4 space-y-2">
            {(runs.data ?? []).map((run) => (
              <button key={run.id} type="button" onClick={() => { setRunId(run.id); setLookup(run.id); }} className={`w-full rounded-lg border p-3 text-left ${runId === run.id ? "border-brand bg-indigo-50" : "border-line"}`}>
                <div className="flex items-start justify-between gap-2"><span className="truncate font-mono text-[10px]">{run.id}</span><StatusBadge value={run.status} /></div>
                <p className="mt-2 text-[10px] text-muted">{run.model_provider ?? "Provider unknown"} / {run.model_name ?? "Model unknown"} · {formatDate(run.created_at)}</p>
                {run.current_node && <p className="mt-1 text-[10px] text-muted">Current node: {run.current_node}</p>}
              </button>
            ))}
            {!runs.loading && !runs.data?.length && <div className="pt-3"><EmptyState title="No tracked runs" description="Start a PRD approval workflow, then return to inspect agent nodes." /></div>}
          </div>
        </Panel>
        <div className="space-y-5">
          {details.loading && runId && <LoadingState label="Loading node logs…" />}
          {details.error && <ErrorState error={details.error} retry={details.reload} />}
          {details.data && (
            <>
              <Panel title="Run summary" description={`Workflow ID ${details.data.run.id}`}>
                <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                  <div><p className="text-[10px] uppercase text-muted">Status</p><div className="mt-2"><StatusBadge value={details.data.run.status} /></div></div>
                  <div><p className="text-[10px] uppercase text-muted">Current node</p><p className="mt-2 text-xs font-semibold">{details.data.run.current_node ?? "—"}</p></div>
                  <div><p className="text-[10px] uppercase text-muted">Model provider</p><p className="mt-2 text-xs font-semibold">{details.data.run.model_provider ?? "Not recorded"}</p></div>
                  <div><p className="text-[10px] uppercase text-muted">Model</p><p className="mt-2 break-all text-xs font-semibold">{details.data.run.model_name ?? "Not recorded"}</p></div>
                </div>
                {details.data.run.error_message && <div className="mt-4 rounded-lg bg-rose-50 p-3 text-xs text-rose">{details.data.run.error_message}</div>}
                <div className="mt-4 flex flex-wrap gap-2 text-[10px] text-muted">
                  <span>Created {formatDate(details.data.run.created_at)}</span>
                  <span>·</span><span>Updated {formatDate(details.data.run.updated_at)}</span>
                  {details.data.run.decided_by && <><span>·</span><span>Decision {details.data.run.human_decision} by {details.data.run.decided_by}</span></>}
                </div>
              </Panel>
              <Panel title="Workflow timeline" description="Raw PRD and other sensitive content are not shown; stored references are hashes. Retry counts are not exposed by the current API.">
                {details.data.logs.length ? (
                  <ol className="relative space-y-4 border-l border-slate-200 pl-5">
                    {details.data.logs.map((log) => (
                      <li key={log.id} className="relative">
                        <span className="absolute -left-[25px] top-1 h-3 w-3 rounded-full border-2 border-white bg-brand ring-1 ring-brand/20" />
                        <div className="rounded-lg border border-line p-3">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div><p className="text-xs font-semibold text-ink">{String(log.sequence).padStart(2, "0")} · {log.node_name.replaceAll("_", " ")}</p><p className="mt-1 text-[10px] text-muted">{formatDate(log.started_at)}{log.completed_at ? ` → ${formatDate(log.completed_at)}` : ""}</p></div>
                            <StatusBadge value={log.status} />
                          </div>
                          {(log.model_provider || log.model_name) && <p className="mt-2 text-[10px] text-muted">{log.model_provider ?? "provider"} · {log.model_name ?? "model"}</p>}
                          {log.human_decision && <div className="mt-2 rounded bg-indigo-50 p-2 text-[10px] text-indigo-800"><Activity className="mr-1 inline h-3 w-3" />Human checkpoint: {log.human_decision}</div>}
                          <details className="mt-2 text-[10px]">
                            <summary className="cursor-pointer font-semibold text-brand">Safe references and node output</summary>
                            <dl className="mt-2 grid gap-2 sm:grid-cols-2">
                              <div><dt className="text-muted">Input reference</dt><dd className="break-all font-mono">{log.input_reference}</dd></div>
                              <div><dt className="text-muted">Output reference</dt><dd className="break-all font-mono">{log.output_reference ?? "—"}</dd></div>
                            </dl>
                            {log.error_message && <p className="mt-2 text-rose">{log.error_message}</p>}
                          </details>
                        </div>
                      </li>
                    ))}
                  </ol>
                ) : <EmptyState title="No node logs returned" description="This run may not have started execution or may not have retained a log yet." />}
              </Panel>
            </>
          )}
          {!details.data && !details.loading && !details.error && <Panel><EmptyState title="Select a workflow" description="Choose a locally tracked run or enter its UUID." /></Panel>}
        </div>
      </div>
    </>
  );
}
