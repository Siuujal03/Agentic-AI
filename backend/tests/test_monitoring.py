from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import numpy as np
import pytest
from app.models import (
    Assignment,
    Project,
    ReplanningRun,
    Schedule,
    ScheduleEvent,
    Skill,
    Task,
    TaskSkillRequirement,
    Worker,
    WorkerAvailability,
    WorkerSkill,
)
from app.schemas.events import (
    EventBatch,
    EventInput,
    TaskCompletedEvent,
    TaskDurationChangedEvent,
    TaskPriorityChangedEvent,
    TaskStartedEvent,
    WorkerUnavailableEvent,
)
from app.schemas.scheduling import ObjectiveWeights, ScheduleSolveRequest
from app.schemas.workflow import WorkflowDecisionRequest
from app.services.event_mutations import apply_event_mutation
from app.services.matching import MatchingService
from app.services.monitoring import MonitoringService
from app.services.replanning import ReplanningService
from app.services.scheduling import SchedulingService
from app.services.workflows import WorkflowService
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

PLANNING_START = datetime(2027, 2, 1, tzinfo=UTC)
EVENT_TIME = PLANNING_START + timedelta(days=1)


class FakeEncoder:
    model_name = "test/monitoring-encoder"
    model_revision = "test-revision"
    encoder_version = "test-version"
    dimension = 384

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        return np.ones((len(texts), self.dimension), dtype=np.float32)


class MockProvider:
    async def generate_structured_output(self, prompt: str, output_schema: type) -> Any:
        _ = prompt, output_schema
        raise AssertionError("Replanning must not parse requirements.")

    async def generate_text(self, prompt: str) -> str:
        _ = prompt
        return "Review the recorded scheduling conflict and intervene."

    def get_provider_name(self) -> str:
        return "mock"

    def get_model_name(self) -> str:
        return "mock-model"

    async def health_check(self) -> bool:
        return True

    async def close(self) -> None:
        return None


def _seed_operational_data(db: Session) -> tuple[Project, Task, Worker]:
    project = Project(
        name="Monitoring Project",
        description="A project used for event and replanning tests.",
        start_date=PLANNING_START,
        deadline=PLANNING_START + timedelta(days=30),
        priority=2,
        status="active",
    )
    skill = Skill(name="Python", description="Python implementation")
    worker = Worker(
        name="Worker One",
        role="Engineer",
        capacity=Decimal("40"),
        availability_status="available",
    )
    db.add_all([project, skill, worker])
    db.flush()
    worker.skills.append(WorkerSkill(skill_id=skill.id, proficiency_level=4))
    worker.availability.append(
        WorkerAvailability(
            start_time=PLANNING_START,
            end_time=PLANNING_START + timedelta(days=30),
            availability_type="available",
        )
    )
    task = Task(
        project_id=project.id,
        title="Implement feature",
        description="Implement the planned feature.",
        duration=Decimal("2"),
        release_time=PLANNING_START,
        priority=1,
        status="pending",
        source="test",
    )
    db.add(task)
    db.flush()
    task.skill_requirements.append(TaskSkillRequirement(skill_id=skill.id, proficiency_level=3))
    db.commit()
    return project, task, worker


def _make_approved_schedule(
    db: Session,
) -> tuple[Schedule, Task, MatchingService]:
    project, task, _ = _seed_operational_data(db)
    matcher = MatchingService(encoder=FakeEncoder())
    scheduler = SchedulingService(matcher=matcher)
    result = scheduler.solve(
        db,
        ScheduleSolveRequest(
            project_ids=[project.id],
            planning_start=PLANNING_START,
            objective_weights=ObjectiveWeights(
                alpha=Decimal("1"),
                beta=Decimal("0"),
                gamma=Decimal("0"),
                delta=Decimal("0"),
            ),
            time_limit_seconds=5,
        ),
        "planner",
    )
    schedule = db.get(Schedule, result.schedule_id)
    assert schedule is not None
    schedule.status = "approved"
    schedule.approved_at = PLANNING_START
    schedule.approved_by = "planner"
    assignments = list(db.scalars(select(Assignment).where(Assignment.schedule_id == schedule.id)))
    for assignment in assignments:
        assignment.assignment_status = "scheduled"
    db.commit()
    return schedule, task, matcher


def _workflow(matcher: MatchingService) -> WorkflowService:
    return WorkflowService(
        provider=MockProvider(),
        checkpointer=InMemorySaver(),
        matcher=matcher,
        scheduler=SchedulingService(matcher=matcher),
    )


