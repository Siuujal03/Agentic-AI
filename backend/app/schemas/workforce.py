from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, field_validator

from app.schemas.common import ORMModel
from app.schemas.project import require_aware

AvailabilityStatus = Literal["available", "busy", "unavailable"]
AvailabilityType = Literal["available", "unavailable", "leave", "other"]


class WorkerCreate(ORMModel):
    name: str = Field(min_length=1, max_length=200)
    role: str | None = Field(default=None, max_length=120)
    capacity: Decimal = Field(ge=0)
    availability_status: AvailabilityStatus = "available"
    working_hours: dict[str, Any] | None = None


class WorkerUpdate(ORMModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    role: str | None = Field(default=None, max_length=120)
    capacity: Decimal | None = Field(default=None, ge=0)
    availability_status: AvailabilityStatus | None = None
    working_hours: dict[str, Any] | None = None

    _non_nullable = field_validator("name", "capacity", "availability_status", mode="before")(
        lambda value: _reject_null(value)
    )


class WorkerRead(ORMModel):
    id: UUID
    name: str
    role: str | None
    capacity: Decimal
    availability_status: str
    working_hours: dict[str, Any] | None
    created_at: datetime


class SkillCreate(ORMModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = None


class SkillUpdate(ORMModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None

    _non_nullable = field_validator("name", mode="before")(lambda value: _reject_null(value))


class SkillRead(ORMModel):
    id: UUID
    name: str
    description: str | None


class WorkerSkillInput(ORMModel):
    skill_id: UUID
    proficiency_level: int = Field(ge=1, le=5)


class WorkerSkillRead(ORMModel):
    worker_id: UUID
    skill_id: UUID
    proficiency_level: int


class AvailabilityCreate(ORMModel):
    start_time: datetime
    end_time: datetime
    availability_type: AvailabilityType = "available"

    @field_validator("start_time", "end_time")
    @classmethod
    def datetime_is_aware(cls, value: datetime) -> datetime:
        result = require_aware(value)
        if result is None:
            raise ValueError("Datetime values are required.")
        return result


class AvailabilityUpdate(ORMModel):
    start_time: datetime | None = None
    end_time: datetime | None = None
    availability_type: AvailabilityType | None = None

    _non_nullable = field_validator("start_time", "end_time", "availability_type", mode="before")(
        lambda value: _reject_null(value)
    )

    @field_validator("start_time", "end_time")
    @classmethod
    def datetime_is_aware(cls, value: datetime | None) -> datetime | None:
        return require_aware(value)


class AvailabilityRead(ORMModel):
    id: UUID
    worker_id: UUID
    start_time: datetime
    end_time: datetime
    availability_type: str


def _reject_null(value):
    if value is None:
        raise ValueError("This field may not be null.")
    return value
