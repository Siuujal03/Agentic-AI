from importlib.metadata import version

from fastapi import APIRouter, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.dependencies import DatabaseSession
from app.core.config import get_settings
from app.schemas.scheduling import ScheduleSolveRequest
from app.schemas.system import (
    DatabaseRuntimeStatus,
    LLMRuntimeStatus,
    SolverRuntimeStatus,
    SystemSettingsRead,
)

router = APIRouter(tags=["system"])


@router.get("/settings", response_model=SystemSettingsRead)
def get_system_settings(request: Request, db: DatabaseSession) -> SystemSettingsRead:
    settings = get_settings()
    provider = getattr(request.app.state, "llm_provider", None)
    if provider is not None:
        llm_provider = provider.get_provider_name()
        llm_model = provider.get_model_name()
    else:
        llm_provider = settings.llm_provider
        llm_model = (
            settings.gemini_model if settings.llm_provider == "gemini" else settings.ollama_model
        )

    bind = db.get_bind()
    try:
        db.execute(text("SELECT 1"))
        database_status = "connected"
    except SQLAlchemyError:
        db.rollback()
        database_status = "unavailable"

    return SystemSettingsRead(
        llm=LLMRuntimeStatus(
            provider=llm_provider,
            model=llm_model,
            initialized=provider is not None,
            timeout_seconds=settings.llm_timeout_seconds,
        ),
        solver=SolverRuntimeStatus(
            name="CBC",
            version=version("ortools"),
            default_time_limit_seconds=ScheduleSolveRequest.model_fields[
                "time_limit_seconds"
            ].default,
            maximum_time_limit_seconds=3600,
            time_resolution_seconds=1,
        ),
        database=DatabaseRuntimeStatus(
            status=database_status,
            dialect=bind.dialect.name,
        ),
    )
