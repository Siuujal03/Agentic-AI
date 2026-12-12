import type {
  Availability,
  AuditLog,
  EventInput,
  EventProcessingResult,
  Experiment,
  ExperimentRunRequest,
  MatchingRun,
  Page,
  ParsedTaskGraph,
  Project,
  ProjectInput,
  ReplanningRun,
  ScheduleChanges,
  ScheduleEvent,
  ScheduleRecord,
  ScheduleResult,
  ScheduleSolveRequest,
  Skill,
  Task,
  TaskDependency,
  TaskInput,
  SystemSettings,
  UUID,
  Worker,
  WorkerInput,
  WorkerSkill,
  WorkflowNodeLog,
  WorkflowRun,
  WorkflowStartRequest,
} from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "/api").replace(/\/$/, "");
const PAGE_SIZE = 100;
const ACTOR_KEY = "workforce.auditActor";
const WORKFLOW_IDS_KEY = "workforce.workflowRuns";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: unknown;

  constructor(status: number, message: string, code = "API_ERROR", details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

function actorName(): string {
  return localStorage.getItem(ACTOR_KEY) || "local-operator";
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const isForm = typeof FormData !== "undefined" && init.body instanceof FormData;
  if (!isForm && init.body !== undefined) headers.set("Content-Type", "application/json");
  if (init.method && init.method.toUpperCase() !== "GET") {
    headers.set("X-Actor", actorName());
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...init, headers });
  } catch (error) {
    const message = error instanceof Error ? error.message : "The API could not be reached.";
    throw new ApiError(0, message, "NETWORK_ERROR");
  }

  if (response.status === 204) return undefined as T;
  const contentType = response.headers.get("content-type") ?? "";
  const body: unknown = contentType.includes("application/json")
    ? await response.json()
    : await response.text();
  if (!response.ok) {
    const envelope = body as {
      error?: { code?: string; message?: string; details?: unknown };
    };
    throw new ApiError(
      response.status,
      envelope.error?.message ?? `Request failed with status ${response.status}.`,
      envelope.error?.code,
      envelope.error?.details,
    );
  }
  return body as T;
}

function queryString(params: Record<string, string | number | boolean | undefined>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) query.set(key, String(value));
  }
  const result = query.toString();
  return result ? `?${result}` : "";
}

async function allPages<T>(
  path: string,
  params: Record<string, string | number | boolean | undefined> = {},
): Promise<Page<T>> {
  const first = await request<Page<T>>(`${path}${queryString({ ...params, offset: 0, limit: PAGE_SIZE })}`);
  const items = [...first.items];
  for (let offset = PAGE_SIZE; offset < first.total; offset += PAGE_SIZE) {
    const page = await request<Page<T>>(`${path}${queryString({ ...params, offset, limit: PAGE_SIZE })}`);
    items.push(...page.items);
  }
  return { ...first, items };
}

