from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import UTCDateTime

json_type = JSON().with_variant(JSONB(), "postgresql")
embedding_type = JSON().with_variant(Vector(384), "postgresql")


def utc_now() -> datetime:
    return datetime.now(UTC)


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (
        CheckConstraint("priority >= 0", name="priority_nonnegative"),
        Index("ix_projects_status_deadline", "status", "deadline"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text)
    start_date: Mapped[datetime | None] = mapped_column(UTCDateTime())
    deadline: Mapped[datetime | None] = mapped_column(UTCDateTime())
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="planned", index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, onupdate=utc_now)

    tasks: Mapped[list[Task]] = relationship(back_populates="project")
    schedule_links: Mapped[list[ScheduleProject]] = relationship(back_populates="project")


class Worker(Base):
    __tablename__ = "workers"
    __table_args__ = (
        CheckConstraint("capacity >= 0", name="capacity_nonnegative"),
        CheckConstraint(
            "availability_status IN ('available', 'busy', 'unavailable')",
            name="availability_status_valid",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    role: Mapped[str | None] = mapped_column(String(120))
    capacity: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    availability_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="available"
    )
    working_hours: Mapped[dict[str, Any] | None] = mapped_column(json_type)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    skills: Mapped[list[WorkerSkill]] = relationship(
        back_populates="worker", cascade="all, delete-orphan"
    )
    availability: Mapped[list[WorkerAvailability]] = relationship(
        back_populates="worker", cascade="all, delete-orphan"
    )
    assignments: Mapped[list[Assignment]] = relationship(back_populates="worker")


class Skill(Base):
    __tablename__ = "skills"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True, index=True)
    description: Mapped[str | None] = mapped_column(Text)

    workers: Mapped[list[WorkerSkill]] = relationship(
        back_populates="skill", cascade="all, delete-orphan"
    )
    task_requirements: Mapped[list[TaskSkillRequirement]] = relationship(back_populates="skill")


class WorkerSkill(Base):
    __tablename__ = "worker_skills"
    __table_args__ = (
        CheckConstraint("proficiency_level BETWEEN 1 AND 5", name="proficiency_level_valid"),
        Index("ix_worker_skills_skill_worker", "skill_id", "worker_id"),
    )

    worker_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workers.id", ondelete="CASCADE"), primary_key=True
    )
    skill_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("skills.id", ondelete="RESTRICT"), primary_key=True
    )
    proficiency_level: Mapped[int] = mapped_column(Integer, nullable=False)

    worker: Mapped[Worker] = relationship(back_populates="skills")
    skill: Mapped[Skill] = relationship(back_populates="workers")


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint("duration > 0", name="duration_positive"),
        CheckConstraint("priority >= 0", name="priority_nonnegative"),
        Index("ix_tasks_project_status", "project_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    duration: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    release_time: Mapped[datetime | None] = mapped_column(UTCDateTime())
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    source: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    project: Mapped[Project] = relationship(back_populates="tasks")
    skill_requirements: Mapped[list[TaskSkillRequirement]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )
    predecessor_links: Mapped[list[TaskDependency]] = relationship(
        foreign_keys="TaskDependency.successor_task_id",
        back_populates="successor",
        cascade="all, delete-orphan",
    )
    successor_links: Mapped[list[TaskDependency]] = relationship(
        foreign_keys="TaskDependency.predecessor_task_id",
        back_populates="predecessor",
        cascade="all, delete-orphan",
    )
    assignments: Mapped[list[Assignment]] = relationship(back_populates="task")


class TaskSkillRequirement(Base):
    __tablename__ = "task_skill_requirements"
    __table_args__ = (
        CheckConstraint("proficiency_level BETWEEN 1 AND 5", name="proficiency_level_valid"),
        Index("ix_task_skill_requirements_skill_task", "skill_id", "task_id"),
    )

    task_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    )
    skill_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("skills.id", ondelete="RESTRICT"), primary_key=True
    )
    proficiency_level: Mapped[int] = mapped_column(Integer, nullable=False)

    task: Mapped[Task] = relationship(back_populates="skill_requirements")
    skill: Mapped[Skill] = relationship(back_populates="task_requirements")


