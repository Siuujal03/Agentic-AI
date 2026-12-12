from __future__ import annotations

import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from pydantic import TypeAdapter
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.errors import ApplicationError, ConflictError, DomainValidationError, NotFoundError
from app.db.base import Base
from app.models import (
    Project,
    ReplanningRun,
    Schedule,
    ScheduleEvent,
    ScheduleProject,
    Skill,
    Task,
    TaskDependency,
    TaskSkillRequirement,
    Worker,
    WorkerAvailability,
    WorkerSkill,
)
from app.schemas.events import EventInput, ReplanningRunRead, ReplanningTriggerRequest
from app.schemas.matching import MatchingRunResponse
from app.schemas.scheduling import (
    FrozenTaskInput,
    ObjectiveWeights,
    PreviousTaskAssignment,
    ScheduleSolveRequest,
)
from app.services.audit import record_audit
from app.services.event_mutations import apply_event_mutation
from app.services.matching import MatchingService
from app.services.scheduling import SchedulingService
from app.services.workflows import WorkflowService

_EVENT_ADAPTER = TypeAdapter(EventInput)
_SCENARIO_COPY_MODELS = (
    Project,
    Worker,
    Skill,
    Task,
    WorkerSkill,
    WorkerAvailability,
    TaskSkillRequirement,
    TaskDependency,
)


