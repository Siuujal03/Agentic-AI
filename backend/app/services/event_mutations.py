from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import DomainValidationError, NotFoundError
from app.matching.embeddings import normalize_skill_name
from app.models import (
    Project,
    ScheduleEvent,
    Skill,
    Task,
    TaskDependency,
    TaskSkillRequirement,
    Worker,
    WorkerAvailability,
    WorkerSkill,
)
from app.schemas.events import (
    DeadlineChangedEvent,
    EventInput,
    NewProjectIntroducedEvent,
    NewTaskIntroducedEvent,
    SkillProfileChangedEvent,
    TaskCancelledEvent,
    TaskCompletedEvent,
    TaskDelayedEvent,
    TaskDurationChangedEvent,
    TaskPriorityChangedEvent,
    TaskStartedEvent,
    WorkerAbsentEvent,
    WorkerAvailabilityChangedEvent,
    WorkerUnavailableEvent,
)
from app.services.audit import record_audit, snapshot


def apply_event_mutation(
    db: Session,
    event: EventInput,
    event_record: ScheduleEvent,
    actor: str,
) -> dict[str, Any]:
    if isinstance(event, TaskStartedEvent):
        task = _get_task(db, event.task_id)
        worker = _get_worker(db, event.worker_id)
        _ensure_event_assignment(db, event_record, task.id, worker.id)
        _ensure_task_not_terminal(task, "started")
        previous = snapshot(task)
        task.status = "in_progress"
        _set_assignment_status(db, event_record, task.id, "active")
        event_record.event_payload = {
            **event_record.event_payload,
            "actual_start_time": event.event_timestamp.isoformat(),
        }
        record_audit(db, actor, "task_started", task, previous_value=previous)
        return {
            "affected_task_ids": [str(task.id)],
            "actual_start_time": event.event_timestamp.isoformat(),
        }

    if isinstance(event, TaskCompletedEvent):
        task = _get_task(db, event.task_id)
        worker_id, actual_start = _completed_task_actuals(db, event)
        _get_worker(db, worker_id)
        _ensure_event_assignment(db, event_record, task.id, worker_id)
        if task.status == "cancelled":
            raise DomainValidationError(
                "TASK_COMPLETION_AFTER_CANCELLATION",
                "A cancelled task cannot be marked completed.",
                {"task_id": str(task.id)},
            )
        previous = snapshot(task)
        task.status = "completed"
        _set_assignment_status(db, event_record, task.id, "completed")
        event_record.worker_id = worker_id
        event_record.event_payload = {
            **event_record.event_payload,
            "worker_id": str(worker_id),
            "actual_start_time": actual_start.isoformat(),
        }
        record_audit(db, actor, "task_completed", task, previous_value=previous)
        return {"affected_task_ids": [str(task.id)], "actual_start_time": actual_start.isoformat()}

    if isinstance(event, TaskDelayedEvent):
        task = _get_task(db, event.task_id)
        if task.status in {"in_progress", "completed"}:
            raise DomainValidationError(
                "TASK_DELAY_STATE_UNSUPPORTED",
                "A running or completed task cannot be delayed without remaining-work data.",
                {"task_id": str(task.id), "status": task.status},
            )
        previous = snapshot(task)
        task.release_time = event.new_release_time
        record_audit(db, actor, "task_delayed", task, previous_value=previous)
        return {"affected_task_ids": [str(task.id)]}

    if isinstance(event, WorkerAbsentEvent):
        worker = _get_worker(db, event.worker_id)
        db.add(
            WorkerAvailability(
                worker_id=worker.id,
                start_time=event.event_timestamp,
                end_time=event.unavailable_until,
                availability_type="unavailable",
            )
        )
        return {"affected_worker_ids": [str(worker.id)]}

    if isinstance(event, WorkerUnavailableEvent):
        worker = _get_worker(db, event.worker_id)
        if event.unavailable_until is None:
            previous = snapshot(worker)
            worker.availability_status = "unavailable"
            record_audit(db, actor, "worker_unavailable", worker, previous_value=previous)
        else:
            db.add(
                WorkerAvailability(
                    worker_id=worker.id,
                    start_time=event.event_timestamp,
                    end_time=event.unavailable_until,
                    availability_type="unavailable",
                )
            )
        return {"affected_worker_ids": [str(worker.id)]}

    if isinstance(event, WorkerAvailabilityChangedEvent):
        worker = _get_worker(db, event.worker_id)
        previous = [
            {
                "start_time": item.start_time.isoformat(),
                "end_time": item.end_time.isoformat(),
                "availability_type": item.availability_type,
            }
            for item in worker.availability
        ]
        worker.availability.clear()
        worker.availability_status = "available"
        worker.availability.extend(
            WorkerAvailability(
                start_time=item.start_time,
                end_time=item.end_time,
                availability_type=item.availability_type,
            )
            for item in event.availability
        )
        record_audit(
            db,
            actor,
            "worker_availability_changed",
            worker,
            previous_value={"availability": previous},
            new_value={
                "availability": [item.model_dump(mode="json") for item in event.availability]
            },
        )
        return {"affected_worker_ids": [str(worker.id)]}

    if isinstance(event, TaskCancelledEvent):
        task = _get_task(db, event.task_id)
        _ensure_task_not_terminal(task, "cancelled")
        previous = snapshot(task)
        task.status = "cancelled"
        _set_assignment_status(db, event_record, task.id, "cancelled")
        record_audit(
            db,
            actor,
            "task_cancelled",
            task,
            previous_value=previous,
            new_value={**previous, "status": "cancelled", "reason": event.reason},
        )
        return {"affected_task_ids": [str(task.id)]}

    if isinstance(event, NewProjectIntroducedEvent):
        project = Project(
            name=event.name,
            description=event.description,
            start_date=event.start_date,
            deadline=event.deadline,
            priority=event.priority,
            status="planned",
        )
        db.add(project)
        db.flush()
        record_audit(db, actor, "project_introduced_by_event", project)
        return {"created_project_id": str(project.id), "affected_task_ids": []}

    if isinstance(event, NewTaskIntroducedEvent):
        project = db.get(Project, event.project_id)
        if project is None:
            raise NotFoundError("Project", event.project_id)
        if project.status in {"cancelled", "completed"}:
            raise DomainValidationError(
                "TASK_PROJECT_STATUS_INVALID",
                "A task cannot be added to a cancelled or completed project.",
            )
        skills = [_resolve_skill(db, item.name) for item in event.required_skills]
        task = Task(
            project_id=project.id,
            title=event.title,
            description=event.description,
            duration=event.duration,
            release_time=event.release_time,
            priority=event.priority,
            status="pending",
            source="execution_event",
        )
        task.skill_requirements = [
            TaskSkillRequirement(
                skill_id=skill.id,
                proficiency_level=skill_input.proficiency_level,
            )
            for skill, skill_input in zip(skills, event.required_skills, strict=True)
        ]
        db.add(task)
        db.flush()
        for predecessor_id in event.dependencies:
            predecessor = _get_task(db, predecessor_id)
            if predecessor.id == task.id:
                raise DomainValidationError(
                    "TASK_DEPENDENCY_CYCLE", "A task cannot depend on itself."
                )
            db.add(
                TaskDependency(
                    predecessor_task_id=predecessor.id,
                    successor_task_id=task.id,
                )
            )
        record_audit(db, actor, "task_introduced_by_event", task)
        return {
            "created_task_id": str(task.id),
            "affected_task_ids": [str(task.id)],
        }

    if isinstance(event, TaskDurationChangedEvent):
        task = _get_task(db, event.task_id)
        if task.status == "completed":
            raise DomainValidationError(
                "COMPLETED_TASK_IMMUTABLE",
                "A completed task's duration cannot be changed by an execution event.",
            )
        previous = snapshot(task)
        task.duration = event.duration
        record_audit(db, actor, "task_duration_changed", task, previous_value=previous)
        return {"affected_task_ids": [str(task.id)]}

    if isinstance(event, TaskPriorityChangedEvent):
        task = _get_task(db, event.task_id)
        previous = snapshot(task)
        task.priority = event.priority
        record_audit(db, actor, "task_priority_changed", task, previous_value=previous)
        return {"affected_task_ids": [str(task.id)]}

    if isinstance(event, DeadlineChangedEvent):
        project = db.get(Project, event.project_id)
        if project is None:
            raise NotFoundError("Project", event.project_id)
        if project.start_date is not None and event.deadline < project.start_date:
            raise DomainValidationError(
                "PROJECT_DEADLINE_BEFORE_START",
                "A project deadline cannot precede its start date.",
                {"project_id": str(project.id)},
            )
        previous = snapshot(project)
        project.deadline = event.deadline
        record_audit(db, actor, "project_deadline_changed", project, previous_value=previous)
        return {
            "affected_task_ids": [
                str(task_id)
                for task_id in db.scalars(select(Task.id).where(Task.project_id == project.id))
            ],
            "affected_project_ids": [str(project.id)],
        }

    if isinstance(event, SkillProfileChangedEvent):
        worker = _get_worker(db, event.worker_id)
        previous = [
            {
                "skill_id": str(item.skill_id),
                "proficiency_level": item.proficiency_level,
            }
            for item in worker.skills
        ]
        worker.skills.clear()
        worker.skills.extend(
            WorkerSkill(
                skill_id=_resolve_skill(db, item.name).id,
                proficiency_level=item.proficiency_level,
            )
            for item in event.skills
        )
        record_audit(
            db,
            actor,
            "worker_skill_profile_changed",
            worker,
            previous_value={"skills": previous},
            new_value={
                "skills": [
                    {
                        "name": item.name,
                        "proficiency_level": item.proficiency_level,
                    }
                    for item in event.skills
                ]
            },
        )
        return {"affected_worker_ids": [str(worker.id)]}

    raise DomainValidationError("EVENT_TYPE_UNSUPPORTED", "The execution event is unsupported.")