def _event_record(event: EventInput) -> ScheduleEvent:
    return ScheduleEvent(
        event_type=event.event_type,
        task_id=getattr(event, "task_id", None),
        worker_id=getattr(event, "worker_id", None),
        event_timestamp=event.event_timestamp,
        event_payload=event.model_dump(mode="json", exclude={"event_type"}),
        is_simulated=event.is_simulated,
        processing_status="received",
    )


@pytest.mark.parametrize(
    ("event_type", "specific_fields"),
    [
        ("task_started", {"task_id": "task", "worker_id": "worker"}),
        (
            "task_completed",
            {
                "task_id": "task",
                "worker_id": "worker",
                "actual_start_time": EVENT_TIME.isoformat(),
            },
        ),
        ("task_delayed", {"task_id": "task", "new_release_time": EVENT_TIME.isoformat()}),
        (
            "worker_absent",
            {
                "worker_id": "worker",
                "unavailable_until": (EVENT_TIME + timedelta(hours=4)).isoformat(),
            },
        ),
        (
            "worker_unavailable",
            {
                "worker_id": "worker",
                "unavailable_until": (EVENT_TIME + timedelta(hours=4)).isoformat(),
            },
        ),
        (
            "worker_availability_changed",
            {
                "worker_id": "worker",
                "availability": [
                    {
                        "start_time": PLANNING_START.isoformat(),
                        "end_time": (PLANNING_START + timedelta(days=30)).isoformat(),
                    }
                ],
            },
        ),
        ("task_cancelled", {"task_id": "task"}),
        (
            "new_task_introduced",
            {
                "project_id": "project",
                "title": "New task",
                "duration": "1",
                "required_skills": [{"name": "Python", "proficiency_level": 2}],
            },
        ),
        (
            "new_project_introduced",
            {
                "name": "New project",
                "deadline": (PLANNING_START + timedelta(days=20)).isoformat(),
            },
        ),
        ("task_duration_changed", {"task_id": "task", "duration": "3"}),
        ("task_priority_changed", {"task_id": "task", "priority": 5}),
        (
            "deadline_changed",
            {
                "project_id": "project",
                "deadline": (PLANNING_START + timedelta(days=20)).isoformat(),
            },
        ),
        (
            "skill_profile_changed",
            {
                "worker_id": "worker",
                "skills": [{"name": "Python", "proficiency_level": 5}],
            },
        ),
    ],
)
def test_each_supported_event_mutates_its_domain_state(
    engine: Engine,
    event_type: str,
    specific_fields: dict[str, Any],
) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        project, task, worker = _seed_operational_data(db)
        ids = {"task": str(task.id), "worker": str(worker.id), "project": str(project.id)}
        payload = {
            "event_type": event_type,
            "event_timestamp": EVENT_TIME.isoformat(),
            **{
                key: ids[value] if isinstance(value, str) and value in ids else value
                for key, value in specific_fields.items()
            },
        }
        parsed = TypeAdapter(EventInput).validate_python(payload)
        result = apply_event_mutation(db, parsed, _event_record(parsed), "tester")
        db.commit()

        if event_type == "task_started":
            updated_task = db.get(Task, task.id)
            assert updated_task is not None and updated_task.status == "in_progress"
        elif event_type == "task_completed":
            updated_task = db.get(Task, task.id)
            assert updated_task is not None and updated_task.status == "completed"
        elif event_type == "task_cancelled":
            updated_task = db.get(Task, task.id)
            assert updated_task is not None and updated_task.status == "cancelled"
        elif event_type == "task_delayed":
            updated_task = db.get(Task, task.id)
            assert updated_task is not None and updated_task.release_time == EVENT_TIME
        elif event_type == "task_duration_changed":
            updated_task = db.get(Task, task.id)
            assert updated_task is not None and updated_task.duration == Decimal("3")
        elif event_type == "task_priority_changed":
            updated_task = db.get(Task, task.id)
            assert updated_task is not None and updated_task.priority == 5
        elif event_type == "deadline_changed":
            updated_project = db.get(Project, project.id)
            assert updated_project is not None
            assert updated_project.deadline == PLANNING_START + timedelta(days=20)
        elif event_type == "new_task_introduced":
            assert result["created_task_id"]
            assert db.scalar(select(func.count()).select_from(Task)) == 2
        elif event_type == "new_project_introduced":
            assert result["created_project_id"]
            assert db.scalar(select(func.count()).select_from(Project)) == 2
        elif event_type in {"worker_absent", "worker_unavailable"}:
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(WorkerAvailability)
                    .where(WorkerAvailability.availability_type == "unavailable")
                )
                == 1
            )
        elif event_type == "worker_availability_changed":
            worker = db.get(Worker, worker.id)
            assert worker is not None
            assert len(worker.availability) == 1
            assert worker.availability[0].availability_type == "available"
        elif event_type == "skill_profile_changed":
            worker = db.get(Worker, worker.id)
            assert worker is not None
            assert worker.skills[0].proficiency_level == 5


