from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.api.dependencies import Actor, DatabaseSession
from app.schemas.scheduling import ScheduleSolveRequest, ScheduleSolveResponse
from app.services.scheduling import SchedulingService, scheduling_service

router = APIRouter(prefix="/scheduling", tags=["scheduling"])


def get_scheduling_service() -> SchedulingService:
    return scheduling_service


SchedulingServiceDependency = Annotated[SchedulingService, Depends(get_scheduling_service)]


@router.post(
    "/solve",
    response_model=ScheduleSolveResponse,
    status_code=status.HTTP_201_CREATED,
)
def solve_schedule(
    payload: ScheduleSolveRequest,
    db: DatabaseSession,
    actor: Actor,
    service: SchedulingServiceDependency,
) -> ScheduleSolveResponse:
    return service.solve(db, payload, actor)


@router.get("/{schedule_id}", response_model=ScheduleSolveResponse)
def get_schedule_result(
    schedule_id: UUID,
    db: DatabaseSession,
    service: SchedulingServiceDependency,
) -> ScheduleSolveResponse:
    return service.get_result(db, schedule_id)


@router.post(
    "/{schedule_id}/validate",
    response_model=ScheduleSolveResponse,
)
def validate_schedule_result(
    schedule_id: UUID,
    db: DatabaseSession,
    actor: Actor,
    service: SchedulingServiceDependency,
) -> ScheduleSolveResponse:
    return service.validate_stored_result(db, schedule_id, actor)
