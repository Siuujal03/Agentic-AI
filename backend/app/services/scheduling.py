from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import ApplicationError, ConflictError, DomainValidationError, NotFoundError
from app.models import (
    Project,
    Schedule,
    Task,
    TaskDependency,
    Worker,
)
from app.scheduling.optimizer import (
    ScheduleOptimizer,
    SolverAssignment,
    SolverUnavailableError,
)
from app.scheduling.validator import validate_schedule
from app.schemas.matching import MatchingRunResponse
from app.schemas.planning import ProposedAssignment
from app.schemas.scheduling import (
    FrozenTaskFix,
    ObjectiveBreakdown,
    PreviousTaskAssignment,
    ProblemProject,
    ProblemTask,
    ProblemWorker,
    ScheduledAssignment,
    ScheduleSolveRequest,
    ScheduleSolveResponse,
    ScheduleValidationResult,
    SchedulingProblemSnapshot,
)
from app.services.audit import record_audit
from app.services.matching import MatchingService, matching_service
from app.services.schedules import ScheduleService, schedule_service


def _whole_seconds(value: datetime, origin: datetime, field_name: str) -> int:
    delta = value.astimezone(UTC) - origin.astimezone(UTC)
    if delta.microseconds:
        raise DomainValidationError(
            "SCHEDULE_TIME_RESOLUTION_INVALID",
            f"{field_name} must be aligned to the one-second scheduling resolution.",
        )
    return delta.days * 86400 + delta.seconds


def _hours_to_seconds(value: Decimal, field_name: str) -> int:
    seconds = value * Decimal(3600)
    if seconds != seconds.to_integral_value():
        raise DomainValidationError(
            "SCHEDULE_TIME_UNIT_INVALID",
            f"{field_name} in hours must convert to a whole number of seconds.",
        )
    return int(seconds)


def _portfolio_series_id(project_ids: list[UUID]) -> UUID:
    portfolio_key = ",".join(sorted(map(str, project_ids)))
    return uuid5(NAMESPACE_URL, f"agentic-workforce-schedule:{portfolio_key}")


