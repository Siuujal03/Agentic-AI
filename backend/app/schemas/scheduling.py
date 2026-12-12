from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.project import require_aware


class ObjectiveWeights(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alpha: Decimal = Field(ge=0)
    beta: Decimal = Field(ge=0)
    gamma: Decimal = Field(ge=0)
    delta: Decimal = Field(ge=0)

    @model_validator(mode="after")
    def normalized_weights(self) -> ObjectiveWeights:
        if abs(sum((self.alpha, self.beta, self.gamma, self.delta)) - Decimal(1)) > Decimal(
            "0.000000001"
        ):
            raise ValueError("Objective weights must be nonnegative and sum to 1.")
        return self


class FrozenTaskInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: UUID
    worker_id: UUID
    status: Literal["completed", "active"]
    actual_start_time: datetime

    @field_validator("actual_start_time")
    @classmethod
    def start_time_is_aware(cls, value: datetime) -> datetime:
        result = _require_whole_second(value)
        if result is None:
            raise ValueError("actual_start_time is required.")
        return result


class PreviousTaskAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: UUID
    worker_id: UUID


class ScheduleSolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_ids: list[UUID] = Field(min_length=1)
    planning_start: datetime
    objective_weights: ObjectiveWeights
    time_limit_seconds: float = Field(default=60, gt=0, le=3600)
    frozen_tasks: list[FrozenTaskInput] = Field(default_factory=list)
    previous_assignments: list[PreviousTaskAssignment] = Field(default_factory=list)
    replanning_at: datetime | None = None
    reassignment_penalty_weight: Decimal = Field(default=Decimal(0), ge=0)

    @field_validator("planning_start")
    @classmethod
    def planning_start_is_aware(cls, value: datetime) -> datetime:
        result = _require_whole_second(value)
        if result is None:
            raise ValueError("planning_start is required.")
        return result

    @field_validator("replanning_at")
    @classmethod
    def replanning_at_is_aware(cls, value: datetime | None) -> datetime | None:
        return _require_whole_second(value)

    @model_validator(mode="after")
    def request_ids_are_unique(self) -> ScheduleSolveRequest:
        if len(self.project_ids) != len(set(self.project_ids)):
            raise ValueError("project_ids must be unique.")
        frozen_ids = [item.task_id for item in self.frozen_tasks]
        if len(frozen_ids) != len(set(frozen_ids)):
            raise ValueError("A task may appear only once in frozen_tasks.")
        previous_ids = [item.task_id for item in self.previous_assignments]
        if len(previous_ids) != len(set(previous_ids)):
            raise ValueError("A task may appear only once in previous_assignments.")
        if self.reassignment_penalty_weight > 0 and not self.previous_assignments:
            raise ValueError("A reassignment penalty requires previous_assignments.")
        if self.replanning_at is not None and self.replanning_at < self.planning_start:
            raise ValueError("replanning_at must not precede planning_start.")
        return self


class TimeWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_seconds: int
    end_seconds: int


class ProblemProject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID
    deadline_seconds: int


class ProblemTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: UUID
    project_id: UUID
    duration_seconds: int = Field(gt=0)
    release_seconds: int = Field(ge=0)
    required_skill_levels: dict[UUID, int]
    predecessor_task_ids: list[UUID] = Field(default_factory=list)
    compatibility_q: dict[UUID, float]


class ProblemWorker(BaseModel):
    model_config = ConfigDict(extra="forbid")

    worker_id: UUID
    capacity_seconds: int = Field(ge=0)
    skill_levels: dict[UUID, int]
    availability: list[TimeWindow]


class FrozenTaskFix(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: UUID
    worker_id: UUID
    status: Literal["completed", "active"]
    start_seconds: int = Field(ge=0)


class SchedulingProblemSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    planning_start: datetime
    objective_weights: ObjectiveWeights
    projects: list[ProblemProject]
    tasks: list[ProblemTask]
    workers: list[ProblemWorker]
    frozen_tasks: list[FrozenTaskFix]
    previous_assignments: list[PreviousTaskAssignment]
    replanning_at: datetime | None = None
    reassignment_penalty_weight: Decimal = Field(default=Decimal(0), ge=0)
    objective_formulation: Literal[
        "paper_eq20_v1", "paper_eq20_v1_with_reassignment_penalty_v1"
    ] = "paper_eq20_v1"
    time_unit: Literal["hours"] = "hours"
    time_resolution_seconds: Literal[1] = 1
    cosine_transform: Literal["affine_to_unit_interval_null_zero"] = (
        "affine_to_unit_interval_null_zero"
    )

    @field_validator("planning_start")
    @classmethod
    def snapshot_start_is_aware(cls, value: datetime) -> datetime:
        result = _require_whole_second(value)
        if result is None:
            raise ValueError("planning_start is required.")
        return result

    @field_validator("replanning_at")
    @classmethod
    def snapshot_replanning_at_is_aware(cls, value: datetime | None) -> datetime | None:
        return _require_whole_second(value)

    @model_validator(mode="after")
    def objective_extension_matches_weight(self) -> SchedulingProblemSnapshot:
        expected = (
            "paper_eq20_v1_with_reassignment_penalty_v1"
            if self.reassignment_penalty_weight > 0
            else "paper_eq20_v1"
        )
        if self.objective_formulation != expected:
            raise ValueError("objective_formulation must match the reassignment penalty weight.")
        return self


class ScheduledAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: UUID
    project_id: UUID
    worker_id: UUID
    start_time: datetime
    end_time: datetime
    duration_seconds: int


class ProjectScheduleMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID
    completion_time: datetime
    completion_seconds: int
    tardiness_seconds: int


class WorkerWorkload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    worker_id: UUID
    workload_seconds: int
    capacity_seconds: int


class ObjectiveBreakdown(BaseModel):
    model_config = ConfigDict(extra="forbid")

    makespan_seconds: int
    total_workload_deviation_seconds: float
    compatibility_mismatch: float
    total_tardiness_seconds: int
    weighted_makespan: float
    weighted_workload_imbalance: float
    weighted_compatibility_mismatch: float
    weighted_tardiness: float
    reassignment_vector_change_count: int = 0
    weighted_reassignment_penalty: float = 0.0
    total: float


class ScheduleValidationIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    task_id: UUID | None = None
    worker_id: UUID | None = None


class ScheduleValidationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    valid: bool
    checked_constraints: list[str]
    issues: list[ScheduleValidationIssue]
    project_metrics: list[ProjectScheduleMetrics] = Field(default_factory=list)
    worker_workloads: list[WorkerWorkload] = Field(default_factory=list)
    portfolio_makespan_seconds: int | None = None
    objective_breakdown: ObjectiveBreakdown | None = None


class ScheduleSolveResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schedule_id: UUID
    created_at: datetime
    schedule_status: Literal["draft", "proposed", "validated", "infeasible"]
    solver_status: str
    solver_name: str
    solver_version: str
    solver_wall_time_ms: int
    solver_time_limit_seconds: float
    objective_formulation: Literal["paper_eq20_v1", "paper_eq20_v1_with_reassignment_penalty_v1"]
    objective_weights: ObjectiveWeights
    reassignment_penalty_weight: Decimal = Decimal(0)
    planning_start: datetime
    time_unit: Literal["hours"] = "hours"
    time_resolution_seconds: Literal[1] = 1
    cosine_transform: Literal["affine_to_unit_interval_null_zero"] = (
        "affine_to_unit_interval_null_zero"
    )
    objective_value: float | None = None
    objective_breakdown: ObjectiveBreakdown | None = None
    assignments: list[ScheduledAssignment] = Field(default_factory=list)
    project_metrics: list[ProjectScheduleMetrics] = Field(default_factory=list)
    worker_workloads: list[WorkerWorkload] = Field(default_factory=list)
    portfolio_makespan_seconds: int | None = None
    portfolio_completion_time: datetime | None = None
    validation: ScheduleValidationResult | None = None
    infeasibility_explanation: str | None = None


def _require_whole_second(value: datetime | None) -> datetime | None:
    result = require_aware(value)
    if result is not None and result.microsecond:
        raise ValueError("Datetime values must align to the one-second scheduling resolution.")
    return result