class TaskDependency(Base):
    __tablename__ = "task_dependencies"
    __table_args__ = (
        CheckConstraint("predecessor_task_id != successor_task_id", name="tasks_distinct"),
        Index("ix_task_dependencies_successor", "successor_task_id"),
    )

    predecessor_task_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    )
    successor_task_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    )

    predecessor: Mapped[Task] = relationship(
        foreign_keys=[predecessor_task_id], back_populates="successor_links"
    )
    successor: Mapped[Task] = relationship(
        foreign_keys=[successor_task_id], back_populates="predecessor_links"
    )


class WorkerAvailability(Base):
    __tablename__ = "worker_availability"
    __table_args__ = (
        CheckConstraint("start_time < end_time", name="interval_positive"),
        Index("ix_worker_availability_worker_time", "worker_id", "start_time", "end_time"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    worker_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workers.id", ondelete="CASCADE"), nullable=False
    )
    start_time: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    end_time: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    availability_type: Mapped[str] = mapped_column(String(32), nullable=False, default="available")

    worker: Mapped[Worker] = relationship(back_populates="availability")


class Schedule(Base):
    __tablename__ = "schedules"
    __table_args__ = (
        UniqueConstraint("series_id", "version", name="uq_schedules_series_version"),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint(
            "status IN ('draft', 'proposed', 'validated', 'approved', 'rejected', "
            "'published', 'infeasible', 'superseded')",
            name="status_valid",
        ),
        Index("ix_schedules_status_created", "status", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    series_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, default=uuid4)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="proposed")
    objective_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    objective_formulation: Mapped[str | None] = mapped_column(String(80))
    objective_weights: Mapped[dict[str, Any] | None] = mapped_column(json_type)
    solver_name: Mapped[str | None] = mapped_column(String(80))
    solver_version: Mapped[str | None] = mapped_column(String(200))
    solver_status: Mapped[str | None] = mapped_column(String(40))
    solver_wall_time_ms: Mapped[int | None] = mapped_column(Integer)
    objective_breakdown: Mapped[dict[str, Any] | None] = mapped_column(json_type)
    validation_result: Mapped[dict[str, Any] | None] = mapped_column(json_type)
    infeasibility_explanation: Mapped[str | None] = mapped_column(Text)
    input_snapshot: Mapped[dict[str, Any] | None] = mapped_column(json_type)
    solver_configuration: Mapped[dict[str, Any] | None] = mapped_column(json_type)
    result_payload: Mapped[dict[str, Any] | None] = mapped_column(json_type)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    approved_by: Mapped[str | None] = mapped_column(String(200))
    superseded_by_schedule_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("schedules.id", ondelete="RESTRICT")
    )

    projects: Mapped[list[ScheduleProject]] = relationship(
        back_populates="schedule", cascade="all, delete-orphan"
    )
    assignments: Mapped[list[Assignment]] = relationship(back_populates="schedule")
    events: Mapped[list[ScheduleEvent]] = relationship(back_populates="schedule")


class ScheduleProject(Base):
    __tablename__ = "schedule_projects"
    __table_args__ = (Index("ix_schedule_projects_project", "project_id"),)

    schedule_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("schedules.id", ondelete="CASCADE"), primary_key=True
    )
    project_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("projects.id", ondelete="RESTRICT"), primary_key=True
    )

    schedule: Mapped[Schedule] = relationship(back_populates="projects")
    project: Mapped[Project] = relationship(back_populates="schedule_links")


class Assignment(Base):
    __tablename__ = "assignments"
    __table_args__ = (
        UniqueConstraint("schedule_id", "task_id", name="uq_assignments_schedule_task"),
        CheckConstraint("start_time < end_time", name="interval_positive"),
        CheckConstraint(
            "assignment_status IN ('proposed', 'scheduled', 'active', 'completed', 'cancelled')",
            name="status_valid",
        ),
        Index("ix_assignments_worker_time", "worker_id", "start_time", "end_time"),
        Index("ix_assignments_task_status", "task_id", "assignment_status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    schedule_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("schedules.id", ondelete="RESTRICT"), nullable=False
    )
    task_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="RESTRICT"), nullable=False
    )
    worker_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workers.id", ondelete="RESTRICT"), nullable=False
    )
    start_time: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    end_time: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    assignment_status: Mapped[str] = mapped_column(String(24), nullable=False, default="proposed")

    schedule: Mapped[Schedule] = relationship(back_populates="assignments")
    task: Mapped[Task] = relationship(back_populates="assignments")
    worker: Mapped[Worker] = relationship(back_populates="assignments")


