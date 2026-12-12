from fastapi import APIRouter

from app.api.routes import (
    experiments,
    matching,
    monitoring,
    prd,
    projects,
    records,
    scheduling,
    system,
    tasks,
    workflows,
    workforce,
)

api_router = APIRouter(prefix="/api")
api_router.include_router(projects.router)
api_router.include_router(workforce.router)
api_router.include_router(tasks.router)
api_router.include_router(records.router)
api_router.include_router(prd.router)
api_router.include_router(matching.router)
api_router.include_router(scheduling.router)
api_router.include_router(workflows.router)
api_router.include_router(monitoring.router)
api_router.include_router(experiments.router)
api_router.include_router(system.router)
