import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import App, { AppRoutes } from "./App";
import { api, ApiError } from "./api";
import type {
  ParsedTaskGraph,
  Project,
  ScheduleRecord,
  ScheduleResult,
  WorkflowRun,
} from "./types";

vi.mock("./components/plotly-chart", () => ({
  PlotlyChart: ({ ariaLabel }: { ariaLabel: string }) => <div data-testid="plotly-chart" aria-label={ariaLabel} />,
}));

const project: Project = {
  id: "project-1",
  name: "Alpha",
  description: "Test portfolio",
  start_date: null,
  deadline: "2027-01-02T00:00:00Z",
  priority: 1,
  status: "active",
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
};

const page = <T,>(items: T[]) => ({ items, total: items.length, offset: 0, limit: 100 });

const scheduleRecord: ScheduleRecord = {
  id: "schedule-1",
  series_id: "series-1",
  project_ids: [project.id],
  version: 1,
  status: "validated",
  objective_value: 0.3,
  created_at: "2026-12-01T00:00:00Z",
  approved_at: null,
  approved_by: null,
};

const scheduleResult: ScheduleResult = {
  schedule_id: scheduleRecord.id,
  created_at: scheduleRecord.created_at,
  schedule_status: "validated",
  solver_status: "OPTIMAL",
  solver_name: "CBC",
  solver_version: "test",
  solver_wall_time_ms: 20,
  solver_time_limit_seconds: 60,
  objective_formulation: "paper_eq20_v1",
  objective_weights: { alpha: 0.25, beta: 0.25, gamma: 0.25, delta: 0.25 },
  reassignment_penalty_weight: 0,
  planning_start: "2026-12-01T00:00:00Z",
  objective_value: 0.3,
  objective_breakdown: null,
  assignments: [],
  project_metrics: [],
  worker_workloads: [],
  portfolio_makespan_seconds: 0,
  portfolio_completion_time: null,
  validation: {
    valid: true,
    checked_constraints: [],
    issues: [],
    project_metrics: [],
    worker_workloads: [],
    portfolio_makespan_seconds: 0,
    objective_breakdown: null,
  },
  infeasibility_explanation: null,
};

const workflow: WorkflowRun = {
  id: "workflow-1",
  status: "awaiting_approval",
  current_node: "human_approval",
  project_id: project.id,
  schedule_id: scheduleRecord.id,
  input_reference: "sha256:example",
  model_provider: "ollama",
  model_name: "test-model",
  created_by: "operator",
  error_message: null,
  state: { policy_result: { passed: true, warnings: [], violations: [] } },
  human_decision: null,
  decided_by: null,
  decided_at: null,
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
  completed_at: null,
};

