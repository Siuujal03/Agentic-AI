from __future__ import annotations

import time
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApplicationError, ConflictError, NotFoundError
from app.models import Assignment, Schedule, ScheduleEvent, Task
from app.schemas.events import (
    EventBatch,
    EventInput,
    EventProcessingResponse,
    ReplanningTriggerRequest,
    ScheduleEventRead,
)
from app.services.audit import record_audit
from app.services.event_mutations import apply_event_mutation
from app.services.replanning import ReplanningService


class MonitoringService:
    def __init__(self, replanning: ReplanningService) -> None:
        self.replanning = replanning

    async def ingest(
        self,
        db: Session,
        payload: EventInput | EventBatch,
        actor: str,
    ) -> EventProcessingResponse:
        started_ns = time.perf_counter_ns()
        inputs = payload.events if isinstance(payload, EventBatch) else [payload]
        simulated = inputs[0].is_simulated
        requested_schedule_ids = {item.schedule_id for item in inputs if item.schedule_id}
        if requested_schedule_ids:
            batch_schedule_id = next(iter(requested_schedule_ids))
            current_schedule = db.get(Schedule, batch_schedule_id)
            if current_schedule is None:
                raise NotFoundError("Schedule", batch_schedule_id)
            if current_schedule.status not in {"approved", "published"}:
                raise ConflictError(
                    "Execution events must target an approved or published schedule.",
                    {
                        "schedule_id": str(current_schedule.id),
                        "status": current_schedule.status,
                    },
                )
        else:
            current_schedule = ReplanningService._current_schedule(db)
            batch_schedule_id = current_schedule.id if current_schedule is not None else None
        records = []
        for item in inputs:
            schedule_id = batch_schedule_id
            values = item.model_dump(mode="json", exclude={"event_type"})
            record = ScheduleEvent(
                schedule_id=schedule_id,
                event_type=item.event_type,
                task_id=getattr(item, "task_id", None),
                worker_id=getattr(item, "worker_id", None),
                event_timestamp=item.event_timestamp,
                event_payload=values,
                is_simulated=simulated,
                processing_status="received",
            )
            db.add(record)
            records.append(record)
        db.flush()

        try:
            if not simulated:
                with db.begin_nested():
                    for item, record in zip(inputs, records, strict=True):
                        result = apply_event_mutation(db, item, record, actor)
                        record.processing_status = "processed"
                        record.processing_result = result
            else:
                for record in records:
                    record.processing_status = "simulated"
                    record.processing_result = {"scenario_only": True}
            for record in records:
                record_audit(
                    db,
                    actor,
                    "execution_event_received",
                    record,
                    new_value={
                        "event_type": record.event_type,
                        "event_timestamp": record.event_timestamp.isoformat(),
                        "is_simulated": record.is_simulated,
                        "processing_status": record.processing_status,
                    },
                    snapshot_current=False,
                )
            db.commit()
        except ApplicationError as exc:
            db.rollback()
            rejected_records = []
            for item in inputs:
                schedule_id = batch_schedule_id
                record = ScheduleEvent(
                    schedule_id=schedule_id,
                    event_type=item.event_type,
                    task_id=getattr(item, "task_id", None),
                    worker_id=getattr(item, "worker_id", None),
                    event_timestamp=item.event_timestamp,
                    event_payload=item.model_dump(mode="json", exclude={"event_type"}),
                    is_simulated=simulated,
                    processing_status="needs_intervention",
                    processing_error=exc.message,
                    processing_result={"error_code": exc.code, "details": exc.details},
                )
                db.add(record)
                rejected_records.append(record)
            db.commit()
            return EventProcessingResponse(
                events=[ScheduleEventRead.model_validate(item) for item in rejected_records],
                no_op_reason=exc.message,
            )

        if current_schedule is None:
            for record in records:
                record.processing_result = {
                    **(record.processing_result or {}),
                    "reason": "No approved or published schedule was active.",
                }
                if record.processing_status == "processed":
                    record.processing_status = "no_op"
            db.commit()
            return EventProcessingResponse(
                events=[ScheduleEventRead.model_validate(item) for item in records],
                no_op_reason="No approved or published schedule was active.",
            )

        reasons = []
        for item, record in zip(inputs, records, strict=True):
            reason = self._no_replan_reason(db, current_schedule, item, record)
            if reason is not None:
                reasons.append(reason)
                record.processing_result = {
                    **(record.processing_result or {}),
                    "replanning_decision": "not_required",
                    "reason": reason,
                }
            else:
                record.processing_result = {
                    **(record.processing_result or {}),
                    "replanning_decision": "required",
                }
        should_replan = len(reasons) < len(records)
        if not should_replan:
            for record in records:
                if record.processing_status == "processed":
                    record.processing_status = "no_op"
                record.processing_result = {
                    **(record.processing_result or {}),
                    "reason": reasons[0]
                    if reasons
                    else "The event does not affect the current plan.",
                }
            db.commit()
            return EventProcessingResponse(
                events=[ScheduleEventRead.model_validate(item) for item in records],
                no_op_reason=reasons[0]
                if reasons
                else "The event does not affect the current plan.",
            )

        run = await self.replanning.trigger(
            db,
            ReplanningTriggerRequest(
                event_ids=[item.id for item in records],
            ),
            actor,
            started_ns=started_ns,
        )
        db.expire_all()
        refreshed = [db.get(ScheduleEvent, item.id) for item in records]
        return EventProcessingResponse(
            events=[ScheduleEventRead.model_validate(item) for item in refreshed if item],
            replanning_run=run,
            no_op_reason=None,
        )

    def list(
        self,
        db: Session,
        offset: int,
        limit: int,
        schedule_id: UUID | None = None,
        is_simulated: bool | None = None,
    ) -> tuple[list[ScheduleEvent], int]:
        statement = select(ScheduleEvent)
        count_statement = select(func.count()).select_from(ScheduleEvent)
        if schedule_id is not None:
            statement = statement.where(ScheduleEvent.schedule_id == schedule_id)
            count_statement = count_statement.where(ScheduleEvent.schedule_id == schedule_id)
        if is_simulated is not None:
            statement = statement.where(ScheduleEvent.is_simulated.is_(is_simulated))
            count_statement = count_statement.where(ScheduleEvent.is_simulated.is_(is_simulated))
        total = db.scalar(count_statement) or 0
        records = list(
            db.scalars(
                statement.order_by(ScheduleEvent.event_timestamp.desc(), ScheduleEvent.id)
                .offset(offset)
                .limit(limit)
            )
        )
        return records, total

    @staticmethod
    def _no_replan_reason(
        db: Session,
        schedule: Schedule,
        event: EventInput,
        event_record: ScheduleEvent,
    ) -> str | None:
        if event.event_type == "task_priority_changed":
            return "Task priority is not part of the selected paper objective or current policy."
        if event.event_type == "task_started":
            assignment = _assignment(db, schedule.id, event.task_id)
            if (
                assignment is not None
                and assignment.worker_id == event.worker_id
                and assignment.start_time == event.event_timestamp
            ):
                return "The task started as scheduled with its approved worker."
        if event.event_type == "task_completed":
            assignment = _assignment(db, schedule.id, event.task_id)
            actual_start = (event_record.event_payload or {}).get("actual_start_time")
            if (
                assignment is not None
                and assignment.end_time == event.event_timestamp
                and actual_start
                and assignment.start_time == datetime.fromisoformat(actual_start)
            ):
                return "The task completed within its approved assignment window."
        if event.event_type == "task_delayed":
            assignment = _assignment(db, schedule.id, event.task_id)
            if assignment is not None and assignment.start_time >= event.new_release_time:
                return "The approved task start already satisfies the revised release time."
        if event.event_type == "task_duration_changed":
            assignment = _assignment(db, schedule.id, event.task_id)
            if assignment is not None:
                current_duration = Decimal(str(event.duration)) * Decimal(3600)
                assigned_duration = Decimal(
                    str((assignment.end_time - assignment.start_time).total_seconds())
                )
                if current_duration == assigned_duration:
                    return "The revised duration matches the approved assignment."
        if event.event_type == "deadline_changed":
            task_ids = set(db.scalars(select(Task.id).where(Task.project_id == event.project_id)))
            result = schedule.result_payload or {}
            metrics = {item["project_id"]: item for item in result.get("project_metrics", [])}
            metric = metrics.get(str(event.project_id))
            if (
                metric is not None
                and datetime.fromisoformat(metric["completion_time"]) <= event.deadline
            ):
                return "The approved project completion remains before the revised deadline."
            if not task_ids:
                return "The deadline changed for a project with no scheduled tasks."
        if event.event_type in {
            "worker_absent",
            "worker_unavailable",
            "worker_availability_changed",
            "skill_profile_changed",
        }:
            worker_id = getattr(event, "worker_id", None)
            if worker_id is None:
                return "The worker event has no worker reference."
            future_assignments = list(
                db.scalars(
                    select(Assignment)
                    .where(
                        Assignment.schedule_id == schedule.id,
                        Assignment.worker_id == worker_id,
                        Assignment.end_time > event.event_timestamp,
                    )
                    .order_by(Assignment.start_time)
                )
            )
            if not future_assignments:
                return "The worker change does not affect a future assignment in this schedule."
            if event.event_type in {"worker_absent", "worker_unavailable"}:
                unavailable_until = getattr(event, "unavailable_until", None)
                impacted = any(
                    assignment.start_time < unavailable_until
                    and assignment.end_time > event.event_timestamp
                    if unavailable_until is not None
                    else assignment.end_time > event.event_timestamp
                    for assignment in future_assignments
                )
                if not impacted:
                    return "No scheduled task overlaps the worker's unavailable interval."
            if event.event_type == "worker_availability_changed":
                from app.models import Worker

                worker = db.get(Worker, worker_id)
                if worker is not None and all(
                    any(
                        window.availability_type == "available"
                        and window.start_time <= assignment.start_time
                        and assignment.end_time <= window.end_time
                        for window in worker.availability
                    )
                    for assignment in future_assignments
                ):
                    return "All future assignments still fit the updated availability windows."
            if event.event_type == "skill_profile_changed":
                return None
        if (
            event.event_type == "task_cancelled"
            and _assignment(db, schedule.id, event.task_id) is None
        ):
            return "The cancelled task has no assignment in the active schedule."
        return None


def _assignment(db: Session, schedule_id: UUID, task_id: UUID) -> Assignment | None:
    return db.scalar(
        select(Assignment).where(
            Assignment.schedule_id == schedule_id,
            Assignment.task_id == task_id,
        )
    )
