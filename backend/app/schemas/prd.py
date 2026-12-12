from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from app.core.errors import DomainValidationError

ValueOrigin = Literal["explicit", "inferred", "unknown"]
_TASK_ID_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,119}\Z")


class ProjectDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    deadline: date | None = None
    deadline_origin: ValueOrigin = "unknown"
    deadline_evidence: str | None = None
    priority: int | None = Field(default=None, ge=0)
    priority_origin: ValueOrigin = "unknown"
    priority_evidence: str | None = None

    @field_validator("name")
    @classmethod
    def project_name_is_not_blank(cls, value: str | None) -> str | None:
        if value is not None:
            value = value.strip()
            if not value:
                raise ValueError("name must not be blank.")
        return value

    @model_validator(mode="after")
    def provenance_matches_values(self) -> ProjectDetails:
        _validate_provenance(
            self.deadline, self.deadline_origin, self.deadline_evidence, "deadline"
        )
        _validate_provenance(
            self.priority, self.priority_origin, self.priority_evidence, "priority"
        )
        return self


class SkillRequirement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    proficiency_level: int | None = Field(default=None, ge=1, le=5)
    level_origin: ValueOrigin = "unknown"
    evidence: str | None = None

    @field_validator("name")
    @classmethod
    def skill_name_is_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank.")
        return value

    @model_validator(mode="after")
    def provenance_matches_level(self) -> SkillRequirement:
        _validate_provenance(
            self.proficiency_level, self.level_origin, self.evidence, "proficiency_level"
        )
        return self


class ParsedTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=240)
    description: str | None = None
    estimated_duration: Decimal | None = Field(default=None, gt=0)
    duration_origin: ValueOrigin = "unknown"
    duration_evidence: str | None = None
    release_time: datetime | None = None
    release_time_origin: ValueOrigin = "unknown"
    release_time_evidence: str | None = None
    required_skills: list[SkillRequirement] | None = None
    skills_origin: ValueOrigin = "unknown"
    skills_evidence: str | None = None
    dependencies: list[str] | None = None
    dependencies_origin: ValueOrigin = "unknown"
    dependencies_evidence: str | None = None
    priority: int | None = Field(default=None, ge=0)
    priority_origin: ValueOrigin = "unknown"
    priority_evidence: str | None = None
    assumptions: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)

    @field_validator("title")
    @classmethod
    def task_title_is_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("title must not be blank.")
        return value

    @field_validator("task_id")
    @classmethod
    def task_id_is_well_formed(cls, value: str) -> str:
        if _TASK_ID_PATTERN.fullmatch(value) is None:
            raise ValueError(
                "task_id must start with a letter and contain only letters, digits, _ or -."
            )
        return value

    @field_validator("dependencies")
    @classmethod
    def dependency_ids_are_well_formed(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        invalid = [value for value in values if _TASK_ID_PATTERN.fullmatch(value) is None]
        if invalid:
            raise ValueError("Each dependency must be a well-formed task_id.")
        if len(values) != len(set(values)):
            raise ValueError("A task may not list the same dependency more than once.")
        return values

    @field_validator("release_time")
    @classmethod
    def release_time_is_timezone_aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("release_time must include a timezone.")
        return value

    @model_validator(mode="after")
    def provenance_matches_values(self) -> ParsedTask:
        _validate_provenance(
            self.estimated_duration,
            self.duration_origin,
            self.duration_evidence,
            "estimated_duration",
        )
        _validate_provenance(
            self.release_time,
            self.release_time_origin,
            self.release_time_evidence,
            "release_time",
        )
        _validate_provenance(
            self.priority, self.priority_origin, self.priority_evidence, "priority"
        )
        _validate_provenance(
            self.required_skills, self.skills_origin, self.skills_evidence, "required_skills"
        )
        _validate_provenance(
            self.dependencies,
            self.dependencies_origin,
            self.dependencies_evidence,
            "dependencies",
        )
        if self.required_skills is not None:
            skill_names = [skill.name.strip().casefold() for skill in self.required_skills]
            if len(skill_names) != len(set(skill_names)):
                raise ValueError("A task may not list the same required skill more than once.")
        return self


class ExtractedTaskGraph(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: ProjectDetails
    tasks: list[ParsedTask] = Field(min_length=1)

    @model_validator(mode="after")
    def task_ids_and_dependencies_form_a_dag(self) -> ExtractedTaskGraph:
        task_ids = [task.task_id for task in self.tasks]
        if len(task_ids) != len(set(task_ids)):
            raise ValueError("task_id values must be unique.")

        known_ids = set(task_ids)
        graph: dict[str, list[str]] = {task_id: [] for task_id in task_ids}
        indegree = dict.fromkeys(task_ids, 0)
        for task in self.tasks:
            for predecessor_id in task.dependencies or []:
                if predecessor_id not in known_ids:
                    raise ValueError(
                        f"Task '{task.task_id}' references unknown dependency '{predecessor_id}'."
                    )
                if predecessor_id == task.task_id:
                    raise ValueError(f"Task '{task.task_id}' cannot depend on itself.")
                graph[predecessor_id].append(task.task_id)
                indegree[task.task_id] += 1

        ready = [task_id for task_id, count in indegree.items() if count == 0]
        visited = 0
        while ready:
            task_id = ready.pop()
            visited += 1
            for successor_id in graph[task_id]:
                indegree[successor_id] -= 1
                if indegree[successor_id] == 0:
                    ready.append(successor_id)
        if visited != len(task_ids):
            raise ValueError("Task dependencies contain a cycle.")

        return self


class ParsedTaskGraph(ExtractedTaskGraph):
    status: Literal["complete", "needs_clarification"] = "needs_clarification"
    clarification_questions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def determine_clarifications(self) -> ParsedTaskGraph:
        questions = _clarification_questions(self.project, self.tasks)
        self.clarification_questions = questions
        self.status = "needs_clarification" if questions else "complete"
        return self

    @computed_field
    @property
    def is_schedulable(self) -> bool:
        return self.status == "complete"

    def require_schedulable(self) -> None:
        if not self.is_schedulable:
            raise DomainValidationError(
                "TASK_GRAPH_NEEDS_CLARIFICATION",
                "The task graph cannot be scheduled until clarification questions are resolved.",
                {"clarification_questions": self.clarification_questions},
            )


def _validate_provenance(
    value: object | None,
    origin: ValueOrigin,
    evidence: str | None,
    field_name: str,
) -> None:
    if value is None and origin != "unknown":
        raise ValueError(f"{field_name} origin must be 'unknown' when its value is missing.")
    if value is not None and origin == "unknown":
        raise ValueError(
            f"{field_name} origin must be explicit or inferred when a value is present."
        )
    if origin == "inferred" and (evidence is None or not evidence.strip()):
        raise ValueError(f"{field_name} evidence is required for inferred values.")


def _clarification_questions(project: ProjectDetails, tasks: list[ParsedTask]) -> list[str]:
    questions: list[str] = []
    if not project.name:
        questions.append("What is the project name?")
    if not project.description:
        questions.append("Please provide or confirm the project description.")
    if project.deadline is None:
        questions.append("What is the project deadline? No deadline was stated in the source.")
    if project.priority is None:
        questions.append("What priority should be assigned to this project?")

    for task in tasks:
        prefix = f"Task '{task.task_id}'"
        if task.estimated_duration is None:
            questions.append(f"{prefix}: what is the estimated duration?")
        if task.required_skills is None:
            questions.append(f"{prefix}: what skills are required?")
        else:
            for skill in task.required_skills:
                if skill.proficiency_level is None:
                    questions.append(
                        f"{prefix}: what proficiency level (1-5) is required for '{skill.name}'?"
                    )
        if task.dependencies is None:
            questions.append(f"{prefix}: what predecessor tasks, if any, must finish first?")
        if task.priority is None:
            questions.append(f"{prefix}: what priority should this task have?")
        questions.extend(f"{prefix}: {item}" for item in task.missing_information)

    return list(dict.fromkeys(questions))
