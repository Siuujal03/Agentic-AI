from typing import Annotated

from fastapi import APIRouter, Query

from app.api.dependencies import DatabaseSession
from app.schemas.common import Page
from app.schemas.schedule import AuditLogRead, ScheduleRead
from app.services.records import audit_log_service
from app.services.schedules import schedule_service

router = APIRouter(tags=["schedules and audit"])


@router.get("/schedules", response_model=Page[ScheduleRead])
def list_schedules(
    db: DatabaseSession,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> Page[ScheduleRead]:
    items, total = schedule_service.list(db, offset, limit)
    return Page[ScheduleRead](
        items=[
            ScheduleRead(
                id=item.id,
                series_id=item.series_id,
                project_ids=[link.project_id for link in item.projects],
                version=item.version,
                status=item.status,
                objective_value=item.objective_value,
                created_at=item.created_at,
                approved_at=item.approved_at,
                approved_by=item.approved_by,
            )
            for item in items
        ],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/audit-logs", response_model=Page[AuditLogRead])
def list_audit_logs(
    db: DatabaseSession,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> Page[AuditLogRead]:
    items, total = audit_log_service.list(db, offset, limit)
    return Page[AuditLogRead](items=items, total=total, offset=offset, limit=limit)
