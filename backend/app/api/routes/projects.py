from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from app.api.dependencies import Actor, DatabaseSession
from app.models import Project
from app.schemas.common import Page
from app.schemas.project import ProjectCreate, ProjectRead, ProjectUpdate
from app.services.projects import project_service

router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("", response_model=Page[ProjectRead])
def list_projects(
    db: DatabaseSession,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> Page[ProjectRead]:
    items, total = project_service.list(db, offset, limit)
    return Page[ProjectRead](items=items, total=total, offset=offset, limit=limit)


@router.post("", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
def create_project(payload: ProjectCreate, db: DatabaseSession, actor: Actor) -> Project:
    return project_service.create(db, payload.model_dump(), actor)


@router.get("/{project_id}", response_model=ProjectRead)
def get_project(project_id: UUID, db: DatabaseSession) -> Project:
    return project_service.get(db, project_id)


@router.put("/{project_id}", response_model=ProjectRead)
def update_project(
    project_id: UUID, payload: ProjectUpdate, db: DatabaseSession, actor: Actor
) -> Project:
    return project_service.update(db, project_id, payload.model_dump(exclude_unset=True), actor)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: UUID, db: DatabaseSession, actor: Actor) -> Response:
    project_service.delete(db, project_id, actor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