def _completed_task_actuals(db: Session, event: TaskCompletedEvent) -> tuple[UUID, datetime]:
    worker_id = event.worker_id
    actual_start = event.actual_start_time
    if worker_id is not None and actual_start is not None:
        return worker_id, actual_start
    started = db.scalar(
        select(ScheduleEvent)
        .where(
            ScheduleEvent.task_id == event.task_id,
            ScheduleEvent.event_type == "task_started",
            ScheduleEvent.is_simulated.is_(False),
        )
        .order_by(ScheduleEvent.event_timestamp.desc())
        .limit(1)
    )
    if started is not None:
        worker_id = worker_id or started.worker_id
        actual_start = actual_start or started.event_timestamp
    if worker_id is None or actual_start is None:
        raise DomainValidationError(
            "TASK_COMPLETION_ACTUALS_REQUIRED",
            "Task completion requires the actual worker and start time, either in this event "
            "or a previously recorded task-started event.",
            {"task_id": str(event.task_id)},
        )
    return worker_id, actual_start


def _ensure_event_assignment(
    db: Session, event_record: ScheduleEvent, task_id: UUID, worker_id: UUID
) -> None:
    if event_record.schedule_id is None:
        return
    from app.models import Assignment

    assignment = db.scalar(
        select(Assignment).where(
            Assignment.schedule_id == event_record.schedule_id,
            Assignment.task_id == task_id,
        )
    )
    if assignment is not None and assignment.worker_id != worker_id:
        raise DomainValidationError(
            "EXECUTION_WORKER_ASSIGNMENT_MISMATCH",
            "The execution worker differs from the approved assignment; an authorized "
            "override is not configured.",
            {"task_id": str(task_id), "worker_id": str(worker_id)},
        )