const parsedGraph: ParsedTaskGraph = {
  status: "complete",
  is_schedulable: true,
  clarification_questions: [],
  project: {
    name: "Alpha",
    description: "Test portfolio",
    deadline: "2027-01-02",
    deadline_origin: "explicit",
    deadline_evidence: "The project is due on 2027-01-02.",
    priority: 1,
    priority_origin: "explicit",
    priority_evidence: "The project is priority 1.",
  },
  tasks: [{
    task_id: "TASK-1",
    title: "Build the feature",
    description: "Implement the requested feature.",
    estimated_duration: 2,
    duration_origin: "explicit",
    duration_evidence: "Two hours are allocated.",
    release_time: null,
    release_time_origin: "unknown",
    release_time_evidence: null,
    required_skills: [{
      name: "Python",
      proficiency_level: 3,
      level_origin: "explicit",
      evidence: "Python level 3 is required.",
    }],
    skills_origin: "explicit",
    skills_evidence: "Python is required.",
    dependencies: [],
    dependencies_origin: "explicit",
    dependencies_evidence: "No predecessor is listed.",
    priority: 1,
    priority_origin: "explicit",
    priority_evidence: "Task priority is 1.",
    assumptions: [],
    missing_information: [],
  }],
};

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(api, "health").mockResolvedValue({ status: "ok", environment: "test" });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("workforce dashboard", () => {
  it("loads API-backed dashboard data and navigates to projects", async () => {
    vi.spyOn(api.projects, "list").mockResolvedValue(page([project]));
    vi.spyOn(api.workforce, "workers").mockResolvedValue(page([]));
    vi.spyOn(api.tasks, "list").mockResolvedValue(page([]));
    vi.spyOn(api.scheduling, "list").mockResolvedValue(page([]));
    vi.spyOn(api.monitoring, "events").mockResolvedValue(page([]));
    vi.spyOn(api, "audit").mockResolvedValue(page([]));

    render(<MemoryRouter><App /></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeInTheDocument();
    expect(await screen.findByText("Alpha")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: /Projects/ }));
    expect(await screen.findByRole("heading", { name: "Projects" })).toBeInTheDocument();
    expect(api.projects.list).toHaveBeenCalled();
  });

  it("creates a project through the shared API client", async () => {
    vi.spyOn(api.projects, "list").mockResolvedValue(page([]));
    vi.spyOn(api.projects, "create").mockResolvedValue(project);
    render(<MemoryRouter initialEntries={["/projects"]}><AppRoutes /></MemoryRouter>);

    await userEvent.click(await screen.findByRole("button", { name: /New project/ }));
    await userEvent.type(screen.getByLabelText("Project name"), "Alpha");
    await userEvent.type(screen.getByLabelText("Description"), "Test portfolio");
    await userEvent.click(screen.getByRole("button", { name: "Save project" }));

    await waitFor(() => expect(api.projects.create).toHaveBeenCalledWith(
      expect.objectContaining({ name: "Alpha", description: "Test portfolio", status: "planned" }),
    ));
  });

  it("shows a structured optimizer validation error", async () => {
    vi.spyOn(api.projects, "list").mockResolvedValue(page([project]));
    vi.spyOn(api.scheduling, "solve").mockRejectedValue(
      new ApiError(422, "A project deadline is required.", "SCHEDULE_DEADLINE_REQUIRED"),
    );
    render(<MemoryRouter initialEntries={["/scheduling"]}><AppRoutes /></MemoryRouter>);

    await userEvent.click(await screen.findByText("Alpha"));
    await userEvent.click(screen.getByRole("button", { name: "Run optimizer" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("A project deadline is required.");
    expect(api.scheduling.solve).toHaveBeenCalled();
  });

  it("records an approval through the backend human checkpoint", async () => {
    vi.spyOn(api.workflows, "get").mockResolvedValue(workflow);
    vi.spyOn(api.workflows, "approve").mockResolvedValue({
      ...workflow,
      status: "completed",
      human_decision: "approved",
      decided_by: "local-operator",
    });
    vi.spyOn(api.scheduling, "get").mockResolvedValue(scheduleResult);
    vi.spyOn(api.scheduling, "list").mockResolvedValue(page([scheduleRecord]));

    render(<MemoryRouter initialEntries={["/approvals?run=workflow-1"]}><AppRoutes /></MemoryRouter>);
    await userEvent.click(await screen.findByRole("button", { name: /Approve schedule/ }));
    await waitFor(() => expect(api.workflows.approve).toHaveBeenCalledWith("workflow-1", ""));
  });

  it("attaches a reviewed PRD graph to the selected existing project", async () => {
    vi.spyOn(api.projects, "list").mockResolvedValue(page([project]));
    vi.spyOn(api.prd, "parse").mockResolvedValue(parsedGraph);
    vi.spyOn(api.prd, "validate").mockResolvedValue(parsedGraph);
    vi.spyOn(api.workflows, "start").mockResolvedValue(workflow);
    render(<MemoryRouter initialEntries={["/prd"]}><AppRoutes /></MemoryRouter>);

    await userEvent.selectOptions(
      await screen.findByLabelText("Attach to an existing project (optional)"),
      project.id,
    );
    await userEvent.type(screen.getByLabelText("Project description"), "Alpha delivery.");
    await userEvent.click(screen.getByRole("button", { name: "Parse requirements" }));
    await userEvent.click(await screen.findByRole("button", { name: "Validate corrected graph" }));
    await userEvent.click(
      screen.getByRole("button", { name: "Confirm graph and start approval workflow" }),
    );

    await waitFor(() => expect(api.workflows.start).toHaveBeenCalledWith(
      expect.objectContaining({
        target_project_id: project.id,
        corrected_task_graph: parsedGraph,
      }),
    ));
  });

  it("renders a responsive navigation control and schedule chart", async () => {
    vi.spyOn(api.scheduling, "list").mockResolvedValue(page([scheduleRecord]));
    vi.spyOn(api.scheduling, "get").mockResolvedValue({
      ...scheduleResult,
      assignments: [{
        task_id: "task-1",
        project_id: project.id,
        worker_id: "worker-1",
        start_time: "2026-12-01T08:00:00Z",
        end_time: "2026-12-01T09:00:00Z",
        duration_seconds: 3600,
      }],
    });
    vi.spyOn(api.projects, "list").mockResolvedValue(page([project]));
    vi.spyOn(api.workforce, "workers").mockResolvedValue(page([{
      id: "worker-1",
      name: "Worker One",
      role: "Engineer",
      capacity: 40,
      availability_status: "available",
      working_hours: null,
      created_at: "2026-12-01T00:00:00Z",
    }]));
    vi.spyOn(api.tasks, "list").mockResolvedValue(page([]));
    vi.spyOn(api.tasks, "dependencies").mockResolvedValue([]);

    render(<MemoryRouter initialEntries={["/schedules?schedule=schedule-1"]}><AppRoutes /></MemoryRouter>);
    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));
    expect(document.querySelector(".sidebar-open")).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Schedule visualization" })).toBeInTheDocument();
    expect(await screen.findByTestId("plotly-chart")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Schedule status"), { target: { value: "validated" } });
    expect(screen.getByText("v1")).toBeInTheDocument();
  });

  it("renders backend evaluation metrics and percentage confidence intervals accurately", async () => {
    vi.spyOn(api.experiments, "list").mockResolvedValue(page([]));
    vi.spyOn(api.scheduling, "list").mockResolvedValue(page([]));
    vi.spyOn(api.experiments, "run").mockResolvedValue({
      id: "exp-1",
      experiment_name: "Audit benchmark",
      model_provider: "ollama",
      model_name: "test-model",
      objective_formulation: "paper_eq20_v1",
      dataset_name: "synthetic-msrcpsp-v1",
      configuration: {},
      seed: 1,
      status: "completed",
      started_at: "2026-12-01T00:00:00Z",
      completed_at: "2026-12-01T00:01:00Z",
      metrics: [],
      trials: [],
      schedule_sources: [],
    });
    vi.spyOn(api.experiments, "metrics").mockResolvedValue({
      experiment_id: "exp-1",
      summaries: [
        {
          baseline: "fcfs",
          metric_name: "schedule_feasibility_rate",
          unit: "percent",
          status: "computed",
          sample_count: 5,
          missing_count: 0,
          undefined_count: 0,
          mean: 80,
          standard_deviation: 10,
          minimum: 60,
          maximum: 100,
          confidence_level: 0.95,
          confidence_interval: [70, 90],
          numerator: 4,
          denominator: 5,
          significance_test: null,
          effect_size: null,
          reason: null,
        },
        {
          baseline: "proposed_hybrid",
          metric_name: "schedule_feasibility_rate",
          unit: "percent",
          status: "computed",
          sample_count: 5,
          missing_count: 0,
          undefined_count: 0,
          mean: 100,
          standard_deviation: 0,
          minimum: 100,
          maximum: 100,
          confidence_level: 0.95,
          confidence_interval: [100, 100],
          numerator: 5,
          denominator: 5,
          significance_test: null,
          effect_size: null,
          reason: null,
        },
      ],
    });

    render(<MemoryRouter initialEntries={["/evaluation"]}><AppRoutes /></MemoryRouter>);
    await userEvent.click(await screen.findByRole("button", { name: "Run experiment" }));
    expect((await screen.findAllByText("100.0000")).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/proposed hybrid · computed/)).toBeInTheDocument();
    expect(screen.getByText("95% [100.000, 100.000]")).toBeInTheDocument();
  });
});