class SchedulingService:
    def __init__(
        self,
        optimizer: ScheduleOptimizer | None = None,
        matcher: MatchingService | None = None,
        schedules: ScheduleService | None = None,
    ) -> None:
        self.optimizer = optimizer or ScheduleOptimizer()
        self.matcher = matcher or matching_service
        self.schedules = schedules or schedule_service

    def solve(
        self,
        db: Session,
        request: ScheduleSolveRequest,
        actor: str,
        matching_runs: Mapping[UUID, MatchingRunResponse] | None = None,
        series_id: UUID | None = None,
    ) -> ScheduleSolveResponse:
        problem = self._prepare_problem(db, request, matching_runs)
        try:
            solver_result = self.optimizer.solve(problem, request.time_limit_seconds)
        except SolverUnavailableError as exc:
            raise ApplicationError("SCHEDULER_UNAVAILABLE", str(exc), 503) from exc

        validation: ScheduleValidationResult | None = None
        assignments: list[ScheduledAssignment] = []
        project_metrics = []
        worker_workloads = []
        objective_breakdown: ObjectiveBreakdown | None = None
        objective_value: float | None = None
        schedule_status = "infeasible"
        infeasibility_explanation = solver_result.explanation
        if solver_result.status in {"OPTIMAL", "FEASIBLE"}:
            validation = validate_schedule(problem, list(solver_result.assignments))
            objective_breakdown = validation.objective_breakdown
            project_metrics = validation.project_metrics
            worker_workloads = validation.worker_workloads
            objective_value = objective_breakdown.total if objective_breakdown else None
            assignments = self._scheduled_assignments(problem, solver_result.assignments)
            schedule_status = "validated" if validation.valid else "draft"
            if not validation.valid:
                infeasibility_explanation = (
                    "The solver returned a candidate that failed independent validation: "
                    + "; ".join(issue.message for issue in validation.issues)
                )
        elif solver_result.status not in {"INFEASIBLE"}:
            schedule_status = "draft"

        schedule_id = uuid4()
        created_at = datetime.now(UTC)
        portfolio_makespan = (
            validation.portfolio_makespan_seconds if validation is not None else None
        )
        completion_time = (
            problem.planning_start + timedelta(seconds=portfolio_makespan)
            if portfolio_makespan is not None
            else None
        )
        response = ScheduleSolveResponse(
            schedule_id=schedule_id,
            created_at=created_at,
            schedule_status=schedule_status,
            solver_status=solver_result.status,
            solver_name=solver_result.solver_name,
            solver_version=solver_result.solver_version,
            solver_wall_time_ms=solver_result.wall_time_ms,
            solver_time_limit_seconds=request.time_limit_seconds,
            objective_formulation=problem.objective_formulation,
            objective_weights=problem.objective_weights,
            reassignment_penalty_weight=problem.reassignment_penalty_weight,
            planning_start=problem.planning_start,
            objective_value=objective_value,
            objective_breakdown=objective_breakdown,
            assignments=assignments,
            project_metrics=project_metrics,
            worker_workloads=worker_workloads,
            portfolio_makespan_seconds=portfolio_makespan,
            portfolio_completion_time=completion_time,
            validation=validation,
            infeasibility_explanation=infeasibility_explanation,
        )
        self.schedules.create_schedule_with_assignments(
            db,
            project_ids=request.project_ids,
            assignments=[
                ProposedAssignment(
                    task_id=item.task_id,
                    worker_id=item.worker_id,
                    start_time=item.start_time,
                    end_time=item.end_time,
                )
                for item in assignments
            ],
            actor=actor,
            series_id=series_id or _portfolio_series_id(request.project_ids),
            objective_value=(
                Decimal(str(objective_value)) if objective_value is not None else None
            ),
            schedule_id=schedule_id,
            created_at=created_at,
            status=schedule_status,
            objective_formulation=problem.objective_formulation,
            objective_weights=problem.objective_weights.model_dump(mode="json"),
            solver_status=solver_result.status,
            solver_name=solver_result.solver_name,
            solver_version=solver_result.solver_version,
            solver_wall_time_ms=solver_result.wall_time_ms,
            objective_breakdown=(
                objective_breakdown.model_dump(mode="json")
                if objective_breakdown is not None
                else None
            ),
            validation_result=(
                validation.model_dump(mode="json") if validation is not None else None
            ),
            infeasibility_explanation=infeasibility_explanation,
            input_snapshot=problem.model_dump(mode="json"),
            solver_configuration={
                "time_limit_seconds": request.time_limit_seconds,
                "solver_name": solver_result.solver_name,
                "solver_version": solver_result.solver_version,
                "time_unit": "hours",
                "time_resolution_seconds": 1,
                "objective_formulation": problem.objective_formulation,
                "reassignment_penalty_weight": str(problem.reassignment_penalty_weight),
                "cosine_transform": problem.cosine_transform,
            },
            result_payload=response.model_dump(mode="json"),
        )
        return response

    def get_result(self, db: Session, schedule_id: UUID) -> ScheduleSolveResponse:
        schedule = db.get(Schedule, schedule_id)
        if schedule is None:
            raise NotFoundError("Schedule", schedule_id)
        if schedule.result_payload is None:
            raise NotFoundError("Scheduling result", schedule_id)
        return ScheduleSolveResponse.model_validate(schedule.result_payload)

    def validate_stored(self, db: Session, schedule_id: UUID, actor: str) -> ScheduleSolveResponse:
        schedule = db.get(Schedule, schedule_id)
        if schedule is None:
            raise NotFoundError("Schedule", schedule_id)
        if schedule.input_snapshot is None or schedule.result_payload is None:
            raise NotFoundError("Scheduling result", schedule_id)
        response = ScheduleSolveResponse.model_validate(schedule.result_payload)
        if response.solver_status not in {"OPTIMAL", "FEASIBLE"}:
            raise ConflictError("This schedule has no solver incumbent to validate.")
        problem = SchedulingProblemSnapshot.model_validate(schedule.input_snapshot)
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
            for item in response.assignments
        ]
        validation = validate_schedule(problem, proposed)
        previous = {
            "status": schedule.status,
            "validation_result": schedule.validation_result,
        }
        response = response.model_copy(
            update={
                "schedule_status": (response.schedule_status if validation.valid else "draft"),
                "validation": validation,
            }
        )
        record_audit(
            db,
            actor,
            "schedule_revalidated",
            schedule,
            previous_value=previous,
            new_value={
                "valid": validation.valid,
                "issues": [issue.model_dump(mode="json") for issue in validation.issues],
                "checked_constraints": validation.checked_constraints,
            },
            snapshot_current=False,
        )
        db.commit()
        return response

    def _prepare_problem(
        self,
        db: Session,
        request: ScheduleSolveRequest,
        matching_runs: Mapping[UUID, MatchingRunResponse] | None = None,
    ) -> SchedulingProblemSnapshot:
        origin = request.planning_start.astimezone(UTC)
        projects = list(
            db.scalars(
                select(Project).where(Project.id.in_(request.project_ids)).order_by(Project.id)
            )
        )
        project_by_id = {project.id: project for project in projects}
        missing_projects = set(request.project_ids) - set(project_by_id)
        if missing_projects:
            raise NotFoundError("Project", sorted(map(str, missing_projects)))
        if any(project.status in {"cancelled", "completed"} for project in projects):
            raise DomainValidationError(
                "SCHEDULE_PROJECT_STATUS_INVALID",
                "Cancelled or completed projects cannot be scheduled.",
            )
        missing_deadlines = [str(project.id) for project in projects if project.deadline is None]
        if missing_deadlines:
            raise DomainValidationError(
                "SCHEDULE_DEADLINE_REQUIRED",
                "Every scheduled project must have an explicit deadline.",
                {"project_ids": missing_deadlines},
            )

        tasks = list(
            db.scalars(
                select(Task)
                .options(selectinload(Task.skill_requirements))
                .where(Task.project_id.in_(request.project_ids))
                .order_by(Task.id)
            ).unique()
        )
        active_tasks = [task for task in tasks if task.status != "cancelled"]
        active_task_by_id = {task.id: task for task in active_tasks}
        frozen_request = {item.task_id: item for item in request.frozen_tasks}
        missing_frozen = [
            task
            for task in active_tasks
            if task.status in {"completed", "in_progress"} and task.id not in frozen_request
        ]
        if missing_frozen:
            raise DomainValidationError(
                "SCHEDULE_FROZEN_TASKS_REQUIRED",
                "Completed and in-progress tasks require explicit actual-value snapshots.",
                {"task_ids": [str(task.id) for task in missing_frozen]},
            )
        for task_id, frozen in frozen_request.items():
            task = active_task_by_id.get(task_id)
            expected_status = (
                "completed" if task is not None and task.status == "completed" else "active"
            )
            if task is None or task.status not in {"completed", "in_progress"}:
                raise DomainValidationError(
                    "SCHEDULE_FROZEN_TASK_INVALID",
                    "Only completed or in-progress tasks may be frozen.",
                    {"task_id": str(task_id)},
                )
            if frozen.status != expected_status:
                raise DomainValidationError(
                    "SCHEDULE_FROZEN_TASK_INVALID",
                    "Frozen status must match the task's current completed/active state.",
                    {"task_id": str(task_id)},
                )

        cancelled_task_ids = {task.id for task in tasks if task.status == "cancelled"}
        edges = list(
            db.scalars(
                select(TaskDependency).where(
                    TaskDependency.successor_task_id.in_(active_task_by_id)
                )
            )
        )
        predecessor_ids: dict[UUID, list[UUID]] = {task.id: [] for task in active_tasks}
        for edge in edges:
            predecessor = db.get(Task, edge.predecessor_task_id)
            if edge.predecessor_task_id in cancelled_task_ids:
                raise DomainValidationError(
                    "SCHEDULE_CANCELLED_PREDECESSOR",
                    "A scheduled task cannot depend on a cancelled task.",
                    {"task_id": str(edge.successor_task_id)},
                )
            if edge.predecessor_task_id not in active_task_by_id:
                raise DomainValidationError(
                    "SCHEDULE_PREDECESSOR_PROJECT_REQUIRED",
                    "Include every predecessor's project in the shared schedule solve.",
                    {
                        "task_id": str(edge.successor_task_id),
                        "predecessor_task_id": str(edge.predecessor_task_id),
                        "predecessor_project_id": (
                            str(predecessor.project_id) if predecessor is not None else None
                        ),
                    },
                )
            predecessor_ids[edge.successor_task_id].append(edge.predecessor_task_id)

        workers = list(
            db.scalars(
                select(Worker)
                .options(
                    selectinload(Worker.skills),
                    selectinload(Worker.availability),
                )
                .order_by(Worker.id)
            ).unique()
        )
        worker_by_id = {worker.id: worker for worker in workers}
        for frozen in request.frozen_tasks:
            if frozen.worker_id not in worker_by_id:
                raise DomainValidationError(
                    "SCHEDULE_FROZEN_WORKER_INVALID",
                    "Frozen tasks must reference an existing worker.",
                    {"worker_id": str(frozen.worker_id)},
                )
        for previous in request.previous_assignments:
            if previous.task_id not in active_task_by_id:
                raise DomainValidationError(
                    "SCHEDULE_PREVIOUS_TASK_INVALID",
                    "Previous assignments must reference scheduled tasks.",
                    {"task_id": str(previous.task_id)},
                )
            if previous.worker_id not in worker_by_id:
                raise DomainValidationError(
                    "SCHEDULE_PREVIOUS_WORKER_INVALID",
                    "Previous assignments must reference existing workers.",
                    {"worker_id": str(previous.worker_id)},
                )

        problem_projects = [
            ProblemProject(
                project_id=project.id,
                deadline_seconds=_whole_seconds(project.deadline, origin, "project deadline"),
            )
            for project in projects
        ]
        problem_workers = []
        for worker in workers:
            availability = []
            if worker.availability_status != "unavailable":
                available_windows = []
                unavailable_windows = []
                for interval in worker.availability:
                    start = _whole_seconds(interval.start_time, origin, "availability start_time")
                    end = _whole_seconds(interval.end_time, origin, "availability end_time")
                    if end <= 0:
                        continue
                    window = (max(0, start), end)
                    if interval.availability_type == "available":
                        available_windows.append(window)
                    elif interval.availability_type in {"unavailable", "leave"}:
                        unavailable_windows.append(window)
                for window_start, window_end in sorted(available_windows):
                    remaining = [(window_start, window_end)]
                    for blocked_start, blocked_end in sorted(unavailable_windows):
                        split = []
                        for start, end in remaining:
                            if blocked_end <= start or blocked_start >= end:
                                split.append((start, end))
                                continue
                            if start < blocked_start:
                                split.append((start, blocked_start))
                            if blocked_end < end:
                                split.append((blocked_end, end))
                        remaining = split
                    availability.extend(
                        {"start_seconds": start, "end_seconds": end}
                        for start, end in remaining
                        if start < end
                    )
            problem_workers.append(
                ProblemWorker(
                    worker_id=worker.id,
                    capacity_seconds=_hours_to_seconds(worker.capacity, "worker capacity"),
                    skill_levels={
                        association.skill_id: association.proficiency_level
                        for association in worker.skills
                    },
                    availability=availability,
                )
            )

        problem_tasks = []
        for task in active_tasks:
            release = (
                max(0, _whole_seconds(task.release_time, origin, "task release_time"))
                if task.release_time is not None
                else 0
            )
            if request.replanning_at is not None and task.id not in frozen_request:
                release = max(
                    release,
                    _whole_seconds(request.replanning_at, origin, "replanning_at"),
                )
            problem_tasks.append(
                ProblemTask(
                    task_id=task.id,
                    project_id=task.project_id,
                    duration_seconds=_hours_to_seconds(task.duration, "task duration"),
                    release_seconds=release,
                    required_skill_levels={
                        requirement.skill_id: requirement.proficiency_level
                        for requirement in task.skill_requirements
                    },
                    predecessor_task_ids=sorted(predecessor_ids[task.id], key=str),
                    compatibility_q={},
                )
            )

        matching_by_project = dict(matching_runs or {})
        if matching_runs is None and workers and active_tasks:
            projects_with_tasks = {task.project_id for task in active_tasks}
            for project_id in request.project_ids:
                if project_id in projects_with_tasks:
                    matching_by_project[project_id] = self.matcher.run(db, project_id)
        for task in problem_tasks:
            raw_scores = self._matching_scores(
                matching_by_project.get(task.project_id), task.task_id, workers
            )
            task.compatibility_q = {
                worker_id: (0.0 if raw_score is None else min(1.0, max(0.0, (raw_score + 1) / 2)))
                for worker_id, raw_score in raw_scores.items()
            }

        frozen_fixes = []
        for item in request.frozen_tasks:
            start_seconds = _whole_seconds(
                item.actual_start_time, origin, "frozen actual_start_time"
            )
            if start_seconds < 0:
                raise DomainValidationError(
                    "SCHEDULE_FROZEN_START_BEFORE_ORIGIN",
                    "planning_start must not be later than a frozen task's actual start.",
                    {"task_id": str(item.task_id)},
                )
            frozen_fixes.append(
                FrozenTaskFix(
                    task_id=item.task_id,
                    worker_id=item.worker_id,
                    status=item.status,
                    start_seconds=start_seconds,
                )
            )
        return SchedulingProblemSnapshot(
            planning_start=origin,
            objective_weights=request.objective_weights,
            projects=problem_projects,
            tasks=problem_tasks,
            workers=problem_workers,
            frozen_tasks=frozen_fixes,
            previous_assignments=[
                PreviousTaskAssignment.model_validate(item.model_dump())
                for item in request.previous_assignments
            ],
            replanning_at=request.replanning_at,
            reassignment_penalty_weight=request.reassignment_penalty_weight,
            objective_formulation=(
                "paper_eq20_v1_with_reassignment_penalty_v1"
                if request.reassignment_penalty_weight > 0
                else "paper_eq20_v1"
            ),
        )

    @staticmethod
    def _matching_scores(
        matching: MatchingRunResponse | None,
        task_id: UUID,
        workers: list[Worker],
    ) -> dict[UUID, float | None]:
        if not workers:
            return {}
        if matching is None or task_id not in matching.task_ids:
            raise DomainValidationError(
                "SCHEDULE_MATCHING_RESULTS_MISSING",
                "A current skill matching result is required for every scheduled task.",
                {"task_id": str(task_id)},
            )
        task_index = matching.task_ids.index(task_id)
        worker_indexes = {worker_id: index for index, worker_id in enumerate(matching.worker_ids)}
        if set(worker_indexes) != {worker.id for worker in workers}:
            raise DomainValidationError(
                "SCHEDULE_MATCHING_WORKFORCE_STALE",
                "Matching results do not cover the current workforce; rerun matching.",
            )
        return {
            worker.id: matching.compatibility_matrix[task_index][worker_indexes[worker.id]]
            for worker in workers
        }

    @staticmethod
    def _scheduled_assignments(
        problem: SchedulingProblemSnapshot,
        assignments: tuple[SolverAssignment, ...],
    ) -> list[ScheduledAssignment]:
        task_projects = {task.task_id: task.project_id for task in problem.tasks}
        return [
            ScheduledAssignment(
                task_id=assignment.task_id,
                project_id=task_projects[assignment.task_id],
                worker_id=assignment.worker_id,
                start_time=problem.planning_start + timedelta(seconds=assignment.start_seconds),
                end_time=problem.planning_start + timedelta(seconds=assignment.end_seconds),
                duration_seconds=assignment.end_seconds - assignment.start_seconds,
            )
            for assignment in assignments
        ]

    def validate_stored_result(
        self, db: Session, schedule_id: UUID, actor: str
    ) -> ScheduleSolveResponse:
        return self.validate_stored(db, schedule_id, actor)


scheduling_service = SchedulingService()
