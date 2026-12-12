from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.common import Page
from app.schemas.project import require_aware
from app.schemas.workforce import AvailabilityType


class EventBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_timestamp: datetime = Field(
        default_factory=lambda: datetime.now(UTC).replace(microsecond=0)
    )
    schedule_id: UUID | None = None
    is_simulated: bool = False

    @field_validator("event_timestamp")
    @classmethod
    def timestamp_is_aware(cls, value: datetime) -> datetime:
        result = _require_whole_second(value)
        if result is None:
            raise ValueError("event_timestamp is required.")
        return result


class TaskCompletedEvent(EventBase):
    event_type: Literal["task_completed"]
    task_id: UUID
    worker_id: UUID | None = None
    actual_start_time: datetime | None = None

    @field_validator("actual_start_time")
    @classmethod
    def actual_start_is_aware(cls, value: datetime | None) -> datetime | None:
        return _require_whole_second(value)


class TaskStartedEvent(EventBase):
    event_type: Literal["task_started"]
    task_id: UUID
    worker_id: UUID


class TaskDelayedEvent(EventBase):
    event_type: Literal["task_delayed"]
    task_id: UUID
    new_release_time: datetime

    @field_validator("new_release_time")
    @classmethod
    def release_time_is_aware(cls, value: datetime) -> datetime:
        result = _require_whole_second(value)
        if result is None:
            raise ValueError("new_release_time is required.")
        return result


class WorkerAbsentEvent(EventBase):
    event_type: Literal["worker_absent"]
    worker_id: UUID
    unavailable_until: datetime

    @field_validator("unavailable_until")
    @classmethod
    def unavailable_until_is_aware(cls, value: datetime) -> datetime:
        result = _require_whole_second(value)
        if result is None:
            raise ValueError("unavailable_until is required.")
        return result

    @model_validator(mode="after")
    def absence_interval_is_positive(self) -> WorkerAbsentEvent:
        if self.unavailable_until <= self.event_timestamp:
            raise ValueError("unavailable_until must be later than event_timestamp.")
        return self


class WorkerUnavailableEvent(EventBase):
    event_type: Literal["worker_unavailable"]
    worker_id: UUID
    unavailable_until: datetime | None = None

    @field_validator("unavailable_until")
    @classmethod
    def unavailable_until_is_aware(cls, value: datetime | None) -> datetime | None:
        return _require_whole_second(value)

    @model_validator(mode="after")
    def interval_is_positive(self) -> WorkerUnavailableEvent:
        if self.unavailable_until is not None and self.unavailable_until <= self.event_timestamp:
            raise ValueError("unavailable_until must be later than event_timestamp.")
        return self


class AvailabilityWindowInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_time: datetime
    end_time: datetime
    availability_type: AvailabilityType = "available"

    @field_validator("start_time", "end_time")
    @classmethod
    def window_datetime_is_aware(cls, value: datetime) -> datetime:
        result = _require_whole_second(value)
        if result is None:
            raise ValueError("Availability window datetimes are required.")
        return result

    @model_validator(mode="after")
    def interval_is_positive(self) -> AvailabilityWindowInput:
        if self.start_time >= self.end_time:
            raise ValueError("start_time must be earlier than end_time.")
        return self


class WorkerAvailabilityChangedEvent(EventBase):
    event_type: Literal["worker_availability_changed"]
    worker_id: UUID
    availability: list[AvailabilityWindowInput]


class TaskCancelledEvent(EventBase):
    event_type: Literal["task_cancelled"]
    task_id: UUID
    reason: str | None = Field(default=None, max_length=4000)


class RequiredSkillInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    proficiency_level: int = Field(ge=1, le=5)


class NewTaskIntroducedEvent(EventBase):
    event_type: Literal["new_task_introduced"]
    project_id: UUID
    title: str = Field(min_length=1, max_length=240)
    description: str | None = None
    duration: Decimal = Field(gt=0)
    release_time: datetime | None = None
    required_skills: list[RequiredSkillInput] = Field(default_factory=list)
    dependencies: list[UUID] = Field(default_factory=list)
    priority: int = Field(default=1, ge=0)

    @field_validator("release_time")
    @classmethod
    def release_time_is_aware(cls, value: datetime | None) -> datetime | None:
        return _require_whole_second(value)

    @field_validator("duration")
    @classmethod
    def duration_is_whole_seconds(cls, value: Decimal) -> Decimal:
        if (value * Decimal(3600)) != (value * Decimal(3600)).to_integral_value():
            raise ValueError("duration must convert to whole seconds.")
        return value

    @model_validator(mode="after")
    def task_references_are_unique(self) -> NewTaskIntroducedEvent:
        if len(set(self.dependencies)) != len(self.dependencies):
            raise ValueError("dependencies must be unique.")
        normalized_names = [item.name.strip().casefold() for item in self.required_skills]
        if len(set(normalized_names)) != len(normalized_names):
            raise ValueError("Required skill names must be unique after normalization.")
        return self


