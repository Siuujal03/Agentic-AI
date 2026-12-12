from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status

from app.api.dependencies import Actor, DatabaseSession
from app.core.errors import ApplicationError
from app.schemas.workflow import (
    WorkflowDecisionRequest,
    WorkflowNodeLogRead,
    WorkflowRunRead,
    WorkflowStartRequest,
)
from app.services.workflows import WorkflowService

router = APIRouter(prefix="/workflows", tags=["workflows"])


def get_workflow_service(request: Request) -> WorkflowService:
    provider = getattr(request.app.state, "llm_provider", None)
    checkpointer = getattr(request.app.state, "workflow_checkpointer", None)
    if provider is None or checkpointer is None:
        raise ApplicationError(
            "WORKFLOW_SERVICE_NOT_INITIALIZED",
            "The workflow provider and checkpoint service must be initialized.",
            503,
        )
    return WorkflowService(
        provider=provider,
        checkpointer=checkpointer,
    )


WorkflowServiceDependency = Annotated[WorkflowService, Depends(get_workflow_service)]


@router.post(
    "/start",
    response_model=WorkflowRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_workflow(
    payload: WorkflowStartRequest,
    db: DatabaseSession,
    actor: Actor,
    service: WorkflowServiceDependency,
) -> WorkflowRunRead:
    return await service.start(db, payload, actor)


@router.get("/{run_id}", response_model=WorkflowRunRead)
def get_workflow(
    run_id: UUID,
    db: DatabaseSession,
    service: WorkflowServiceDependency,
) -> WorkflowRunRead:
    return service.get(db, run_id)


@router.get("/{run_id}/logs", response_model=list[WorkflowNodeLogRead])
def get_workflow_logs(
    run_id: UUID,
    db: DatabaseSession,
    service: WorkflowServiceDependency,
) -> list[WorkflowNodeLogRead]:
    return service.get_logs(db, run_id)


@router.post("/{run_id}/approve", response_model=WorkflowRunRead)
async def approve_workflow(
    run_id: UUID,
    payload: WorkflowDecisionRequest,
    db: DatabaseSession,
    actor: Actor,
    service: WorkflowServiceDependency,
) -> WorkflowRunRead:
    return await service.decide(db, run_id, "approved", payload, actor)


@router.post("/{run_id}/reject", response_model=WorkflowRunRead)
async def reject_workflow(
    run_id: UUID,
    payload: WorkflowDecisionRequest,
    db: DatabaseSession,
    actor: Actor,
    service: WorkflowServiceDependency,
) -> WorkflowRunRead:
    return await service.decide(db, run_id, "rejected", payload, actor)
