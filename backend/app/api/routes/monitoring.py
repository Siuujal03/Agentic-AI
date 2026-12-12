from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import Actor, DatabaseSession
from app.api.routes.workflows import WorkflowServiceDependency
from app.schemas.common import Page
from app.schemas.events import (
    EventBatch,
    EventInput,
    EventProcessingResponse,
    ReplanningRunRead,
    ReplanningTriggerRequest,
    ScheduleChangesRead,
    ScheduleEventRead,
)
from app.services.monitoring import MonitoringService
from app.services.replanning import ReplanningService

router = APIRouter(tags=["execution monitoring and replanning"])


def get_replanning_service(workflow: WorkflowServiceDependency) -> ReplanningService:
    return ReplanningService(workflow)


ReplanningServiceDependency = Annotated[ReplanningService, Depends(get_replanning_service)]


def get_monitoring_service(
    replanning: ReplanningServiceDependency,
) -> MonitoringService:
    return MonitoringService(replanning)


MonitoringServiceDependency = Annotated[MonitoringService, Depends(get_monitoring_service)]

EventSubmission = EventInput | EventBatch


@router.post(
    "/events",
    response_model=EventProcessingResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def receive_events(
    payload: EventSubmission,
    db: DatabaseSession,
    actor: Actor,
    service: MonitoringServiceDependency,
) -> EventProcessingResponse:
    return await service.ingest(db, payload, actor)


@router.get("/events", response_model=Page[ScheduleEventRead])
def list_events(
    db: DatabaseSession,
    service: MonitoringServiceDependency,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    schedule_id: UUID | None = None,
    is_simulated: bool | None = None,
) -> Page[ScheduleEventRead]:
    records, total = service.list(db, offset, limit, schedule_id, is_simulated)
    return Page[ScheduleEventRead](
        items=[ScheduleEventRead.model_validate(item) for item in records],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post(
    "/replanning/trigger",
    response_model=ReplanningRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def trigger_replanning(
    payload: ReplanningTriggerRequest,
    db: DatabaseSession,
    actor: Actor,
    service: ReplanningServiceDependency,
) -> ReplanningRunRead:
    return await service.trigger(db, payload, actor)


@router.get("/replanning/{run_id}", response_model=ReplanningRunRead)
def get_replanning_run(
    run_id: UUID,
    db: DatabaseSession,
    service: ReplanningServiceDependency,
) -> ReplanningRunRead:
    return service.get(db, run_id)


@router.get(
    "/schedules/{schedule_id}/changes",
    response_model=list[ScheduleChangesRead],
)
def get_schedule_changes(
    schedule_id: UUID,
    db: DatabaseSession,
    service: ReplanningServiceDependency,
) -> list[ScheduleChangesRead]:
    return [
        ScheduleChangesRead.model_validate(item) for item in service.list_changes(db, schedule_id)
    ]
