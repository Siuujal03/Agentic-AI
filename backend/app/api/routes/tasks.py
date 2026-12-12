from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from app.api.dependencies import Actor, DatabaseSession
from app.schemas.common import Page
from app.schemas.task import (
    TaskCreate,
    TaskDependencyCreate,
    TaskDependencyRead,
    TaskRead,
    TaskUpdate,
)
from app.services.tasks import dependency_service, task_service

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.get("", response_model=Page[TaskRead])
def list_tasks(
    db: DatabaseSession,
    project_id: UUID | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> Page[TaskRead]:
    items, total = task_service.list(db, offset, limit, project_id)
    return Page[TaskRead](
        items=[task_service.to_read(item) for item in items],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post("", response_model=TaskRead, status_code=status.HTTP_201_CREATED)
def create_task(payload: TaskCreate, db: DatabaseSession, actor: Actor) -> TaskRead:
    task = task_service.create(db, payload, actor)
    return task_service.to_read(task)


@router.get("/{task_id}", response_model=TaskRead)
def get_task(task_id: UUID, db: DatabaseSession) -> TaskRead:
    return task_service.to_read(task_service.get(db, task_id))


@router.put("/{task_id}", response_model=TaskRead)
def update_task(task_id: UUID, payload: TaskUpdate, db: DatabaseSession, actor: Actor) -> TaskRead:
    task = task_service.update(db, task_id, payload, actor)
    return task_service.to_read(task)


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(task_id: UUID, db: DatabaseSession, actor: Actor) -> Response:
    task_service.delete(db, task_id, actor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{task_id}/dependencies", response_model=list[TaskDependencyRead])
def list_dependencies(task_id: UUID, db: DatabaseSession) -> list[TaskDependencyRead]:
    return dependency_service.list_for_task(db, task_id)


@router.post(
    "/{task_id}/dependencies",
    response_model=TaskDependencyRead,
    status_code=status.HTTP_201_CREATED,
)
def create_dependency(
    task_id: UUID,
    payload: TaskDependencyCreate,
    db: DatabaseSession,
    actor: Actor,
) -> TaskDependencyRead:
    return dependency_service.create(db, task_id, payload.predecessor_task_id, actor)


@router.delete(
    "/{task_id}/dependencies/{predecessor_task_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_dependency(
    task_id: UUID,
    predecessor_task_id: UUID,
    db: DatabaseSession,
    actor: Actor,
) -> Response:
    dependency_service.delete(db, task_id, predecessor_task_id, actor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
