import { useCallback } from "react";
import {
  Activity,
  BriefcaseBusiness,
  CalendarClock,
  CheckCircle2,
  ClipboardList,
  UsersRound,
} from "lucide-react";
import { Link } from "react-router-dom";
import { api, rememberedWorkflows } from "../api";
import { Button, EmptyState, ErrorState, formatDate, formatHours, MetricCard, PageHeader, Panel, StatusBadge, TableEmpty, LoadingState } from "../components/ui";
import { useResource } from "../hooks/useResource";
import type { WorkflowRun } from "../types";

async function loadWorkflowRuns(): Promise<WorkflowRun[]> {
  const ids = rememberedWorkflows();
  const results = await Promise.allSettled(ids.slice(0, 6).map((id) => api.workflows.get(id)));
  return results.flatMap((result) => (result.status === "fulfilled" ? [result.value] : []));
}

export function DashboardPage() {
  const load = useCallback(async () => {
    const [projectsPage, workersPage, tasksPage, schedulesPage, eventsPage, auditPage, workflows] =
      await Promise.all([
        api.projects.list(),
        api.workforce.workers(),
        api.tasks.list(),
        api.scheduling.list(),
        api.monitoring.events(),
        api.audit(),
        loadWorkflowRuns(),
      ]);
    const latestRecord = schedulesPage.items[0];
    const latestSchedule = latestRecord ? await api.scheduling.get(latestRecord.id) : null;
    return {
      projects: projectsPage.items,
      workers: workersPage.items,
      tasks: tasksPage.items,
      schedules: schedulesPage.items,
      events: eventsPage.items,
      audit: auditPage.items,
      workflows,
      latestSchedule,
    };
  }, []);
  const { data, loading, error, reload } = useResource(load);

  return (
    <>
      <PageHeader
        eyebrow="Portfolio overview"
        title="Dashboard"
        description="A live view of project delivery, shared workforce capacity, schedule validation, and operational activity."
        actions={<Button variant="secondary" onClick={reload}>Refresh</Button>}
      />
      {loading && <LoadingState label="Loading portfolio data…" />}
      {error && <ErrorState error={error} retry={reload} />}
      {data && (
        <div className="space-y-6">
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard
              label="Active projects"
              value={data.projects.filter((project) => project.status === "active").length}
              hint={`${data.projects.length} projects in portfolio`}
              icon={<BriefcaseBusiness className="h-4 w-4" />}
            />
            <MetricCard
              label="Total workers"
              value={data.workers.length}
              hint={`${data.workers.filter((worker) => worker.availability_status === "available").length} available`}
              icon={<UsersRound className="h-4 w-4" />}
            />
            <MetricCard
              label="Total tasks"
              value={data.tasks.length}
              hint={`${data.tasks.filter((task) => task.status === "pending" || task.status === "ready").length} not started`}
              icon={<ClipboardList className="h-4 w-4" />}
            />
            <MetricCard
              label="Pending approvals"
              value={data.workflows.filter((workflow) => workflow.status === "awaiting_approval").length}
              hint="Workflow runs known to this browser"
              icon={<CheckCircle2 className="h-4 w-4" />}
            />
          </div>

          <div className="grid gap-5 xl:grid-cols-[1.25fr_0.75fr]">
            <Panel title="Current schedule" description="Latest persisted schedule version. Validation is not publication or approval.">
              {data.latestSchedule ? (
                <div className="space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <p className="font-mono text-xs text-muted">{data.latestSchedule.schedule_id}</p>
                      <p className="mt-1 text-sm font-semibold text-ink">
                        {data.latestSchedule.solver_name} · {data.latestSchedule.solver_status}
                      </p>
                    </div>
                    <StatusBadge value={data.latestSchedule.schedule_status} />
                  </div>
                  <div className="grid gap-3 sm:grid-cols-3">
                    <div className="rounded-lg bg-slate-50 p-3">
                      <p className="text-[10px] uppercase tracking-wide text-muted">Makespan</p>
                      <p className="mt-1 text-sm font-semibold">
                        {formatHours(data.latestSchedule.portfolio_makespan_seconds)}
                      </p>
                    </div>
                    <div className="rounded-lg bg-slate-50 p-3">
                      <p className="text-[10px] uppercase tracking-wide text-muted">Workload deviation</p>
                      <p className="mt-1 text-sm font-semibold">
                        {formatHours(data.latestSchedule.validation?.objective_breakdown?.total_workload_deviation_seconds)}
                      </p>
                      <p className="mt-1 text-[10px] text-muted">Optimizer term, not U-bar</p>
                    </div>
                    <div className="rounded-lg bg-slate-50 p-3">
                      <p className="text-[10px] uppercase tracking-wide text-muted">Total tardiness</p>
                      <p className="mt-1 text-sm font-semibold">
                        {formatHours(data.latestSchedule.validation?.objective_breakdown?.total_tardiness_seconds)}
                      </p>
                    </div>
                  </div>
                  {data.latestSchedule.infeasibility_explanation && (
                    <div className="inline-notice notice-warning">{data.latestSchedule.infeasibility_explanation}</div>
                  )}
                  {data.schedules[0]?.status !== "approved" && (
                    <div className="inline-notice notice-info">
                      This schedule is not shown as published. An approval workflow is required before it becomes approved.
                    </div>
                  )}
                  <div className="flex gap-2">
                    <Link to="/schedules" className="button button-secondary">Open schedule</Link>
                    <Link to="/approvals" className="button button-secondary">Review approvals</Link>
                  </div>
                </div>
              ) : (
                <EmptyState
                  title="No schedule versions yet"
                  description="Create projects, tasks, workers, and deadlines before running the optimizer."
                  action={<Link to="/scheduling" className="button button-primary">Set up scheduling</Link>}
                />
              )}
            </Panel>
            <Panel title="Delivery signals" description="Values are read from the backend schedule result.">
              <div className="space-y-3">
                <div className="flex items-center justify-between border-b border-line pb-3">
                  <span className="text-xs text-muted">Latest schedule status</span>
                  <StatusBadge value={data.latestSchedule?.schedule_status ?? "not scheduled"} />
                </div>
                <div className="flex items-center justify-between border-b border-line pb-3">
                  <span className="text-xs text-muted">Validated</span>
                  <span className="text-xs font-semibold">
                    {data.latestSchedule?.validation ? (data.latestSchedule.validation.valid ? "Yes" : "No") : "Not evaluated"}
                  </span>
                </div>
                <div className="flex items-center justify-between border-b border-line pb-3">
                  <span className="text-xs text-muted">Portfolio completion</span>
                  <span className="text-xs font-semibold">{formatDate(data.latestSchedule?.portfolio_completion_time)}</span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-xs text-muted">Events received</span>
                  <span className="text-xs font-semibold">{data.events.length} recent records</span>
                </div>
              </div>
            </Panel>
          </div>

          <div className="grid gap-5 xl:grid-cols-2">
            <Panel title="Recent events" description="Operational and simulated events are explicitly distinguished.">
              <div className="data-table-wrap">
                <table className="data-table">
                  <thead><tr><th>Event</th><th>Time</th><th>Mode</th><th>Status</th></tr></thead>
                  <tbody>
                    {data.events.slice(0, 6).map((event) => (
                      <tr key={event.id}>
                        <td className="font-medium text-ink">{event.event_type.replaceAll("_", " ")}</td>
                        <td>{formatDate(event.event_timestamp)}</td>
                        <td><StatusBadge value={event.is_simulated ? "simulated" : "operational"} /></td>
                        <td><StatusBadge value={event.processing_status} /></td>
                      </tr>
                    ))}
                    {data.events.length === 0 && <TableEmpty colSpan={4} text="No event records returned by the API." />}
                  </tbody>
                </table>
              </div>
              <Link to="/monitoring" className="mt-3 inline-block text-xs font-semibold text-brand">Open monitoring →</Link>
            </Panel>
            <Panel title="Recent agent activity" description="Runs are loaded from IDs started in this browser or entered in Agent Activity.">
              {data.workflows.length ? (
                <div className="space-y-3">
                  {data.workflows.slice(0, 5).map((workflow) => (
                    <Link key={workflow.id} to={`/agents?run=${workflow.id}`} className="flex items-center justify-between gap-4 rounded-lg border border-line p-3 hover:bg-slate-50">
                      <div className="min-w-0">
                        <p className="truncate font-mono text-[11px] text-muted">{workflow.id}</p>
                        <p className="mt-1 text-xs text-ink">{workflow.current_node ?? "Workflow"} · {workflow.model_provider ?? "provider not recorded"}</p>
                      </div>
                      <StatusBadge value={workflow.status} />
                    </Link>
                  ))}
                </div>
              ) : (
                <EmptyState
                  title="No locally tracked workflow runs"
                  description="The API has no workflow collection endpoint. Runs started here are retained in browser history; enter an existing run ID on Agent Activity."
                  action={<Link to="/agents" className="button button-secondary"><Activity className="h-4 w-4" />Open activity</Link>}
                />
              )}
            </Panel>
          </div>
          <Panel title="Portfolio deadlines" description="Projects and deadlines returned by the project API.">
            <div className="data-table-wrap">
              <table className="data-table">
                <thead><tr><th>Project</th><th>Status</th><th>Priority</th><th>Deadline</th></tr></thead>
                <tbody>
                  {data.projects.slice(0, 8).map((project) => (
                    <tr key={project.id}>
                      <td><Link className="font-semibold text-brand" to={`/projects/${project.id}`}>{project.name}</Link></td>
                      <td><StatusBadge value={project.status} /></td>
                      <td>{project.priority}</td>
                      <td>{formatDate(project.deadline)}</td>
                    </tr>
                  ))}
                  {data.projects.length === 0 && <TableEmpty colSpan={4} text="No projects found." />}
                </tbody>
              </table>
            </div>
            <div className="mt-3 flex items-center gap-2 text-[10px] text-muted">
              <CalendarClock className="h-3.5 w-3.5" /> Source: project and schedule APIs; no demo values.
            </div>
          </Panel>
        </div>
      )}
    </>
  );
}
