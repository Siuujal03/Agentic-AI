from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from app.schemas.common import ORMModel

ProjectStatus = Literal["planned", "active", "completed", "cancelled", "on_hold"]


def require_aware(value: datetime | None) -> datetime | None:
    if value is not None and (value.tzinfo is None or value.utcoffset() is None):
        raise ValueError("Datetime values must include a timezone.")
    return value


class ProjectCreate(ORMModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    start_date: datetime | None = None
    deadline: datetime | None = None
    priority: int = Field(default=1, ge=0)
    status: ProjectStatus = "planned"

    _aware_dates = field_validator("start_date", "deadline")(require_aware)

    @model_validator(mode="after")
    def dates_are_ordered(self) -> "ProjectCreate":
        if self.start_date is not None and self.deadline is not None:
            if self.start_date > self.deadline:
                raise ValueError("start_date must be earlier than or equal to deadline.")
        return self


class ProjectUpdate(ORMModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    start_date: datetime | None = None
    deadline: datetime | None = None
    priority: int | None = Field(default=None, ge=0)
    status: ProjectStatus | None = None

    _aware_dates = field_validator("start_date", "deadline")(require_aware)
    _non_nullable = field_validator("name", "priority", "status", mode="before")(
        lambda value: _reject_null(value)
    )


def _reject_null(value):
    if value is None:
        raise ValueError("This field may not be null.")
    return value


class ProjectRead(ORMModel):
    id: UUID
    name: str
    description: str | None
    start_date: datetime | None
    deadline: datetime | None
    priority: int
    status: str
    created_at: datetime
    updated_at: datetime
