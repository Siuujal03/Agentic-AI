from typing import Any, Generic, TypeVar

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.base import Base

ModelT = TypeVar("ModelT", bound=Base)


class BaseRepository(Generic[ModelT]):
    def __init__(self, model: type[ModelT]) -> None:
        self.model = model

    def get(self, db: Session, entity_id: Any) -> ModelT | None:
        return db.get(self.model, entity_id)

    def list(self, db: Session, offset: int, limit: int) -> tuple[list[ModelT], int]:
        total = db.scalar(select(func.count()).select_from(self.model)) or 0
        items = list(
            db.scalars(select(self.model).order_by(self.model.id).offset(offset).limit(limit))
        )
        return items, total

    def create(self, db: Session, values: dict[str, Any]) -> ModelT:
        entity = self.model(**values)
        db.add(entity)
        db.flush()
        return entity

    def delete(self, db: Session, entity: ModelT) -> None:
        db.delete(entity)
        db.flush()
