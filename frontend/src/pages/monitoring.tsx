import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Activity, RefreshCw, Send } from "lucide-react";
import { api } from "../api";
import { Button, ErrorState, Field, formatDate, InlineNotice, LoadingState, PageHeader, Panel, StatusBadge, TableEmpty } from "../components/ui";
import { useResource } from "../hooks/useResource";
import type { EventInput, EventType, ReplanningRun, ScheduleEvent, ScheduleResult, UUID } from "../types";

const eventTypes: EventType[] = [
  "task_completed",
  "task_started",
  "task_delayed",
  "worker_absent",
  "worker_unavailable",
  "worker_availability_changed",
  "task_cancelled",
  "new_task_introduced",
  "new_project_introduced",
  "task_duration_changed",
  "task_priority_changed",
  "deadline_changed",
  "skill_profile_changed",
];

const payloadTemplates: Record<EventType, string> = {
  task_completed: JSON.stringify({ task_id: "", worker_id: null }, null, 2),
  task_started: JSON.stringify({ task_id: "", worker_id: "" }, null, 2),
  task_delayed: JSON.stringify({ task_id: "", new_release_time: "2027-01-02T09:00:00Z" }, null, 2),
  worker_absent: JSON.stringify({ worker_id: "", unavailable_until: "2027-01-02T17:00:00Z" }, null, 2),
  worker_unavailable: JSON.stringify({ worker_id: "", unavailable_until: null }, null, 2),
  worker_availability_changed: JSON.stringify({ worker_id: "", availability: [] }, null, 2),
  task_cancelled: JSON.stringify({ task_id: "", reason: "Simulated cancellation" }, null, 2),
  new_task_introduced: JSON.stringify({ project_id: "", title: "", description: null, duration: 2, release_time: null, required_skills: [], dependencies: [], priority: 1 }, null, 2),
  new_project_introduced: JSON.stringify({ name: "", description: null, start_date: null, deadline: "2027-01-02T17:00:00Z", priority: 1 }, null, 2),
  task_duration_changed: JSON.stringify({ task_id: "", duration: 3 }, null, 2),
  task_priority_changed: JSON.stringify({ task_id: "", priority: 2 }, null, 2),
  deadline_changed: JSON.stringify({ project_id: "", deadline: "2027-01-02T17:00:00Z" }, null, 2),
  skill_profile_changed: JSON.stringify({ worker_id: "", skills: [] }, null, 2),
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function MonitoringPage() {
  const events = useResource(api.monitoring.events);
  const schedules = useResource(api.scheduling.list);
  const [eventType, setEventType] = useState<EventType>("task_delayed");
  const [payload, setPayload] = useState(payloadTemplates.task_delayed);
  const [scheduleId, setScheduleId] = useState("");
  const [simulatedFilter, setSimulatedFilter] = useState("all");
  const [typeFilter, setTypeFilter] = useState("all");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [result, setResult] = useState<{ events: ScheduleEvent[]; run: ReplanningRun | null; noOp: string | null } | null>(null);
  const [runId, setRunId] = useState<UUID | null>(null);
  const [schedulePair, setSchedulePair] = useState<{ previous: ScheduleResult; next: ScheduleResult } | null>(null);
  const [comparisonError, setComparisonError] = useState<Error | null>(null);

  const loadRun = useCallback(
    () => runId ? api.monitoring.replanning(runId) : Promise.resolve(null),
    [runId],
  );
  const replanning = useResource<ReplanningRun | null>(loadRun);

  useEffect(() => {
    if (replanning.data?.new_schedule_id) {
      let active = true;
      Promise.all([
        api.scheduling.get(replanning.data.previous_schedule_id),
        api.scheduling.get(replanning.data.new_schedule_id),
      ])
        .then(([previous, next]) => { if (active) setSchedulePair({ previous, next }); })
        .catch((cause: unknown) => { if (active) setComparisonError(cause instanceof Error ? cause : new Error("Unable to load schedule versions.")); });
      return () => { active = false; };
    }
    setSchedulePair(null);
    return undefined;
  }, [replanning.data]);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    setResult(null);
    setRunId(null);
    setSubmitting(true);
    let details: unknown;
    try {
      details = JSON.parse(payload);
    } catch (cause) {
      setError(cause instanceof Error ? new Error(`Event payload JSON is invalid: ${cause.message}`) : new Error("Event payload JSON is invalid."));
      setSubmitting(false);
      return;
    }
    if (!isRecord(details)) {
      setError(new Error("Event-specific payload must be a JSON object."));
      setSubmitting(false);
      return;
    }
    const now = new Date();
    now.setMilliseconds(0);
    const input: EventInput = {
      ...details,
      event_type: eventType,
      event_timestamp: now.toISOString(),
      schedule_id: scheduleId || null,
      is_simulated: true,
    };
    try {
      const response = await api.monitoring.submitEvent(input);
      setResult({
        events: response.events,
        run: response.replanning_run,
        noOp: response.no_op_reason,
      });
      setRunId(response.replanning_run?.id ?? null);
      events.reload();
    } catch (cause) {
      setError(cause instanceof Error ? cause : new Error("Event simulation failed."));
    } finally {
      setSubmitting(false);
    }
  };

  const filteredEvents = (events.data?.items ?? []).filter((item) =>
    (simulatedFilter === "all" || String(item.is_simulated) === simulatedFilter) &&
    (typeFilter === "all" || item.event_type === typeFilter),
  );

  return (
    <>
      <PageHeader
        eyebrow="Execution monitoring"
        title="Monitoring and replanning"
        description="Inspect operational event history and simulate typed disruptions. Simulation mode is always marked simulated and runs against an isolated copy."
      />
      {error && <ErrorState error={error} />}
      <div className="grid gap-5 xl:grid-cols-[0.85fr_1.15fr]">
        <Panel title="Simulate an event" description="Provide event-specific JSON matching the selected backend event schema. This control always sets is_simulated=true.">
          <form className="space-y-4" onSubmit={submit}>
            <Field label="Event type">
              <select className="select" value={eventType} onChange={(event) => {
                const next = event.target.value as EventType;
                setEventType(next);
                setPayload(payloadTemplates[next]);
              }}>
                {eventTypes.map((type) => <option key={type} value={type}>{type.replaceAll("_", " ")}</option>)}
              </select>
            </Field>
            <Field label="Schedule version (optional)">
              <select className="select" value={scheduleId} onChange={(event) => setScheduleId(event.target.value)}>
                <option value="">Let the event processor resolve current schedule</option>
                {(schedules.data?.items ?? []).map((schedule) => <option key={schedule.id} value={schedule.id}>v{schedule.version} · {schedule.status} · {schedule.id.slice(0, 8)}</option>)}
              </select>
            </Field>
            <Field label="Event-specific payload (JSON)" hint="Use UUIDs and timezone-aware timestamps. The server validates event fields and schedule impact.">
              <textarea className="textarea min-h-[230px] font-mono text-[11px]" spellCheck={false} value={payload} onChange={(event) => setPayload(event.target.value)} />
            </Field>
            <div className="inline-notice notice-warning"><Activity className="mt-0.5 h-4 w-4 shrink-0" />Simulation events are isolated and cannot be mistaken for live operational events.</div>
            <Button type="submit" disabled={submitting}><Send className="h-4 w-4" />{submitting ? "Simulating…" : "Simulate event"}</Button>
          </form>
        </Panel>

        <div className="space-y-5">
          {result && (
            <Panel title="Event processing result" description="Result returned by the event monitor.">
              <div className="space-y-3">
                <div className="flex flex-wrap gap-2">{result.events.map((event) => <StatusBadge key={event.id} value={event.is_simulated ? "simulated event stored" : "operational event"} />)}</div>
                {result.noOp && <InlineNotice tone="info">No replan required: {result.noOp}</InlineNotice>}
                {result.run && (
                  <div className="rounded-lg border border-line p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="font-mono text-[10px]">{result.run.id}</p>
                      <StatusBadge value={result.run.status} />
                    </div>
                    <div className="mt-3 grid gap-2 sm:grid-cols-3 text-xs">
                      <p>Affected tasks: {result.run.affected_task_ids.length}</p>
                      <p>Validation: {result.run.validation_status === null ? "Pending" : result.run.validation_status ? "Passed" : "Failed"}</p>
                      <p>Approval: {result.run.approval_status ?? "Not required / pending"}</p>
                    </div>
                    <Button className="mt-3" variant="secondary" onClick={() => { setRunId(result.run!.id); }}>Refresh replan status</Button>
                  </div>
                )}
              </div>
            </Panel>
          )}

          {replanning.loading && runId && <LoadingState label="Refreshing replanning status…" />}
          {replanning.error && <ErrorState error={replanning.error} retry={replanning.reload} />}
          {replanning.data && (
            <Panel title="Replanning outcome" description="Historical schedule remains in place until the backend records the required human approval.">
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                <div className="rounded-lg bg-slate-50 p-3"><p className="text-[10px] text-muted">Previous schedule</p><p className="mt-2 break-all font-mono text-[10px]">{replanning.data.previous_schedule_id}</p></div>
                <div className="rounded-lg bg-slate-50 p-3"><p className="text-[10px] text-muted">Revised schedule</p><p className="mt-2 break-all font-mono text-[10px]">{replanning.data.new_schedule_id ?? "No committed revision"}</p></div>
                <div className="rounded-lg bg-slate-50 p-3"><p className="text-[10px] text-muted">Latency</p><p className="mt-2 text-sm font-semibold">{replanning.data.replanning_latency_ms === null ? "—" : `${replanning.data.replanning_latency_ms} ms`}</p></div>
                <div className="rounded-lg bg-slate-50 p-3"><p className="text-[10px] text-muted">Approval state</p><div className="mt-2"><StatusBadge value={replanning.data.approval_status ?? replanning.data.status} /></div></div>
              </div>
              <div className="mt-4 grid gap-4 md:grid-cols-2">
                <div><p className="text-xs font-semibold">Affected tasks ({replanning.data.affected_task_ids.length})</p><p className="mt-2 break-all text-[10px] text-muted">{replanning.data.affected_task_ids.join(", ") || "None reported"}</p></div>
                <div><p className="text-xs font-semibold">Unaffected tasks ({replanning.data.unaffected_task_ids.length})</p><p className="mt-2 break-all text-[10px] text-muted">{replanning.data.unaffected_task_ids.join(", ") || "None reported"}</p></div>
              </div>
              {replanning.data.error_message && <div className="mt-4"><InlineNotice tone="error">{replanning.data.error_message}</InlineNotice></div>}
              {!!replanning.data.assignment_changes.length && (
                <div className="mt-4">
                  <p className="mb-2 text-xs font-semibold">Assignment changes</p>
                  <pre className="max-h-44 overflow-auto rounded-lg bg-slate-50 p-3 text-[10px]">{JSON.stringify(replanning.data.assignment_changes, null, 2)}</pre>
                </div>
              )}
              {!!replanning.data.start_time_changes.length && (
                <div className="mt-4">
                  <p className="mb-2 text-xs font-semibold">Start-time changes</p>
                  <pre className="max-h-44 overflow-auto rounded-lg bg-slate-50 p-3 text-[10px]">{JSON.stringify(replanning.data.start_time_changes, null, 2)}</pre>
                </div>
              )}
              <div className="mt-4 flex flex-wrap gap-3 text-xs">
                <span>Objective before: {replanning.data.objective_before ?? "—"}</span>
                <span>Objective after: {replanning.data.objective_after ?? "—"}</span>
                <span>Objective change: {replanning.data.objective_change ?? "—"}</span>
              </div>
            </Panel>
          )}

          {comparisonError && <ErrorState error={comparisonError} />}
          {schedulePair && (
            <Panel title="Previous vs revised schedule" description="Both versions are fetched from immutable scheduling snapshots.">
              <div className="grid gap-3 sm:grid-cols-2">
                {[schedulePair.previous, schedulePair.next].map((schedule, index) => (
                  <div key={schedule.schedule_id} className="rounded-lg border border-line p-4">
                    <div className="flex items-center justify-between"><p className="text-xs font-semibold">{index === 0 ? "Previous" : "Revised"}</p><StatusBadge value={schedule.schedule_status} /></div>
                    <p className="mt-2 break-all font-mono text-[10px] text-muted">{schedule.schedule_id}</p>
                    <p className="mt-2 text-xs">{schedule.assignments.length} assignments · {schedule.objective_value?.toFixed(4) ?? "objective unavailable"}</p>
                    <p className="mt-1 text-[10px] text-muted">{schedule.validation?.valid ? "Validator passed" : "Not independently validated"}</p>
                  </div>
                ))}
              </div>
              <div className="mt-4">
                <p className="mb-2 text-xs font-semibold">Task assignment differences from the backend</p>
                <pre className="max-h-56 overflow-auto rounded-lg bg-slate-50 p-3 text-[10px]">
                  {JSON.stringify(replanning.data?.assignment_changes ?? [], null, 2)}
                </pre>
              </div>
            </Panel>
          )}
        </div>
      </div>

      <Panel className="mt-5" title="Event history" description="Use filters to distinguish simulated events from operational records.">
        <div className="mb-4 flex flex-wrap items-end gap-3">
          <Field label="Mode">
            <select className="select min-w-[150px]" value={simulatedFilter} onChange={(event) => setSimulatedFilter(event.target.value)}>
              <option value="all">All events</option><option value="true">Simulated only</option><option value="false">Operational only</option>
            </select>
          </Field>
          <Field label="Event type">
            <select className="select min-w-[210px]" value={typeFilter} onChange={(event) => setTypeFilter(event.target.value)}>
              <option value="all">All event types</option>
              {eventTypes.map((type) => <option key={type} value={type}>{type.replaceAll("_", " ")}</option>)}
            </select>
          </Field>
          <Button variant="secondary" onClick={events.reload}><RefreshCw className="h-4 w-4" />Refresh events</Button>
        </div>
        {events.loading && <LoadingState label="Loading event history…" />}
        {events.error && <ErrorState error={events.error} retry={events.reload} />}
        {events.data && (
          <div className="data-table-wrap">
            <table className="data-table">
              <thead><tr><th>Type</th><th>Event time</th><th>Mode</th><th>Schedule</th><th>Processing</th><th>Details</th></tr></thead>
              <tbody>
                {filteredEvents.map((item) => (
                  <tr key={item.id}>
                    <td className="font-semibold text-ink">{item.event_type.replaceAll("_", " ")}</td>
                    <td>{formatDate(item.event_timestamp)}</td>
                    <td><StatusBadge value={item.is_simulated ? "simulated" : "operational"} /></td>
                    <td className="font-mono text-[10px]">{item.schedule_id?.slice(0, 8) ?? "—"}</td>
                    <td><StatusBadge value={item.processing_status} /></td>
                    <td className="max-w-[260px] truncate text-[10px]" title={item.processing_error ?? undefined}>{item.processing_error ?? JSON.stringify(item.processing_result ?? {})}</td>
                  </tr>
                ))}
                {!filteredEvents.length && <TableEmpty colSpan={6} text="No event records match the selected filters." />}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </>
  );
}
