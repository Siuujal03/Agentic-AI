import { useCallback, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { Plus, Save, X } from "lucide-react";
import { api } from "../api";
import { Button, EmptyState, ErrorState, Field, FormMessage, formatDate, PageHeader, Panel, StatusBadge, TableEmpty, LoadingState } from "../components/ui";
import { useResource } from "../hooks/useResource";
import type { Project, ProjectInput, Task } from "../types";

const PROJECT_STATUSES: ProjectInput["status"][] = ["planned", "active", "completed", "cancelled", "on_hold"];

function localDateTime(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  const offset = date.getTimezoneOffset() * 60_000;
  return new Date(date.getTime() - offset).toISOString().slice(0, 16);
}

function utcDateTime(value: string): string | null {
  return value ? new Date(value).toISOString().replace(/\.\d{3}Z$/, "Z") : null;
}

export function ProjectsPage() {
  const { data, loading, error, reload } = useResource(api.projects.list);
  const [editing, setEditing] = useState<Project | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");
  const [formError, setFormError] = useState<Error | null>(null);

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSaving(true);
    setFormError(null);
    setMessage("");
    const form = new FormData(event.currentTarget);
    const input: ProjectInput = {
      name: String(form.get("name") ?? "").trim(),
      description: String(form.get("description") ?? "").trim() || null,
      start_date: utcDateTime(String(form.get("start_date") ?? "")),
      deadline: utcDateTime(String(form.get("deadline") ?? "")),
      priority: Number(form.get("priority") ?? 1),
      status: String(form.get("status") ?? "planned") as ProjectInput["status"],
    };
    try {
      if (editing) await api.projects.update(editing.id, input);
      else await api.projects.create(input);
      setMessage(editing ? "Project updated." : "Project created.");
      setEditing(null);
      setFormOpen(false);
      reload();
    } catch (cause) {
      setFormError(cause instanceof Error ? cause : new Error("Unable to save project."));
    } finally {
      setSaving(false);
    }
  };

  const remove = async (project: Project) => {
    if (!window.confirm(`Delete "${project.name}"? Historical references may prevent deletion.`)) return;
    setFormError(null);
    try {
      await api.projects.delete(project.id);
      setMessage("Project deleted.");
      reload();
    } catch (cause) {
      setFormError(cause instanceof Error ? cause : new Error("Unable to delete project."));
    }
  };

  return (
    <>
      <PageHeader
        eyebrow="Portfolio"
        title="Projects"
        description="Manage project scope, priority, status, deadlines, and task associations."
        actions={
          <Button onClick={() => { setEditing(null); setFormOpen(true); }}>
            <Plus className="h-4 w-4" />New project
          </Button>
        }
      />
      {loading && <LoadingState label="Loading projects…" />}
      {error && <ErrorState error={error} retry={reload} />}
      {formError && <ErrorState error={formError} />}
      <FormMessage>{message}</FormMessage>
      {data && (
        <>
          {formOpen && (
            <Panel className="mb-5" title={editing ? "Edit project" : "Create project"}>
              <form className="grid gap-4 md:grid-cols-2" onSubmit={save}>
                <Field label="Project name">
                  <input className="input" name="name" required maxLength={200} defaultValue={editing?.name ?? ""} />
                </Field>
                <Field label="Priority" hint="Nonnegative integer; the current baseline solver does not optimize priority.">
                  <input className="input" name="priority" type="number" min="0" step="1" required defaultValue={editing?.priority ?? 1} />
                </Field>
                <Field label="Start date">
                  <input className="input" name="start_date" type="datetime-local" step="1" defaultValue={localDateTime(editing?.start_date ?? null)} />
                </Field>
                <Field label="Deadline">
                  <input className="input" name="deadline" type="datetime-local" step="1" defaultValue={localDateTime(editing?.deadline ?? null)} />
                </Field>
                <Field label="Status">
                  <select className="select" name="status" defaultValue={editing?.status ?? "planned"}>
                    {PROJECT_STATUSES.map((status) => <option key={status} value={status}>{status.replaceAll("_", " ")}</option>)}
                  </select>
                </Field>
                <Field label="Description" className="md:col-span-2">
                  <textarea className="textarea" name="description" rows={3} defaultValue={editing?.description ?? ""} />
                </Field>
                <div className="flex gap-2 md:col-span-2">
                  <Button type="submit" disabled={saving}><Save className="h-4 w-4" />{saving ? "Saving…" : "Save project"}</Button>
                  <Button variant="secondary" type="button" onClick={() => { setFormOpen(false); setEditing(null); }}><X className="h-4 w-4" />Cancel</Button>
                </div>
              </form>
            </Panel>
          )}
          <Panel title="Project portfolio" description={`${data.total} projects returned from the backend.`}>
            {data.items.length ? (
              <div className="data-table-wrap">
                <table className="data-table">
                  <thead><tr><th>Project</th><th>Status</th><th>Priority</th><th>Deadline</th><th>Actions</th></tr></thead>
                  <tbody>
                    {data.items.map((project) => (
                      <tr key={project.id}>
                        <td>
                          <Link className="font-semibold text-brand hover:underline" to={`/projects/${project.id}`}>{project.name}</Link>
                          <p className="mt-1 max-w-sm truncate text-[10px] text-muted">{project.description || "No description"}</p>
                        </td>
                        <td><StatusBadge value={project.status} /></td>
                        <td>{project.priority}</td>
                        <td>{formatDate(project.deadline)}</td>
                        <td>
                          <div className="flex gap-2">
                            <Button variant="secondary" onClick={() => { setEditing(project); setFormOpen(true); }}>Edit</Button>
                            <Button variant="ghost" onClick={() => void remove(project)}>Delete</Button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <EmptyState title="No projects yet" description="Create a project to start organizing tasks and workforce capacity." />
            )}
          </Panel>
        </>
      )}
    </>
  );
}

export function ProjectDetailPage() {
  const { projectId = "" } = useParams();
  const load = useCallback(async () => {
    const [project, tasks] = await Promise.all([api.projects.get(projectId), api.tasks.list(projectId)]);
    return { project, tasks: tasks.items };
  }, [projectId]);
  const { data, loading, error, reload } = useResource(load);

  return (
    <>
      <PageHeader
        eyebrow="Project detail"
        title={data?.project.name ?? "Project"}
        description={data?.project.description ?? "Associated task graph and delivery status."}
        actions={<Link className="button button-secondary" to="/projects">All projects</Link>}
      />
      {loading && <LoadingState />}
      {error && <ErrorState error={error} retry={reload} />}
      {data && (
        <div className="space-y-5">
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <div className="metric-card"><p className="text-xs text-muted">Status</p><div className="mt-3"><StatusBadge value={data.project.status} /></div></div>
            <div className="metric-card"><p className="text-xs text-muted">Priority</p><p className="mt-3 text-xl font-semibold">{data.project.priority}</p></div>
            <div className="metric-card"><p className="text-xs text-muted">Start</p><p className="mt-3 text-sm font-semibold">{formatDate(data.project.start_date)}</p></div>
            <div className="metric-card"><p className="text-xs text-muted">Deadline</p><p className="mt-3 text-sm font-semibold">{formatDate(data.project.deadline)}</p></div>
          </div>
          <Panel title="Associated tasks" description="Tasks are loaded using the project filter from the task API." action={<Link className="button button-secondary" to={`/task-graph?project=${projectId}`}>Open task graph</Link>}>
            <div className="data-table-wrap">
              <table className="data-table">
                <thead><tr><th>Task</th><th>Duration</th><th>Priority</th><th>Status</th><th>Required skills</th></tr></thead>
                <tbody>
                  {data.tasks.map((task: Task) => (
                    <tr key={task.id}>
                      <td><p className="font-semibold text-ink">{task.title}</p><p className="mt-1 font-mono text-[10px] text-muted">{task.id}</p></td>
                      <td>{task.duration} h</td>
                      <td>{task.priority}</td>
                      <td><StatusBadge value={task.status} /></td>
                      <td>{task.required_skills.length} skill requirements</td>
                    </tr>
                  ))}
                  {data.tasks.length === 0 && <TableEmpty colSpan={5} text="No tasks are associated with this project." />}
                </tbody>
              </table>
            </div>
          </Panel>
        </div>
      )}
    </>
  );
}
