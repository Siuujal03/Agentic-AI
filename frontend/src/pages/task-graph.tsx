import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { Save } from "lucide-react";
import { api } from "../api";
import { Button, EmptyState, ErrorState, Field, FormMessage, InlineNotice, LoadingState, PageHeader, Panel, StatusBadge } from "../components/ui";
import { useResource } from "../hooks/useResource";
import type { Project, Task, TaskDependency, TaskStatus, UUID } from "../types";

type GraphNode = { task: Task; level: number; x: number; y: number };

function layoutTasks(tasks: Task[], dependencies: TaskDependency[]) {
  const taskMap = new Map(tasks.map((task) => [task.id, task]));
  const edges = dependencies.filter(
    (edge) => taskMap.has(edge.predecessor_task_id) && taskMap.has(edge.successor_task_id),
  );
  const incoming = new Map(tasks.map((task) => [task.id, 0]));
  const successors = new Map(tasks.map((task) => [task.id, [] as UUID[]]));
  for (const edge of edges) {
    incoming.set(edge.successor_task_id, (incoming.get(edge.successor_task_id) ?? 0) + 1);
    successors.get(edge.predecessor_task_id)?.push(edge.successor_task_id);
  }
  const ready = tasks.filter((task) => incoming.get(task.id) === 0).map((task) => task.id);
  const levels = new Map<UUID, number>(ready.map((id) => [id, 0]));
  let visited = 0;
  while (ready.length) {
    const id = ready.shift()!;
    visited += 1;
    for (const successor of successors.get(id) ?? []) {
      levels.set(successor, Math.max(levels.get(successor) ?? 0, (levels.get(id) ?? 0) + 1));
      incoming.set(successor, (incoming.get(successor) ?? 1) - 1);
      if (incoming.get(successor) === 0) ready.push(successor);
    }
  }
  const cyclic = visited !== tasks.length;
  if (cyclic) tasks.forEach((task) => { if (!levels.has(task.id)) levels.set(task.id, 0); });
  const rowsByLevel = new Map<number, number>();
  const nodes: GraphNode[] = tasks.map((task) => {
    const level = levels.get(task.id) ?? 0;
    const yIndex = rowsByLevel.get(level) ?? 0;
    rowsByLevel.set(level, yIndex + 1);
    return { task, level, x: level * 280 + 12, y: yIndex * 130 + 12 };
  });
  const width = Math.max(640, ...nodes.map((node) => node.x + 250));
  const height = Math.max(220, ...nodes.map((node) => node.y + 110));
  return { nodes, edges, width, height, cyclic };
}

const taskStatuses: TaskStatus[] = ["pending", "ready", "in_progress", "completed", "blocked", "cancelled"];

