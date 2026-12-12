from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.schemas.common import ORMModel


class ScheduleRead(ORMModel):
    id: UUID
    series_id: UUID
    project_ids: list[UUID]
    version: int
    status: str
    objective_value: Decimal | None
    created_at: datetime
    approved_at: datetime | None
    approved_by: str | None


class AuditLogRead(ORMModel):
    id: UUID
    actor: str
    action: str
    entity_type: str
    entity_id: str
    previous_value: dict[str, Any] | None
    new_value: dict[str, Any] | None
    timestamp: datetime
