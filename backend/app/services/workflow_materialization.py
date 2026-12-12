from __future__ import annotations

import logging
from datetime import UTC, datetime, time
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, DomainValidationError, NotFoundError
from app.matching.embeddings import normalize_skill_name
from app.models import (
    Project,
    Skill,
    Task,
    TaskDependency,
    TaskSkillRequirement,
)
from app.schemas.prd import ParsedTaskGraph
from app.services.audit import record_audit

logger = logging.getLogger(__name__)


class WorkflowGraphMaterializer:
    def materialize(
        self,
        db: Session,
        graph: ParsedTaskGraph,
        additional_project_ids: list[UUID],
        actor: str,
        target_project_id: UUID | None = None,
    ) -> UUID:
        graph.require_schedulable()
        project = graph.project
        if (
            project.name is None
            or project.description is None
            or project.deadline is None
            or project.priority is None
        ):
            raise DomainValidationError(
                "WORKFLOW_PROJECT_INCOMPLETE",
                "The parsed project must be clarified before it can be scheduled.",
            )
        self._validate_additional_projects(db, additional_project_ids)
        if target_project_id in additional_project_ids:
            raise DomainValidationError(
                "WORKFLOW_PROJECT_IDS_DUPLICATE",
                "The target project must not also be listed as an additional project.",
            )
        self._validate_task_values(graph)
        skills_by_name = self._resolve_skills(db, graph)

        if target_project_id is None:
            project_id = uuid4()
            created_project = Project(
                id=project_id,
                name=project.name,
                description=project.description,
                deadline=datetime.combine(project.deadline, time(23, 59, 59), tzinfo=UTC),
                priority=project.priority,
                status="planned",
            )
        else:
            created_project = None
            existing_project = db.get(Project, target_project_id)
            if existing_project is None:
                raise NotFoundError("Project", target_project_id)
            if existing_project.status not in {"planned", "active"}:
                raise DomainValidationError(
                    "WORKFLOW_TARGET_PROJECT_NOT_SCHEDULABLE",
                    "The selected project must be planned or active.",
                    {"project_id": str(target_project_id), "status": existing_project.status},
                )
            if existing_project.deadline is None:
                raise DomainValidationError(
                    "WORKFLOW_TARGET_PROJECT_DEADLINE_REQUIRED",
                    "The selected project must have a deadline before it can be scheduled.",
                    {"project_id": str(target_project_id)},
                )
            if db.scalar(select(Task.id).where(Task.project_id == target_project_id)) is not None:
                raise ConflictError(
                    "The selected project already has tasks; task graph replacement is not "
                    "supported.",
                    {"project_id": str(target_project_id)},
                )
            project_id = existing_project.id
        task_ids = {task.task_id: uuid4() for task in graph.tasks}
        created_tasks: list[Task] = []
        created_dependencies: list[TaskDependency] = []
        for parsed_task in graph.tasks:
            if parsed_task.required_skills is None or parsed_task.dependencies is None:
                raise DomainValidationError(
                    "WORKFLOW_TASK_INCOMPLETE",
                    f"Task '{parsed_task.task_id}' needs clarification before scheduling.",
                )
            task = Task(
                id=task_ids[parsed_task.task_id],
                project_id=project_id,
                title=parsed_task.title,
                description=parsed_task.description,
                duration=parsed_task.estimated_duration,
                release_time=parsed_task.release_time,
                priority=parsed_task.priority,
                status="pending",
                source="prd_parser",
                skill_requirements=[
                    TaskSkillRequirement(
                        skill_id=skills_by_name[normalize_skill_name(requirement.name)].id,
                        proficiency_level=requirement.proficiency_level,
                    )
                    for requirement in parsed_task.required_skills
                ],
            )
            created_tasks.append(task)
            created_dependencies.extend(
                TaskDependency(
                    predecessor_task_id=task_ids[predecessor_id],
                    successor_task_id=task.id,
                )
                for predecessor_id in parsed_task.dependencies
            )

        try:
            if created_project is not None:
                db.add(created_project)
                db.flush()
            created_skills = [skill for skill in skills_by_name.values() if skill not in db]
            db.add_all(created_skills)
            db.flush()
            db.add_all(created_tasks)
            db.add_all(created_dependencies)
            db.flush()

            if created_project is not None:
                record_audit(db, actor, "workflow_project_materialized", created_project)
            else:
                existing_project = db.get(Project, project_id)
                if existing_project is None:
                    raise ConflictError("The target project was removed during materialization.")
                record_audit(
                    db,
                    actor,
                    "workflow_task_graph_attached",
                    existing_project,
                    new_value={
                        "project_id": str(project_id),
                        "task_ids": [str(task.id) for task in created_tasks],
                    },
                )
            for skill in created_skills:
                record_audit(db, actor, "workflow_skill_created", skill)
            for task in created_tasks:
                record_audit(
                    db,
                    actor,
                    "workflow_task_materialized",
                    task,
                    new_value={
                        "task_id": str(task.id),
                        "project_id": str(project_id),
                        "required_skills": [
                            {
                                "skill_id": str(requirement.skill_id),
                                "proficiency_level": requirement.proficiency_level,
                            }
                            for requirement in task.skill_requirements
                        ],
                    },
                )
            for dependency in created_dependencies:
                record_audit(db, actor, "workflow_dependency_materialized", dependency)
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            logger.info("Workflow task graph violated a database constraint")
            raise ConflictError("The parsed task graph conflicts with existing data.") from exc
        except Exception:
            db.rollback()
            raise

        return project_id

    @staticmethod
    def _validate_task_values(graph: ParsedTaskGraph) -> None:
        for task in graph.tasks:
            if task.estimated_duration is None or task.priority is None:
                raise DomainValidationError(
                    "WORKFLOW_TASK_INCOMPLETE",
                    f"Task '{task.task_id}' needs clarification before scheduling.",
                )
            seconds = task.estimated_duration * Decimal(3600)
            if seconds != seconds.to_integral_value():
                raise DomainValidationError(
                    "SCHEDULE_TIME_UNIT_INVALID",
                    f"Task '{task.task_id}' duration in hours must convert to whole seconds.",
                )
            if task.estimated_duration.quantize(Decimal("0.01")) != task.estimated_duration:
                raise DomainValidationError(
                    "SCHEDULE_DURATION_PRECISION_UNSUPPORTED",
                    f"Task '{task.task_id}' duration has more precision than the database "
                    "stores; provide an estimate in hundredths of an hour.",
                )
            for requirement in task.required_skills or []:
                if requirement.proficiency_level is None:
                    raise DomainValidationError(
                        "WORKFLOW_TASK_INCOMPLETE",
                        f"Task '{task.task_id}' needs skill-level clarification.",
                    )
            if task.release_time is not None and task.release_time.microsecond:
                raise DomainValidationError(
                    "SCHEDULE_TIME_RESOLUTION_INVALID",
                    f"Task '{task.task_id}' release_time must align to a whole second.",
                )

    @staticmethod
    def _validate_additional_projects(db: Session, project_ids: list[UUID]) -> None:
        if len(project_ids) != len(set(project_ids)):
            raise DomainValidationError(
                "WORKFLOW_PROJECT_IDS_DUPLICATE",
                "additional_project_ids must be unique.",
            )
        projects = list(db.scalars(select(Project).where(Project.id.in_(project_ids))))
        if len(projects) != len(project_ids):
            found = {project.id for project in projects}
            missing = sorted(map(str, set(project_ids) - found))
            raise DomainValidationError(
                "WORKFLOW_PROJECT_NOT_FOUND",
                "One or more additional projects do not exist.",
                {"project_ids": missing},
            )
        invalid = [
            str(project.id)
            for project in projects
            if project.status in {"cancelled", "completed"} or project.deadline is None
        ]
        if invalid:
            raise DomainValidationError(
                "WORKFLOW_PROJECT_NOT_SCHEDULABLE",
                "Additional projects must be active or planned and have deadlines.",
                {"project_ids": invalid},
            )

    @staticmethod
    def _resolve_skills(db: Session, graph: ParsedTaskGraph) -> dict[str, Skill]:
        existing = list(db.scalars(select(Skill).order_by(Skill.id)))
        skills_by_name: dict[str, Skill] = {}
        for skill in existing:
            normalized = normalize_skill_name(skill.name)
            if normalized in skills_by_name and skills_by_name[normalized].id != skill.id:
                raise DomainValidationError(
                    "MATCHING_SKILL_NAME_AMBIGUOUS",
                    "Existing skills contain normalized-name collisions; resolve them before "
                    "starting a workflow.",
                    {"normalized_name": normalized},
                )
            skills_by_name[normalized] = skill

        for task in graph.tasks:
            for requirement in task.required_skills or []:
                normalized = normalize_skill_name(requirement.name)
                skills_by_name.setdefault(
                    normalized,
                    Skill(id=uuid4(), name=requirement.name, description=None),
                )
        return skills_by_name
