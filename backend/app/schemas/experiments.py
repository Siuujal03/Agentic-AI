from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from math import isfinite
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import Page
from app.schemas.scheduling import ObjectiveWeights, SchedulingProblemSnapshot

ScenarioName = Literal[
    "single_project",
    "multiple_projects_shared_workers",
    "different_skill_requirements",
    "worker_availability",
    "high_project_contention",
    "tight_project_deadlines",
    "worker_absence",
    "task_delay",
    "new_project_insertion",
    "replanning_with_stability",
]
EventType = Literal[
    "task_completed",
    "task_started",
    "task_delayed",
    "worker_absent",
    "worker_unavailable",
    "worker_availability_changed",
    "task_cancelled",
    "new_task_introduced",
    "new_project_introduced",
    "task_duration_changed",
    "task_priority_changed",
    "deadline_changed",
    "skill_profile_changed",
]

BaselineName = Literal[
    "fcfs",
    "earliest_deadline_first",
    "greedy_skill_based",
    "without_workload_balancing",
    "without_skill_compatibility",
    "proposed_hybrid",
    "without_stability_extension",
    "without_llm_parsing",
    "without_agentic_orchestration",
]

DEFAULT_SCENARIOS: list[ScenarioName] = [
    "single_project",
    "multiple_projects_shared_workers",
    "different_skill_requirements",
    "worker_availability",
    "high_project_contention",
    "tight_project_deadlines",
    "worker_absence",
    "task_delay",
    "new_project_insertion",
    "replanning_with_stability",
]
DEFAULT_BASELINES: list[BaselineName] = [
    "fcfs",
    "earliest_deadline_first",
    "greedy_skill_based",
    "without_workload_balancing",
    "without_skill_compatibility",
    "proposed_hybrid",
    "without_stability_extension",
]


class BenchmarkInstanceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instance_id: str = Field(min_length=1, max_length=160)
    label: str = Field(min_length=1, max_length=240)
    scenario: ScenarioName
    problem: SchedulingProblemSnapshot
    replanning_problem: SchedulingProblemSnapshot | None = None
    event_type: EventType | None = None

    @model_validator(mode="after")
    def replan_has_previous_schedule(self) -> BenchmarkInstanceInput:
        if self.replanning_problem is not None and not self.event_type:
            raise ValueError("event_type is required when replanning_problem is supplied.")
        return self


class ExperimentRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    experiment_name: str = Field(min_length=1, max_length=200)
    dataset_name: str = Field(default="synthetic-msrcpsp-v1", min_length=1, max_length=200)
    dataset_label: Literal["synthetic", "benchmark_import"] = "synthetic"
    seed: int = Field(default=1, ge=0, le=2**31 - 1)
    repetitions: int = Field(default=1, ge=1, le=10)
    scenarios: list[ScenarioName] = Field(
        default_factory=lambda: DEFAULT_SCENARIOS.copy(),
        min_length=1,
        max_length=len(DEFAULT_SCENARIOS),
    )
    baselines: list[BaselineName] = Field(
        default_factory=lambda: DEFAULT_BASELINES.copy(),
        min_length=1,
        max_length=len(BaselineName.__args__),
    )
    objective_weights: ObjectiveWeights
    solver_time_limit_seconds: float = Field(default=10, gt=0, le=300)
    reassignment_penalty_weight: Decimal = Field(default=Decimal(0), ge=0)
    assume_independent_instances: bool = False
    source_schedule_ids: list[UUID] = Field(default_factory=list, max_length=2)
    benchmark_instances: list[BenchmarkInstanceInput] | None = Field(
        default=None,
        max_length=100,
    )

    @model_validator(mode="after")
    def selections_are_valid(self) -> ExperimentRunRequest:
        if len(set(self.scenarios)) != len(self.scenarios):
            raise ValueError("scenarios must be unique.")
        if len(set(self.baselines)) != len(self.baselines):
            raise ValueError("baselines must be unique.")
        if len(set(self.source_schedule_ids)) != len(self.source_schedule_ids):
            raise ValueError("source_schedule_ids must be unique.")
        if not self.scenarios:
            raise ValueError("At least one scenario is required.")
        if not self.baselines:
            raise ValueError("At least one baseline is required.")
        instance_count = (
            len(self.benchmark_instances)
            if self.benchmark_instances is not None
            else (1 if self.source_schedule_ids else len(self.scenarios))
        )
        if instance_count * self.repetitions * len(self.baselines) > 500:
            raise ValueError(
                "A single experiment may contain at most 500 baseline-instance trials."
            )
        if "without_workload_balancing" in self.baselines and self.objective_weights.beta == 1:
            raise ValueError(
                "The workload-balance ablation needs at least one other nonzero objective weight."
            )
        if "without_skill_compatibility" in self.baselines and self.objective_weights.gamma == 1:
            raise ValueError(
                "The skill-compatibility ablation needs another nonzero objective weight."
            )
        if self.benchmark_instances is not None:
            ids = [item.instance_id for item in self.benchmark_instances]
            if not self.benchmark_instances:
                raise ValueError("benchmark_instances must not be empty.")
            if len(ids) != len(set(ids)):
                raise ValueError("benchmark instance IDs must be unique.")
        if self.source_schedule_ids and self.dataset_label != "benchmark_import":
            raise ValueError("Source schedules must use dataset_label='benchmark_import'.")
        if self.benchmark_instances is not None or self.source_schedule_ids:
            if self.dataset_label != "benchmark_import":
                raise ValueError(
                    "Imported benchmark instances must use dataset_label='benchmark_import'."
                )
        elif self.dataset_label != "synthetic":
            raise ValueError(
                "benchmark_instances or source_schedule_ids are required for "
                "benchmark_import datasets."
            )
        expected = "proposed_hybrid" in self.baselines
        if self.reassignment_penalty_weight > 0 and not expected:
            raise ValueError("The reassignment penalty requires the proposed_hybrid baseline.")
        return self


class MetricResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    value: float | None
    unit: str
    status: Literal["computed", "undefined", "missing"]
    reason: str | None = None
    numerator: int | None = Field(default=None, ge=0)
    denominator: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def value_matches_status(self) -> MetricResult:
        if self.status == "computed" and (self.value is None or not isfinite(self.value)):
            raise ValueError("A computed metric must have a finite numeric value.")
        if self.status != "computed" and self.value is not None:
            raise ValueError("Undefined or missing metrics must not include a numeric value.")
        if (self.numerator is None) != (self.denominator is None):
            raise ValueError("Metric numerator and denominator must be supplied together.")
        if (
            self.numerator is not None
            and self.denominator is not None
            and self.numerator > self.denominator
        ):
            raise ValueError("Metric numerator cannot exceed its denominator.")
        return self


class MetricSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    baseline: str
    metric_name: str
    unit: str
    status: Literal["computed", "undefined"]
    sample_count: int
    missing_count: int
    undefined_count: int
    mean: float | None
    standard_deviation: float | None
    minimum: float | None
    maximum: float | None
    confidence_level: float | None = None
    confidence_interval: tuple[float, float] | None = None
    numerator: int | None = None
    denominator: int | None = None
    significance_test: dict[str, Any] | None = None
    effect_size: dict[str, Any] | None = None
    reason: str | None = None


class ExperimentTrialRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    experiment_id: UUID
    instance_id: str
    scenario: str
    baseline: str
    repetition: int
    solver_status: str | None
    feasible: bool | None
    manual_override: bool
    metrics: dict[str, Any]
    result_payload: dict[str, Any] | None
    error_message: str | None
    created_at: datetime


class ExperimentScheduleSourceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    schedule_id: UUID
    input_snapshot_sha256: str
    result_payload_sha256: str
    schedule_status_at_experiment_start: str
    objective_formulation: str | None
    objective_weights: dict[str, Any] | None
    solver_configuration: dict[str, Any] | None
    solver_status: str | None


class ExperimentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    experiment_name: str
    model_provider: str | None
    model_name: str | None
    objective_formulation: str | None
    dataset_name: str | None
    configuration: dict[str, Any]
    seed: int | None
    status: str
    started_at: datetime | None
    completed_at: datetime | None
    metrics: list[dict[str, Any]] = Field(default_factory=list)
    trials: list[ExperimentTrialRead] = Field(default_factory=list)
    schedule_sources: list[ExperimentScheduleSourceRead] = Field(default_factory=list)


class ExperimentPage(Page[ExperimentRead]):
    pass


class ExperimentMetricsRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    experiment_id: UUID
    summaries: list[MetricSummary]


class ExperimentComparisonRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    experiment_ids: list[UUID]
    dataset_names: list[str | None]
    summaries: list[MetricSummary]
    caveats: list[str] = Field(default_factory=list)


class ExperimentComparisonQuery(BaseModel):
    experiment_ids: list[UUID] = Field(min_length=2)

    @model_validator(mode="after")
    def ids_are_unique(self) -> ExperimentComparisonQuery:
        if len(set(self.experiment_ids)) != len(self.experiment_ids):
            raise ValueError("experiment_ids must be unique.")
        return self


class ExperimentExportQuery(BaseModel):
    format: Literal["zip", "json", "csv"] = "zip"