class NewProjectIntroducedEvent(EventBase):
    event_type: Literal["new_project_introduced"]
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    start_date: datetime | None = None
    deadline: datetime
    priority: int = Field(default=1, ge=0)

    @field_validator("start_date", "deadline")
    @classmethod
    def project_dates_are_aware(cls, value: datetime | None) -> datetime | None:
        return _require_whole_second(value)

    @model_validator(mode="after")
    def project_dates_are_ordered(self) -> NewProjectIntroducedEvent:
        if self.start_date is not None and self.start_date > self.deadline:
            raise ValueError("start_date must be earlier than or equal to deadline.")
        return self


class TaskDurationChangedEvent(EventBase):
    event_type: Literal["task_duration_changed"]
    task_id: UUID
    duration: Decimal = Field(gt=0)

    @field_validator("duration")
    @classmethod
    def duration_is_whole_seconds(cls, value: Decimal) -> Decimal:
        if (value * Decimal(3600)) != (value * Decimal(3600)).to_integral_value():
            raise ValueError("duration must convert to whole seconds.")
        return value


class TaskPriorityChangedEvent(EventBase):
    event_type: Literal["task_priority_changed"]
    task_id: UUID
    priority: int = Field(ge=0)


class DeadlineChangedEvent(EventBase):
    event_type: Literal["deadline_changed"]
    project_id: UUID
    deadline: datetime

    @field_validator("deadline")
    @classmethod
    def deadline_is_aware(cls, value: datetime) -> datetime:
        result = _require_whole_second(value)
        if result is None:
            raise ValueError("deadline is required.")
        return result


class WorkerSkillInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    proficiency_level: int = Field(ge=1, le=5)


class SkillProfileChangedEvent(EventBase):
    event_type: Literal["skill_profile_changed"]
    worker_id: UUID
    skills: list[WorkerSkillInput]

    @model_validator(mode="after")
    def skills_are_unique(self) -> SkillProfileChangedEvent:
        names = [item.name.strip().casefold() for item in self.skills]
        if len(names) != len(set(names)):
            raise ValueError("Skill names must be unique after normalization.")
        return self


EventInput = Annotated[
    TaskCompletedEvent
    | TaskStartedEvent
    | TaskDelayedEvent
    | WorkerAbsentEvent
    | WorkerUnavailableEvent
    | WorkerAvailabilityChangedEvent
    | TaskCancelledEvent
    | NewTaskIntroducedEvent
    | NewProjectIntroducedEvent
    | TaskDurationChangedEvent
    | TaskPriorityChangedEvent
    | DeadlineChangedEvent
    | SkillProfileChangedEvent,
    Field(discriminator="event_type"),
]


class ScheduleEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    schedule_id: UUID | None
    event_type: str
    task_id: UUID | None
    worker_id: UUID | None
    event_timestamp: datetime
    event_payload: dict
    is_simulated: bool
    processing_status: str
    processing_error: str | None
    processing_result: dict | None


class ReplanningTriggerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_ids: list[UUID] = Field(min_length=1)
    reassignment_penalty_weight: Decimal | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def event_ids_are_unique(self) -> ReplanningTriggerRequest:
        if len(self.event_ids) != len(set(self.event_ids)):
            raise ValueError("event_ids must be unique.")
        return self


class ReplanningRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    previous_schedule_id: UUID
    new_schedule_id: UUID | None
    workflow_run_id: UUID | None
    event_ids: list[str]
    status: str
    is_simulated: bool
    affected_task_ids: list[str]
    unaffected_task_ids: list[str]
    assignment_changes: list[dict]
    start_time_changes: list[dict]
    objective_before: Decimal | None
    objective_after: Decimal | None
    objective_change: Decimal | None
    validation_status: bool | None
    replanning_latency_ms: int | None
    approval_status: str | None
    scenario_result: dict | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime


class ScheduleChangesRead(BaseModel):
    previous_schedule_id: UUID
    new_schedule_id: UUID
    event_ids: list[str]
    affected_task_ids: list[str]
    unaffected_task_ids: list[str]
    assignment_changes: list[dict]
    start_time_changes: list[dict]
    objective_change: Decimal | None
    validation_status: bool | None
    replanning_latency_ms: int | None
    approval_status: str | None


EventPage = Page[ScheduleEventRead]


class EventBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[EventInput] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def event_modes_are_consistent(self) -> EventBatch:
        if len({event.is_simulated for event in self.events}) > 1:
            raise ValueError("A batch cannot mix simulated and operational events.")
        schedule_ids = {event.schedule_id for event in self.events if event.schedule_id}
        if len(schedule_ids) > 1:
            raise ValueError("A batch must refer to one schedule.")
        return self


class EventProcessingResponse(BaseModel):
    events: list[ScheduleEventRead]
    replanning_run: ReplanningRunRead | None = None
    no_op_reason: str | None = None


def _require_whole_second(value: datetime | None) -> datetime | None:
    result = require_aware(value)
    if result is not None and result.microsecond:
        raise ValueError("Datetime values must align to the one-second scheduling resolution.")
    return result
