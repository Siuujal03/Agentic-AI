from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.models import AuditLog


def _json_value(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (UUID, Decimal, Enum)):
        return str(value.value if isinstance(value, Enum) else value)
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def snapshot(entity: object) -> dict[str, Any]:
    mapper = inspect(entity).mapper
    return {
        attribute.key: _json_value(getattr(entity, attribute.key))
        for attribute in mapper.column_attrs
    }


def record_audit(
    db: Session,
    actor: str,
    action: str,
    entity: object,
    previous_value: dict[str, Any] | None = None,
    new_value: dict[str, Any] | None = None,
    snapshot_current: bool = True,
) -> None:
    values = snapshot(entity) if snapshot_current and new_value is None else new_value
    identifier = getattr(entity, "id", None)
    if identifier is None:
        identifier = "/".join(
            str(getattr(entity, key.key)) for key in inspect(entity).mapper.primary_key
        )
    db.add(
        AuditLog(
            actor=actor,
            action=action,
            entity_type=type(entity).__name__,
            entity_id=str(identifier),
            previous_value=previous_value,
            new_value=values,
        )
    )
