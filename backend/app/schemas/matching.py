from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class MatchingRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID


class ProficiencyGap(BaseModel):
    skill_name: str
    required_level: int = Field(ge=1, le=5)
    worker_level: int = Field(ge=1, le=5)


class MatchingPairResult(BaseModel):
    task_id: UUID
    worker_id: UUID
    eligible: bool
    cosine_similarity: float | None = Field(default=None, ge=-1, le=1)
    missing_skills: list[str]
    proficiency_gaps: list[ProficiencyGap]
    explanation: str


class MatchingRunResponse(BaseModel):
    matching_run_id: UUID
    project_id: UUID
    created_at: datetime
    execution_time_seconds: float = Field(ge=0)
    embedding_model: str
    model_revision: str
    encoder_version: str
    embedding_dimension: int = Field(gt=0)
    task_ids: list[UUID]
    worker_ids: list[UUID]
    eligibility_matrix: list[list[bool]]
    compatibility_matrix: list[list[float | None]]
    matches: list[MatchingPairResult]

    @model_validator(mode="after")
    def matrices_match_id_axes(self) -> MatchingRunResponse:
        if len(self.eligibility_matrix) != len(self.task_ids):
            raise ValueError("Eligibility matrix rows must match task_ids.")
        if len(self.compatibility_matrix) != len(self.task_ids):
            raise ValueError("Compatibility matrix rows must match task_ids.")
        if any(len(row) != len(self.worker_ids) for row in self.eligibility_matrix):
            raise ValueError("Eligibility matrix columns must match worker_ids.")
        if any(len(row) != len(self.worker_ids) for row in self.compatibility_matrix):
            raise ValueError("Compatibility matrix columns must match worker_ids.")
        if any(
            score is not None and not -1 <= score <= 1
            for row in self.compatibility_matrix
            for score in row
        ):
            raise ValueError("Cosine compatibility scores must be within [-1, 1].")
        return self


class TaskMatchingResponse(BaseModel):
    matching_run_id: UUID
    project_id: UUID
    task_id: UUID
    created_at: datetime
    embedding_model: str
    model_revision: str
    encoder_version: str
    worker_ids: list[UUID]
    eligibility_row: list[bool]
    compatibility_row: list[float | None]
    matches: list[MatchingPairResult]

    @model_validator(mode="after")
    def row_widths_match_workers(self) -> TaskMatchingResponse:
        if len(self.eligibility_row) != len(self.worker_ids):
            raise ValueError("Eligibility row width must match worker_ids.")
        if len(self.compatibility_row) != len(self.worker_ids):
            raise ValueError("Compatibility row width must match worker_ids.")
        return self
