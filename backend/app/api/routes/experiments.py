from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status

from app.api.dependencies import DatabaseSession
from app.core.errors import ApplicationError
from app.schemas.common import Page
from app.schemas.experiments import (
    ExperimentComparisonQuery,
    ExperimentComparisonRead,
    ExperimentMetricsRead,
    ExperimentRead,
    ExperimentRunRequest,
)
from app.services.experiments import ExperimentService, experiment_service

router = APIRouter(prefix="/experiments", tags=["experiments"])


def get_experiment_service() -> ExperimentService:
    return experiment_service


ExperimentServiceDependency = Annotated[ExperimentService, Depends(get_experiment_service)]


@router.post(
    "/run",
    response_model=ExperimentRead,
    status_code=status.HTTP_201_CREATED,
)
def run_experiment(
    payload: ExperimentRunRequest,
    db: DatabaseSession,
    request: Request,
    service: ExperimentServiceDependency,
) -> ExperimentRead:
    provider = getattr(request.app.state, "llm_provider", None)
    if provider is None:
        raise ApplicationError(
            "LLM_PROVIDER_NOT_INITIALIZED",
            "The selected provider must be initialized before recording experiment metadata.",
            503,
        )
    return service.run(
        db,
        payload,
        model_provider=provider.get_provider_name(),
        model_name=provider.get_model_name(),
    )


@router.get("/compare", response_model=ExperimentComparisonRead)
def compare_experiments(
    db: DatabaseSession,
    query: Annotated[ExperimentComparisonQuery, Query()],
    service: ExperimentServiceDependency,
) -> ExperimentComparisonRead:
    return service.compare(db, query.experiment_ids)


@router.get("", response_model=Page[ExperimentRead])
def list_experiments(
    db: DatabaseSession,
    service: ExperimentServiceDependency,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> Page[ExperimentRead]:
    items, total = service.list(db, offset, limit)
    return Page[ExperimentRead](items=items, total=total, offset=offset, limit=limit)


@router.get("/{experiment_id}/metrics", response_model=ExperimentMetricsRead)
def get_experiment_metrics(
    experiment_id: UUID,
    db: DatabaseSession,
    service: ExperimentServiceDependency,
) -> ExperimentMetricsRead:
    return service.metrics(db, experiment_id)


@router.get("/{experiment_id}/export")
def export_experiment(
    experiment_id: UUID,
    db: DatabaseSession,
    service: ExperimentServiceDependency,
    output_format: Annotated[str, Query(alias="format", pattern="^(zip|json|csv)$")] = "zip",
) -> Response:
    content, media_type, filename = service.export(db, experiment_id, output_format)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{experiment_id}", response_model=ExperimentRead)
def get_experiment(
    experiment_id: UUID,
    db: DatabaseSession,
    service: ExperimentServiceDependency,
) -> ExperimentRead:
    return service.get(db, experiment_id)
