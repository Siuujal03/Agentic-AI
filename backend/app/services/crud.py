import logging
from typing import Any, Generic, TypeVar

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.db.base import Base
from app.repositories.base import BaseRepository
from app.services.audit import record_audit, snapshot

logger = logging.getLogger(__name__)
ModelT = TypeVar("ModelT", bound=Base)


class CrudService(Generic[ModelT]):
    def __init__(self, model: type[ModelT], resource_name: str) -> None:
        self.repository = BaseRepository(model)
        self.resource_name = resource_name

    def list(self, db: Session, offset: int, limit: int) -> tuple[list[ModelT], int]:
        return self.repository.list(db, offset, limit)

    def get(self, db: Session, entity_id: Any) -> ModelT:
        entity = self.repository.get(db, entity_id)
        if entity is None:
            raise NotFoundError(self.resource_name, entity_id)
        return entity

    def create(self, db: Session, values: dict[str, Any], actor: str) -> ModelT:
        try:
            entity = self.repository.create(db, values)
            record_audit(db, actor, "created", entity)
            db.commit()
            db.refresh(entity)
            return entity
        except IntegrityError as exc:
            db.rollback()
            logger.info("Constraint conflict while creating %s", self.resource_name)
            raise ConflictError(f"{self.resource_name} conflicts with existing data.") from exc

    def update(self, db: Session, entity_id: Any, values: dict[str, Any], actor: str) -> ModelT:
        entity = self.get(db, entity_id)
        previous = snapshot(entity)
        for key, value in values.items():
            setattr(entity, key, value)
        try:
            db.flush()
            record_audit(db, actor, "updated", entity, previous_value=previous)
            db.commit()
            db.refresh(entity)
            return entity
        except IntegrityError as exc:
            db.rollback()
            logger.info("Constraint conflict while updating %s", self.resource_name)
            raise ConflictError(f"{self.resource_name} conflicts with existing data.") from exc

    def delete(self, db: Session, entity_id: Any, actor: str) -> None:
        entity = self.get(db, entity_id)
        previous = snapshot(entity)
        try:
            record_audit(
                db,
                actor,
                "deleted",
                entity,
                previous_value=previous,
                new_value=None,
                snapshot_current=False,
            )
            db.delete(entity)
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            logger.info("Delete restricted by related records for %s", self.resource_name)
            raise ConflictError(
                f"{self.resource_name} cannot be deleted while related records exist."
            ) from exc