export function TaskGraphPage() {
  const [searchParams] = useSearchParams();
  const [projectId, setProjectId] = useState(searchParams.get("project") ?? "");
  const [selectedTaskId, setSelectedTaskId] = useState<UUID | null>(null);
  const [dependencyPredecessor, setDependencyPredecessor] = useState("");
  const [formMessage, setFormMessage] = useState("");
  const [formError, setFormError] = useState<Error | null>(null);
  const [saving, setSaving] = useState(false);
  const projectsResource = useResource(api.projects.list);

  useEffect(() => {
    if (!projectId && projectsResource.data?.items[0]) {
      setProjectId(projectsResource.data.items[0].id);
    }
  }, [projectId, projectsResource.data]);

  const loadGraph = useCallback(async () => {
    if (!projectId) return { tasks: [] as Task[], dependencies: [] as TaskDependency[] };
    const tasks = (await api.tasks.list(projectId)).items;
    const dependencies = (await Promise.all(
      tasks.map((task) => api.tasks.dependencies(task.id)),
    )).flat();
    return { tasks, dependencies };
  }, [projectId]);
  const graphResource = useResource(loadGraph);
  const graph = useMemo(
    () => layoutTasks(graphResource.data?.tasks ?? [], graphResource.data?.dependencies ?? []),
    [graphResource.data],
  );
  const selectedTask = graphResource.data?.tasks.find((task) => task.id === selectedTaskId) ?? null;

  const saveTask = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!selectedTask) return;
    setSaving(true);
    setFormError(null);
    setFormMessage("");
    const form = new FormData(event.currentTarget);
    try {
      await api.tasks.update(selectedTask.id, {
        title: String(form.get("title") ?? "").trim(),
        duration: Number(form.get("duration")),
        priority: Number(form.get("priority")),
        status: String(form.get("status")) as TaskStatus,
      });
      setFormMessage("Task updated.");
      graphResource.reload();
    } catch (cause) {
      setFormError(cause instanceof Error ? cause : new Error("Unable to update task."));
    } finally {
      setSaving(false);
    }
  };

  const addDependency = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!selectedTask || !dependencyPredecessor) return;
    setFormError(null);
    setFormMessage("");
    try {
      await api.tasks.addDependency(selectedTask.id, dependencyPredecessor);
      setFormMessage("Dependency added. The backend checks for cycles.");
      setDependencyPredecessor("");
      graphResource.reload();
    } catch (cause) {
      setFormError(cause instanceof Error ? cause : new Error("Unable to add dependency."));
    }
  };

  const removeDependency = async (edge: TaskDependency) => {
    setFormError(null);
    try {
      await api.tasks.removeDependency(edge.successor_task_id, edge.predecessor_task_id);
      setFormMessage("Dependency removed.");
      graphResource.reload();
    } catch (cause) {
      setFormError(cause instanceof Error ? cause : new Error("Unable to remove dependency."));
    }
  };

  return (
    <>
      <PageHeader
        eyebrow="Task planning"
        title="Task graph"
        description="Inspect dependencies and task status. Dependency changes are validated by the backend and cyclic graphs are rejected."
        actions={
          <label className="flex items-center gap-2 text-xs text-muted">
            Project
            <select className="select min-w-[190px]" value={projectId} onChange={(event) => { setProjectId(event.target.value); setSelectedTaskId(null); }}>
              <option value="">Select a project</option>
              {(projectsResource.data?.items ?? []).map((project: Project) => <option key={project.id} value={project.id}>{project.name}</option>)}
            </select>
          </label>
        }
      />
      {projectsResource.loading && <LoadingState label="Loading projects…" />}
      {projectsResource.error && <ErrorState error={projectsResource.error} retry={projectsResource.reload} />}
      {graphResource.loading && <LoadingState label="Loading tasks and dependency edges…" />}
      {graphResource.error && <ErrorState error={graphResource.error} retry={graphResource.reload} />}
      {formError && <ErrorState error={formError} />}
      <FormMessage>{formMessage}</FormMessage>
      {graphResource.data && (
        <div className="space-y-5">
          {graph.cyclic && (
            <InlineNotice tone="error">
              A cycle was found in the returned task graph. No schedule should be started until the source data is corrected.
            </InlineNotice>
          )}
          <Panel title="Dependency graph" description="Directed edges point from predecessor to successor. Select a node to inspect or edit the task.">
            {graph.nodes.length ? (
              <div className="overflow-x-auto rounded-lg bg-slate-50 p-2" role="img" aria-label="Task dependency graph">
                <svg width={graph.width} height={graph.height} viewBox={`0 0 ${graph.width} ${graph.height}`} className="min-w-full">
                  <defs>
                    <marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
                      <path d="M0,0 L8,4 L0,8 z" fill="#9aa9bd" />
                    </marker>
                  </defs>
                  {graph.edges.map((edge) => {
                    const from = graph.nodes.find((node) => node.task.id === edge.predecessor_task_id);
                    const to = graph.nodes.find((node) => node.task.id === edge.successor_task_id);
                    if (!from || !to) return null;
                    return <line key={`${edge.predecessor_task_id}-${edge.successor_task_id}`} x1={from.x + 225} y1={from.y + 46} x2={to.x - 7} y2={to.y + 46} stroke="#9aa9bd" strokeWidth="2" markerEnd="url(#arrow)" />;
                  })}
                  {graph.nodes.map(({ task, x, y }) => (
                    <g key={task.id} transform={`translate(${x},${y})`} onClick={() => setSelectedTaskId(task.id)} className="cursor-pointer">
                      <rect width="224" height="92" rx="10" fill={task.id === selectedTaskId ? "#eaf0ff" : "#ffffff"} stroke={task.id === selectedTaskId ? "#3158d4" : "#dce3ed"} strokeWidth={task.id === selectedTaskId ? 2 : 1} />
                      <text x="12" y="20" fill="#718096" fontSize="10" fontFamily="monospace">{task.id.slice(0, 12)}</text>
                      <text x="12" y="42" fill="#172438" fontSize="12" fontWeight="600">{task.title.slice(0, 27)}{task.title.length > 27 ? "…" : ""}</text>
                      <text x="12" y="62" fill="#64748b" fontSize="10">{Number(task.duration).toFixed(1)} h · priority {task.priority}</text>
                      <text x="12" y="79" fill="#3158d4" fontSize="10">{task.status.replaceAll("_", " ")}</text>
                    </g>
                  ))}
                </svg>
              </div>
            ) : (
              <EmptyState title="No tasks in this project" description="Tasks created from a confirmed PRD or task records will appear here." />
            )}
          </Panel>

          {selectedTask && (
            <div className="grid gap-5 xl:grid-cols-2">
              <Panel title="Edit task" description="Edits are audited by the backend actor label. Authorization is not implemented by this API.">
                <form className="grid gap-3 sm:grid-cols-2" onSubmit={saveTask}>
                  <Field label="Task title" className="sm:col-span-2">
                    <input className="input" name="title" required defaultValue={selectedTask.title} />
                  </Field>
                  <Field label="Duration (hours)">
                    <input className="input" name="duration" type="number" step="0.01" min="0.01" required defaultValue={selectedTask.duration} />
                  </Field>
                  <Field label="Priority">
                    <input className="input" name="priority" type="number" min="0" step="1" required defaultValue={selectedTask.priority} />
                  </Field>
                  <Field label="Status">
                    <select className="select" name="status" defaultValue={selectedTask.status}>
                      {taskStatuses.map((status) => <option key={status} value={status}>{status.replaceAll("_", " ")}</option>)}
                    </select>
                  </Field>
                  <div className="flex items-end">
                    <Button type="submit" disabled={saving}><Save className="h-4 w-4" />Save task</Button>
                  </div>
                </form>
              </Panel>
              <Panel title="Dependencies" description={`Selected successor: ${selectedTask.title}`}>
                <form className="flex flex-wrap gap-2" onSubmit={addDependency}>
                  <select className="select min-w-[220px] flex-1" aria-label="Predecessor task" value={dependencyPredecessor} onChange={(event) => setDependencyPredecessor(event.target.value)}>
                    <option value="">Choose predecessor</option>
                    {(graphResource.data.tasks ?? []).filter((task) => task.id !== selectedTask.id).map((task) => <option key={task.id} value={task.id}>{task.title}</option>)}
                  </select>
                  <Button type="submit" disabled={!dependencyPredecessor}>Add prerequisite</Button>
                </form>
                <ul className="mt-4 space-y-2">
                  {graph.edges.filter((edge) => edge.successor_task_id === selectedTask.id).map((edge) => {
                    const predecessor = graphResource.data?.tasks.find((task) => task.id === edge.predecessor_task_id);
                    return (
                      <li key={edge.predecessor_task_id} className="flex items-center justify-between gap-3 rounded-lg bg-slate-50 px-3 py-2 text-xs">
                        <span>{predecessor?.title ?? edge.predecessor_task_id}</span>
                        <Button variant="ghost" type="button" onClick={() => void removeDependency(edge)}>Remove</Button>
                      </li>
                    );
                  })}
                  {!graph.edges.some((edge) => edge.successor_task_id === selectedTask.id) && <li className="text-xs text-muted">No predecessors.</li>}
                </ul>
              </Panel>
            </div>
          )}
          <Panel title="Task register">
            <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
              {graphResource.data.tasks.map((task) => (
                <button key={task.id} type="button" onClick={() => setSelectedTaskId(task.id)} className="flex items-center justify-between gap-3 rounded-lg border border-line p-3 text-left hover:border-brand">
                  <div className="min-w-0">
                    <p className="truncate text-xs font-semibold text-ink">{task.title}</p>
                    <p className="mt-1 truncate font-mono text-[9px] text-muted">{task.id}</p>
                  </div>
                  <StatusBadge value={task.status} />
                </button>
              ))}
            </div>
          </Panel>
        </div>
      )}
    </>
  );
}