def _set_assignment_status(
    db: Session, event_record: ScheduleEvent, task_id: UUID, status: str
) -> None:
    if event_record.schedule_id is None:
        return
    from app.models import Assignment

    assignment = db.scalar(
        select(Assignment).where(
            Assignment.schedule_id == event_record.schedule_id,
            Assignment.task_id == task_id,
        )
    )
    if assignment is not None:
        assignment.assignment_status = status


def _ensure_task_not_terminal(task: Task, action: str) -> None:
    if task.status in {"completed", "cancelled"} or (
        action == "cancelled" and task.status == "in_progress"
    ):
        raise DomainValidationError(
            "TASK_STATUS_TRANSITION_INVALID",
            f"A {task.status} task cannot be {action}.",
            {"task_id": str(task.id), "status": task.status},
        )


def _get_task(db: Session, task_id: UUID) -> Task:
    task = db.get(Task, task_id)
    if task is None:
        raise NotFoundError("Task", task_id)
    return task


def _get_worker(db: Session, worker_id: UUID) -> Worker:
    worker = db.get(Worker, worker_id)
    if worker is None:
        raise NotFoundError("Worker", worker_id)
    return worker


def _resolve_skill(db: Session, name: str) -> Skill:
    normalized = normalize_skill_name(name)
    skills = db.scalars(select(Skill)).all()
    existing = next(
        (skill for skill in skills if normalize_skill_name(skill.name) == normalized),
        None,
    )
    if existing is not None:
        return existing
    skill = Skill(name=name.strip())
    db.add(skill)
    db.flush()
    return skill
