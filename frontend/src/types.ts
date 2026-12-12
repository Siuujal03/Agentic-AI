export type UUID = string;
export type ProjectStatus = "planned" | "active" | "completed" | "cancelled" | "on_hold";
export type TaskStatus = "pending" | "ready" | "in_progress" | "completed" | "blocked" | "cancelled";
export type WorkflowStatus =
  | "running"
  | "awaiting_clarification"
  | "awaiting_approval"
  | "needs_intervention"
  | "approved"
  | "rejected"
  | "completed"
  | "failed";
export type MetricState = "computed" | "undefined" | "missing";

export interface Page<T> {
  items: T[];
  total: number;
  offset: number;
  limit: number;
}

export interface Project {
  id: UUID;
  name: string;
  description: string | null;
  start_date: string | null;
  deadline: string | null;
  priority: number;
  status: ProjectStatus;
  created_at: string;
  updated_at: string;
}

export interface ProjectInput {
  name: string;
  description?: string | null;
  start_date?: string | null;
  deadline?: string | null;
  priority: number;
  status: ProjectStatus;
}

export interface TaskSkill {
  skill_id: UUID;
  proficiency_level: number;
}

export interface Task {
  id: UUID;
  project_id: UUID;
  title: string;
  description: string | null;
  duration: string | number;
  release_time: string | null;
  required_skills: TaskSkill[];
  priority: number;
  status: TaskStatus;
  source: string | null;
  created_at: string;
}

export interface TaskInput {
  project_id: UUID;
  title: string;
  description?: string | null;
  duration: number;
  release_time?: string | null;
  required_skills: TaskSkill[];
  priority: number;
  status: TaskStatus;
  source?: string | null;
}

export interface TaskDependency {
  predecessor_task_id: UUID;
  successor_task_id: UUID;
}

export interface Worker {
  id: UUID;
  name: string;
  role: string | null;
  capacity: string | number;
  availability_status: "available" | "busy" | "unavailable";
  working_hours: Record<string, unknown> | null;
  created_at: string;
}

export interface WorkerInput {
  name: string;
  role?: string | null;
  capacity: number;
  availability_status: Worker["availability_status"];
  working_hours?: Record<string, unknown> | null;
}

export interface Skill {
  id: UUID;
  name: string;
  description: string | null;
}

export interface WorkerSkill {
  worker_id: UUID;
  skill_id: UUID;
  proficiency_level: number;
}

export interface Availability {
  id: UUID;
  worker_id: UUID;
  start_time: string;
  end_time: string;
  availability_type: "available" | "unavailable" | "leave" | "other" | string;
}

export interface ProjectDetails {
  name: string | null;
  description: string | null;
  deadline: string | null;
  deadline_origin: "explicit" | "inferred" | "unknown";
  deadline_evidence: string | null;
  priority: number | null;
  priority_origin: "explicit" | "inferred" | "unknown";
  priority_evidence: string | null;
}

export interface ParsedSkill {
  name: string;
  proficiency_level: number | null;
  level_origin: "explicit" | "inferred" | "unknown";
  evidence: string | null;
}

export interface ParsedTask {
  task_id: string;
  title: string;
  description: string | null;
  estimated_duration: number | string | null;
  duration_origin: "explicit" | "inferred" | "unknown";
  duration_evidence: string | null;
  release_time: string | null;
  release_time_origin: "explicit" | "inferred" | "unknown";
  release_time_evidence: string | null;
  required_skills: ParsedSkill[] | null;
  skills_origin: "explicit" | "inferred" | "unknown";
  skills_evidence: string | null;
  dependencies: string[] | null;
  dependencies_origin: "explicit" | "inferred" | "unknown";
  dependencies_evidence: string | null;
  priority: number | null;
  priority_origin: "explicit" | "inferred" | "unknown";
  priority_evidence: string | null;
  assumptions: string[];
  missing_information: string[];
}

export interface ParsedTaskGraph {
  project: ProjectDetails;
  tasks: ParsedTask[];
  status: "complete" | "needs_clarification";
  clarification_questions: string[];
  is_schedulable: boolean;
}

export interface ObjectiveWeights {
  alpha: number;
  beta: number;
  gamma: number;
  delta: number;
}

export interface ScheduleSolveRequest {
  project_ids: UUID[];
  planning_start: string;
  objective_weights: ObjectiveWeights;
  time_limit_seconds: number;
  frozen_tasks?: Array<{
    task_id: UUID;
    worker_id: UUID;
    status: "completed" | "active";
    actual_start_time: string;
  }>;
  previous_assignments?: Array<{ task_id: UUID; worker_id: UUID }>;
  replanning_at?: string | null;
  reassignment_penalty_weight?: number;
}

