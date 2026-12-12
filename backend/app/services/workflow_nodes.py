from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from langgraph.errors import GraphInterrupt
from langgraph.types import interrupt
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApplicationError, DomainValidationError
from app.llm.provider import LLMProvider
from app.models import (
    Assignment,
    AuditLog,
    ReplanningRun,
    Schedule,
    ScheduleEvent,
    Task,
    WorkflowNodeLog,
    WorkflowRun,
)
from app.scheduling.optimizer import SolverAssignment
from app.scheduling.validator import validate_schedule
from app.schemas.matching import MatchingRunResponse
from app.schemas.prd import ParsedTaskGraph
from app.schemas.scheduling import (
    FrozenTaskInput,
    ObjectiveWeights,
    PreviousTaskAssignment,
    ScheduleSolveRequest,
    ScheduleSolveResponse,
    SchedulingProblemSnapshot,
)
from app.schemas.workflow import WorkflowState
from app.services.audit import record_audit
from app.services.matching import MatchingService, matching_service
from app.services.prd_parser import PRDParser, _redact_credentials
from app.services.scheduling import SchedulingService, _whole_seconds, scheduling_service
from app.services.workflow_materialization import WorkflowGraphMaterializer

logger = logging.getLogger(__name__)

TERMINAL_STATUSES = {"completed", "rejected", "failed"}


