import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { RefreshCw } from "lucide-react";
import { api } from "../api";
import { GanttPlot, WorkloadPlot } from "../components/plots";
import { Button, EmptyState, ErrorState, formatDate, formatHours, LoadingState, PageHeader, Panel, StatusBadge, TableEmpty } from "../components/ui";
import { useResource } from "../hooks/useResource";
import type { Project, ScheduleRecord, ScheduleResult, Task, TaskDependency, Worker } from "../types";

const ALL = "all";

export function SchedulesPage() {
  const [searchParams] = useSearchParams();
  const [selectedId, setSelectedId] = useState(searchParams.get("schedule") ?? "");
  const [projectFilter, setProjectFilter] = useState(ALL);
  const [workerFilter, setWorkerFilter] = useState(ALL);
  const [statusFilter, setStatusFilter] = useState(ALL);
  const [graphData, setGraphData] = useState<{ tasks: Task[]; dependencies: TaskDependency[] } | null>(null);
  const [graphError, setGraphError] = useState<Error | null>(null);

  const loadRecords = useCallback(async () => {
    const [schedules, projects, workers] = await Promise.all([
      api.scheduling.list(),
      api.projects.list(),
      api.workforce.workers(),
    ]);
    return { schedules: schedules.items, projects: projects.items, workers: workers.items };
  }, []);
  const records = useResource(loadRecords);
  const loadResult = useCallback(
    () => (selectedId ? api.scheduling.get(selectedId) : Promise.resolve(null)),
    [selectedId],
  );
  const schedule = useResource<ScheduleResult | null>(loadResult);

  useEffect(() => {
    if (!selectedId && records.data?.schedules[0]) setSelectedId(records.data.schedules[0].id);
  }, [records.data, selectedId]);

  useEffect(() => {
    let active = true;
    const projects = schedule.data?.validation?.project_metrics ?? schedule.data?.project_metrics ?? [];
    if (!schedule.data || !projects.length) {
      setGraphData({ tasks: [], dependencies: [] });
      return () => { active = false; };
    }
    api.tasks.list()
      .then(async (page) => {
        const selectedProjects = new Set(projects.map((item) => item.project_id));
        const tasks = page.items.filter((task) => selectedProjects.has(task.project_id));
        const dependencies = (await Promise.all(tasks.map((task) => api.tasks.dependencies(task.id)))).flat();
        if (active) setGraphData({ tasks, dependencies });
      })
      .catch((cause: unknown) => {
        if (active) setGraphError(cause instanceof Error ? cause : new Error("Unable to load task dependencies."));
      });
    return () => { active = false; };
  }, [schedule.data]);

  const projectNames = useMemo(() => new Map((records.data?.projects ?? []).map((project: Project) => [project.id, project.name])), [records.data?.projects]);
  const workerNames = useMemo(() => new Map((records.data?.workers ?? []).map((worker: Worker) => [worker.id, worker.name])), [records.data?.workers]);
  const projectIds = useMemo(() => [...new Set((records.data?.schedules ?? []).flatMap((record) => record.project_ids))], [records.data?.schedules]);
  const filteredSchedules = (records.data?.schedules ?? []).filter((item: ScheduleRecord) =>
    (statusFilter === ALL || item.status === statusFilter) &&
    (projectFilter === ALL || item.project_ids.includes(projectFilter)),
  );

  useEffect(() => {
    if (selectedId && !filteredSchedules.some((item) => item.id === selectedId)) {
      setSelectedId(filteredSchedules[0]?.id ?? "");
    }
  }, [filteredSchedules, selectedId]);

  const assignments = (schedule.data?.assignments ?? []).filter((item) =>
    (projectFilter === ALL || item.project_id === projectFilter) &&
    (workerFilter === ALL || item.worker_id === workerFilter),
  );
  const visibleTasks = new Map((graphData?.tasks ?? []).map((task) => [task.id, task]));
  const visibleWorkloads = (schedule.data?.worker_workloads ?? []).filter(
    (item) => workerFilter === ALL || item.worker_id === workerFilter,
  );
  const selectedScheduleStatus = records.data?.schedules.find((item) => item.id === selectedId)?.status;

  return (
    <>
      <PageHeader
        eyebrow="Schedule history"
        title="Schedule visualization"
        description="Inspect persisted schedule versions as Gantt timelines, worker capacity charts, completion dates, and dependencies."
        actions={<Button variant="secondary" onClick={records.reload}><RefreshCw className="h-4 w-4" />Refresh history</Button>}
      />
      {records.loading && <LoadingState label="Loading schedule history and labels…" />}
      {records.error && <ErrorState error={records.error} retry={records.reload} />}
      {schedule.loading && selectedId && <LoadingState label="Loading selected schedule snapshot…" />}
      {schedule.error && <ErrorState error={schedule.error} retry={schedule.reload} />}
      {graphError && <ErrorState error={graphError} />}
      {records.data && (
        <div className="space-y-5">
          <Panel title="Filters" description="Project filters apply to schedule history and assignments; worker filters apply to the timeline.">
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <label className="field"><span className="field-label">Schedule version</span>
                <select className="select" value={selectedId} onChange={(event) => setSelectedId(event.target.value)}>
                  <option value="">Select schedule</option>
                  {filteredSchedules.map((item) => <option key={item.id} value={item.id}>v{item.version} · {item.status} · {item.id.slice(0, 8)}</option>)}
                </select>
              </label>
              <label className="field"><span className="field-label">Project</span>
                <select className="select" value={projectFilter} onChange={(event) => setProjectFilter(event.target.value)}>
                  <option value={ALL}>All projects</option>
                  {projectIds.map((id) => <option key={id} value={id}>{projectNames.get(id) ?? id.slice(0, 8)}</option>)}
                </select>
              </label>
              <label className="field"><span className="field-label">Worker</span>
                <select className="select" value={workerFilter} onChange={(event) => setWorkerFilter(event.target.value)}>
                  <option value={ALL}>All workers</option>
                  {(records.data.workers ?? []).map((worker: Worker) => <option key={worker.id} value={worker.id}>{worker.name}</option>)}
                </select>
              </label>
              <label className="field"><span className="field-label">Schedule status</span>
                <select className="select" value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
                  <option value={ALL}>All statuses</option>
                  {[...new Set(records.data.schedules.map((item) => item.status))].map((status) => <option key={status} value={status}>{status}</option>)}
                </select>
              </label>
            </div>
          </Panel>

          {schedule.data && (
            <>
              <Panel
                title="Worker-wise and project-wise timeline"
                description={`Schedule ${schedule.data.schedule_id} · ${schedule.data.solver_status} · selected bars are filtered by project and worker.`}
                action={<StatusBadge value={schedule.data.schedule_status} />}
              >
                {assignments.length ? (
                  <GanttPlot assignments={assignments} workerNames={workerNames} projectNames={projectNames} />
                ) : (
                  <EmptyState title="No assignments match these filters" description="Choose another project, worker, or schedule version." />
                )}
              </Panel>
              {selectedScheduleStatus !== "approved" && (
                <div><p className="inline-notice notice-warning">This is an unapproved schedule version; it is not shown as published.</p></div>
              )}
              <div className="grid gap-5 xl:grid-cols-2">
                <Panel title="Workload distribution" description="Hours and capacities are returned by the schedule service.">
                  {visibleWorkloads.length ? (
                    <WorkloadPlot
                      workloads={visibleWorkloads}
                      workerNames={workerNames}
                    />
                  ) : <EmptyState title="No workload matches this worker filter" />}
                </Panel>
                <Panel title="Project completion dates" description="Completion and tardiness values are from backend validation.">
                  <div className="space-y-2">
                    {(schedule.data.validation?.project_metrics ?? schedule.data.project_metrics).filter((item) => projectFilter === ALL || item.project_id === projectFilter).map((metric) => (
                      <div key={metric.project_id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-slate-50 p-3">
                        <div><p className="text-xs font-semibold">{projectNames.get(metric.project_id) ?? metric.project_id.slice(0, 8)}</p><p className="mt-1 text-[10px] text-muted">{formatDate(metric.completion_time)}</p></div>
                        <span className="text-xs">Tardiness {formatHours(metric.tardiness_seconds)}</span>
                      </div>
                    ))}
                    {!schedule.data.project_metrics.length && <EmptyState title="No completion metrics" />}
                  </div>
                </Panel>
              </div>
              <Panel title="Task dependencies in this schedule" description="Edges are read from task dependency endpoints; this page does not infer or alter the graph.">
                {graphData && graphData.dependencies.length ? (
                  <ul className="grid gap-2 sm:grid-cols-2">
                    {graphData.dependencies.map((edge) => (
                      <li key={`${edge.predecessor_task_id}-${edge.successor_task_id}`} className="rounded-lg border border-line p-3 text-xs">
                        <span className="font-semibold">{visibleTasks.get(edge.predecessor_task_id)?.title ?? edge.predecessor_task_id.slice(0, 8)}</span>
                        <span className="mx-2 text-muted">→</span>
                        <span>{visibleTasks.get(edge.successor_task_id)?.title ?? edge.successor_task_id.slice(0, 8)}</span>
                      </li>
                    ))}
                  </ul>
                ) : <EmptyState title="No dependency edges found for this schedule." />}
              </Panel>
            </>
          )}

          <Panel title="Schedule version history" description="Validated is a mathematical status; approved is a human decision.">
            <div className="data-table-wrap">
              <table className="data-table">
                <thead><tr><th>Version</th><th>Projects</th><th>Status</th><th>Objective</th><th>Created</th><th>Approval</th></tr></thead>
                <tbody>
                  {filteredSchedules.map((item) => (
                    <tr key={item.id} className={selectedId === item.id ? "bg-indigo-50/50" : ""}>
                      <td><button type="button" className="font-semibold text-brand" onClick={() => setSelectedId(item.id)}>v{item.version}</button><p className="mt-1 font-mono text-[9px] text-muted">{item.id.slice(0, 12)}</p></td>
                      <td>{item.project_ids.map((id) => projectNames.get(id) ?? id.slice(0, 8)).join(", ")}</td>
                      <td><StatusBadge value={item.status} /></td>
                      <td>{item.objective_value ?? "—"}</td>
                      <td>{formatDate(item.created_at)}</td>
                      <td>{item.approved_by ?? "Not approved"}</td>
                    </tr>
                  ))}
                  {!filteredSchedules.length && <TableEmpty colSpan={6} text="No schedule versions match the selected filters." />}
                </tbody>
              </table>
            </div>
          </Panel>
        </div>
      )}
      {!records.loading && records.data?.schedules.length === 0 && <Panel><EmptyState title="No schedule history" description="Run the optimizer to create the first schedule version." /></Panel>}
    </>
  );
}