export interface ScheduledAssignment {
  task_id: UUID;
  project_id: UUID;
  worker_id: UUID;
  start_time: string;
  end_time: string;
  duration_seconds: number;
}

export interface WorkerWorkload {
  worker_id: UUID;
  workload_seconds: number;
  capacity_seconds: number;
}

export interface ProjectScheduleMetrics {
  project_id: UUID;
  completion_time: string;
  completion_seconds: number;
  tardiness_seconds: number;
}

export interface ScheduleValidation {
  valid: boolean;
  checked_constraints: string[];
  issues: Array<{ code: string; message: string; task_id?: UUID | null; worker_id?: UUID | null }>;
  project_metrics: ProjectScheduleMetrics[];
  worker_workloads: WorkerWorkload[];
  portfolio_makespan_seconds: number | null;
  objective_breakdown: Record<string, number> | null;
}

export interface ScheduleResult {
  schedule_id: UUID;
  created_at: string;
  schedule_status: "draft" | "proposed" | "validated" | "infeasible";
  solver_status: string;
  solver_name: string;
  solver_version: string;
  solver_wall_time_ms: number;
  solver_time_limit_seconds: number;
  objective_formulation: string;
  objective_weights: ObjectiveWeights;
  reassignment_penalty_weight: number;
  planning_start: string;
  objective_value: number | null;
  objective_breakdown: Record<string, number> | null;
  assignments: ScheduledAssignment[];
  project_metrics: ProjectScheduleMetrics[];
  worker_workloads: WorkerWorkload[];
  portfolio_makespan_seconds: number | null;
  portfolio_completion_time: string | null;
  validation: ScheduleValidation | null;
  infeasibility_explanation: string | null;
}

export interface ScheduleRecord {
  id: UUID;
  series_id: UUID;
  project_ids: UUID[];
  version: number;
  status: string;
  objective_value: string | number | null;
  created_at: string;
  approved_at: string | null;
  approved_by: string | null;
}

export interface MatchingPair {
  task_id: UUID;
  worker_id: UUID;
  eligible: boolean;
  cosine_similarity: number | null;
  missing_skills: string[];
  proficiency_gaps: Array<{
    skill_name: string;
    required_level: number;
    worker_level: number;
  }>;
  explanation: string;
}

export interface MatchingRun {
  matching_run_id: UUID;
  project_id: UUID;
  created_at: string;
  execution_time_seconds: number;
  embedding_model: string;
  model_revision: string;
  encoder_version: string;
  embedding_dimension: number;
  task_ids: UUID[];
  worker_ids: UUID[];
  eligibility_matrix: boolean[][];
  compatibility_matrix: Array<Array<number | null>>;
  matches: MatchingPair[];
}

