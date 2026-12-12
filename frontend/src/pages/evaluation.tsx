import { useState, type FormEvent } from "react";
import { Download, Play, Scale } from "lucide-react";
import { api } from "../api";
import { MetricsPlot } from "../components/plots";
import { Button, EmptyState, ErrorState, Field, formatDate, InlineNotice, LoadingState, PageHeader, Panel, StatusBadge, TableEmpty } from "../components/ui";
import { useResource } from "../hooks/useResource";
import type { BaselineName, Experiment, ExperimentRunRequest, MetricSummary, ScenarioName, UUID } from "../types";

const scenarios: Array<{ value: ScenarioName; label: string }> = [
  { value: "single_project", label: "Single project" },
  { value: "multiple_projects_shared_workers", label: "Shared workforce" },
  { value: "different_skill_requirements", label: "Different skill requirements" },
  { value: "worker_availability", label: "Availability constraints" },
  { value: "high_project_contention", label: "High project contention" },
  { value: "tight_project_deadlines", label: "Tight deadlines" },
  { value: "worker_absence", label: "Worker absence" },
  { value: "task_delay", label: "Task delay" },
  { value: "new_project_insertion", label: "New project insertion" },
  { value: "replanning_with_stability", label: "Replanning with stability" },
];

const baselines: Array<{ value: BaselineName; label: string }> = [
  { value: "fcfs", label: "FCFS" },
  { value: "earliest_deadline_first", label: "Earliest Deadline First" },
  { value: "greedy_skill_based", label: "Greedy skill-based" },
  { value: "without_workload_balancing", label: "Without workload balancing" },
  { value: "without_skill_compatibility", label: "Without skill compatibility" },
  { value: "proposed_hybrid", label: "Proposed optimizer + validator" },
  { value: "without_stability_extension", label: "Without stability extension" },
  { value: "without_llm_parsing", label: "Without LLM parsing (not applicable)" },
  { value: "without_agentic_orchestration", label: "Without agent orchestration (not applicable)" },
];

const metrics = [
  ["schedule_feasibility_rate", "Schedule feasibility rate"],
  ["workload_imbalance_deviation", "Workload imbalance deviation"],
  ["portfolio_tardiness_ratio", "Portfolio tardiness ratio"],
  ["reassignment_nervousness", "Reassignment nervousness"],
  ["replanning_latency", "Replanning latency"],
] as const;

const initialScenario: ScenarioName[] = ["single_project"];
const initialBaselines: BaselineName[] = [
  "fcfs",
  "earliest_deadline_first",
  "greedy_skill_based",
  "without_workload_balancing",
  "without_skill_compatibility",
  "proposed_hybrid",
  "without_stability_extension",
];

