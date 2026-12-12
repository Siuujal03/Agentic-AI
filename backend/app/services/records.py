from sqlalchemy.orm import Session

from app.models import AuditLog
from app.repositories.base import BaseRepository


class AuditLogService:
    def __init__(self) -> None:
        self.repository = BaseRepository(AuditLog)

    def list(self, db: Session, offset: int, limit: int) -> tuple[list[AuditLog], int]:
        return self.repository.list(db, offset, limit)


audit_log_service = AuditLogService()