class ScheduleEvent(Base):
    __tablename__ = "schedule_events"
    __table_args__ = (
        Index("ix_schedule_events_schedule", "schedule_id"),
        Index("ix_schedule_events_event_timestamp", "event_timestamp"),
        Index("ix_schedule_events_task", "task_id"),
        Index("ix_schedule_events_worker", "worker_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    schedule_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("schedules.id", ondelete="RESTRICT")
    )
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    task_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="RESTRICT")
    )
    worker_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workers.id", ondelete="RESTRICT")
    )
    event_timestamp: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    event_payload: Mapped[dict[str, Any]] = mapped_column(json_type, nullable=False, default=dict)
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    processing_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="received", index=True
    )
    processing_error: Mapped[str | None] = mapped_column(Text)
    processing_result: Mapped[dict[str, Any] | None] = mapped_column(json_type)

    schedule: Mapped[Schedule | None] = relationship(back_populates="events")


class ReplanningRun(Base):
    __tablename__ = "replanning_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'awaiting_approval', 'approved', 'rejected', "
            "'needs_intervention', 'failed', 'simulated')",
            name="status_valid",
        ),
        CheckConstraint(
            "replanning_latency_ms IS NULL OR replanning_latency_ms >= 0",
            name="latency_nonnegative",
        ),
        Index("ix_replanning_runs_status_created", "status", "created_at"),
        Index("ix_replanning_runs_previous_schedule", "previous_schedule_id"),
        Index("ix_replanning_runs_new_schedule", "new_schedule_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    previous_schedule_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("schedules.id", ondelete="RESTRICT"), nullable=False
    )
    new_schedule_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("schedules.id", ondelete="RESTRICT")
    )
    workflow_run_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workflow_runs.id", ondelete="RESTRICT")
    )
    event_ids: Mapped[list[str]] = mapped_column(json_type, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="running")
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    affected_task_ids: Mapped[list[str]] = mapped_column(json_type, nullable=False, default=list)
    unaffected_task_ids: Mapped[list[str]] = mapped_column(json_type, nullable=False, default=list)
    assignment_changes: Mapped[list[dict[str, Any]]] = mapped_column(
        json_type, nullable=False, default=list
    )
    start_time_changes: Mapped[list[dict[str, Any]]] = mapped_column(
        json_type, nullable=False, default=list
    )
    objective_before: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    objective_after: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    objective_change: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    validation_status: Mapped[bool | None] = mapped_column(Boolean)
    replanning_latency_ms: Mapped[int | None] = mapped_column(Integer)
    approval_status: Mapped[str | None] = mapped_column(String(24))
    scenario_result: Mapped[dict[str, Any] | None] = mapped_column(json_type)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, onupdate=utc_now)