def test_priority_event_is_recorded_as_a_no_op_without_replanning(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        _, task, matcher = _make_approved_schedule(db)
        monitoring = MonitoringService(ReplanningService(_workflow(matcher)))
        response = asyncio.run(
            monitoring.ingest(
                db,
                TaskPriorityChangedEvent(
                    event_type="task_priority_changed",
                    task_id=task.id,
                    priority=4,
                    event_timestamp=EVENT_TIME,
                ),
                "manager",
            )
        )

        assert response.replanning_run is None
        assert response.no_op_reason is not None
        assert "not part" in response.no_op_reason
        assert response.events[0].processing_status == "no_op"
        updated_task = db.get(Task, task.id)
        assert updated_task is not None and updated_task.priority == 4
        assert db.scalar(select(func.count()).select_from(ReplanningRun)) == 0


def test_task_started_on_schedule_is_a_no_op(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        schedule, task, matcher = _make_approved_schedule(db)
        assignment = db.scalar(
            select(Assignment).where(
                Assignment.schedule_id == schedule.id,
                Assignment.task_id == task.id,
            )
        )
        assert assignment is not None
        monitoring = MonitoringService(ReplanningService(_workflow(matcher)))
        response = asyncio.run(
            monitoring.ingest(
                db,
                TaskStartedEvent(
                    event_type="task_started",
                    task_id=task.id,
                    worker_id=assignment.worker_id,
                    schedule_id=schedule.id,
                    event_timestamp=assignment.start_time,
                ),
                "manager",
            )
        )

        assert response.replanning_run is None
        assert response.events[0].processing_status == "no_op"
        updated_task = db.get(Task, task.id)
        assert updated_task is not None and updated_task.status == "in_progress"


def test_event_can_explicitly_target_another_approved_schedule(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        first_schedule, task, matcher = _make_approved_schedule(db)
        db.add(
            Schedule(
                status="approved",
                approved_at=EVENT_TIME,
                approved_by="planner",
            )
        )
        db.commit()

        response = asyncio.run(
            MonitoringService(ReplanningService(_workflow(matcher))).ingest(
                db,
                TaskPriorityChangedEvent(
                    event_type="task_priority_changed",
                    task_id=task.id,
                    priority=4,
                    schedule_id=first_schedule.id,
                    event_timestamp=EVENT_TIME,
                ),
                "manager",
            )
        )
        assert response.events[0].schedule_id == first_schedule.id
        assert response.replanning_run is None


def test_operational_replan_waits_for_approval_then_supersedes_base_schedule(
    engine: Engine,
) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        previous, task, matcher = _make_approved_schedule(db)
        workflow = _workflow(matcher)
        monitoring = MonitoringService(ReplanningService(workflow))
        payload = EventBatch(
            events=[
                TaskPriorityChangedEvent(
                    event_type="task_priority_changed",
                    task_id=task.id,
                    priority=3,
                    event_timestamp=EVENT_TIME,
                ),
                TaskDurationChangedEvent(
                    event_type="task_duration_changed",
                    task_id=task.id,
                    duration=Decimal("3"),
                    event_timestamp=EVENT_TIME,
                ),
            ]
        )
        pending = asyncio.run(monitoring.ingest(db, payload, "manager"))

        assert pending.replanning_run is not None
        assert pending.replanning_run.status == "awaiting_approval"
        assert pending.replanning_run.workflow_run_id is not None
        assert pending.replanning_run.new_schedule_id is not None
        assert pending.replanning_run.is_simulated is False
        previous_in_db = db.get(Schedule, previous.id)
        updated_task = db.get(Task, task.id)
        assert previous_in_db is not None and previous_in_db.status == "approved"
        assert updated_task is not None and updated_task.duration == Decimal("3")
        assert len(pending.replanning_run.event_ids) == 2
        assert pending.replanning_run.validation_status is True

        asyncio.run(
            workflow.decide(
                db,
                pending.replanning_run.workflow_run_id,
                "approved",
                request=WorkflowDecisionRequest(comment="Approved after review."),
                actor="approver",
            )
        )
        db.refresh(previous)
        replanning_run = db.get(ReplanningRun, pending.replanning_run.id)
        candidate = db.get(Schedule, pending.replanning_run.new_schedule_id)
        assert replanning_run is not None and replanning_run.status == "approved"
        assert candidate is not None and candidate.status == "approved"
        assert previous.status == "superseded"
        assert previous.superseded_by_schedule_id == candidate.id
        assert replanning_run.assignment_changes == []
        assert replanning_run.start_time_changes
        for event_id in replanning_run.event_ids:
            event_record = db.get(ScheduleEvent, UUID(event_id))
            assert event_record is not None and event_record.processing_status == "approved"


def test_active_tasks_are_frozen_at_actual_times(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        schedule, task, matcher = _make_approved_schedule(db)
        assignment = db.scalar(
            select(Assignment).where(
                Assignment.schedule_id == schedule.id,
                Assignment.task_id == task.id,
            )
        )
        assert assignment is not None
        workflow = _workflow(matcher)
        monitoring = MonitoringService(ReplanningService(workflow))
        actual_start = assignment.start_time + timedelta(hours=1)
        started = asyncio.run(
            monitoring.ingest(
                db,
                TaskStartedEvent(
                    event_type="task_started",
                    task_id=task.id,
                    worker_id=assignment.worker_id,
                    schedule_id=schedule.id,
                    event_timestamp=actual_start,
                ),
                "manager",
            )
        )
        run = started.replanning_run
        assert run is not None and run.status == "awaiting_approval"
        assert run.new_schedule_id is not None and run.workflow_run_id is not None
        candidate = db.get(Schedule, run.new_schedule_id)
        assert candidate is not None and candidate.result_payload is not None
        frozen_active = candidate.result_payload["assignments"][0]
        assert frozen_active["worker_id"] == str(assignment.worker_id)
        assert datetime.fromisoformat(frozen_active["start_time"]) == actual_start
        asyncio.run(
            workflow.decide(
                db,
                run.workflow_run_id,
                "rejected",
                request=WorkflowDecisionRequest(comment="Test active-task freeze."),
                actor="approver",
            )
        )
        db.refresh(schedule)
        assert schedule.status == "approved"


def test_completed_tasks_are_frozen_at_actual_times(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        schedule, task, matcher = _make_approved_schedule(db)
        assignment = db.scalar(
            select(Assignment).where(
                Assignment.schedule_id == schedule.id,
                Assignment.task_id == task.id,
            )
        )
        assert assignment is not None
        workflow = _workflow(matcher)
        monitoring = MonitoringService(ReplanningService(workflow))
        actual_completion = assignment.end_time + timedelta(hours=1)
        completed = asyncio.run(
            monitoring.ingest(
                db,
                TaskCompletedEvent(
                    event_type="task_completed",
                    task_id=task.id,
                    worker_id=assignment.worker_id,
                    actual_start_time=assignment.start_time,
                    schedule_id=schedule.id,
                    event_timestamp=actual_completion,
                ),
                "manager",
            )
        )
        assert completed.replanning_run is not None
        assert completed.replanning_run.status == "awaiting_approval"
        candidate = db.get(Schedule, completed.replanning_run.new_schedule_id)
        assert candidate is not None and candidate.result_payload is not None
        frozen_completed = candidate.result_payload["assignments"][0]
        assert frozen_completed["worker_id"] == str(assignment.worker_id)
        assert datetime.fromisoformat(frozen_completed["start_time"]) == assignment.start_time


def test_worker_unavailable_infeasibility_escalates_without_replacing_schedule(
    engine: Engine,
) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        schedule, _, matcher = _make_approved_schedule(db)
        worker = db.scalar(select(Worker).where(Worker.name == "Worker One"))
        assert worker is not None
        monitoring = MonitoringService(ReplanningService(_workflow(matcher)))
        response = asyncio.run(
            monitoring.ingest(
                db,
                WorkerUnavailableEvent(
                    event_type="worker_unavailable",
                    worker_id=worker.id,
                    schedule_id=schedule.id,
                    event_timestamp=PLANNING_START + timedelta(hours=1),
                ),
                "manager",
            )
        )

        assert response.replanning_run is not None
        assert response.replanning_run.status == "needs_intervention"
        assert response.replanning_run.approval_status == "not_eligible"
        assert response.replanning_run.validation_status is False
        assert response.replanning_run.replanning_latency_ms is None
        assert response.events[0].processing_status == "needs_intervention"
        previous = db.get(Schedule, schedule.id)
        assert previous is not None and previous.status == "approved"


def test_rejected_replan_retains_previous_schedule_and_candidate_history(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        previous, task, matcher = _make_approved_schedule(db)
        workflow = _workflow(matcher)
        monitoring = MonitoringService(ReplanningService(workflow))
        response = asyncio.run(
            monitoring.ingest(
                db,
                TaskDurationChangedEvent(
                    event_type="task_duration_changed",
                    task_id=task.id,
                    duration=Decimal("3"),
                    event_timestamp=EVENT_TIME,
                ),
                "manager",
            )
        )
        run = response.replanning_run
        assert run is not None and run.workflow_run_id is not None
        assert run.new_schedule_id is not None
        asyncio.run(
            workflow.decide(
                db,
                run.workflow_run_id,
                "rejected",
                request=WorkflowDecisionRequest(comment="Keep the current schedule."),
                actor="approver",
            )
        )
        previous_in_db = db.get(Schedule, previous.id)
        candidate = db.get(Schedule, run.new_schedule_id)
        persisted_run = db.get(ReplanningRun, run.id)
        event_record = db.get(ScheduleEvent, UUID(run.event_ids[0]))
        assert previous_in_db is not None and previous_in_db.status == "approved"
        assert candidate is not None and candidate.status == "rejected"
        assert persisted_run is not None and persisted_run.status == "rejected"
        assert event_record is not None and event_record.processing_status == "rejected"


def test_simulated_replan_isolated_from_operational_records(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        previous, task, matcher = _make_approved_schedule(db)
        monitoring = MonitoringService(ReplanningService(_workflow(matcher)))
        original_duration = task.duration
        response = asyncio.run(
            monitoring.ingest(
                db,
                TaskDurationChangedEvent(
                    event_type="task_duration_changed",
                    task_id=task.id,
                    duration=Decimal("3"),
                    event_timestamp=EVENT_TIME,
                    is_simulated=True,
                ),
                "researcher",
            )
        )

        assert response.replanning_run is not None
        assert response.replanning_run.status == "simulated"
        assert response.replanning_run.is_simulated is True
        assert response.replanning_run.new_schedule_id is None
        assert response.replanning_run.workflow_run_id is None
        assert response.replanning_run.validation_status is True
        scenario_result = response.replanning_run.scenario_result
        assert scenario_result is not None
        assert scenario_result["schedule_persisted"] is False
        assert "schedule_id" not in scenario_result["schedule_result"]
        updated_task = db.get(Task, task.id)
        previous_in_db = db.get(Schedule, previous.id)
        assert updated_task is not None and updated_task.duration == original_duration
        assert previous_in_db is not None and previous_in_db.status == "approved"
        assert response.events[0].is_simulated is True
        assert response.events[0].processing_status == "simulated"
        assert db.scalar(select(func.count()).select_from(Schedule)) == 1


def test_event_rejects_unauthorized_active_worker_override(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        _, task, matcher = _make_approved_schedule(db)
        other_worker = Worker(name="Other Worker", capacity=Decimal("40"))
        db.add(other_worker)
        db.commit()
        monitoring = MonitoringService(ReplanningService(_workflow(matcher)))
        response = asyncio.run(
            monitoring.ingest(
                db,
                TypeAdapter(EventInput).validate_python(
                    {
                        "event_type": "task_started",
                        "task_id": str(task.id),
                        "worker_id": str(other_worker.id),
                        "event_timestamp": EVENT_TIME.isoformat(),
                    }
                ),
                "manager",
            )
        )
        assert response.replanning_run is None
        assert response.events[0].processing_status == "needs_intervention"
        updated_task = db.get(Task, task.id)
        assert updated_task is not None and updated_task.status == "pending"


def test_replanning_uses_event_timestamp_on_historical_schedule_and_compares_utc_timestamps(
    engine: Engine,
) -> None:
    historical_start = datetime(2026, 1, 1, tzinfo=UTC)
    historical_event = historical_start + timedelta(hours=2)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        project = Project(
            name="Historical Project",
            description="Historical availability window test.",
            start_date=historical_start,
            deadline=historical_start + timedelta(days=2),
            priority=1,
            status="active",
        )
        skill = Skill(name="Python", description="Python")
        worker = Worker(
            name="Historical Worker",
            role="Engineer",
            capacity=Decimal("8"),
            availability_status="available",
        )
        db.add_all([project, skill, worker])
        db.flush()
        worker.skills.append(WorkerSkill(skill_id=skill.id, proficiency_level=4))
        worker.availability.append(
            WorkerAvailability(
                start_time=historical_start,
                end_time=historical_start + timedelta(hours=8),
                availability_type="available",
            )
        )
        task = Task(
            project_id=project.id,
            title="Historical task",
            description="Run within 2026-01-01 window.",
            duration=Decimal("2"),
            release_time=historical_start,
            priority=1,
            status="pending",
            source="test",
        )
        db.add(task)
        db.flush()
        task.skill_requirements.append(TaskSkillRequirement(skill_id=skill.id, proficiency_level=3))
        db.commit()

        matcher = MatchingService(encoder=FakeEncoder())
        scheduler = SchedulingService(matcher=matcher)
        solved = scheduler.solve(
            db,
            ScheduleSolveRequest(
                project_ids=[project.id],
                planning_start=historical_start,
                objective_weights=ObjectiveWeights(
                    alpha=Decimal("1"), beta=Decimal("0"), gamma=Decimal("0"), delta=Decimal("0")
                ),
                time_limit_seconds=5,
            ),
            "planner",
        )
        schedule = db.get(Schedule, solved.schedule_id)
        assert schedule is not None
        schedule.status = "approved"
        schedule.approved_at = historical_start
        schedule.approved_by = "planner"
        for assignment in db.scalars(
            select(Assignment).where(Assignment.schedule_id == schedule.id)
        ):
            assignment.assignment_status = "scheduled"
        db.commit()

        monitoring = MonitoringService(ReplanningService(_workflow(matcher)))
        response = asyncio.run(
            monitoring.ingest(
                db,
                TaskDurationChangedEvent(
                    event_type="task_duration_changed",
                    task_id=task.id,
                    duration=Decimal("3"),
                    event_timestamp=historical_event,
                ),
                "manager",
            )
        )

        assert response.replanning_run is not None
        assert response.replanning_run.status == "awaiting_approval"
        assert response.replanning_run.validation_status is True
        assert response.replanning_run.replanning_latency_ms is not None
        assert response.replanning_run.replanning_latency_ms >= 0

        from app.services.replanning import _compare_assignments

        comparison = _compare_assignments(
            [
                {
                    "task_id": str(task.id),
                    "worker_id": str(worker.id),
                    "start_time": "2026-01-01T02:00:00+00:00",
                }
            ],
            [
                {
                    "task_id": str(task.id),
                    "worker_id": str(worker.id),
                    "start_time": "2026-01-01T02:00:00Z",
                }
            ],
            set(),
        )
        assert comparison["start_time_changes"] == []


def test_simulated_task_completed_resolves_prior_live_task_started_event(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        schedule, task, matcher = _make_approved_schedule(db)
        assignment = db.scalar(
            select(Assignment).where(
                Assignment.schedule_id == schedule.id,
                Assignment.task_id == task.id,
            )
        )
        assert assignment is not None
        monitoring = MonitoringService(ReplanningService(_workflow(matcher)))
        asyncio.run(
            monitoring.ingest(
                db,
                TaskStartedEvent(
                    event_type="task_started",
                    task_id=task.id,
                    worker_id=assignment.worker_id,
                    schedule_id=schedule.id,
                    event_timestamp=assignment.start_time,
                ),
                "manager",
            )
        )
        simulated_complete = asyncio.run(
            monitoring.ingest(
                db,
                TaskCompletedEvent(
                    event_type="task_completed",
                    task_id=task.id,
                    schedule_id=schedule.id,
                    event_timestamp=assignment.end_time + timedelta(hours=1),
                    is_simulated=True,
                ),
                "researcher",
            )
        )
        assert simulated_complete.replanning_run is not None
        assert simulated_complete.replanning_run.status == "simulated"
        assert simulated_complete.replanning_run.validation_status is True
