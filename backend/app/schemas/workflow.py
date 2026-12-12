from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, TypedDict
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.prd import ParsedTaskGraph
from app.schemas.project import require_aware
from app.schemas.scheduling import ObjectiveWeights

WorkflowStatus = Literal[
    "running",
    "awaiting_clarification",
    "awaiting_approval",
    "needs_intervention",
    "approved",
    "rejected",
    "completed",
    "failed",
]


class WorkflowStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_description: str = Field(min_length=1, max_length=100_000)
    prd_text: str | None = Field(default=None, max_length=100_000)
    target_project_id: UUID | None = None
    additional_project_ids: list[UUID] = Field(default_factory=list)
    planning_start: datetime
    objective_weights: ObjectiveWeights
    time_limit_seconds: float = Field(default=60, gt=0, le=3600)
    corrected_task_graph: ParsedTaskGraph | None = None

    @field_validator("planning_start")
    @classmethod
    def planning_start_is_aware(cls, value: datetime) -> datetime:
        result = require_aware(value)
        if result is None:
            raise ValueError("planning_start is required.")
        return result

    @model_validator(mode="after")
    def project_ids_are_unique(self) -> WorkflowStartRequest:
        if len(self.additional_project_ids) != len(set(self.additional_project_ids)):
            raise ValueError("additional_project_ids must be unique.")
        if self.target_project_id in self.additional_project_ids:
            raise ValueError("target_project_id must not appear in additional_project_ids.")
        return self


class WorkflowDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: str | None = Field(default=None, max_length=4000)


class WorkflowPolicyResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passed: bool
    approval_required: bool = True
    violations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class WorkflowNodeLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workflow_run_id: UUID
    sequence: int
    node_name: str
    model_provider: str | None
    model_name: str | None
    input_reference: str
    output_reference: str | None
    status: str
    error_message: str | None
    human_decision: str | None
    started_at: datetime
    completed_at: datetime | None


class WorkflowRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: WorkflowStatus
    current_node: str | None
    project_id: UUID | None
    schedule_id: UUID | None
    input_reference: str
    model_provider: str | None
    model_name: str | None
    created_by: str
    error_message: str | None
    state: dict[str, Any]
    human_decision: str | None
    decided_by: str | None
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class WorkflowState(TypedDict, total=False):
    workflow_run_id: str
    workflow_mode: Literal["requirements", "replanning"]
    input_reference: str
    project_description_reference: str
    prd_text_reference: str | None
    additional_project_ids: list[str]
    target_project_id: str | None
    planning_start: str
    objective_weights: dict[str, Any]
    time_limit_seconds: float
    corrected_task_graph: dict[str, Any]
    current_node: str
    status: WorkflowStatus
    parsed_graph: dict[str, Any]
    clarification_questions: list[str]
    project_id: str
    project_ids: list[str]
    matching_results: dict[str, dict[str, Any]]
    ineligible_task_ids: list[str]
    schedule_id: str
    schedule_result: dict[str, Any]
    problem_snapshot: dict[str, Any]
    validation_result: dict[str, Any]
    policy_result: dict[str, Any]
    approval_decision: Literal["approved", "rejected"]
    approver: str
    approval_comment: str | None
    conflict_explanation: str
    conflict_explanation_error: str | None
    manager_intervention_required: bool
    monitoring_status: str
    error_code: str
    error_message: str
    error_details: Any
    graph_valid: bool
    graph_schedulable: bool
    previous_schedule_id: str
    replanning_run_id: str
    replanning_event_ids: list[str]
    replanning_at: str
    frozen_tasks: list[dict[str, Any]]
    previous_assignments: list[dict[str, Any]]
    reassignment_penalty_weight: str
    replanning_affected_task_ids: list[str]


class ParserNodeInput(TypedDict):
    workflow_run_id: str
    input_reference: str
    project_description_reference: str
    prd_text_reference: str | None


class ParserNodeOutput(TypedDict, total=False):
    parsed_graph: dict[str, Any]
    clarification_questions: list[str]
    error_code: str
    error_message: str


class MatchingNodeInput(TypedDict):
    workflow_run_id: str
    project_id: str
    project_ids: list[str]


class MatchingNodeOutput(TypedDict, total=False):
    matching_results: dict[str, dict[str, Any]]
    ineligible_task_ids: list[str]
    error_code: str
    error_message: str


class SchedulingNodeInput(TypedDict):
    workflow_run_id: str
    project_ids: list[str]
    planning_start: str
    objective_weights: dict[str, Any]
    time_limit_seconds: float
    matching_results: dict[str, dict[str, Any]]


class SchedulingNodeOutput(TypedDict, total=False):
    schedule_id: str
    schedule_result: dict[str, Any]
    problem_snapshot: dict[str, Any]
    error_code: str
    error_message: str


class ValidationNodeInput(TypedDict):
    schedule_id: str
    schedule_result: dict[str, Any]
    problem_snapshot: dict[str, Any]


class ValidationNodeOutput(TypedDict, total=False):
    validation_result: dict[str, Any]
    error_code: str
    error_message: str


class PolicyNodeInput(TypedDict):
    schedule_result: dict[str, Any]
    validation_result: dict[str, Any]


class PolicyNodeOutput(TypedDict, total=False):
    policy_result: dict[str, Any]
    error_code: str
    error_message: str


class HumanApprovalNodeInput(TypedDict):
    workflow_run_id: str
    schedule_id: str
    policy_result: dict[str, Any]


class HumanApprovalNodeOutput(TypedDict, total=False):
    approval_decision: Literal["approved", "rejected"]
    approver: str
    approval_comment: str | None
    error_code: str
    error_message: str


class ConflictNodeInput(TypedDict, total=False):
    error_code: str
    error_message: str
    error_details: Any
    ineligible_task_ids: list[str]
    schedule_result: dict[str, Any]
    validation_result: dict[str, Any]
    policy_result: dict[str, Any]


class ConflictNodeOutput(TypedDict, total=False):
    conflict_explanation: str
    manager_intervention_required: bool
    status: WorkflowStatus
