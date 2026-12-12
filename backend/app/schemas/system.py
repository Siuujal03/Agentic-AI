from typing import Literal

from pydantic import BaseModel, ConfigDict


class LLMRuntimeStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    model: str | None
    initialized: bool
    timeout_seconds: float


class SolverRuntimeStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    version: str
    default_time_limit_seconds: float
    maximum_time_limit_seconds: float
    time_resolution_seconds: int


class DatabaseRuntimeStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["connected", "unavailable"]
    dialect: str


class SystemSettingsRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    llm: LLMRuntimeStatus
    solver: SolverRuntimeStatus
    database: DatabaseRuntimeStatus