export interface WorkflowRun {
  id: UUID;
  status: WorkflowStatus;
  current_node: string | null;
  project_id: UUID | null;
  schedule_id: UUID | null;
  input_reference: string;
  model_provider: string | null;
  model_name: string | null;
  created_by: string;
  error_message: string | null;
  state: Record<string, unknown>;
  human_decision: string | null;
  decided_by: string | null;
  decided_at: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface WorkflowStartRequest {
  project_description: string;
  prd_text?: string | null;
  target_project_id?: UUID | null;
  additional_project_ids?: UUID[];
  planning_start: string;
  objective_weights: ObjectiveWeights;
  time_limit_seconds: number;
  corrected_task_graph?: ParsedTaskGraph | null;
}

export interface WorkflowNodeLog {
  id: UUID;
  workflow_run_id: UUID;
  sequence: number;
  node_name: string;
  model_provider: string | null;
  model_name: string | null;
  input_reference: string;
  output_reference: string | null;
  status: string;
  error_message: string | null;
  human_decision: string | null;
  started_at: string;
  completed_at: string | null;
}

export type EventType =
  | "task_completed"
  | "task_started"
  | "task_delayed"
  | "worker_absent"
  | "worker_unavailable"
  | "worker_availability_changed"
  | "task_cancelled"
  | "new_task_introduced"
  | "new_project_introduced"
  | "task_duration_changed"
  | "task_priority_changed"
  | "deadline_changed"
  | "skill_profile_changed";

export interface EventInput {
  event_type: EventType;
  event_timestamp: string;
  schedule_id: UUID | null;
  is_simulated: boolean;
  [key: string]: unknown;
}

export interface ScheduleEvent {
  id: UUID;
  schedule_id: UUID | null;
  event_type: EventType | string;
  task_id: UUID | null;
  worker_id: UUID | null;
  event_timestamp: string;
  event_payload: Record<string, unknown>;
  is_simulated: boolean;
  processing_status: string;
  processing_error: string | null;
  processing_result: Record<string, unknown> | null;
}

export interface ReplanningRun {
  id: UUID;
  previous_schedule_id: UUID;
  new_schedule_id: UUID | null;
  workflow_run_id: UUID | null;
  event_ids: string[];
  status: string;
  is_simulated: boolean;
  affected_task_ids: string[];
  unaffected_task_ids: string[];
  assignment_changes: Array<Record<string, unknown>>;
  start_time_changes: Array<Record<string, unknown>>;
  objective_before: number | string | null;
  objective_after: number | string | null;
  objective_change: number | string | null;
  validation_status: boolean | null;
  replanning_latency_ms: number | null;
  approval_status: string | null;
  scenario_result: Record<string, unknown> | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface EventProcessingResult {
  events: ScheduleEvent[];
  replanning_run: ReplanningRun | null;
  no_op_reason: string | null;
}

export interface ScheduleChanges {
  previous_schedule_id: UUID;
  new_schedule_id: UUID;
  event_ids: string[];
  affected_task_ids: string[];
  unaffected_task_ids: string[];
  assignment_changes: Array<Record<string, unknown>>;
  start_time_changes: Array<Record<string, unknown>>;
  objective_change: number | string | null;
  validation_status: boolean | null;
  replanning_latency_ms: number | null;
  approval_status: string | null;
}

export type ScenarioName =
  | "single_project"
  | "multiple_projects_shared_workers"
  | "different_skill_requirements"
  | "worker_availability"
  | "high_project_contention"
  | "tight_project_deadlines"
  | "worker_absence"
  | "task_delay"
  | "new_project_insertion"
  | "replanning_with_stability";

export type BaselineName =
  | "fcfs"
  | "earliest_deadline_first"
  | "greedy_skill_based"
  | "without_workload_balancing"
  | "without_skill_compatibility"
  | "proposed_hybrid"
  | "without_stability_extension"
  | "without_llm_parsing"
  | "without_agentic_orchestration";

export interface ExperimentRunRequest {
  experiment_name: string;
  dataset_name: string;
  dataset_label: "synthetic" | "benchmark_import";
  seed: number;
  repetitions: number;
  scenarios: ScenarioName[];
  baselines: BaselineName[];
  source_schedule_ids?: UUID[];
  objective_weights: ObjectiveWeights;
  solver_time_limit_seconds: number;
  reassignment_penalty_weight: number;
  assume_independent_instances: boolean;
}

export interface MetricSummary {
  baseline: string;
  metric_name: string;
  unit: string;
  status: "computed" | "undefined";
  sample_count: number;
  missing_count: number;
  undefined_count: number;
  mean: number | null;
  standard_deviation: number | null;
  minimum: number | null;
  maximum: number | null;
  confidence_level: number | null;
  confidence_interval: [number, number] | null;
  numerator: number | null;
  denominator: number | null;
  significance_test: Record<string, unknown> | null;
  effect_size: Record<string, unknown> | null;
  reason: string | null;
}

export interface ExperimentTrial {
  id: UUID;
  experiment_id: UUID;
  instance_id: string;
  scenario: string;
  baseline: string;
  repetition: number;
  solver_status: string | null;
  feasible: boolean | null;
  manual_override: boolean;
  metrics: Record<string, {
    value: number | null;
    unit: string;
    status: MetricState;
    reason: string | null;
    numerator?: number | null;
    denominator?: number | null;
  }>;
  result_payload: Record<string, unknown> | null;
  error_message: string | null;
  created_at: string;
}

export interface Experiment {
  id: UUID;
  experiment_name: string;
  model_provider: string | null;
  model_name: string | null;
  objective_formulation: string | null;
  dataset_name: string | null;
  configuration: Record<string, unknown>;
  seed: number | null;
  status: string;
  started_at: string | null;
  completed_at: string | null;
  metrics: Array<Record<string, unknown>>;
  trials: ExperimentTrial[];
  schedule_sources: Array<{
    schedule_id: UUID;
    input_snapshot_sha256: string;
    result_payload_sha256: string;
    schedule_status_at_experiment_start: string;
    objective_formulation: string | null;
    objective_weights: ObjectiveWeights | null;
    solver_configuration: Record<string, unknown> | null;
    solver_status: string | null;
  }>;
}

export interface ExperimentMetrics {
  experiment_id: UUID;
  summaries: MetricSummary[];
}

export interface SystemSettings {
  llm: {
    provider: string;
    model: string | null;
    initialized: boolean;
    timeout_seconds: number;
  };
  solver: {
    name: string;
    version: string;
    default_time_limit_seconds: number;
    maximum_time_limit_seconds: number;
    time_resolution_seconds: number;
  };
  database: {
    status: "connected" | "unavailable";
    dialect: string;
  };
}

export interface AuditLog {
  id: UUID;
  actor: string;
  action: string;
  entity_type: string;
  entity_id: string;
  previous_value: Record<string, unknown> | null;
  new_value: Record<string, unknown> | null;
  timestamp: string;
}
