from __future__ import annotations

import logging
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import (
    ConflictError,
    DomainValidationError,
    NotFoundError,
)
from app.models import Skill, Worker, WorkerAvailability, WorkerSkill
from app.schemas.workforce import AvailabilityCreate, AvailabilityUpdate, WorkerSkillInput
from app.services.audit import record_audit, snapshot
from app.services.crud import CrudService

logger = logging.getLogger(__name__)


class WorkerSkillService:
    @staticmethod
    def list(db: Session, worker_id: UUID) -> list[WorkerSkill]:
        WorkerSkillService._ensure_worker(db, worker_id)
        return list(
            db.scalars(
                select(WorkerSkill)
                .where(WorkerSkill.worker_id == worker_id)
                .order_by(WorkerSkill.skill_id)
            )
        )

    @staticmethod
    def replace(
        db: Session, worker_id: UUID, skills: list[WorkerSkillInput], actor: str
    ) -> list[WorkerSkill]:
        worker = WorkerSkillService._ensure_worker(db, worker_id)
        ids = [item.skill_id for item in skills]
        if len(ids) != len(set(ids)):
            raise DomainValidationError(
                "DUPLICATE_WORKER_SKILL", "A worker skill may be specified only once."
            )
        missing = [str(skill_id) for skill_id in ids if db.get(Skill, skill_id) is None]
        if missing:
            raise DomainValidationError(
                "SKILL_NOT_FOUND", "One or more worker skills do not exist.", {"skill_ids": missing}
            )
        current = WorkerSkillService.list(db, worker_id)
        previous = [
            {"skill_id": str(item.skill_id), "proficiency_level": item.proficiency_level}
            for item in current
        ]
        current_by_skill = {item.skill_id: item for item in current}
        requested_by_skill = {item.skill_id: item for item in skills}
        retained = []
        for skill_id, item in current_by_skill.items():
            if skill_id not in requested_by_skill:
                db.delete(item)
            else:
                item.proficiency_level = requested_by_skill[skill_id].proficiency_level
                retained.append(item)
        retained.extend(
            WorkerSkill(
                worker_id=worker_id,
                skill_id=item.skill_id,
                proficiency_level=item.proficiency_level,
            )
            for item in skills
            if item.skill_id not in current_by_skill
        )
        db.add_all(retained)
        try:
            db.flush()
            record_audit(
                db,
                actor,
                "skills_replaced",
                worker,
                previous_value={"skills": previous},
                new_value={
                    "skills": [
                        {
                            "skill_id": str(item.skill_id),
                            "proficiency_level": item.proficiency_level,
                        }
                        for item in retained
                    ]
                },
            )
            db.commit()
            return WorkerSkillService.list(db, worker_id)
        except IntegrityError as exc:
            db.rollback()
            logger.info("Worker skill update conflicts with existing data")
            raise ConflictError("Worker skills conflict with existing data.") from exc

    @staticmethod
    def delete(db: Session, worker_id: UUID, skill_id: UUID, actor: str) -> None:
        WorkerSkillService._ensure_worker(db, worker_id)
        association = db.get(WorkerSkill, (worker_id, skill_id))
        if association is None:
            raise NotFoundError("Worker skill", f"{worker_id}/{skill_id}")
        previous = snapshot(association)
        record_audit(
            db,
            actor,
            "skill_removed",
            association,
            previous_value=previous,
            new_value=None,
            snapshot_current=False,
        )
        db.delete(association)
        db.commit()

    @staticmethod
    def _ensure_worker(db: Session, worker_id: UUID) -> Worker:
        worker = db.get(Worker, worker_id)
        if worker is None:
            raise NotFoundError("Worker", worker_id)
        return worker


class AvailabilityService:
    def __init__(self) -> None:
        self.repository = CrudService(WorkerAvailability, "Worker availability")

    def list_for_worker(
        self, db: Session, worker_id: UUID, offset: int, limit: int
    ) -> tuple[list[WorkerAvailability], int]:
        WorkerSkillService._ensure_worker(db, worker_id)
        query = select(WorkerAvailability).where(WorkerAvailability.worker_id == worker_id)
        count_query = (
            select(func.count())
            .select_from(WorkerAvailability)
            .where(WorkerAvailability.worker_id == worker_id)
        )
        items = list(
            db.scalars(query.order_by(WorkerAvailability.start_time).offset(offset).limit(limit))
        )
        total = db.scalar(count_query) or 0
        return items, total

    def create(
        self, db: Session, worker_id: UUID, payload: AvailabilityCreate, actor: str
    ) -> WorkerAvailability:
        WorkerSkillService._ensure_worker(db, worker_id)
        if payload.start_time >= payload.end_time:
            raise DomainValidationError(
                "INVALID_AVAILABILITY_INTERVAL", "start_time must be earlier than end_time."
            )
        return self.repository.create(
            db,
            {
                "worker_id": worker_id,
                **payload.model_dump(),
            },
            actor,
        )

    def get_for_worker(
        self, db: Session, worker_id: UUID, availability_id: UUID
    ) -> WorkerAvailability:
        entry = self.repository.get(db, availability_id)
        if entry is None or entry.worker_id != worker_id:
            raise NotFoundError("Worker availability", availability_id)
        return entry

    def update(
        self,
        db: Session,
        worker_id: UUID,
        availability_id: UUID,
        payload: AvailabilityUpdate,
        actor: str,
    ) -> WorkerAvailability:
        entry = self.get_for_worker(db, worker_id, availability_id)
        values = payload.model_dump(exclude_unset=True)
        start_time = values.get("start_time", entry.start_time)
        end_time = values.get("end_time", entry.end_time)
        if start_time >= end_time:
            raise DomainValidationError(
                "INVALID_AVAILABILITY_INTERVAL", "start_time must be earlier than end_time."
            )
        return self.repository.update(db, availability_id, values, actor)

    def delete(self, db: Session, worker_id: UUID, availability_id: UUID, actor: str) -> None:
        self.get_for_worker(db, worker_id, availability_id)
        self.repository.delete(db, availability_id, actor)


worker_skill_service = WorkerSkillService()
availability_service = AvailabilityService()