class WorkflowNodes:
    def __init__(
        self,
        db: Session,
        provider: LLMProvider,
        actor: str,
        workflow_run_id: UUID,
        project_description: str,
        prd_text: str | None,
        matcher: MatchingService = matching_service,
        scheduler: SchedulingService = scheduling_service,
        materializer: WorkflowGraphMaterializer | None = None,
    ) -> None:
        self.db = db
        self.provider = provider
        self.actor = actor
        self.workflow_run_id = workflow_run_id
        self.project_description = project_description
        self.prd_text = prd_text
        self.matcher = matcher
        self.scheduler = scheduler
        self.materializer = materializer or WorkflowGraphMaterializer()

    async def parse_requirements(self, state: WorkflowState) -> dict[str, Any]:
        async def operation() -> dict[str, Any]:
            corrected_graph = state.get("corrected_task_graph")
            if corrected_graph is not None:
                graph = ParsedTaskGraph.model_validate(corrected_graph)
            else:
                graph = await PRDParser(self.provider).parse(
                    self.db, self.project_description, self.prd_text
                )
            structured_graph = _redact_credentials(
                graph.model_dump(mode="json", exclude={"is_schedulable"})
            )
            return {
                "parsed_graph": structured_graph,
                "clarification_questions": structured_graph["clarification_questions"],
                "graph_valid": True,
            }

        return await self._execute_node(
            state,
            "requirement_parser",
            {
                "project_description_reference": state.get("project_description_reference"),
                "prd_text_reference": state.get("prd_text_reference"),
            },
            operation,
            uses_model=state.get("corrected_task_graph") is None,
        )

    async def validate_graph(self, state: WorkflowState) -> dict[str, Any]:
        async def operation() -> dict[str, Any]:
            graph = ParsedTaskGraph.model_validate(_required_mapping(state, "parsed_graph"))
            if not graph.is_schedulable:
                return {
                    "graph_valid": True,
                    "graph_schedulable": False,
                    "status": "awaiting_clarification",
                    "clarification_questions": graph.clarification_questions,
                }
            return {"graph_valid": True, "graph_schedulable": True}

        return await self._execute_node(
            state, "graph_validation", state.get("parsed_graph", {}), operation
        )

    async def handle_parser_failure(self, state: WorkflowState) -> dict[str, Any]:
        error_code = state.get("error_code", "PARSER_INVALID_OUTPUT")
        error_message = state.get(
            "error_message", "The requirements could not be converted into a task graph."
        )
        details = state.get("error_details")
        if _contains_cycle(error_message, details):
            output = {
                "status": "rejected",
                "clarification_questions": [],
                "error_code": "TASK_GRAPH_CYCLE",
                "error_message": "The parsed task graph contains a dependency cycle.",
            }
        elif error_code in {"LLM_PROVIDER_TIMEOUT", "LLM_PROVIDER_UNAVAILABLE"}:
            output = {
                "status": "failed",
                "clarification_questions": [],
                "error_message": error_message,
            }
        else:
            output = {
                "status": "awaiting_clarification",
                "clarification_questions": [
                    "Please clarify the requirements and resubmit them so a valid task graph "
                    "can be created."
                ],
                "error_message": error_message,
            }
        return await self._execute_node(
            state, "parser_failure", {"error_code": error_code, "details": details}, output
        )

    async def reject_invalid_graph(self, state: WorkflowState) -> dict[str, Any]:
        return await self._execute_node(
            state,
            "reject_invalid_graph",
            {"graph_valid": state.get("graph_valid", False)},
            {
                "status": "rejected",
                "error_code": "TASK_GRAPH_INVALID",
                "error_message": "The task graph is invalid and cannot be scheduled.",
            },
        )

    async def materialize_graph(self, state: WorkflowState) -> dict[str, Any]:
        async def operation() -> dict[str, Any]:
            graph = ParsedTaskGraph.model_validate(_required_mapping(state, "parsed_graph"))
            project_id = self.materializer.materialize(
                self.db,
                graph,
                [UUID(item) for item in state.get("additional_project_ids", [])],
                self.actor,
                (UUID(state["target_project_id"]) if state.get("target_project_id") else None),
            )
            project_ids = [str(project_id), *state.get("additional_project_ids", [])]
            return {
                "project_id": str(project_id),
                "project_ids": project_ids,
            }

        return await self._execute_node(
            state, "materialize_task_graph", state.get("parsed_graph", {}), operation
        )

    async def match_skills(self, state: WorkflowState) -> dict[str, Any]:
        async def operation() -> dict[str, Any]:
            project_ids = [UUID(item) for item in _required_string_list(state, "project_ids")]
            results: dict[str, dict[str, Any]] = {}
            ineligible_task_ids: list[str] = []
            for project_id in project_ids:
                task_ids = list(
                    self.db.scalars(
                        select(Task.id).where(
                            Task.project_id == project_id,
                            Task.status != "cancelled",
                        )
                    )
                )
                if not task_ids:
                    continue
                result = self.matcher.run(self.db, project_id)
                results[str(project_id)] = result.model_dump(mode="json")
                active_task_ids = {str(task_id) for task_id in task_ids}
                for index, task_id in enumerate(result.task_ids):
                    if str(task_id) in active_task_ids and not any(
                        result.eligibility_matrix[index]
                    ):
                        ineligible_task_ids.append(str(task_id))
            return {
                "matching_results": results,
                "ineligible_task_ids": ineligible_task_ids,
            }

        return await self._execute_node(
            state, "skill_matching", state.get("project_ids", []), operation
        )

    async def schedule(self, state: WorkflowState) -> dict[str, Any]:
        async def operation() -> dict[str, Any]:
            project_ids = [UUID(item) for item in _required_string_list(state, "project_ids")]
            matching_runs = {
                UUID(project_id): MatchingRunResponse.model_validate(result)
                for project_id, result in state.get("matching_results", {}).items()
            }
            replanning_at = state.get("replanning_at")
            request = ScheduleSolveRequest(
                project_ids=project_ids,
                planning_start=datetime.fromisoformat(_required_string(state, "planning_start")),
                objective_weights=ObjectiveWeights.model_validate(
                    _required_mapping(state, "objective_weights")
                ),
                time_limit_seconds=_required_number(state, "time_limit_seconds"),
                frozen_tasks=[
                    FrozenTaskInput.model_validate(item) for item in state.get("frozen_tasks", [])
                ],
                previous_assignments=[
                    PreviousTaskAssignment.model_validate(item)
                    for item in state.get("previous_assignments", [])
                ],
                replanning_at=(datetime.fromisoformat(replanning_at) if replanning_at else None),
                reassignment_penalty_weight=Decimal(state.get("reassignment_penalty_weight", "0")),
            )
            previous_schedule_id = state.get("previous_schedule_id")
            previous_schedule = (
                self.db.get(Schedule, UUID(previous_schedule_id)) if previous_schedule_id else None
            )
            result = self.scheduler.solve(
                self.db,
                request,
                self.actor,
                matching_runs=matching_runs,
                series_id=previous_schedule.series_id if previous_schedule else None,
            )
            schedule = self.db.get(Schedule, result.schedule_id)
            if schedule is None or schedule.input_snapshot is None:
                raise ApplicationError(
                    "WORKFLOW_SCHEDULE_NOT_PERSISTED",
                    "The scheduling service did not persist its schedule input snapshot.",
                    500,
                )
            return {
                "schedule_id": str(result.schedule_id),
                "schedule_result": result.model_dump(mode="json"),
                "problem_snapshot": schedule.input_snapshot,
            }

        return await self._execute_node(
            state, "scheduling_coordinator", state.get("project_ids", []), operation
        )

    async def validate_schedule(self, state: WorkflowState) -> dict[str, Any]:
        async def operation() -> dict[str, Any]:
            result = ScheduleSolveResponse.model_validate(
                _required_mapping(state, "schedule_result")
            )
            problem = SchedulingProblemSnapshot.model_validate(
                _required_mapping(state, "problem_snapshot")
            )
            proposed = [
                SolverAssignment(
                    task_id=item.task_id,
                    worker_id=item.worker_id,
                    start_seconds=_whole_seconds(
                        item.start_time, problem.planning_start, "assignment start_time"
                    ),
                    end_seconds=_whole_seconds(
                        item.end_time, problem.planning_start, "assignment end_time"
                    ),
                )
                for item in result.assignments
            ]
            validation = validate_schedule(problem, proposed)
            schedule = self.db.get(Schedule, result.schedule_id)
            if schedule is None:
                raise ApplicationError(
                    "WORKFLOW_SCHEDULE_NOT_FOUND",
                    "The schedule disappeared before independent validation.",
                    500,
                )
            previous = {
                "validation_result": schedule.validation_result,
                "status": schedule.status,
            }
            schedule.validation_result = validation.model_dump(mode="json")
            schedule.status = "validated" if validation.valid else "draft"
            updated_result = result.model_copy(
                update={
                    "schedule_status": schedule.status,
                    "validation": validation,
                }
            )
            schedule.result_payload = updated_result.model_dump(mode="json")
            if state.get("replanning_run_id"):
                self._record_replanning_validation(
                    state,
                    schedule,
                    updated_result.model_dump(mode="json"),
                    validation.valid,
                )
            record = AuditLog(
                actor=self.actor,
                action="workflow_schedule_independently_validated",
                entity_type="Schedule",
                entity_id=str(schedule.id),
                previous_value=previous,
                new_value={
                    "valid": validation.valid,
                    "issues": [issue.model_dump(mode="json") for issue in validation.issues],
                },
            )
            self.db.add(record)
            self.db.commit()
            return {
                "validation_result": validation.model_dump(mode="json"),
                "schedule_result": updated_result.model_dump(mode="json"),
            }

        return await self._execute_node(
            state,
            "constraint_validation",
            {
                "schedule_result": state.get("schedule_result"),
                "problem_snapshot": state.get("problem_snapshot"),
            },
            operation,
        )

    async def validate_policy(self, state: WorkflowState) -> dict[str, Any]:
        async def operation() -> dict[str, Any]:
            result = ScheduleSolveResponse.model_validate(
                _required_mapping(state, "schedule_result")
            )
            problem = SchedulingProblemSnapshot.model_validate(
                _required_mapping(state, "problem_snapshot")
            )
            validation = _required_mapping(state, "validation_result")
            violations: list[str] = []
            warnings = [
                "No organization-specific policy configuration exists; only validated "
                "mathematical constraints were checked."
            ]
            if not validation.get("valid", False):
                violations.append("The independent mathematical schedule validation failed.")
            if result.schedule_status not in {"validated"}:
                violations.append(
                    f"Schedule status '{result.schedule_status}' is not eligible for approval."
                )
            if result.solver_status not in {"OPTIMAL", "FEASIBLE"}:
                violations.append(f"Solver status '{result.solver_status}' has no feasible result.")
            expected_tasks = {task.task_id for task in problem.tasks}
            actual_tasks = [item.task_id for item in result.assignments]
            if len(actual_tasks) != len(set(actual_tasks)) or set(actual_tasks) != expected_tasks:
                violations.append(
                    "The assignment list does not contain exactly one assignment per task."
                )
            return {
                "policy_result": {
                    "passed": not violations,
                    "approval_required": True,
                    "violations": violations,
                    "warnings": warnings,
                }
            }

        return await self._execute_node(
            state,
            "policy_validation",
            {
                "schedule_result": state.get("schedule_result"),
                "validation_result": state.get("validation_result"),
            },
            operation,
        )

    async def request_human_approval(self, state: WorkflowState) -> dict[str, Any]:
        workflow_run_id = _required_string(state, "workflow_run_id")
        schedule_id = _required_string(state, "schedule_id")
        policy_result = _required_mapping(state, "policy_result")
        input_value = {
            "workflow_run_id": workflow_run_id,
            "schedule_id": schedule_id,
            "policy_result": policy_result,
        }
        log_entry = self._start_node("human_approval", input_value, uses_model=False)
        try:
            decision = interrupt(
                {
                    "workflow_run_id": workflow_run_id,
                    "schedule_id": schedule_id,
                    "policy_result": policy_result,
                    "actions": ["approve", "reject"],
                }
            )
        except GraphInterrupt:
            self._finish_interrupted(log_entry, state)
            raise

        if not isinstance(decision, dict) or decision.get("decision") not in {
            "approved",
            "rejected",
        }:
            self._finish_failed(
                log_entry,
                state,
                "WORKFLOW_APPROVAL_DECISION_INVALID",
                "The approval decision was invalid.",
            )
            return {
                "error_code": "WORKFLOW_APPROVAL_DECISION_INVALID",
                "error_message": "The approval decision was invalid.",
            }
        approver = decision.get("approver")
        if not isinstance(approver, str) or not approver.strip():
            self._finish_failed(
                log_entry,
                state,
                "WORKFLOW_APPROVER_INVALID",
                "The approval decision must identify an approver.",
            )
            return {
                "error_code": "WORKFLOW_APPROVER_INVALID",
                "error_message": "The approval decision must identify an approver.",
            }
        output = {
            "approval_decision": decision["decision"],
            "approver": approver,
            "approval_comment": decision.get("comment"),
        }
        log_entry.human_decision = output["approval_decision"]
        self._finish_node(log_entry, state, output)
        return output

    async def commit_approval(self, state: WorkflowState) -> dict[str, Any]:
        schedule_id = _required_string(state, "schedule_id")
        approver = _required_string(state, "approver")
        workflow_run_id = _required_string(state, "workflow_run_id")

        async def operation() -> dict[str, Any]:
            schedule = self.db.get(Schedule, UUID(schedule_id))
            if schedule is None:
                raise ApplicationError(
                    "WORKFLOW_SCHEDULE_NOT_FOUND", "The schedule was not found.", 404
                )
            if schedule.status != "validated":
                raise DomainValidationError(
                    "WORKFLOW_SCHEDULE_NOT_APPROVABLE",
                    "Only an independently validated schedule can be approved.",
                    {"status": schedule.status},
                )
            previous_schedule = None
            previous_schedule_id = state.get("previous_schedule_id")
            if previous_schedule_id:
                previous_schedule = self.db.scalar(
                    select(Schedule)
                    .where(Schedule.id == UUID(previous_schedule_id))
                    .with_for_update()
                )
                if previous_schedule is None or previous_schedule.status not in {
                    "approved",
                    "published",
                }:
                    raise DomainValidationError(
                        "REPLANNING_BASE_SCHEDULE_STALE",
                        "The approved schedule being replaced is no longer current.",
                    )
            previous = {
                "status": schedule.status,
                "approved_by": schedule.approved_by,
                "approved_at": schedule.approved_at.isoformat() if schedule.approved_at else None,
            }
            now = datetime.now(UTC)
            schedule.status = "approved"
            schedule.approved_by = approver
            schedule.approved_at = now
            if previous_schedule is not None:
                previous_schedule.status = "superseded"
                previous_schedule.superseded_by_schedule_id = schedule.id
            run = self._get_run()
            run.status = "approved"
            run.human_decision = "approved"
            run.decided_by = approver
            run.decided_at = now
            run.state_json = {
                **run.state_json,
                "status": "approved",
                "human_decision": "approved",
                "approver": approver,
                "approval_comment": state.get("approval_comment"),
            }
            replanning_run_id = state.get("replanning_run_id")
            if replanning_run_id:
                replanning_run = self.db.get(ReplanningRun, UUID(replanning_run_id))
                if replanning_run is not None:
                    replanning_run.status = "approved"
                    replanning_run.approval_status = "approved"
            for event_id in state.get("replanning_event_ids", []):
                event_record = self.db.get(ScheduleEvent, UUID(event_id))
                if event_record is not None:
                    event_record.processing_status = "approved"
                    event_record.processing_result = {
                        **(event_record.processing_result or {}),
                        "approval_status": "approved",
                        "approver": approver,
                    }
            assignments = list(
                self.db.scalars(select(Assignment).where(Assignment.schedule_id == schedule.id))
            )
            for assignment in assignments:
                assignment.assignment_status = "scheduled"
            record_audit(
                self.db,
                approver,
                "workflow_schedule_approved",
                schedule,
                previous_value=previous,
                new_value={
                    "status": "approved",
                    "approved_by": approver,
                    "approved_at": now.isoformat(),
                    "workflow_run_id": workflow_run_id,
                },
                snapshot_current=False,
            )
            self.db.commit()
            return {
                "status": "approved",
                "human_decision": "approved",
                "decided_by": approver,
                "decided_at": now.isoformat(),
            }

        return await self._execute_node(state, "commit_approved_schedule", schedule_id, operation)

    async def record_rejection(self, state: WorkflowState) -> dict[str, Any]:
        schedule_id = _required_string(state, "schedule_id")
        approver = _required_string(state, "approver")
        workflow_run_id = _required_string(state, "workflow_run_id")

        async def operation() -> dict[str, Any]:
            schedule = self.db.get(Schedule, UUID(schedule_id))
            if schedule is None:
                raise ApplicationError(
                    "WORKFLOW_SCHEDULE_NOT_FOUND", "The schedule was not found.", 404
                )
            if schedule.status != "validated":
                raise DomainValidationError(
                    "WORKFLOW_SCHEDULE_NOT_REJECTABLE",
                    "Only the proposed validated schedule may be rejected.",
                    {"status": schedule.status},
                )
            previous = {"status": schedule.status}
            schedule.status = "rejected"
            now = datetime.now(UTC)
            run = self._get_run()
            run.status = "rejected"
            run.human_decision = "rejected"
            run.decided_by = approver
            run.decided_at = now
            run.state_json = {
                **run.state_json,
                "status": "rejected",
                "human_decision": "rejected",
                "approver": approver,
                "approval_comment": state.get("approval_comment"),
            }
            replanning_run_id = state.get("replanning_run_id")
            if replanning_run_id:
                replanning_run = self.db.get(ReplanningRun, UUID(replanning_run_id))
                if replanning_run is not None:
                    replanning_run.status = "rejected"
                    replanning_run.approval_status = "rejected"
            for event_id in state.get("replanning_event_ids", []):
                event_record = self.db.get(ScheduleEvent, UUID(event_id))
                if event_record is not None:
                    event_record.processing_status = "rejected"
                    event_record.processing_result = {
                        **(event_record.processing_result or {}),
                        "approval_status": "rejected",
                        "approver": approver,
                        "comment": state.get("approval_comment"),
                    }
            record_audit(
                self.db,
                approver,
                "workflow_schedule_rejected",
                schedule,
                previous_value=previous,
                new_value={
                    "status": "rejected",
                    "decided_by": approver,
                    "comment": state.get("approval_comment"),
                    "workflow_run_id": workflow_run_id,
                },
                snapshot_current=False,
            )
            self.db.commit()
            return {
                "status": "rejected",
                "human_decision": "rejected",
                "decided_by": approver,
                "decided_at": now.isoformat(),
            }

        return await self._execute_node(state, "record_schedule_rejection", schedule_id, operation)

    async def monitoring_handoff(self, state: WorkflowState) -> dict[str, Any]:
        return await self._execute_node(
            state,
            "monitoring_handoff",
            {"schedule_id": state.get("schedule_id")},
            {
                "status": "completed",
                "monitoring_status": "execution_event_processing_enabled",
            },
        )

    async def resolve_conflict(self, state: WorkflowState) -> dict[str, Any]:
        async def operation() -> dict[str, Any]:
            replanning_run_id = state.get("replanning_run_id")
            if replanning_run_id:
                replanning_run = self.db.get(ReplanningRun, UUID(replanning_run_id))
                if replanning_run is not None:
                    schedule_result = state.get("schedule_result")
                    if isinstance(schedule_result, dict) and schedule_result.get("schedule_id"):
                        replanning_run.new_schedule_id = UUID(schedule_result["schedule_id"])
                    replanning_run.status = "needs_intervention"
                    replanning_run.approval_status = "not_eligible"
                    replanning_run.validation_status = False
                    replanning_run.error_message = state.get("error_message")
                    replanning_run.replanning_latency_ms = None
            context = {
                "error_code": state.get("error_code"),
                "error_message": state.get("error_message"),
                "error_details": state.get("error_details"),
                "ineligible_task_ids": state.get("ineligible_task_ids", []),
                "schedule_result": state.get("schedule_result"),
                "validation_result": state.get("validation_result"),
                "policy_result": state.get("policy_result"),
            }
            prompt = (
                "Explain this workforce scheduling conflict for a human manager. "
                "Do not create or alter assignments, invent new times, or bypass constraints. "
                "Summarize the known evidence and the specific human action needed. "
                "If evidence is insufficient, say so plainly.\n\n"
                + json.dumps(context, sort_keys=True, default=str)[:12_000]
            )
            explanation_error: str | None = None
            try:
                explanation = await self.provider.generate_text(prompt)
            except Exception as exc:
                logger.warning("Conflict explanation provider failed: %s", type(exc).__name__)
                explanation_error = type(exc).__name__
                explanation = (
                    "Automatic conflict explanation was unavailable. Review the recorded "
                    "solver, validation, and eligibility details and intervene manually."
                )
            return {
                "conflict_explanation": explanation[:8_000],
                "conflict_explanation_error": explanation_error,
                "manager_intervention_required": True,
                "status": "needs_intervention",
            }

        return await self._execute_node(
            state,
            "conflict_resolution",
            {
                "error_code": state.get("error_code"),
                "error_message": state.get("error_message"),
                "ineligible_task_ids": state.get("ineligible_task_ids", []),
                "schedule_result": state.get("schedule_result"),
                "validation_result": state.get("validation_result"),
                "policy_result": state.get("policy_result"),
            },
            operation,
            uses_model=True,
        )

    def _record_replanning_validation(
        self,
        state: WorkflowState,
        new_schedule: Schedule,
        new_result: dict[str, Any],
        valid: bool,
    ) -> None:
        run_id = state.get("replanning_run_id")
        if not run_id:
            return
        replanning_run = self.db.get(ReplanningRun, UUID(run_id))
        previous_schedule_id = state.get("previous_schedule_id")
        previous_schedule = (
            self.db.get(Schedule, UUID(previous_schedule_id)) if previous_schedule_id else None
        )
        if replanning_run is None or previous_schedule is None:
            raise ApplicationError(
                "REPLANNING_RECORD_MISSING",
                "The replanning history or base schedule is unavailable.",
                500,
            )
        old_result = previous_schedule.result_payload or {}
        old_assignments = {item["task_id"]: item for item in old_result.get("assignments", [])}
        new_assignments = {item["task_id"]: item for item in new_result.get("assignments", [])}
        task_ids = set(old_assignments) | set(new_assignments)
        assignment_changes = []
        start_time_changes = []
        for task_id in sorted(task_ids):
            before = old_assignments.get(task_id)
            after = new_assignments.get(task_id)
            before_worker = before.get("worker_id") if before else None
            after_worker = after.get("worker_id") if after else None
            before_start = before.get("start_time") if before else None
            after_start = after.get("start_time") if after else None
            if before_worker != after_worker:
                assignment_changes.append(
                    {
                        "task_id": task_id,
                        "previous_worker_id": before_worker,
                        "new_worker_id": after_worker,
                    }
                )
            if _timestamps_differ(before_start, after_start):
                start_time_changes.append(
                    {
                        "task_id": task_id,
                        "previous_start_time": before_start,
                        "new_start_time": after_start,
                    }
                )
        affected = set(state.get("replanning_affected_task_ids", []))
        affected.update(item["task_id"] for item in assignment_changes)
        affected.update(item["task_id"] for item in start_time_changes)
        replanning_run.affected_task_ids = sorted(affected)
        replanning_run.unaffected_task_ids = sorted(task_ids - affected)
        replanning_run.assignment_changes = assignment_changes
        replanning_run.start_time_changes = start_time_changes
        replanning_run.previous_schedule_id = previous_schedule.id
        replanning_run.new_schedule_id = new_schedule.id
        replanning_run.objective_before = previous_schedule.objective_value
        replanning_run.objective_after = new_schedule.objective_value
        if (
            previous_schedule.objective_value is not None
            and new_schedule.objective_value is not None
        ):
            replanning_run.objective_change = (
                new_schedule.objective_value - previous_schedule.objective_value
            )
        replanning_run.validation_status = valid
        replanning_run.status = "awaiting_approval" if valid else "needs_intervention"
        replanning_run.approval_status = "pending" if valid else "not_eligible"
        replanning_run.replanning_latency_ms = max(
            0,
            int((datetime.now(UTC) - replanning_run.created_at).total_seconds() * 1000),
        )

    async def _execute_node(
        self,
        state: WorkflowState,
        node_name: str,
        input_value: Any,
        operation: dict[str, Any] | Callable[[], Awaitable[dict[str, Any]]],
        uses_model: bool = False,
    ) -> dict[str, Any]:
        log_entry = self._start_node(node_name, input_value, uses_model)
        try:
            output = await operation() if callable(operation) else operation
        except ApplicationError as exc:
            self.db.rollback()
            self._finish_failed(log_entry, state, exc.code, exc.message, exc.details)
            return {
                "error_code": exc.code,
                "error_message": exc.message,
                "error_details": exc.details,
            }
        except Exception as exc:
            logger.exception("Workflow node %s failed", node_name)
            self.db.rollback()
            message = f"An internal error occurred in workflow node '{node_name}'."
            self._finish_failed(
                log_entry,
                state,
                "WORKFLOW_NODE_FAILED",
                message,
                {"exception_type": type(exc).__name__},
            )
            return {
                "error_code": "WORKFLOW_NODE_FAILED",
                "error_message": message,
                "error_details": {"exception_type": type(exc).__name__},
            }
        self._finish_node(log_entry, state, output)
        return output

    def _start_node(self, node_name: str, input_value: Any, uses_model: bool) -> WorkflowNodeLog:
        run = self._get_run()
        sequence = (
            self.db.scalar(
                select(func.max(WorkflowNodeLog.sequence)).where(
                    WorkflowNodeLog.workflow_run_id == run.id
                )
            )
            or 0
        ) + 1
        entry = WorkflowNodeLog(
            workflow_run_id=run.id,
            sequence=sequence,
            node_name=node_name,
            model_provider=self.provider.get_provider_name() if uses_model else None,
            model_name=self.provider.get_model_name() if uses_model else None,
            input_reference=_reference(input_value),
            status="running",
            started_at=datetime.now(UTC),
        )
        run.status = "running"
        run.current_node = node_name
        self.db.add(entry)
        self.db.commit()
        return entry

    def _finish_node(
        self, entry: WorkflowNodeLog, state: WorkflowState, output: dict[str, Any]
    ) -> None:
        entry.status = "succeeded"
        entry.output_reference = _reference(output)
        entry.completed_at = datetime.now(UTC)
        self._update_run(state, output)
        run = self._get_run()
        run.current_node = entry.node_name
        self.db.commit()

    def _finish_interrupted(self, entry: WorkflowNodeLog, state: WorkflowState) -> None:
        entry.status = "interrupted"
        entry.completed_at = datetime.now(UTC)
        run = self._get_run()
        run.status = "awaiting_approval"
        run.current_node = "human_approval"
        run.state_json = {**run.state_json, **dict(state)}
        run.state_json["status"] = "awaiting_approval"
        run.state_json["current_node"] = "human_approval"
        self.db.commit()

    def _finish_failed(
        self,
        entry: WorkflowNodeLog,
        state: WorkflowState,
        error_code: str,
        message: str,
        details: Any = None,
    ) -> None:
        entry.status = "failed"
        entry.error_message = message
        entry.output_reference = _reference(
            {"error_code": error_code, "message": message, "details": details}
        )
        entry.completed_at = datetime.now(UTC)
        self._update_run(
            state,
            {
                "error_code": error_code,
                "error_message": message,
                "error_details": details,
            },
        )
        run = self._get_run()
        run.current_node = entry.node_name
        self.db.commit()

    def _update_run(self, state: WorkflowState, output: dict[str, Any]) -> None:
        run = self._get_run()
        merged_state = {**run.state_json, **dict(state), **output}
        run.state_json = merged_state
        run.status = output.get("status", state.get("status", "running"))
        run.current_node = state.get("current_node")
        if output.get("project_id"):
            run.project_id = UUID(output["project_id"])
        if output.get("schedule_id"):
            run.schedule_id = UUID(output["schedule_id"])
        if output.get("human_decision"):
            run.human_decision = output["human_decision"]
            run.decided_by = output.get("decided_by")
            decided_at = output.get("decided_at")
            run.decided_at = datetime.fromisoformat(decided_at) if decided_at else datetime.now(UTC)
        if run.status in TERMINAL_STATUSES:
            run.completed_at = datetime.now(UTC)
        if output.get("error_message"):
            run.error_message = output["error_message"]

    def _get_run(self) -> WorkflowRun:
        run = self.db.get(WorkflowRun, self.workflow_run_id)
        if run is None:
            raise RuntimeError(f"Workflow run '{self.workflow_run_id}' no longer exists.")
        return run


