from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.api.dependencies import DatabaseSession
from app.schemas.matching import (
    MatchingRunRequest,
    MatchingRunResponse,
    TaskMatchingResponse,
)
from app.services.matching import MatchingService, matching_service

router = APIRouter(prefix="/matching", tags=["skill matching"])


def get_matching_service() -> MatchingService:
    return matching_service


MatchingServiceDependency = Annotated[MatchingService, Depends(get_matching_service)]


@router.post("/run", response_model=MatchingRunResponse, status_code=status.HTTP_201_CREATED)
def run_matching(
    payload: MatchingRunRequest,
    db: DatabaseSession,
    service: MatchingServiceDependency,
) -> MatchingRunResponse:
    return service.run(db, payload.project_id)


@router.get("/task/{task_id}", response_model=TaskMatchingResponse)
def get_task_matching(
    task_id: UUID,
    db: DatabaseSession,
    service: MatchingServiceDependency,
) -> TaskMatchingResponse:
    return service.get_task_results(db, task_id)


@router.get("/{project_id}", response_model=MatchingRunResponse)
def get_project_matching(
    project_id: UUID,
    db: DatabaseSession,
    service: MatchingServiceDependency,
) -> MatchingRunResponse:
    return service.get_project_results(db, project_id)