class AgentExecution(Base):
    __tablename__ = "agent_executions"
    __table_args__ = (
        CheckConstraint("execution_time >= 0", name="execution_time_nonnegative"),
        Index("ix_agent_executions_status_timestamp", "status", "timestamp"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    agent_name: Mapped[str] = mapped_column(String(120), nullable=False)
    input_reference: Mapped[str | None] = mapped_column(Text)
    output_reference: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    error_message: Mapped[str | None] = mapped_column(Text)
    execution_time: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    model_provider: Mapped[str | None] = mapped_column(String(80))
    model_name: Mapped[str | None] = mapped_column(String(160))
    prompt_version: Mapped[str | None] = mapped_column(String(80))
    structured_output: Mapped[dict[str, Any] | None] = mapped_column(json_type)
    validation_result: Mapped[dict[str, Any] | None] = mapped_column(json_type)
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)


class Experiment(Base):
    __tablename__ = "experiments"
    __table_args__ = (Index("ix_experiments_status_started", "status", "started_at"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    experiment_name: Mapped[str] = mapped_column(String(200), nullable=False)
    model_provider: Mapped[str | None] = mapped_column(String(80))
    model_name: Mapped[str | None] = mapped_column(String(160))
    objective_formulation: Mapped[str | None] = mapped_column(String(80))
    dataset_name: Mapped[str | None] = mapped_column(String(200))
    configuration: Mapped[dict[str, Any]] = mapped_column(json_type, nullable=False, default=dict)
    seed: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    metrics: Mapped[list[ExperimentMetric]] = relationship(back_populates="experiment")
    trials: Mapped[list[ExperimentTrial]] = relationship(back_populates="experiment")
    schedule_sources: Mapped[list[ExperimentScheduleSource]] = relationship(
        back_populates="experiment", cascade="all, delete-orphan"
    )


class ExperimentMetric(Base):
    __tablename__ = "experiment_metrics"
    __table_args__ = (
        UniqueConstraint("experiment_id", "metric_name", name="uq_experiment_metrics_name"),
        Index("ix_experiment_metrics_metric_name", "metric_name"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    experiment_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("experiments.id", ondelete="RESTRICT"), nullable=False
    )
    metric_name: Mapped[str] = mapped_column(String(120), nullable=False)
    metric_value: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    metric_unit: Mapped[str | None] = mapped_column(String(80))

    experiment: Mapped[Experiment] = relationship(back_populates="metrics")


class ExperimentTrial(Base):
    __tablename__ = "experiment_trials"
    __table_args__ = (
        CheckConstraint("repetition >= 0", name="repetition_nonnegative"),
        UniqueConstraint(
            "experiment_id",
            "instance_id",
            "baseline",
            "repetition",
            name="uq_experiment_trial_execution",
        ),
        Index("ix_experiment_trials_experiment_baseline", "experiment_id", "baseline"),
        Index("ix_experiment_trials_scenario", "scenario"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    experiment_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("experiments.id", ondelete="RESTRICT"), nullable=False
    )
    instance_id: Mapped[str] = mapped_column(String(160), nullable=False)
    scenario: Mapped[str] = mapped_column(String(80), nullable=False)
    baseline: Mapped[str] = mapped_column(String(80), nullable=False)
    repetition: Mapped[int] = mapped_column(Integer, nullable=False)
    solver_status: Mapped[str | None] = mapped_column(String(40))
    feasible: Mapped[bool | None] = mapped_column(Boolean)
    manual_override: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    metrics: Mapped[dict[str, Any]] = mapped_column(json_type, nullable=False, default=dict)
    result_payload: Mapped[dict[str, Any] | None] = mapped_column(json_type)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    experiment: Mapped[Experiment] = relationship(back_populates="trials")


class ExperimentScheduleSource(Base):
    __tablename__ = "experiment_schedule_sources"
    __table_args__ = (Index("ix_experiment_schedule_sources_schedule", "schedule_id"),)

    experiment_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("experiments.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    schedule_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("schedules.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    input_snapshot_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    result_payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    schedule_status_at_experiment_start: Mapped[str] = mapped_column(String(24), nullable=False)
    objective_formulation: Mapped[str | None] = mapped_column(String(80))
    objective_weights: Mapped[dict[str, Any] | None] = mapped_column(json_type)
    solver_configuration: Mapped[dict[str, Any] | None] = mapped_column(json_type)
    solver_status: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    experiment: Mapped[Experiment] = relationship(back_populates="schedule_sources")
    schedule: Mapped[Schedule] = relationship()


class SkillEmbeddingCache(Base):
    __tablename__ = "skill_embedding_cache"
    __table_args__ = (
        UniqueConstraint(
            "text_hash",
            "embedding_model",
            "model_revision",
            "encoder_version",
            name="uq_skill_embedding_cache_model_text",
        ),
        CheckConstraint("length(text_hash) = 64", name="text_hash_sha256"),
        Index(
            "ix_skill_embedding_cache_model",
            "embedding_model",
            "model_revision",
            "encoder_version",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    normalized_text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(200), nullable=False)
    model_revision: Mapped[str] = mapped_column(String(80), nullable=False)
    encoder_version: Mapped[str] = mapped_column(String(40), nullable=False)
    embedding: Mapped[list[float]] = mapped_column(embedding_type, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)


class MatchingRun(Base):
    __tablename__ = "matching_runs"
    __table_args__ = (
        CheckConstraint("execution_time >= 0", name="execution_time_nonnegative"),
        CheckConstraint("embedding_dimension > 0", name="embedding_dimension_positive"),
        Index("ix_matching_runs_project_created", "project_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    embedding_model: Mapped[str] = mapped_column(String(200), nullable=False)
    model_revision: Mapped[str] = mapped_column(String(80), nullable=False)
    encoder_version: Mapped[str] = mapped_column(String(40), nullable=False)
    embedding_dimension: Mapped[int] = mapped_column(Integer, nullable=False)
    execution_time: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    task_ids: Mapped[list[str]] = mapped_column(json_type, nullable=False)
    worker_ids: Mapped[list[str]] = mapped_column(json_type, nullable=False)
    eligibility_matrix: Mapped[list[list[bool]]] = mapped_column(json_type, nullable=False)
    compatibility_matrix: Mapped[list[list[float | None]]] = mapped_column(
        json_type, nullable=False
    )
    pair_results: Mapped[list[dict[str, Any]]] = mapped_column(json_type, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'awaiting_clarification', 'awaiting_approval', "
            "'needs_intervention', 'approved', 'rejected', 'completed', 'failed')",
            name="status_valid",
        ),
        Index("ix_workflow_runs_status_created", "status", "created_at"),
        Index("ix_workflow_runs_schedule", "schedule_id"),
        Index("ix_workflow_runs_project", "project_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    current_node: Mapped[str | None] = mapped_column(String(80))
    project_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("projects.id", ondelete="RESTRICT")
    )
    schedule_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("schedules.id", ondelete="RESTRICT")
    )
    input_reference: Mapped[str] = mapped_column(Text, nullable=False)
    model_provider: Mapped[str | None] = mapped_column(String(80))
    model_name: Mapped[str | None] = mapped_column(String(160))
    created_by: Mapped[str] = mapped_column(String(200), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text)
    state_json: Mapped[dict[str, Any]] = mapped_column(json_type, nullable=False, default=dict)
    human_decision: Mapped[str | None] = mapped_column(String(16))
    decided_by: Mapped[str | None] = mapped_column(String(200))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, onupdate=utc_now)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    node_logs: Mapped[list[WorkflowNodeLog]] = relationship(back_populates="workflow_run")


class WorkflowNodeLog(Base):
    __tablename__ = "workflow_node_logs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'succeeded', 'failed', 'interrupted')",
            name="status_valid",
        ),
        UniqueConstraint("workflow_run_id", "sequence", name="uq_workflow_node_logs_sequence"),
        Index("ix_workflow_node_logs_run_sequence", "workflow_run_id", "sequence"),
        Index("ix_workflow_node_logs_status_started", "status", "started_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workflow_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workflow_runs.id", ondelete="RESTRICT"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    node_name: Mapped[str] = mapped_column(String(80), nullable=False)
    model_provider: Mapped[str | None] = mapped_column(String(80))
    model_name: Mapped[str | None] = mapped_column(String(160))
    input_reference: Mapped[str] = mapped_column(String(80), nullable=False)
    output_reference: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text)
    human_decision: Mapped[str | None] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    workflow_run: Mapped[WorkflowRun] = relationship(back_populates="node_logs")


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_entity_time", "entity_type", "entity_id", "timestamp"),
        Index("ix_audit_logs_timestamp", "timestamp"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    actor: Mapped[str] = mapped_column(String(200), nullable=False, default="anonymous")
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(120), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(80), nullable=False)
    previous_value: Mapped[dict[str, Any] | None] = mapped_column(json_type)
    new_value: Mapped[dict[str, Any] | None] = mapped_column(json_type)
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
