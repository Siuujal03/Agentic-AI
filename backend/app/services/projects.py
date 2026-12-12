from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.errors import DomainValidationError
from app.models import Project
from app.services.crud import CrudService


class ProjectService(CrudService[Project]):
    def __init__(self) -> None:
        super().__init__(Project, "Project")

    def update(self, db: Session, entity_id: UUID, values: dict[str, Any], actor: str) -> Project:
        current = self.get(db, entity_id)
        start_date = values.get("start_date", current.start_date)
        deadline = values.get("deadline", current.deadline)
        if (
            isinstance(start_date, datetime)
            and isinstance(deadline, datetime)
            and start_date > deadline
        ):
            raise DomainValidationError(
                "INVALID_PROJECT_DATES",
                "start_date must be earlier than or equal to deadline.",
            )
        return super().update(db, entity_id, values, actor)


project_service = ProjectService()