def _reference(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _timestamps_differ(before: str | None, after: str | None) -> bool:
    if before is None or after is None:
        return before != after
    return datetime.fromisoformat(before) != datetime.fromisoformat(after)


def _contains_cycle(message: str, details: Any) -> bool:
    if "cycle" in message.casefold():
        return True
    if isinstance(details, dict):
        return any(_contains_cycle(str(value), value) for value in details.values())
    if isinstance(details, list):
        return any(_contains_cycle(str(value), value) for value in details)
    return isinstance(details, str) and "cycle" in details.casefold()


def _required_string(
    state: WorkflowState,
    key: Literal[
        "workflow_run_id",
        "project_description_reference",
        "planning_start",
        "schedule_id",
        "approver",
    ],
) -> str:
    value = state.get(key)
    if not isinstance(value, str):
        raise DomainValidationError(
            "WORKFLOW_STATE_INVALID", f"Required workflow state field '{key}' is missing."
        )
    return value


def _required_mapping(
    state: WorkflowState,
    key: Literal[
        "parsed_graph",
        "objective_weights",
        "schedule_result",
        "problem_snapshot",
        "validation_result",
        "policy_result",
    ],
) -> dict[str, Any]:
    value = state.get(key)
    if not isinstance(value, dict):
        raise DomainValidationError(
            "WORKFLOW_STATE_INVALID", f"Required workflow state field '{key}' is missing."
        )
    return value


def _required_string_list(state: WorkflowState, key: Literal["project_ids"]) -> list[str]:
    value = state.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise DomainValidationError(
            "WORKFLOW_STATE_INVALID", f"Required workflow state field '{key}' is invalid."
        )
    return value


def _required_number(state: WorkflowState, key: Literal["time_limit_seconds"]) -> float:
    value = state.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DomainValidationError(
            "WORKFLOW_STATE_INVALID", f"Required workflow state field '{key}' is invalid."
        )
    return float(value)