class ReplanningService:
    def __init__(self, workflow_service: WorkflowService) -> None:
        self.workflow_service = workflow_service
        self.matcher = workflow_service.matcher
        self.scheduler = workflow_service.scheduler

    async def trigger(
        self,
        db: Session,
        request: ReplanningTriggerRequest,
        actor: str,
        *,
        started_ns: int | None = None,
    ) -> ReplanningRunRead:
        events = list(
            db.scalars(
                select(ScheduleEvent)
                .where(ScheduleEvent.id.in_(request.event_ids))
                .order_by(ScheduleEvent.event_timestamp, ScheduleEvent.id)
            )
        )
        if len(events) != len(request.event_ids):
            found = {item.id for item in events}
            missing = [str(item) for item in request.event_ids if item not in found]
            raise NotFoundError("Schedule event", missing)
        if len({item.is_simulated for item in events}) != 1:
            raise DomainValidationError(
                "REPLANNING_EVENT_MODE_MISMATCH",
                "Operational and simulated events cannot share one replanning run.",
            )
        previous_ids = {item.schedule_id for item in events if item.schedule_id is not None}
        if len(previous_ids) > 1:
            raise DomainValidationError(
                "REPLANNING_SCHEDULE_MISMATCH",
                "All triggering events must reference the same schedule version.",
            )
        previous_schedule_id = next(iter(previous_ids), None)
        previous_schedule = (
            db.get(Schedule, previous_schedule_id)
            if previous_schedule_id is not None
            else self._current_schedule(db)
        )
        if previous_schedule is None:
            raise NotFoundError("Approved schedule", "current")
        if previous_schedule.status not in {"approved", "published"}:
            raise ConflictError(
                "Only the current approved schedule can be replanned.",
                {"schedule_id": str(previous_schedule.id), "status": previous_schedule.status},
            )
        if any(
            item.processing_status in {"awaiting_approval", "replanning_started"} for item in events
        ):
            raise ConflictError("One or more triggering events already have an active replan.")

        trigger_started_ns = started_ns if started_ns is not None else time.perf_counter_ns()
        run = ReplanningRun(
            id=uuid4(),
            previous_schedule_id=previous_schedule.id,
            event_ids=[str(item.id) for item in events],
            status="running",
            is_simulated=events[0].is_simulated,
            approval_status="not_started",
        )
        db.add(run)
        db.flush()

        try:
            if run.is_simulated:
                await self._run_simulation(
                    db,
                    run,
                    previous_schedule,
                    events,
                    request.reassignment_penalty_weight,
                    actor,
                )
                workflow_result = None
            else:
                project_ids = self._project_ids(db, previous_schedule, events)
                objective_weights, time_limit, penalty_weight = self._solve_configuration(
                    previous_schedule, request.reassignment_penalty_weight
                )
                frozen_tasks, previous_assignments = self._replanning_assignments(
                    db,
                    previous_schedule,
                    project_ids=project_ids,
                )
                affected_task_ids = self._affected_tasks(db, previous_schedule, events)
                latest_event_time = max(item.event_timestamp for item in events)
                replanning_at = max(
                    latest_event_time.astimezone(UTC),
                    _planning_start(previous_schedule),
                )
                workflow_result = await self.workflow_service.start_replanning(
                    db,
                    replanning_run_id=run.id,
                    previous_schedule_id=previous_schedule.id,
                    project_ids=project_ids,
                    planning_start=_planning_start(previous_schedule),
                    replanning_at=replanning_at,
                    objective_weights=objective_weights,
                    time_limit_seconds=time_limit,
                    frozen_tasks=frozen_tasks,
                    previous_assignments=previous_assignments,
                    affected_task_ids=affected_task_ids,
                    reassignment_penalty_weight=penalty_weight,
                    event_ids=[item.id for item in events],
                    actor=actor,
                )
                db.refresh(run)
                run.workflow_run_id = workflow_result.id
                if workflow_result.status == "awaiting_approval":
                    run.status = "awaiting_approval"
                    run.approval_status = "pending"
                elif workflow_result.status == "needs_intervention":
                    run.status = "needs_intervention"
                    run.approval_status = "not_eligible"
                elif workflow_result.status in {"failed", "rejected"}:
                    run.status = workflow_result.status
                    run.approval_status = workflow_result.status
                run.error_message = workflow_result.error_message
                for event_row in events:
                    event_row.processing_status = (
                        "awaiting_approval"
                        if run.status == "awaiting_approval"
                        else "needs_intervention"
                    )
                    event_row.processing_result = {
                        **(event_row.processing_result or {}),
                        "replanning_run_id": str(run.id),
                        "workflow_run_id": str(workflow_result.id),
                    }
            run.replanning_latency_ms = (
                max(0, (time.perf_counter_ns() - trigger_started_ns) // 1_000_000)
                if run.validation_status is True
                else None
            )
            record_audit(
                db,
                actor,
                "replanning_run_created",
                run,
                new_value={
                    "status": run.status,
                    "is_simulated": run.is_simulated,
                    "event_ids": run.event_ids,
                    "previous_schedule_id": str(run.previous_schedule_id),
                    "workflow_run_id": str(run.workflow_run_id) if run.workflow_run_id else None,
                },
                snapshot_current=False,
            )
            db.commit()
        except Exception as exc:
            db.rollback()
            persisted = db.get(ReplanningRun, run.id)
            if persisted is not None:
                persisted.status = "failed"
                persisted.approval_status = "not_eligible"
                persisted.error_message = (
                    exc.message if isinstance(exc, ApplicationError) else str(exc)
                )
                persisted.replanning_latency_ms = None
                db.commit()
            failed_events = list(
                db.scalars(select(ScheduleEvent).where(ScheduleEvent.id.in_(request.event_ids)))
            )
            for event_row in failed_events:
                event_row.processing_status = "failed"
                event_row.processing_error = (
                    exc.message if isinstance(exc, ApplicationError) else str(exc)
                )
            db.commit()
            raise

        db.refresh(run)
        return ReplanningRunRead.model_validate(run)

    def get(self, db: Session, run_id: UUID) -> ReplanningRunRead:
        run = db.get(ReplanningRun, run_id)
        if run is None:
            raise NotFoundError("Replanning run", run_id)
        return ReplanningRunRead.model_validate(run)

    def list_changes(self, db: Session, schedule_id: UUID) -> list[dict[str, Any]]:
        if db.get(Schedule, schedule_id) is None:
            raise NotFoundError("Schedule", schedule_id)
        runs = db.scalars(
            select(ReplanningRun)
            .where(ReplanningRun.new_schedule_id == schedule_id)
            .order_by(ReplanningRun.created_at)
        )
        return [
            {
                "previous_schedule_id": run.previous_schedule_id,
                "new_schedule_id": schedule_id,
                "event_ids": run.event_ids,
                "affected_task_ids": run.affected_task_ids,
                "unaffected_task_ids": run.unaffected_task_ids,
                "assignment_changes": run.assignment_changes,
                "start_time_changes": run.start_time_changes,
                "objective_change": run.objective_change,
                "validation_status": run.validation_status,
                "replanning_latency_ms": run.replanning_latency_ms,
                "approval_status": run.approval_status,
            }
            for run in runs
        ]

    async def _run_simulation(
        self,
        db: Session,
        replanning_run: ReplanningRun,
        previous_schedule: Schedule,
        events: list[ScheduleEvent],
        requested_penalty: Decimal | None,
        actor: str,
    ) -> None:
        engine = sa.create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )

        @sqlalchemy_event.listens_for(engine, "connect")
        def enable_foreign_keys(connection: Any, _: Any) -> None:
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        try:
            Base.metadata.create_all(engine)
            ScenarioSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
            with ScenarioSession() as scenario_db:
                self._copy_operational_data(db, scenario_db)
                self._copy_prior_start_events(db, scenario_db, previous_schedule)
                scenario_event_results = []
                parsed_events = [
                    _EVENT_ADAPTER.validate_python(
                        {"event_type": row.event_type, **row.event_payload}
                    )
                    for row in events
                ]
                prior_assignment_by_task = {
                    item["task_id"]: item["worker_id"]
                    for item in (previous_schedule.result_payload or {}).get("assignments", [])
                }
                for parsed_event, row in zip(parsed_events, events, strict=True):
                    self._ensure_no_active_override(parsed_event, prior_assignment_by_task)
                    event_record = ScheduleEvent(
                        schedule_id=None,
                        event_type=row.event_type,
                        task_id=row.task_id,
                        worker_id=row.worker_id,
                        event_timestamp=row.event_timestamp,
                        event_payload=row.event_payload,
                        is_simulated=True,
                        processing_status="simulated",
                    )
                    result = apply_event_mutation(scenario_db, parsed_event, event_record, actor)
                    scenario_db.flush()
                    scenario_event_results.append((parsed_event, result))
                project_ids = self._project_ids(
                    scenario_db, previous_schedule, events, scenario_event_results
                )
                objective_weights, time_limit, penalty_weight = self._solve_configuration(
                    previous_schedule, requested_penalty
                )
                frozen_tasks, previous_assignments = self._replanning_assignments(
                    scenario_db,
                    previous_schedule,
                    parsed_events=parsed_events,
                    project_ids=project_ids,
                    history_events=[
                        item
                        for item in db.scalars(
                            select(ScheduleEvent).where(
                                ScheduleEvent.task_id.in_(
                                    {
                                        UUID(value["task_id"])
                                        for value in (previous_schedule.result_payload or {}).get(
                                            "assignments", []
                                        )
                                    }
                                ),
                                ScheduleEvent.is_simulated.is_(False),
                                ScheduleEvent.event_type.in_(["task_started", "task_completed"]),
                            )
                        )
                    ],
                )
                matcher = MatchingService(encoder=self.matcher._get_encoder())
                scheduler = SchedulingService(
                    optimizer=self.scheduler.optimizer,
                    matcher=matcher,
                )
                matching_runs: dict[UUID, MatchingRunResponse] = {}
                for project_id in project_ids:
                    if scenario_db.scalar(
                        select(Task.id).where(
                            Task.project_id == project_id,
                            Task.status != "cancelled",
                        )
                    ):
                        matching_runs[project_id] = matcher.run(scenario_db, project_id)
                planning_start = _planning_start(previous_schedule)
                replanning_at = max(
                    max(item.event_timestamp.astimezone(UTC) for item in events),
                    planning_start,
                )
                request = ScheduleSolveRequest(
                    project_ids=project_ids,
                    planning_start=planning_start,
                    objective_weights=objective_weights,
                    time_limit_seconds=time_limit,
                    frozen_tasks=frozen_tasks,
                    previous_assignments=previous_assignments,
                    replanning_at=replanning_at,
                    reassignment_penalty_weight=penalty_weight,
                )
                result = scheduler.solve(
                    scenario_db,
                    request,
                    actor,
                    matching_runs=matching_runs,
                    series_id=previous_schedule.series_id,
                )
                replanning_run.status = "simulated"
                replanning_run.approval_status = "not_required_simulation"
                run_result = result.model_dump(mode="json")
                run_result.pop("schedule_id", None)
                run_result.pop("created_at", None)
                replanning_run.scenario_result = {
                    "schedule_result": run_result,
                    "schedule_persisted": False,
                    "objective_formulation": result.objective_formulation,
                }
                replanning_run.validation_status = bool(
                    result.validation and result.validation.valid
                )
                replanning_run.new_schedule_id = None
                replanning_run.objective_before = previous_schedule.objective_value
                replanning_run.objective_after = (
                    Decimal(str(result.objective_value))
                    if result.objective_value is not None
                    else None
                )
                objective_before = replanning_run.objective_before
                objective_after = replanning_run.objective_after
                if objective_before is not None and objective_after is not None:
                    replanning_run.objective_change = objective_after - objective_before
                old_result = previous_schedule.result_payload or {}
                comparison = _compare_assignments(
                    old_result.get("assignments", []),
                    run_result.get("assignments", []),
                    {str(item) for item in self._affected_tasks(db, previous_schedule, events)},
                )
                replanning_run.affected_task_ids = comparison["affected_task_ids"]
                replanning_run.unaffected_task_ids = comparison["unaffected_task_ids"]
                replanning_run.assignment_changes = comparison["assignment_changes"]
                replanning_run.start_time_changes = comparison["start_time_changes"]
                for row in events:
                    row.processing_status = "simulated"
                    row.processing_result = {
                        **(row.processing_result or {}),
                        "replanning_run_id": str(replanning_run.id),
                        "simulation_result_available": True,
                    }
        finally:
            engine.dispose()

    def _copy_operational_data(self, source: Session, destination: Session) -> None:
        for model in _SCENARIO_COPY_MODELS:
            rows = source.scalars(select(model)).all()
            destination.add_all(
                model(
                    **{column.name: getattr(row, column.name) for column in model.__table__.columns}
                )
                for row in rows
            )
            destination.flush()

    def _copy_prior_start_events(
        self,
        source: Session,
        destination: Session,
        previous_schedule: Schedule,
    ) -> None:
        task_ids = {
            UUID(value["task_id"])
            for value in (previous_schedule.result_payload or {}).get("assignments", [])
        }
        if not task_ids:
            return
        rows = source.scalars(
            select(ScheduleEvent)
            .where(
                ScheduleEvent.task_id.in_(task_ids),
                ScheduleEvent.is_simulated.is_(False),
                ScheduleEvent.event_type == "task_started",
            )
            .order_by(ScheduleEvent.event_timestamp)
        ).all()
        destination.add_all(
            ScheduleEvent(
                schedule_id=None,
                event_type=row.event_type,
                task_id=row.task_id,
                worker_id=row.worker_id,
                event_timestamp=row.event_timestamp,
                event_payload=row.event_payload,
                is_simulated=False,
                processing_status=row.processing_status,
            )
            for row in rows
        )
        destination.flush()

    def _project_ids(
        self,
        db: Session,
        previous_schedule: Schedule,
        events: list[ScheduleEvent],
        scenario_event_results: list[tuple[EventInput, dict[str, Any]]] | None = None,
    ) -> list[UUID]:
        project_ids = {link.project_id for link in previous_schedule.projects}
        if not project_ids:
            project_ids.update(
                link.project_id
                for link in db.scalars(
                    select(ScheduleProject).where(
                        ScheduleProject.schedule_id == previous_schedule.id
                    )
                )
            )
        project_ids.update(
            UUID(event.processing_result["created_project_id"])
            for event in events
            if event.processing_result and event.processing_result.get("created_project_id")
        )
        if scenario_event_results:
            for _, result in scenario_event_results:
                if result.get("created_project_id"):
                    project_ids.add(UUID(result["created_project_id"]))
        return sorted(project_ids, key=str)

    def _solve_configuration(
        self,
        previous_schedule: Schedule,
        requested_penalty: Decimal | None,
    ) -> tuple[ObjectiveWeights, float, Decimal]:
        snapshot = previous_schedule.input_snapshot
        if not snapshot:
            raise ConflictError("The previous schedule has no reproducible input snapshot.")
        objective_weights = ObjectiveWeights.model_validate(snapshot["objective_weights"])
        solver_configuration = previous_schedule.solver_configuration or {}
        time_limit = float(solver_configuration.get("time_limit_seconds", 60))
        penalty = (
            requested_penalty
            if requested_penalty is not None
            else Decimal(str(snapshot.get("reassignment_penalty_weight", "0")))
        )
        return objective_weights, time_limit, penalty

    def _replanning_assignments(
        self,
        db: Session,
        previous_schedule: Schedule,
        parsed_events: list[EventInput] | None = None,
        project_ids: list[UUID] | None = None,
        history_events: list[ScheduleEvent] | None = None,
    ) -> tuple[list[FrozenTaskInput], list[PreviousTaskAssignment]]:
        old_assignments = (previous_schedule.result_payload or {}).get("assignments", [])
        task_ids = {UUID(item["task_id"]) for item in old_assignments}
        if project_ids:
            task_ids.update(db.scalars(select(Task.id).where(Task.project_id.in_(project_ids))))
        tasks = {
            item.id: item
            for item in db.scalars(
                select(Task)
                .options(selectinload(Task.skill_requirements))
                .where(Task.id.in_(task_ids))
            )
        }
        previous = [
            PreviousTaskAssignment(task_id=task_id, worker_id=UUID(item["worker_id"]))
            for item in old_assignments
            if (task_id := UUID(item["task_id"])) in tasks and tasks[task_id].status != "cancelled"
        ]
        starts: dict[UUID, tuple[UUID, datetime]] = {}
        event_history = history_events
        if event_history is None:
            event_history = list(
                db.scalars(
                    select(ScheduleEvent)
                    .where(
                        ScheduleEvent.task_id.in_(task_ids),
                        ScheduleEvent.is_simulated.is_(False),
                        ScheduleEvent.event_type.in_(["task_started", "task_completed"]),
                    )
                    .order_by(ScheduleEvent.event_timestamp)
                )
            )
        for row in event_history:
            payload = row.event_payload
            worker_id = payload.get("worker_id") or (str(row.worker_id) if row.worker_id else None)
            actual_start = payload.get("actual_start_time")
            if row.event_type == "task_started":
                actual_start = actual_start or row.event_timestamp.isoformat()
            if worker_id and actual_start and row.task_id is not None:
                starts[row.task_id] = (
                    UUID(str(worker_id)),
                    datetime.fromisoformat(actual_start),
                )
        if parsed_events:
            for event in parsed_events:
                if event.event_type == "task_started":
                    starts[event.task_id] = (event.worker_id, event.event_timestamp)
                elif event.event_type == "task_completed":
                    if event.worker_id and event.actual_start_time:
                        starts[event.task_id] = (event.worker_id, event.actual_start_time)
        frozen = []
        for task_id, task in tasks.items():
            if task.status not in {"completed", "in_progress"}:
                continue
            actual = starts.get(task_id)
            if actual is None:
                raise DomainValidationError(
                    "REPLANNING_ACTUAL_TASK_STATE_MISSING",
                    "Completed and active tasks require a recorded actual worker and start time.",
                    {"task_id": str(task_id), "status": task.status},
                )
            worker_id, actual_start = actual
            frozen.append(
                FrozenTaskInput(
                    task_id=task_id,
                    worker_id=worker_id,
                    status="completed" if task.status == "completed" else "active",
                    actual_start_time=actual_start,
                )
            )
        return frozen, previous

    def _affected_tasks(
        self,
        db: Session,
        previous_schedule: Schedule,
        events: list[ScheduleEvent],
    ) -> list[UUID]:
        old_assignments = (previous_schedule.result_payload or {}).get("assignments", [])
        affected: set[UUID] = set()
        for row in events:
            if row.task_id is not None:
                affected.add(row.task_id)
            if row.processing_result:
                affected.update(
                    UUID(item) for item in row.processing_result.get("affected_task_ids", [])
                )
                created_task = row.processing_result.get("created_task_id")
                if created_task:
                    affected.add(UUID(created_task))
                created_project = row.processing_result.get("created_project_id")
                if created_project:
                    affected.update(
                        db.scalars(select(Task.id).where(Task.project_id == UUID(created_project)))
                    )
            if row.worker_id is not None:
                affected.update(
                    UUID(item["task_id"])
                    for item in old_assignments
                    if UUID(item["worker_id"]) == row.worker_id
                    and datetime.fromisoformat(item["end_time"]) > row.event_timestamp
                )
            project_id = (row.processing_result or {}).get("affected_project_ids", [])
            if project_id:
                affected.update(
                    db.scalars(
                        select(Task.id).where(
                            Task.project_id.in_([UUID(item) for item in project_id])
                        )
                    )
                )
        graph: dict[UUID, list[UUID]] = {}
        for predecessor_id, successor_id in db.execute(
            select(TaskDependency.predecessor_task_id, TaskDependency.successor_task_id)
        ):
            graph.setdefault(predecessor_id, []).append(successor_id)
        pending = list(affected)
        while pending:
            task_id = pending.pop()
            for successor in graph.get(task_id, []):
                if successor not in affected:
                    affected.add(successor)
                    pending.append(successor)
        return sorted(affected, key=str)

    @staticmethod
    def _ensure_no_active_override(
        event: EventInput, prior_assignment_by_task: dict[str, str]
    ) -> None:
        if event.event_type not in {"task_started", "task_completed"}:
            return
        task_id = getattr(event, "task_id", None)
        if task_id is None:
            return
        task_key = str(task_id)
        worker_id = getattr(event, "worker_id", None)
        previous_worker_id = prior_assignment_by_task.get(task_key)
        if previous_worker_id and worker_id and str(worker_id) != previous_worker_id:
            raise DomainValidationError(
                "ACTIVE_TASK_OVERRIDE_UNAUTHORIZED",
                "Simulated task execution cannot override the approved worker assignment.",
                {"task_id": task_key},
            )

    @staticmethod
    def _current_schedule(db: Session) -> Schedule | None:
        return db.scalar(
            select(Schedule)
            .where(Schedule.status.in_(["approved", "published"]))
            .order_by(Schedule.approved_at.desc(), Schedule.created_at.desc())
            .limit(1)
        )


