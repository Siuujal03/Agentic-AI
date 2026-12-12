from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.prd import ParsedTaskGraph
from app.schemas.project import require_aware
from app.schemas.task import TaskSkillInput

__all__ = ["ParsedTaskGraph", "PlannedDependency", "PlannedTask", "ProposedAssignment"]


class PlannedTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=240)
    description: str | None = None
    duration: Decimal = Field(gt=0)
    release_time: datetime | None = None
    required_skills: list[TaskSkillInput] = Field(default_factory=list)

    @field_validator("release_time")
    @classmethod
    def release_time_is_aware(cls, value: datetime | None) -> datetime | None:
        return require_aware(value)


class PlannedDependency(BaseModel):
    predecessor_external_id: str
    successor_external_id: str


class ScheduleProblem(BaseModel):
    project_ids: list[UUID]
    task_ids: list[UUID]
    workforce_ids: list[UUID]
    configuration: dict[str, Any] = Field(default_factory=dict)


class ProposedAssignment(BaseModel):
    task_id: UUID
    worker_id: UUID
    start_time: datetime
    end_time: datetime

    @field_validator("start_time", "end_time")
    @classmethod
    def timestamp_is_aware(cls, value: datetime) -> datetime:
        result = require_aware(value)
        if result is None:
            raise ValueError("Datetime values are required.")
        return result

    @model_validator(mode="after")
    def interval_is_positive(self) -> "ProposedAssignment":
        if self.start_time >= self.end_time:
            raise ValueError("start_time must be earlier than end_time.")
        return self


class ScheduleProposal(BaseModel):
    assignments: list[ProposedAssignment]
    objective_value: Decimal | None = None
    diagnostics: dict[str, Any] = Field(default_factory=dict)
