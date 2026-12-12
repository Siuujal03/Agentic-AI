from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from app.schemas.common import ORMModel
from app.schemas.project import require_aware

TaskStatus = Literal["pending", "ready", "in_progress", "completed", "blocked", "cancelled"]


class TaskSkillInput(ORMModel):
    skill_id: UUID
    proficiency_level: int = Field(ge=1, le=5)


class TaskCreate(ORMModel):
    project_id: UUID
    title: str = Field(min_length=1, max_length=240)
    description: str | None = None
    duration: Decimal = Field(gt=0)
    release_time: datetime | None = None
    required_skills: list[TaskSkillInput] = Field(default_factory=list)
    priority: int = Field(default=1, ge=0)
    status: TaskStatus = "pending"
    source: str | None = Field(default=None, max_length=120)

    @field_validator("release_time")
    @classmethod
    def release_time_is_aware(cls, value: datetime | None) -> datetime | None:
        return require_aware(value)

    @model_validator(mode="after")
    def skills_are_unique(self) -> "TaskCreate":
        ids = [item.skill_id for item in self.required_skills]
        if len(ids) != len(set(ids)):
            raise ValueError("Each required skill may appear only once.")
        return self


class TaskUpdate(ORMModel):
    project_id: UUID | None = None
    title: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = None
    duration: Decimal | None = Field(default=None, gt=0)
    release_time: datetime | None = None
    required_skills: list[TaskSkillInput] | None = None
    priority: int | None = Field(default=None, ge=0)
    status: TaskStatus | None = None
    source: str | None = Field(default=None, max_length=120)

    _non_nullable = field_validator(
        "project_id",
        "title",
        "duration",
        "required_skills",
        "priority",
        "status",
        mode="before",
    )(lambda value: _reject_null(value))

    @field_validator("release_time")
    @classmethod
    def release_time_is_aware(cls, value: datetime | None) -> datetime | None:
        return require_aware(value)

    @model_validator(mode="after")
    def skills_are_unique(self) -> "TaskUpdate":
        if self.required_skills is not None:
            ids = [item.skill_id for item in self.required_skills]
            if len(ids) != len(set(ids)):
                raise ValueError("Each required skill may appear only once.")
        return self


class TaskSkillRead(ORMModel):
    skill_id: UUID
    proficiency_level: int


class TaskRead(ORMModel):
    id: UUID
    project_id: UUID
    title: str
    description: str | None
    duration: Decimal
    release_time: datetime | None
    required_skills: list[TaskSkillRead]
    priority: int
    status: str
    source: str | None
    created_at: datetime


class TaskDependencyCreate(ORMModel):
    predecessor_task_id: UUID


class TaskDependencyRead(ORMModel):
    predecessor_task_id: UUID
    successor_task_id: UUID


def _reject_null(value):
    if value is None:
        raise ValueError("This field may not be null.")
    return value