function download(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

export function EvaluationPage() {
  const experiments = useResource(api.experiments.list);
  const schedules = useResource(api.scheduling.list);
  const [name, setName] = useState("Workforce benchmark");
  const [selectedScenarios, setSelectedScenarios] = useState<ScenarioName[]>(initialScenario);
  const [selectedBaselines, setSelectedBaselines] = useState<BaselineName[]>(initialBaselines);
  const [repetitions, setRepetitions] = useState(1);
  const [seed, setSeed] = useState(1);
  const [timeLimit, setTimeLimit] = useState(10);
  const [sourceScheduleIds, setSourceScheduleIds] = useState<UUID[]>([]);
  const [assumeIndependent, setAssumeIndependent] = useState(false);
  const [selectedId, setSelectedId] = useState<UUID | null>(null);
  const [latestRun, setLatestRun] = useState<Experiment | null>(null);
  const [metricName, setMetricName] = useState<string>(metrics[0][0]);
  const [summaries, setSummaries] = useState<MetricSummary[] | null>(null);
  const [compareIds, setCompareIds] = useState<UUID[]>([]);
  const [comparison, setComparison] = useState<{
    summaries: MetricSummary[];
    caveats: string[];
  } | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [message, setMessage] = useState("");

  const selectedExperiment: Experiment | null =
    experiments.data?.items.find((experiment) => experiment.id === selectedId) ??
    (latestRun && latestRun.id === selectedId ? latestRun : null) ??
    experiments.data?.items[0] ??
    latestRun ??
    null;

  const toggle = <T extends string>(current: T[], value: T, update: (next: T[]) => void) => {
    update(current.includes(value) ? current.filter((item) => item !== value) : [...current, value]);
  };

  const run = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setRunning(true);
    setError(null);
    setMessage("");
    setSummaries(null);
    setComparison(null);
    const request: ExperimentRunRequest = {
      experiment_name: name.trim(),
      dataset_name: sourceScheduleIds.length ? "stored-schedule-inputs-v1" : "synthetic-msrcpsp-v1",
      dataset_label: sourceScheduleIds.length ? "benchmark_import" : "synthetic",
      seed,
      repetitions,
      scenarios: selectedScenarios,
      baselines: selectedBaselines,
      source_schedule_ids: sourceScheduleIds,
      objective_weights: { alpha: 0.25, beta: 0.25, gamma: 0.25, delta: 0.25 },
      solver_time_limit_seconds: timeLimit,
      reassignment_penalty_weight: 0,
      assume_independent_instances: assumeIndependent,
    };
    try {
      const response = await api.experiments.run(request);
      setLatestRun(response);
      setSelectedId(response.id);
      setMessage(`Experiment saved with status ${response.status}.`);
      experiments.reload();
      const metricsResponse = await api.experiments.metrics(response.id);
      setSummaries(metricsResponse.summaries);
    } catch (cause) {
      setError(cause instanceof Error ? cause : new Error("Experiment run failed."));
    } finally {
      setRunning(false);
    }
  };

  const loadMetrics = async (id: UUID) => {
    setSelectedId(id);
    setError(null);
    setComparison(null);
    try {
      const response = await api.experiments.metrics(id);
      setSummaries(response.summaries);
    } catch (cause) {
      setError(cause instanceof Error ? cause : new Error("Unable to load experiment metrics."));
    }
  };

  const compare = async () => {
    setError(null);
    try {
      const response = await api.experiments.compare(compareIds);
      setComparison({ summaries: response.summaries, caveats: response.caveats });
    } catch (cause) {
      setError(cause instanceof Error ? cause : new Error("Experiment comparison failed."));
    }
  };

  const exportResult = async (id: UUID, format: "csv" | "json" | "zip") => {
    setError(null);
    try {
      const result = await api.experiments.export(id, format);
      download(result.blob, result.filename);
    } catch (cause) {
      setError(cause instanceof Error ? cause : new Error("Experiment export failed."));
    }
  };

  const displayedSummaries = comparison?.summaries ?? summaries ?? [];
  const baselineNames = [...new Set(displayedSummaries.map((item) => item.baseline))];

  return (
    <>
      <PageHeader
        eyebrow="Research benchmarks"
        title="Evaluation"
        description="Run seeded synthetic scheduling trials, inspect backend-computed research metrics and statistical summaries, compare baselines, and export raw data."
      />
      {error && <ErrorState error={error} />}
      {message && <div className="mb-4"><InlineNotice tone="success">{message}</InlineNotice></div>}
      <div className="grid gap-5 xl:grid-cols-[0.85fr_1.15fr]">
        <Panel title="Run an experiment" description="Run seeded synthetic cases or evaluate persisted schedule inputs; source schedule versions are retained with snapshot hashes.">
          <form className="space-y-4" onSubmit={run}>
            <Field label="Experiment name"><input className="input" required maxLength={200} value={name} onChange={(event) => setName(event.target.value)} /></Field>
            <Field label="Source schedule versions (optional)" hint="Select one schedule to benchmark its stored input, or select both versions from an approved replan to evaluate all five metrics.">
              <select
                className="select min-h-[100px]"
                multiple
                value={sourceScheduleIds}
                onChange={(event) => {
                  const selected = Array.from(
                    event.currentTarget.selectedOptions,
                    (option) => option.value,
                  );
                  if (selected.length <= 2) {
                    setSourceScheduleIds(selected);
                    setError(null);
                  } else {
                    setError(new Error("Select at most two schedule versions."));
                  }
                }}
              >
                {(schedules.data?.items ?? []).map((schedule) => (
                  <option key={schedule.id} value={schedule.id}>
                    v{schedule.version} · {schedule.status} · {schedule.id.slice(0, 8)}
                  </option>
                ))}
              </select>
              {schedules.loading && <span className="text-[10px] text-muted">Loading stored schedules…</span>}
              {schedules.error && <ErrorState error={schedules.error} retry={schedules.reload} />}
              {sourceScheduleIds.length > 0 && (
                <span className="mt-1 block text-[10px] text-muted">
                  The API verifies source snapshots. Two schedules must be linked by an approved operational replan.
                </span>
              )}
            </Field>
            <Field label="Random seed"><input className="input" type="number" min="0" max="2147483647" step="1" value={seed} onChange={(event) => setSeed(Number(event.target.value))} /></Field>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Repetitions (1–10)"><input className="input" type="number" min="1" max="10" step="1" value={repetitions} onChange={(event) => setRepetitions(Number(event.target.value))} /></Field>
              <Field label="Solver limit (seconds)"><input className="input" type="number" min="1" max="300" step="1" value={timeLimit} onChange={(event) => setTimeLimit(Number(event.target.value))} /></Field>
            </div>
            <fieldset>
              <legend className="mb-2 text-[11px] font-semibold text-slate-700">Experiment scenarios</legend>
              <div className="grid gap-2 sm:grid-cols-2">
                {scenarios.map((item) => (
                  <label key={item.value} className="flex items-center gap-2 text-[11px] text-slate-600">
                    <input type="checkbox" className="accent-brand" checked={selectedScenarios.includes(item.value)} onChange={() => toggle(selectedScenarios, item.value, setSelectedScenarios)} />
                    {item.label}
                  </label>
                ))}
              </div>
            </fieldset>
            <fieldset>
              <legend className="mb-2 text-[11px] font-semibold text-slate-700">Baseline methods and ablations</legend>
              <div className="grid gap-2 sm:grid-cols-2">
                {baselines.map((item) => (
                  <label key={item.value} className="flex items-center gap-2 text-[11px] text-slate-600">
                    <input type="checkbox" className="accent-brand" checked={selectedBaselines.includes(item.value)} onChange={() => toggle(selectedBaselines, item.value, setSelectedBaselines)} />
                    {item.label}
                  </label>
                ))}
              </div>
            </fieldset>
            <label className="flex items-start gap-2 text-[11px] leading-5 text-slate-600">
              <input type="checkbox" className="mt-1 accent-brand" checked={assumeIndependent} onChange={(event) => setAssumeIndependent(event.target.checked)} />
              Assume independent instances to enable paired significance tests. Enable only when the statistical assumptions are justified.
            </label>
            <InlineNotice tone="info">
              Provider/model metadata is recorded, but this structured scheduler benchmark does not invoke the LLM or LangGraph. Those ablations are not applicable, not scored.
            </InlineNotice>
            <Button type="submit" disabled={running || selectedScenarios.length === 0 || selectedBaselines.length === 0 || !name.trim()}>
              <Play className="h-4 w-4" />{running ? "Running trials…" : "Run experiment"}
            </Button>
          </form>
        </Panel>

        <div className="space-y-5">
          <Panel title="Experiment history" description="Experiments are loaded from the evaluation API.">
            {experiments.loading && <LoadingState label="Loading experiment history…" />}
            {experiments.error && <ErrorState error={experiments.error} retry={experiments.reload} />}
            {experiments.data && (
              <div className="data-table-wrap">
                <table className="data-table">
                  <thead><tr><th>Experiment</th><th>Dataset / seed</th><th>Provider</th><th>Status</th><th>Actions</th></tr></thead>
                  <tbody>
                    {experiments.data.items.map((item: Experiment) => (
                      <tr key={item.id} className={selectedExperiment?.id === item.id ? "bg-indigo-50/50" : ""}>
                        <td><button type="button" className="text-left font-semibold text-brand hover:underline" onClick={() => void loadMetrics(item.id)}>{item.experiment_name}</button><p className="mt-1 font-mono text-[9px] text-muted">{item.id.slice(0, 10)}</p></td>
                        <td>
                          {item.dataset_name ?? "—"}
                          <p className="mt-1 text-[10px] text-muted">seed {item.seed ?? "—"}</p>
                          {item.schedule_sources.length > 0 && (
                            <p className="mt-1 text-[10px] text-muted">
                              {item.schedule_sources.length} linked schedule version(s)
                            </p>
                          )}
                        </td>
                        <td>{item.model_provider ?? "—"} / {item.model_name ?? "—"}</td>
                        <td><StatusBadge value={item.status} /></td>
                        <td><div className="flex flex-wrap gap-1">
                          <Button variant="secondary" onClick={() => void loadMetrics(item.id)}>Metrics</Button>
                          <Button variant="ghost" aria-label={`Export ${item.experiment_name} as CSV`} onClick={() => void exportResult(item.id, "csv")}><Download className="h-3.5 w-3.5" />CSV</Button>
                          <Button variant="ghost" aria-label={`Export ${item.experiment_name} as JSON`} onClick={() => void exportResult(item.id, "json")}>JSON</Button>
                          <Button variant="ghost" aria-label={`Export ${item.experiment_name} as ZIP`} onClick={() => void exportResult(item.id, "zip")}>PNG / ZIP</Button>
                        </div></td>
                      </tr>
                    ))}
                    {!experiments.data.items.length && <TableEmpty colSpan={5} text="No experiments have been persisted." />}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>

          <Panel title="Compare experiments" description="The backend checks matching datasets/configuration and reports statistical caveats.">
            <div className="flex flex-wrap items-end gap-3">
              <Field label="Select experiments to compare" className="min-w-[220px] flex-1">
                <select
                  className="select min-h-[100px]"
                  multiple
                  value={compareIds}
                  onChange={(event) => setCompareIds(Array.from(event.currentTarget.selectedOptions, (option) => option.value))}
                >
                  {(experiments.data?.items ?? []).map((item) => <option key={item.id} value={item.id}>{item.experiment_name} · {item.id.slice(0, 8)}</option>)}
                </select>
              </Field>
              <Button variant="secondary" onClick={() => void compare()} disabled={compareIds.length < 2}><Scale className="h-4 w-4" />Compare selected</Button>
            </div>
            {comparison?.caveats.map((caveat) => <div key={caveat} className="mt-3"><InlineNotice tone="warning">{caveat}</InlineNotice></div>)}
          </Panel>
        </div>
      </div>

      <div className="mt-5 space-y-5">
        {selectedExperiment && (
          <Panel title={`Metrics · ${selectedExperiment.experiment_name}`} description={`Started ${formatDate(selectedExperiment.started_at)} · ${selectedExperiment.objective_formulation ?? "objective not recorded"}`}>
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
              {metrics.map(([key, label]) => {
                const metricSummaries = displayedSummaries.filter((item) => item.metric_name === key);
                const match =
                  metricSummaries.find((item) => item.baseline === "proposed_hybrid") ??
                  metricSummaries.find((item) => item.status === "computed") ??
                  metricSummaries[0];
                return (
                  <button
                    key={key}
                    type="button"
                    className={`rounded-lg border p-3 text-left ${metricName === key ? "border-brand bg-indigo-50" : "border-line"}`}
                    onClick={() => setMetricName(key)}
                  >
                    <p className="text-[10px] font-semibold uppercase text-muted">{label}</p>
                    <p className="mt-2 text-lg font-semibold text-ink">
                      {match?.mean === null || match?.mean === undefined ? "—" : match.mean.toFixed(4)}
                    </p>
                    <p className="mt-1 text-[10px] text-muted">
                      {match
                        ? `${match.baseline.replaceAll("_", " ")} · ${match.status} · n=${match.sample_count} · missing=${match.missing_count} · undefined=${match.undefined_count}`
                        : "No summary loaded"}
                    </p>
                  </button>
                );
              })}
            </div>
            {displayedSummaries.length ? (
              <div className="mt-4"><MetricsPlot summaries={displayedSummaries} metric={metricName} /></div>
            ) : (
              <div className="mt-4"><EmptyState title="Load metrics to see research results" description="Choose an experiment above. Metric formulas are computed by the backend and are not recalculated here." /></div>
            )}
            {baselineNames.length > 0 && (
              <div className="mt-4 data-table-wrap">
                <table className="data-table">
                  <thead><tr><th>Baseline</th><th>Metric</th><th>Mean</th><th>SD</th><th>Min / max</th><th>Confidence interval</th><th>Counts</th></tr></thead>
                  <tbody>
                    {displayedSummaries.filter((summary) => summary.metric_name === metricName).map((summary, index) => (
                      <tr key={`${summary.baseline}-${index}`}>
                        <td className="font-semibold">{summary.baseline.replaceAll("_", " ")}</td>
                        <td>{summary.unit}</td>
                        <td>{summary.mean?.toFixed(4) ?? summary.reason ?? "Undefined"}</td>
                        <td>{summary.standard_deviation?.toFixed(4) ?? "—"}</td>
                        <td>{summary.minimum?.toFixed(4) ?? "—"} / {summary.maximum?.toFixed(4) ?? "—"}</td>
                        <td>{summary.confidence_interval ? `${Math.round((summary.confidence_level ?? 0) * 100)}% [${summary.confidence_interval[0].toFixed(3)}, ${summary.confidence_interval[1].toFixed(3)}]` : "—"}</td>
                        <td>{summary.sample_count} / {summary.missing_count} / {summary.undefined_count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        )}
        {selectedExperiment && selectedExperiment.trials.length > 0 && (
          <Panel title="Persisted trial records" description="Raw solver outcomes and per-trial metric statuses.">
            <div className="data-table-wrap">
              <table className="data-table">
                <thead><tr><th>Instance</th><th>Scenario</th><th>Baseline</th><th>Repetition</th><th>Solver</th><th>Feasible</th><th>Error</th></tr></thead>
                <tbody>
                  {selectedExperiment.trials.slice(0, 100).map((trial) => (
                    <tr key={trial.id}>
                      <td>{trial.instance_id}</td><td>{trial.scenario.replaceAll("_", " ")}</td><td>{trial.baseline.replaceAll("_", " ")}</td><td>{trial.repetition + 1}</td><td>{trial.solver_status ?? "—"}</td><td><StatusBadge value={trial.feasible === null ? "missing" : trial.feasible ? "feasible" : "infeasible"} /></td><td>{trial.error_message ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
        )}
        {selectedExperiment && !selectedExperiment.trials.length && (
          <Panel><EmptyState title="Trial detail not included in experiment list response" description="Use a single experiment record or export to inspect raw trials. The selected list row is still backed by stored metadata." /></Panel>
        )}
      </div>
    </>
  );
}
