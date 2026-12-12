import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.errors import ConflictError, DomainValidationError, NotFoundError
from app.models import Assignment, Project, Schedule, ScheduleProject, Task, Worker
from app.repositories.base import BaseRepository
from app.schemas.planning import ProposedAssignment
from app.services.audit import record_audit

logger = logging.getLogger(__name__)


class ScheduleService:
    def __init__(self) -> None:
        self.repository = BaseRepository(Schedule)

    def list(self, db: Session, offset: int, limit: int) -> tuple[list[Schedule], int]:
        total = db.scalar(select(func.count()).select_from(Schedule)) or 0
        schedules = list(
            db.scalars(
                select(Schedule)
                .options(selectinload(Schedule.projects))
                .order_by(Schedule.created_at.desc(), Schedule.version.desc(), Schedule.id.desc())
                .offset(offset)
                .limit(limit)
            ).unique()
        )
        return schedules, total

    def create_schedule_with_assignments(
        self,
        db: Session,
        project_ids: Sequence[UUID],
        assignments: Sequence[ProposedAssignment],
        actor: str = "optimizer",
        series_id: UUID | None = None,
        objective_value: Decimal | None = None,
        schedule_id: UUID | None = None,
        created_at: datetime | None = None,
        status: str = "proposed",
        objective_formulation: str | None = None,
        objective_weights: dict[str, Any] | None = None,
        solver_status: str | None = None,
        solver_name: str | None = None,
        solver_version: str | None = None,
        solver_wall_time_ms: int | None = None,
        objective_breakdown: dict[str, Any] | None = None,
        validation_result: dict[str, Any] | None = None,
        infeasibility_explanation: str | None = None,
        input_snapshot: dict[str, Any] | None = None,
        solver_configuration: dict[str, Any] | None = None,
        result_payload: dict[str, Any] | None = None,
    ) -> Schedule:
        unique_project_ids = set(project_ids)
        if not unique_project_ids:
            raise DomainValidationError(
                "SCHEDULE_PROJECTS_REQUIRED", "A schedule must include at least one project."
            )
        existing_projects = set(
            db.scalars(select(Project.id).where(Project.id.in_(unique_project_ids)))
        )
        missing_projects = unique_project_ids - existing_projects
        if missing_projects:
            raise NotFoundError("Project", sorted(map(str, missing_projects)))

        resolved_assignments: list[tuple[ProposedAssignment, Task]] = []
        for assignment in assignments:
            task = db.get(Task, assignment.task_id)
            worker = db.get(Worker, assignment.worker_id)
            if task is None or worker is None:
                raise DomainValidationError(
                    "ASSIGNMENT_REFERENCE_INVALID",
                    "Each assignment must reference an existing task and worker.",
                )
            if task.project_id not in unique_project_ids:
                raise DomainValidationError(
                    "TASK_OUTSIDE_SCHEDULE",
                    "Every assigned task must belong to a project in the schedule.",
                    {"task_id": str(task.id)},
                )
            resolved_assignments.append((assignment, task))

        schedule_series = series_id or uuid4()
        latest_version = db.scalar(
            select(Schedule.version)
            .where(Schedule.series_id == schedule_series)
            .order_by(Schedule.version.desc())
            .limit(1)
        )
        schedule = Schedule(
            id=schedule_id or uuid4(),
            series_id=schedule_series,
            version=(latest_version or 0) + 1,
            status=status,
            objective_value=objective_value,
            objective_formulation=objective_formulation,
            objective_weights=objective_weights,
            solver_status=solver_status,
            solver_name=solver_name,
            solver_version=solver_version,
            solver_wall_time_ms=solver_wall_time_ms,
            objective_breakdown=objective_breakdown,
            validation_result=validation_result,
            infeasibility_explanation=infeasibility_explanation,
            input_snapshot=input_snapshot,
            solver_configuration=solver_configuration,
            result_payload=result_payload,
            created_at=created_at or datetime.now(UTC),
        )
        schedule.projects = [
            ScheduleProject(project_id=project_id)
            for project_id in sorted(unique_project_ids, key=str)
        ]
        db.add(schedule)
        try:
            db.flush()
            for assignment, _task in resolved_assignments:
                db.add(
                    Assignment(
                        schedule_id=schedule.id,
                        **assignment.model_dump(),
                        assignment_status="proposed",
                    )
                )
            db.flush()
            if result_payload is None:
                record_audit(db, actor, "schedule_created", schedule)
            else:
                record_audit(
                    db,
                    actor,
                    "schedule_created",
                    schedule,
                    new_value={
                        "status": schedule.status,
                        "objective_value": (
                            str(schedule.objective_value)
                            if schedule.objective_value is not None
                            else None
                        ),
                        "objective_formulation": schedule.objective_formulation,
                        "solver_status": schedule.solver_status,
                    },
                    snapshot_current=False,
                )
            db.commit()
            db.refresh(schedule)
            return schedule
        except IntegrityError as exc:
            db.rollback()
            logger.info("Schedule commit violated a database constraint")
            raise ConflictError(
                "Schedule assignments conflict with existing or historical data."
            ) from exc


schedule_service = ScheduleService()
