from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from app.api.dependencies import Actor, DatabaseSession
from app.models import Skill, Worker, WorkerAvailability
from app.schemas.common import Page
from app.schemas.workforce import (
    AvailabilityCreate,
    AvailabilityRead,
    AvailabilityUpdate,
    SkillCreate,
    SkillRead,
    SkillUpdate,
    WorkerCreate,
    WorkerRead,
    WorkerSkillInput,
    WorkerSkillRead,
    WorkerUpdate,
)
from app.services.registry import skill_service, worker_service
from app.services.workforce import availability_service, worker_skill_service

router = APIRouter(tags=["workforce"])


@router.get("/workers", response_model=Page[WorkerRead])
def list_workers(
    db: DatabaseSession,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> Page[WorkerRead]:
    items, total = worker_service.list(db, offset, limit)
    return Page[WorkerRead](items=items, total=total, offset=offset, limit=limit)


@router.post("/workers", response_model=WorkerRead, status_code=status.HTTP_201_CREATED)
def create_worker(payload: WorkerCreate, db: DatabaseSession, actor: Actor) -> Worker:
    return worker_service.create(db, payload.model_dump(), actor)


@router.get("/workers/{worker_id}", response_model=WorkerRead)
def get_worker(worker_id: UUID, db: DatabaseSession) -> Worker:
    return worker_service.get(db, worker_id)


@router.put("/workers/{worker_id}", response_model=WorkerRead)
def update_worker(
    worker_id: UUID, payload: WorkerUpdate, db: DatabaseSession, actor: Actor
) -> Worker:
    return worker_service.update(db, worker_id, payload.model_dump(exclude_unset=True), actor)


@router.delete("/workers/{worker_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_worker(worker_id: UUID, db: DatabaseSession, actor: Actor) -> Response:
    worker_service.delete(db, worker_id, actor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/skills", response_model=Page[SkillRead])
def list_skills(
    db: DatabaseSession,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> Page[SkillRead]:
    items, total = skill_service.list(db, offset, limit)
    return Page[SkillRead](items=items, total=total, offset=offset, limit=limit)


@router.post("/skills", response_model=SkillRead, status_code=status.HTTP_201_CREATED)
def create_skill(payload: SkillCreate, db: DatabaseSession, actor: Actor) -> Skill:
    return skill_service.create(db, payload.model_dump(), actor)


@router.get("/skills/{skill_id}", response_model=SkillRead)
def get_skill(skill_id: UUID, db: DatabaseSession) -> Skill:
    return skill_service.get(db, skill_id)


@router.put("/skills/{skill_id}", response_model=SkillRead)
def update_skill(skill_id: UUID, payload: SkillUpdate, db: DatabaseSession, actor: Actor) -> Skill:
    return skill_service.update(db, skill_id, payload.model_dump(exclude_unset=True), actor)


@router.delete("/skills/{skill_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_skill(skill_id: UUID, db: DatabaseSession, actor: Actor) -> Response:
    skill_service.delete(db, skill_id, actor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/workers/{worker_id}/skills", response_model=list[WorkerSkillRead])
def list_worker_skills(worker_id: UUID, db: DatabaseSession) -> list[WorkerSkillRead]:
    return worker_skill_service.list(db, worker_id)


@router.put("/workers/{worker_id}/skills", response_model=list[WorkerSkillRead])
def replace_worker_skills(
    worker_id: UUID,
    skills: list[WorkerSkillInput],
    db: DatabaseSession,
    actor: Actor,
) -> list[WorkerSkillRead]:
    return worker_skill_service.replace(db, worker_id, skills, actor)


@router.delete("/workers/{worker_id}/skills/{skill_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_worker_skill(
    worker_id: UUID, skill_id: UUID, db: DatabaseSession, actor: Actor
) -> Response:
    worker_skill_service.delete(db, worker_id, skill_id, actor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/workers/{worker_id}/availability", response_model=Page[AvailabilityRead])
def list_availability(
    worker_id: UUID,
    db: DatabaseSession,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> Page[AvailabilityRead]:
    items, total = availability_service.list_for_worker(db, worker_id, offset, limit)
    return Page[AvailabilityRead](items=items, total=total, offset=offset, limit=limit)


@router.post(
    "/workers/{worker_id}/availability",
    response_model=AvailabilityRead,
    status_code=status.HTTP_201_CREATED,
)
def create_availability(
    worker_id: UUID, payload: AvailabilityCreate, db: DatabaseSession, actor: Actor
) -> WorkerAvailability:
    return availability_service.create(db, worker_id, payload, actor)


@router.get("/workers/{worker_id}/availability/{availability_id}", response_model=AvailabilityRead)
def get_availability(
    worker_id: UUID, availability_id: UUID, db: DatabaseSession
) -> WorkerAvailability:
    return availability_service.get_for_worker(db, worker_id, availability_id)


@router.put("/workers/{worker_id}/availability/{availability_id}", response_model=AvailabilityRead)
def update_availability(
    worker_id: UUID,
    availability_id: UUID,
    payload: AvailabilityUpdate,
    db: DatabaseSession,
    actor: Actor,
) -> WorkerAvailability:
    return availability_service.update(db, worker_id, availability_id, payload, actor)


@router.delete(
    "/workers/{worker_id}/availability/{availability_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_availability(
    worker_id: UUID, availability_id: UUID, db: DatabaseSession, actor: Actor
) -> Response:
    availability_service.delete(db, worker_id, availability_id, actor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
