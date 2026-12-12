import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { Play, ShieldCheck } from "lucide-react";
import { api } from "../api";
import { Button, EmptyState, ErrorState, Field, formatDate, formatHours, FormMessage, InlineNotice, LoadingState, PageHeader, Panel, StatusBadge } from "../components/ui";
import { useResource } from "../hooks/useResource";
import type { ObjectiveWeights, Project, ScheduleResult, UUID } from "../types";

function localInput(date: Date) {
  const adjusted = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return adjusted.toISOString().slice(0, 19);
}

function zonedIso(value: string) {
  return new Date(value).toISOString().replace(/\.\d{3}Z$/, "Z");
}

const initialWeights: ObjectiveWeights = { alpha: 0.25, beta: 0.25, gamma: 0.25, delta: 0.25 };

export function SchedulingPage() {
  const projects = useResource(api.projects.list);
  const [selectedProjectIds, setSelectedProjectIds] = useState<UUID[]>([]);
  const [weights, setWeights] = useState(initialWeights);
  const [planningStart, setPlanningStart] = useState(() => localInput(new Date()));
  const [timeLimit, setTimeLimit] = useState(60);
  const [result, setResult] = useState<ScheduleResult | null>(null);
  const [running, setRunning] = useState(false);
  const [validating, setValidating] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [message, setMessage] = useState("");

  const weightSum = Object.values(weights).reduce((sum, value) => sum + value, 0);
  const toggleProject = (id: UUID) => {
    setSelectedProjectIds((current) =>
      current.includes(id) ? current.filter((value) => value !== id) : [...current, id],
    );
  };
  const solve = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setRunning(true);
    setError(null);
    setMessage("");
    setResult(null);
    try {
      const response = await api.scheduling.solve({
        project_ids: selectedProjectIds,
        planning_start: zonedIso(planningStart),
        objective_weights: weights,
        time_limit_seconds: timeLimit,
      });
      setResult(response);
      setMessage(response.validation?.valid ? "Candidate solution was independently validated." : "Solver returned without a validated candidate; review its status and explanation.");
    } catch (cause) {
      setError(cause instanceof Error ? cause : new Error("Schedule solve failed."));
    } finally {
      setRunning(false);
    }
  };
  const validate = async () => {
    if (!result) return;
    setValidating(true);
    setError(null);
    try {
      const updated = await api.scheduling.validate(result.schedule_id);
      setResult(updated);
      setMessage(updated.validation?.valid ? "Stored schedule snapshot passed independent revalidation." : "Stored schedule snapshot did not pass revalidation.");
    } catch (cause) {
      setError(cause instanceof Error ? cause : new Error("Schedule validation failed."));
    } finally {
      setValidating(false);
    }
  };

  return (
    <>
      <PageHeader
        eyebrow="OR-Tools optimizer"
        title="Scheduling"
        description="Select the project portfolio and objective weights. The backend applies hard constraints, solves the model, and independently validates any incumbent."
      />
      {projects.loading && <LoadingState label="Loading project portfolio…" />}
      {projects.error && <ErrorState error={projects.error} retry={projects.reload} />}
      <Panel title="Schedule configuration" description="Projects are optimized together against the shared workforce. Project priority is recorded but not part of the current Equation (20) objective.">
        <form className="space-y-5" onSubmit={solve}>
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {(projects.data?.items ?? []).map((project: Project) => (
              <label key={project.id} className={`flex cursor-pointer items-start gap-3 rounded-lg border p-3 ${selectedProjectIds.includes(project.id) ? "border-brand bg-indigo-50" : "border-line"}`}>
                <input type="checkbox" className="mt-1 accent-brand" checked={selectedProjectIds.includes(project.id)} onChange={() => toggleProject(project.id)} />
                <span className="min-w-0">
                  <span className="block truncate text-xs font-semibold text-ink">{project.name}</span>
                  <span className="mt-1 block text-[10px] text-muted">Priority {project.priority} · deadline {formatDate(project.deadline)}</span>
                </span>
              </label>
            ))}
            {!projects.loading && projects.data?.items.length === 0 && <EmptyState title="No projects available" description="Create projects with deadlines before scheduling." />}
          </div>
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            <Field label="Planning start (timezone-local input; sent as UTC)">
              <input className="input" type="datetime-local" step="1" value={planningStart} onChange={(event) => setPlanningStart(event.target.value)} required />
            </Field>
            <Field label="Solver time limit (seconds)" hint="Maximum accepted by the API: 3600 seconds.">
              <input className="input" type="number" min="1" max="3600" step="1" value={timeLimit} onChange={(event) => setTimeLimit(Number(event.target.value))} required />
            </Field>
            <Field label={`Objective weight sum: ${weightSum.toFixed(3)}`} hint="Weights must sum to 1; the backend enforces this.">
              <div className={`rounded-lg px-3 py-2 text-xs ${Math.abs(weightSum - 1) < 1e-8 ? "bg-emerald-50 text-teal" : "bg-amber-50 text-amber"}`}>
                α makespan + β workload + γ compatibility + δ tardiness
              </div>
            </Field>
          </div>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {(["alpha", "beta", "gamma", "delta"] as const).map((key) => (
              <Field key={key} label={`${key} · ${{
                alpha: "Portfolio makespan",
                beta: "Workload deviation",
                gamma: "Compatibility mismatch",
                delta: "Project tardiness",
              }[key]}`}>
                <input
                  className="input"
                  type="number"
                  min="0"
                  max="1"
                  step="0.01"
                  value={weights[key]}
                  onChange={(event) => setWeights((value) => ({ ...value, [key]: Number(event.target.value) }))}
                />
              </Field>
            ))}
          </div>
          <Button type="submit" disabled={running || selectedProjectIds.length === 0 || Math.abs(weightSum - 1) > 1e-8 || !planningStart}>
            {running ? <Play className="h-4 w-4 animate-pulse" /> : <Play className="h-4 w-4" />}
            {running ? "Solving…" : "Run optimizer"}
          </Button>
        </form>
      </Panel>

      {error && <div className="mt-5"><ErrorState error={error} /></div>}
      <FormMessage>{message}</FormMessage>
      {result && (
        <div className="mt-5 space-y-5">
          <Panel title="Solver result" description={`Schedule ${result.schedule_id}`}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <p className="text-sm font-semibold text-ink">{result.solver_name} {result.solver_version} · {result.solver_status}</p>
                <p className="mt-1 text-xs text-muted">Runtime {result.solver_wall_time_ms} ms · {result.objective_formulation}</p>
              </div>
              <StatusBadge value={result.schedule_status} />
            </div>
            <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <div className="rounded-lg bg-slate-50 p-3"><p className="text-[10px] text-muted">Objective</p><p className="mt-1 text-sm font-semibold">{result.objective_value?.toFixed(4) ?? "—"}</p></div>
              <div className="rounded-lg bg-slate-50 p-3"><p className="text-[10px] text-muted">Portfolio makespan</p><p className="mt-1 text-sm font-semibold">{formatHours(result.portfolio_makespan_seconds)}</p></div>
              <div className="rounded-lg bg-slate-50 p-3"><p className="text-[10px] text-muted">Completion</p><p className="mt-1 text-sm font-semibold">{formatDate(result.portfolio_completion_time)}</p></div>
              <div className="rounded-lg bg-slate-50 p-3"><p className="text-[10px] text-muted">Validation</p><div className="mt-1"><StatusBadge value={result.validation ? (result.validation.valid ? "valid" : "invalid") : "not validated"} /></div></div>
            </div>
            {result.infeasibility_explanation && <InlineNotice tone="warning">{result.infeasibility_explanation}</InlineNotice>}
            {result.validation?.issues?.length ? (
              <div className="mt-4 rounded-lg border border-rose-100 bg-rose-50 p-3">
                <p className="mb-2 text-xs font-semibold text-rose">Validation issues</p>
                <ul className="list-inside list-disc space-y-1 text-xs text-rose">{result.validation.issues.map((issue, index) => <li key={`${issue.code}-${index}`}>{issue.code}: {issue.message}</li>)}</ul>
              </div>
            ) : null}
            <div className="mt-4 flex flex-wrap gap-2">
              <Button variant="secondary" onClick={() => void validate()} disabled={validating}><ShieldCheck className="h-4 w-4" />{validating ? "Validating…" : "Revalidate stored snapshot"}</Button>
              <Link to={`/schedules?schedule=${result.schedule_id}`} className="button button-secondary">Open visualization</Link>
              <Link to="/approvals" className="button button-secondary">Approval queue</Link>
            </div>
            <div className="mt-4"><InlineNotice tone="info">A mathematically validated result is still a proposal. It is not published or approved by this solver action.</InlineNotice></div>
          </Panel>
          <div className="grid gap-5 xl:grid-cols-2">
            <Panel title="Assignments" description="Times and worker assignments from the solver response.">
              <div className="data-table-wrap">
                <table className="data-table">
                  <thead><tr><th>Task</th><th>Worker</th><th>Start</th><th>Finish</th></tr></thead>
                  <tbody>
                    {result.assignments.map((assignment) => <tr key={assignment.task_id}><td className="font-mono text-[10px]">{assignment.task_id.slice(0, 8)}</td><td className="font-mono text-[10px]">{assignment.worker_id.slice(0, 8)}</td><td>{formatDate(assignment.start_time)}</td><td>{formatDate(assignment.end_time)}</td></tr>)}
                    {!result.assignments.length && <tr><td className="py-8 text-center text-xs text-muted" colSpan={4}>No assignments returned.</td></tr>}
                  </tbody>
                </table>
              </div>
            </Panel>
            <Panel title="Project completion and tardiness" description="These values are computed and returned by the independent validator.">
              <div className="space-y-2">
                {(result.validation?.project_metrics ?? result.project_metrics).map((metric) => (
                  <div key={metric.project_id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-slate-50 p-3">
                    <span className="font-mono text-[10px] text-muted">{metric.project_id.slice(0, 12)}</span>
                    <span className="text-xs">Complete {formatDate(metric.completion_time)}</span>
                    <span className="text-xs font-semibold">Tardy {formatHours(metric.tardiness_seconds)}</span>
                  </div>
                ))}
                {!result.project_metrics.length && <EmptyState title="No project metrics returned" />}
              </div>
            </Panel>
          </div>
        </div>
      )}
    </>
  );
}
