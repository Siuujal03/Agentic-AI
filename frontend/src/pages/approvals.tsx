import { useCallback, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Check, X } from "lucide-react";
import { api, rememberedWorkflows } from "../api";
import { Button, EmptyState, ErrorState, Field, formatDate, InlineNotice, LoadingState, PageHeader, Panel, StatusBadge } from "../components/ui";
import { useResource } from "../hooks/useResource";
import type { ScheduleRecord, ScheduleResult, WorkflowRun } from "../types";

async function loadKnownRuns(): Promise<WorkflowRun[]> {
  const results = await Promise.allSettled(rememberedWorkflows().map((id) => api.workflows.get(id)));
  return results.flatMap((result) => result.status === "fulfilled" ? [result.value] : []);
}

export function ApprovalsPage() {
  const [searchParams] = useSearchParams();
  const [runId, setRunId] = useState(searchParams.get("run") ?? "");
  const [lookupId, setLookupId] = useState(searchParams.get("run") ?? "");
  const [comment, setComment] = useState("");
  const [decisionError, setDecisionError] = useState<Error | null>(null);
  const [decisionMessage, setDecisionMessage] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const knownRuns = useResource(loadKnownRuns);
  const loadRun = useCallback(
    () => runId ? api.workflows.get(runId) : Promise.resolve(null),
    [runId],
  );
  const run = useResource<WorkflowRun | null>(loadRun);
  const scheduleId = run.data?.schedule_id ?? "";
  const loadSchedule = useCallback(
    () => scheduleId ? api.scheduling.get(scheduleId) : Promise.resolve(null),
    [scheduleId],
  );
  const schedule = useResource<ScheduleResult | null>(loadSchedule);
  const schedules = useResource(api.scheduling.list);

  const decide = async (choice: "approve" | "reject") => {
    if (!runId) return;
    setSubmitting(true);
    setDecisionError(null);
    setDecisionMessage("");
    try {
      const updated = choice === "approve"
        ? await api.workflows.approve(runId, comment)
        : await api.workflows.reject(runId, comment);
      setDecisionMessage(`Workflow decision recorded: ${updated.human_decision ?? choice}.`);
      run.reload();
      knownRuns.reload();
      schedules.reload();
      if (updated.schedule_id) setRunId(updated.id);
    } catch (cause) {
      setDecisionError(cause instanceof Error ? cause : new Error("Unable to record approval decision."));
    } finally {
      setSubmitting(false);
    }
  };

  const workflowState = run.data?.state ?? {};
  const policy = workflowState.policy_result as { passed?: boolean; violations?: string[]; warnings?: string[] } | undefined;
  const persistedSchedule = schedules.data?.items.find((item) => item.id === run.data?.schedule_id);

  return (
    <>
      <PageHeader
        eyebrow="Human checkpoint"
        title="Approval"
        description="Review the proposed schedule, independent validation, and policy warnings. A schedule is not published by this page; only the backend approval action changes its approval status."
      />
      {decisionError && <ErrorState error={decisionError} />}
      {decisionMessage && <div className="mb-4"><InlineNotice tone="success">{decisionMessage}</InlineNotice></div>}
      <div className="grid gap-5 xl:grid-cols-[0.8fr_1.2fr]">
        <div className="space-y-5">
          <Panel title="Find workflow" description="The API has no global workflow-list endpoint. Runs started in this browser are shown below; paste a run UUID to inspect another.">
            <form className="flex gap-2" onSubmit={(event) => { event.preventDefault(); setRunId(lookupId.trim()); }}>
              <Field label="Workflow run ID" className="flex-1">
                <input className="input font-mono" value={lookupId} onChange={(event) => setLookupId(event.target.value)} placeholder="UUID" />
              </Field>
              <Button className="mt-auto" type="submit">Load run</Button>
            </form>
            {knownRuns.loading && <LoadingState label="Loading locally tracked workflows…" />}
            {knownRuns.error && <ErrorState error={knownRuns.error} retry={knownRuns.reload} />}
            {knownRuns.data?.length ? (
              <div className="mt-4 space-y-2">
                {knownRuns.data.map((item) => (
                  <button key={item.id} type="button" onClick={() => { setRunId(item.id); setLookupId(item.id); }} className={`flex w-full items-center justify-between gap-3 rounded-lg border p-3 text-left ${runId === item.id ? "border-brand bg-indigo-50" : "border-line"}`}>
                    <span className="min-w-0"><span className="block truncate font-mono text-[10px]">{item.id}</span><span className="mt-1 block text-[10px] text-muted">{item.model_provider ?? "provider not recorded"} · {formatDate(item.created_at)}</span></span>
                    <StatusBadge value={item.status} />
                  </button>
                ))}
              </div>
            ) : (
              <div className="mt-3"><EmptyState title="No local workflow history" description="Start a workflow from PRD intake or enter a run ID." /></div>
            )}
          </Panel>
          <Panel title="Approval history" description="Records from locally tracked workflow IDs and persisted schedule history.">
            {schedules.loading && <LoadingState />}
            {schedules.error && <ErrorState error={schedules.error} retry={schedules.reload} />}
            {schedules.data && (
              <div className="space-y-2">
                {knownRuns.data?.map((item) => (
                  <div key={item.id} className="flex items-center justify-between gap-3 rounded-lg bg-slate-50 p-3 text-xs">
                    <div className="min-w-0"><p className="truncate font-mono text-[10px]">{item.id}</p><p className="mt-1 text-[10px] text-muted">{item.decided_by ?? item.created_by} · {formatDate(item.decided_at ?? item.created_at)}</p></div>
                    <StatusBadge value={item.human_decision ?? item.status} />
                  </div>
                ))}
                {schedules.data.items.map((item: ScheduleRecord) => (
                  <div key={item.id} className="flex items-center justify-between gap-3 rounded-lg border border-line p-3 text-xs">
                    <span className="font-mono text-[10px]">Schedule v{item.version} · {item.id.slice(0, 10)}</span>
                    <span>{item.approved_by ?? "No approver"}</span>
                    <StatusBadge value={item.status} />
                  </div>
                ))}
                {!knownRuns.data?.length && !schedules.data.items.length && <EmptyState title="No approval history" />}
              </div>
            )}
          </Panel>
        </div>

        <div className="space-y-5">
          {run.loading && runId && <LoadingState label="Loading workflow state…" />}
          {run.error && <ErrorState error={run.error} retry={run.reload} />}
          {run.data && (
            <>
              <Panel title="Workflow decision" description={`Run ${run.data.id}`}>
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div><p className="text-sm font-semibold">{run.data.current_node ?? "Workflow"}</p><p className="mt-1 text-xs text-muted">{run.data.model_provider ?? "Provider not recorded"} · {run.data.model_name ?? "Model not recorded"}</p></div>
                  <StatusBadge value={run.data.status} />
                </div>
                {run.data.error_message && <div className="mt-3"><InlineNotice tone="error">{run.data.error_message}</InlineNotice></div>}
                {run.data.status !== "awaiting_approval" && (
                  <div className="mt-4"><InlineNotice tone="info">This workflow is not waiting for approval. Approval and rejection controls are disabled.</InlineNotice></div>
                )}
                <Field label="Decision comment" className="mt-4">
                  <textarea className="textarea min-h-[72px]" maxLength={4000} value={comment} onChange={(event) => setComment(event.target.value)} />
                </Field>
                <div className="mt-3 flex flex-wrap gap-2">
                  <Button onClick={() => void decide("approve")} disabled={submitting || run.data.status !== "awaiting_approval"}><Check className="h-4 w-4" />Approve schedule</Button>
                  <Button variant="danger" onClick={() => void decide("reject")} disabled={submitting || run.data.status !== "awaiting_approval"}><X className="h-4 w-4" />Reject proposal</Button>
                </div>
                <p className="mt-3 text-[10px] text-muted">The backend records the provided X-Actor label. This foundation does not authenticate or authorize that label.</p>
              </Panel>

              {policy && (
                <Panel title="Policy validation">
                  <div className="flex items-center gap-2"><span className="text-xs">Policy checks passed</span><StatusBadge value={policy.passed ? "passed" : "review required"} /></div>
                  {!!policy.violations?.length && <ul className="mt-3 list-inside list-disc text-xs text-rose">{policy.violations.map((item) => <li key={item}>{item}</li>)}</ul>}
                  {!!policy.warnings?.length && <ul className="mt-3 list-inside list-disc text-xs text-amber">{policy.warnings.map((item) => <li key={item}>{item}</li>)}</ul>}
                </Panel>
              )}
              {schedule.loading && <LoadingState label="Loading proposed schedule…" />}
              {schedule.error && <ErrorState error={schedule.error} retry={schedule.reload} />}
              {schedule.data && (
                <Panel title={persistedSchedule?.status === "approved" ? "Approved schedule" : "Proposed schedule"} description="Review solver status and independent validation before making a decision." action={<StatusBadge value={persistedSchedule?.status ?? schedule.data.schedule_status} />}>
                  <div className="mb-4">
                    {persistedSchedule?.status === "approved"
                      ? <InlineNotice tone="success">The backend schedule history records this version as approved. This UI does not provide a separate publish operation.</InlineNotice>
                      : <InlineNotice tone="warning">This schedule is proposed/unapproved and is not published. Approval must be recorded through the human checkpoint.</InlineNotice>}
                  </div>
                  <div className="grid gap-3 sm:grid-cols-3">
                    <div className="rounded-lg bg-slate-50 p-3"><p className="text-[10px] text-muted">Solver</p><p className="mt-1 text-xs font-semibold">{schedule.data.solver_name} · {schedule.data.solver_status}</p></div>
                    <div className="rounded-lg bg-slate-50 p-3"><p className="text-[10px] text-muted">Validation</p><p className="mt-1 text-xs font-semibold">{schedule.data.validation?.valid ? "Valid" : "Not valid"}</p></div>
                    <div className="rounded-lg bg-slate-50 p-3"><p className="text-[10px] text-muted">Assignments</p><p className="mt-1 text-xs font-semibold">{schedule.data.assignments.length}</p></div>
                  </div>
                  {schedule.data.validation?.issues.length ? <ul className="mt-3 space-y-1 text-xs text-rose">{schedule.data.validation.issues.map((issue, index) => <li key={`${issue.code}-${index}`}>{issue.code}: {issue.message}</li>)}</ul> : null}
                </Panel>
              )}
            </>
          )}
        </div>
      </div>
    </>
  );
}