def _planning_start(schedule: Schedule) -> datetime:
    snapshot = schedule.input_snapshot or {}
    value = snapshot.get("planning_start")
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        raise ConflictError("The previous schedule snapshot has no planning_start.")
    return datetime.fromisoformat(value)


def _timestamps_differ(before: str | None, after: str | None) -> bool:
    if before is None or after is None:
        return before != after
    return datetime.fromisoformat(before) != datetime.fromisoformat(after)


def _compare_assignments(
    previous: list[dict[str, Any]],
    current: list[dict[str, Any]],
    initially_affected: set[str],
) -> dict[str, Any]:
    previous_by_task = {item["task_id"]: item for item in previous}
    current_by_task = {item["task_id"]: item for item in current}
    task_ids = set(previous_by_task) | set(current_by_task)
    assignment_changes = []
    start_time_changes = []
    affected = set(initially_affected)
    for task_id in sorted(task_ids):
        before = previous_by_task.get(task_id)
        after = current_by_task.get(task_id)
        old_worker = before.get("worker_id") if before else None
        new_worker = after.get("worker_id") if after else None
        old_start = before.get("start_time") if before else None
        new_start = after.get("start_time") if after else None
        if old_worker != new_worker:
            assignment_changes.append(
                {
                    "task_id": task_id,
                    "previous_worker_id": old_worker,
                    "new_worker_id": new_worker,
                }
            )
            affected.add(task_id)
        if _timestamps_differ(old_start, new_start):
            start_time_changes.append(
                {
                    "task_id": task_id,
                    "previous_start_time": old_start,
                    "new_start_time": new_start,
                }
            )
            affected.add(task_id)
    return {
        "assignment_changes": assignment_changes,
        "start_time_changes": start_time_changes,
        "affected_task_ids": sorted(affected),
        "unaffected_task_ids": sorted(task_ids - affected),
    }