export const api = {
  health: () => request<{ status: string; environment: string }>("/health"),
  settings: () => request<SystemSettings>("/settings"),
  projects: {
    list: () => allPages<Project>("/projects"),
    get: (id: UUID) => request<Project>(`/projects/${id}`),
    create: (input: ProjectInput) =>
      request<Project>("/projects", { method: "POST", body: JSON.stringify(input) }),
    update: (id: UUID, input: Partial<ProjectInput>) =>
      request<Project>(`/projects/${id}`, { method: "PUT", body: JSON.stringify(input) }),
    delete: (id: UUID) => request<void>(`/projects/${id}`, { method: "DELETE" }),
  },
  tasks: {
    list: (projectId?: UUID) =>
      allPages<Task>("/tasks", { project_id: projectId }),
    get: (id: UUID) => request<Task>(`/tasks/${id}`),
    create: (input: TaskInput) =>
      request<Task>("/tasks", { method: "POST", body: JSON.stringify(input) }),
    update: (id: UUID, input: Partial<TaskInput>) =>
      request<Task>(`/tasks/${id}`, { method: "PUT", body: JSON.stringify(input) }),
    dependencies: (taskId: UUID) =>
      request<TaskDependency[]>(`/tasks/${taskId}/dependencies`),
    addDependency: (taskId: UUID, predecessorTaskId: UUID) =>
      request<TaskDependency>(`/tasks/${taskId}/dependencies`, {
        method: "POST",
        body: JSON.stringify({ predecessor_task_id: predecessorTaskId }),
      }),
    removeDependency: (taskId: UUID, predecessorTaskId: UUID) =>
      request<void>(`/tasks/${taskId}/dependencies/${predecessorTaskId}`, { method: "DELETE" }),
  },
  workforce: {
    workers: () => allPages<Worker>("/workers"),
    getWorker: (id: UUID) => request<Worker>(`/workers/${id}`),
    createWorker: (input: WorkerInput) =>
      request<Worker>("/workers", { method: "POST", body: JSON.stringify(input) }),
    updateWorker: (id: UUID, input: Partial<WorkerInput>) =>
      request<Worker>(`/workers/${id}`, { method: "PUT", body: JSON.stringify(input) }),
    skills: () => allPages<Skill>("/skills"),
    createSkill: (input: { name: string; description?: string | null }) =>
      request<Skill>("/skills", { method: "POST", body: JSON.stringify(input) }),
    workerSkills: (workerId: UUID) =>
      request<WorkerSkill[]>(`/workers/${workerId}/skills`),
    replaceWorkerSkills: (workerId: UUID, skills: Array<Omit<WorkerSkill, "worker_id">>) =>
      request<WorkerSkill[]>(`/workers/${workerId}/skills`, {
        method: "PUT",
        body: JSON.stringify(skills),
      }),
    availability: (workerId: UUID) =>
      allPages<Availability>(`/workers/${workerId}/availability`),
    addAvailability: (
      workerId: UUID,
      input: Pick<Availability, "start_time" | "end_time" | "availability_type">,
    ) =>
      request<Availability>(`/workers/${workerId}/availability`, {
        method: "POST",
        body: JSON.stringify(input),
      }),
  },
  prd: {
    parse: (projectDescription: string, prdText: string, document?: File) => {
      const body = new FormData();
      body.set("project_description", projectDescription);
      if (prdText.trim()) body.set("prd_text", prdText);
      if (document) body.set("document", document);
      return request<ParsedTaskGraph>("/prd/parse", { method: "POST", body });
    },
    validate: (graph: ParsedTaskGraph) => {
      const { is_schedulable, ...payload } = graph;
      void is_schedulable;
      return request<ParsedTaskGraph>("/prd/validate", {
        method: "POST",
        body: JSON.stringify(payload),
      });
    },
  },
  matching: {
    run: (projectId: UUID) =>
      request<MatchingRun>("/matching/run", {
        method: "POST",
        body: JSON.stringify({ project_id: projectId }),
      }),
    get: (projectId: UUID) => request<MatchingRun>(`/matching/${projectId}`),
  },
  scheduling: {
    list: () => allPages<ScheduleRecord>("/schedules"),
    get: (id: UUID) => request<ScheduleResult>(`/scheduling/${id}`),
    solve: (input: ScheduleSolveRequest) =>
      request<ScheduleResult>("/scheduling/solve", {
        method: "POST",
        body: JSON.stringify(input),
      }),
    validate: (id: UUID) =>
      request<ScheduleResult>(`/scheduling/${id}/validate`, { method: "POST" }),
  },
  workflows: {
    start: (input: WorkflowStartRequest) => {
      const correctedGraph = input.corrected_task_graph;
      if (correctedGraph) {
        const { is_schedulable, ...payloadGraph } = correctedGraph;
        void is_schedulable;
        return request<WorkflowRun>("/workflows/start", {
          method: "POST",
          body: JSON.stringify({ ...input, corrected_task_graph: payloadGraph }),
        });
      }
      return request<WorkflowRun>("/workflows/start", {
        method: "POST",
        body: JSON.stringify(input),
      });
    },
    get: (id: UUID) => request<WorkflowRun>(`/workflows/${id}`),
    logs: (id: UUID) => request<WorkflowNodeLog[]>(`/workflows/${id}/logs`),
    approve: (id: UUID, comment: string) =>
      request<WorkflowRun>(`/workflows/${id}/approve`, {
        method: "POST",
        body: JSON.stringify({ comment: comment || null }),
      }),
    reject: (id: UUID, comment: string) =>
      request<WorkflowRun>(`/workflows/${id}/reject`, {
        method: "POST",
        body: JSON.stringify({ comment: comment || null }),
      }),
  },
  monitoring: {
    events: () => allPages<ScheduleEvent>("/events"),
    submitEvent: (event: EventInput) =>
      request<EventProcessingResult>("/events", {
        method: "POST",
        body: JSON.stringify(event),
      }),
    replanning: (id: UUID) => request<ReplanningRun>(`/replanning/${id}`),
    scheduleChanges: (id: UUID) =>
      request<ScheduleChanges[]>(`/schedules/${id}/changes`),
  },
  audit: () => allPages<AuditLog>("/audit-logs"),
  experiments: {
    list: () => allPages<Experiment>("/experiments"),
    get: (id: UUID) => request<Experiment>(`/experiments/${id}`),
    run: (input: ExperimentRunRequest) =>
      request<Experiment>("/experiments/run", {
        method: "POST",
        body: JSON.stringify(input),
      }),
    metrics: (id: UUID) => request<{ experiment_id: UUID; summaries: import("./types").MetricSummary[] }>(
      `/experiments/${id}/metrics`,
    ),
    compare: (ids: UUID[]) => {
      const params = new URLSearchParams();
      ids.forEach((id) => params.append("experiment_ids", id));
      return request<{
        experiment_ids: UUID[];
        dataset_names: Array<string | null>;
        summaries: import("./types").MetricSummary[];
        caveats: string[];
      }>(`/experiments/compare?${params.toString()}`);
    },
    export: async (id: UUID, format: "csv" | "json" | "zip") => {
      const response = await fetch(
        `${API_BASE}/experiments/${id}/export?format=${format}`,
      );
      if (!response.ok) {
        const body = (await response.json()) as {
          error?: { code?: string; message?: string; details?: unknown };
        };
        throw new ApiError(
          response.status,
          body.error?.message ?? "Export failed.",
          body.error?.code,
          body.error?.details,
        );
      }
      const blob = await response.blob();
      const disposition = response.headers.get("content-disposition") ?? "";
      const filename = disposition.match(/filename="([^"]+)"/)?.[1] ?? `experiment.${format}`;
      return { blob, filename };
    },
  },
};

export function getAuditActor(): string {
  return actorName();
}

export function setAuditActor(value: string): void {
  localStorage.setItem(ACTOR_KEY, value.trim() || "local-operator");
}

export function rememberWorkflow(id: UUID): void {
  const prior = JSON.parse(localStorage.getItem(WORKFLOW_IDS_KEY) ?? "[]") as UUID[];
  localStorage.setItem(WORKFLOW_IDS_KEY, JSON.stringify([id, ...prior.filter((item) => item !== id)].slice(0, 30)));
}

export function rememberedWorkflows(): UUID[] {
  try {
    const ids: unknown = JSON.parse(localStorage.getItem(WORKFLOW_IDS_KEY) ?? "[]");
    return Array.isArray(ids) ? ids.filter((id): id is UUID => typeof id === "string") : [];
  } catch {
    return [];
  }
}
