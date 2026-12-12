import { useCallback, useState } from "react";
import { Play, Sparkles } from "lucide-react";
import { ApiError, api } from "../api";
import { Button, EmptyState, ErrorState, LoadingState, PageHeader, Panel, StatusBadge } from "../components/ui";
import { useResource } from "../hooks/useResource";
import type { MatchingPair, MatchingRun, Project, UUID } from "../types";

export function MatchingPage() {
  const projects = useResource(api.projects.list);
  const workers = useResource(api.workforce.workers);
  const tasks = useResource(api.tasks.list);
  const [projectId, setProjectId] = useState("");
  const [result, setResult] = useState<MatchingRun | null>(null);
  const [selectedPair, setSelectedPair] = useState<MatchingPair | null>(null);
  const [runError, setRunError] = useState<Error | null>(null);
  const [running, setRunning] = useState(false);

  const loadExisting = useCallback(async () => {
    if (!projectId) return null;
    try {
      return await api.matching.get(projectId);
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 404) return null;
      throw cause;
    }
  }, [projectId]);
  const existing = useResource(loadExisting);
  const matching = result ?? existing.data;
  const projectTasks = tasks.data?.items.filter((task) => task.project_id === projectId) ?? [];
  const taskNames = new Map(projectTasks.map((task) => [task.id, task.title]));
  const workerNames = new Map((workers.data?.items ?? []).map((worker) => [worker.id, worker.name]));

  const run = async () => {
    if (!projectId) return;
    setRunning(true);
    setRunError(null);
    setSelectedPair(null);
    try {
      const response = await api.matching.run(projectId);
      setResult(response);
    } catch (cause) {
      setRunError(cause instanceof Error ? cause : new Error("Skill matching failed."));
    } finally {
      setRunning(false);
    }
  };

  const pairFor = (taskId: UUID, workerId: UUID) =>
    matching?.matches.find((pair) => pair.task_id === taskId && pair.worker_id === workerId);

  return (
    <>
      <PageHeader
        eyebrow="Eligibility and compatibility"
        title="Skill matching"
        description="Eligibility is a hard proficiency check. Cosine similarity is a separate soft score and never proves qualification."
        actions={
          <div className="flex flex-wrap gap-2">
            <select
              className="select min-w-[210px]"
              aria-label="Select project for matching"
              value={projectId}
              onChange={(event) => { setProjectId(event.target.value); setResult(null); setSelectedPair(null); }}
            >
              <option value="">Select a project</option>
              {(projects.data?.items ?? []).map((project: Project) => <option key={project.id} value={project.id}>{project.name}</option>)}
            </select>
            <Button onClick={() => void run()} disabled={!projectId || running}>
              {running ? <Sparkles className="h-4 w-4 animate-pulse" /> : <Play className="h-4 w-4" />}
              {running ? "Matching…" : "Run matching"}
            </Button>
          </div>
        }
      />
      {projects.loading || tasks.loading || workers.loading ? <LoadingState label="Loading project, task, and workforce data…" /> : null}
      {(projects.error || tasks.error || workers.error) && (
        <ErrorState error={projects.error ?? tasks.error ?? workers.error!} />
      )}
      {existing.loading && projectId && !result && <LoadingState label="Checking for a previous matching run…" />}
      {existing.error && <ErrorState error={existing.error} retry={existing.reload} />}
      {runError && <ErrorState error={runError} />}
      {matching && (
        <div className="space-y-5">
          <Panel title="Matching run metadata" description="Embedding settings are fixed independently of the selected LLM provider.">
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
              <div><p className="text-[10px] uppercase text-muted">Embedding model</p><p className="mt-1 break-all text-xs font-semibold">{matching.embedding_model}</p></div>
              <div><p className="text-[10px] uppercase text-muted">Model revision</p><p className="mt-1 break-all font-mono text-[10px]">{matching.model_revision}</p></div>
              <div><p className="text-[10px] uppercase text-muted">Encoder version</p><p className="mt-1 text-xs font-semibold">{matching.encoder_version}</p></div>
              <div><p className="text-[10px] uppercase text-muted">Execution time</p><p className="mt-1 text-xs font-semibold">{matching.execution_time_seconds.toFixed(2)} s</p></div>
              <div><p className="text-[10px] uppercase text-muted">Last run</p><p className="mt-1 text-xs font-semibold">{new Date(matching.created_at).toLocaleString()}</p></div>
            </div>
          </Panel>

          <div className="grid gap-5">
            <Panel title="Eligibility matrix" description="Rows are tasks; columns are workers. Every required skill level must be met.">
              {matching.task_ids.length && matching.worker_ids.length ? (
                <div className="data-table-wrap">
                  <table className="data-table min-w-max">
                    <thead>
                      <tr><th>Task</th>{matching.worker_ids.map((workerId) => <th key={workerId}>{workerNames.get(workerId) ?? workerId.slice(0, 8)}</th>)}</tr>
                    </thead>
                    <tbody>
                      {matching.task_ids.map((taskId, rowIndex) => (
                        <tr key={taskId}>
                          <td className="max-w-[220px] truncate font-semibold text-ink">{taskNames.get(taskId) ?? taskId}</td>
                          {matching.worker_ids.map((workerId, columnIndex) => {
                            const eligible = matching.eligibility_matrix[rowIndex]?.[columnIndex] ?? false;
                            return (
                              <td key={workerId}>
                                <button
                                  type="button"
                                  className={`rounded px-2 py-1 text-xs font-bold ${eligible ? "bg-emerald-50 text-teal" : "bg-rose-50 text-rose"}`}
                                  aria-label={`${taskNames.get(taskId) ?? taskId} and ${workerNames.get(workerId) ?? workerId}: ${eligible ? "eligible" : "not eligible"}`}
                                  onClick={() => setSelectedPair(pairFor(taskId, workerId) ?? null)}
                                >
                                  {eligible ? "Eligible" : "Not eligible"}
                                </button>
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : <EmptyState title="No task-worker pairs" description="This project or workforce has no matchable records." />}
            </Panel>

            <Panel title="Cosine compatibility matrix" description="Raw score range is −1 to 1. Null means the backend could not compare vectors.">
              {matching.task_ids.length && matching.worker_ids.length ? (
                <div className="data-table-wrap">
                  <table className="data-table min-w-max">
                    <thead><tr><th>Task</th>{matching.worker_ids.map((workerId) => <th key={workerId}>{workerNames.get(workerId) ?? workerId.slice(0, 8)}</th>)}</tr></thead>
                    <tbody>
                      {matching.task_ids.map((taskId, rowIndex) => (
                        <tr key={taskId}>
                          <td className="max-w-[220px] truncate font-semibold text-ink">{taskNames.get(taskId) ?? taskId}</td>
                          {matching.worker_ids.map((workerId, columnIndex) => {
                            const score = matching.compatibility_matrix[rowIndex]?.[columnIndex] ?? null;
                            return (
                              <td key={workerId}>
                                <button
                                  type="button"
                                  className="rounded bg-indigo-50 px-2 py-1 font-mono text-xs text-indigo-800 hover:bg-indigo-100"
                                  onClick={() => setSelectedPair(pairFor(taskId, workerId) ?? null)}
                                  aria-label={`View compatibility explanation for ${taskId} and ${workerId}`}
                                >
                                  {score === null ? "n/a" : score.toFixed(3)}
                                </button>
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : <EmptyState title="No compatibility scores" />}
            </Panel>
          </div>

          <Panel title="Worker-task explanation" description="Select any matrix cell to inspect the backend's eligibility explanation.">
            {selectedPair ? (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center gap-3">
                  <span className="text-sm font-semibold text-ink">{taskNames.get(selectedPair.task_id) ?? selectedPair.task_id}</span>
                  <span className="text-xs text-muted">→</span>
                  <span className="text-sm font-semibold text-ink">{workerNames.get(selectedPair.worker_id) ?? selectedPair.worker_id}</span>
                  <StatusBadge value={selectedPair.eligible ? "eligible" : "not eligible"} />
                  <span className="font-mono text-xs text-muted">cosine {selectedPair.cosine_similarity?.toFixed(3) ?? "n/a"}</span>
                </div>
                <p className="text-sm text-slate-600">{selectedPair.explanation}</p>
                <div className="grid gap-3 sm:grid-cols-2">
                  <div className="rounded-lg bg-slate-50 p-3">
                    <p className="text-[10px] font-semibold uppercase text-muted">Missing skills</p>
                    <p className="mt-2 text-xs">{selectedPair.missing_skills.join(", ") || "None"}</p>
                  </div>
                  <div className="rounded-lg bg-slate-50 p-3">
                    <p className="text-[10px] font-semibold uppercase text-muted">Proficiency gaps</p>
                    <ul className="mt-2 space-y-1 text-xs">
                      {selectedPair.proficiency_gaps.map((gap) => <li key={gap.skill_name}>{gap.skill_name}: required {gap.required_level}, worker {gap.worker_level}</li>)}
                      {!selectedPair.proficiency_gaps.length && <li>None</li>}
                    </ul>
                  </div>
                </div>
              </div>
            ) : <EmptyState title="No pair selected" description="Choose a cell in either matrix to read its explanation." />}
          </Panel>
        </div>
      )}
      {!matching && !existing.loading && projectId && !existing.error && (
        <Panel><EmptyState title="No persisted matching result" description="Run matching to calculate and store the eligibility and compatibility matrices." /></Panel>
      )}
    </>
  );
}
