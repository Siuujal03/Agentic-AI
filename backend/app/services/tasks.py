from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.errors import ConflictError, DomainValidationError, NotFoundError
from app.models import Project, Skill, Task, TaskDependency, TaskSkillRequirement
from app.repositories.base import BaseRepository
from app.schemas.task import TaskCreate, TaskRead, TaskUpdate
from app.services.audit import record_audit, snapshot

logger = logging.getLogger(__name__)


class TaskService:
    def __init__(self) -> None:
        self.repository = BaseRepository(Task)

    def list(
        self, db: Session, offset: int, limit: int, project_id: UUID | None = None
    ) -> tuple[list[Task], int]:
        statement = select(Task).options(selectinload(Task.skill_requirements))
        count_statement = select(func.count()).select_from(Task)
        if project_id is not None:
            statement = statement.where(Task.project_id == project_id)
            count_statement = count_statement.where(Task.project_id == project_id)
        total = db.scalar(count_statement) or 0
        items = list(db.scalars(statement.order_by(Task.id).offset(offset).limit(limit)).unique())
        return items, total

    def get(self, db: Session, task_id: UUID) -> Task:
        task = db.scalar(
            select(Task).options(selectinload(Task.skill_requirements)).where(Task.id == task_id)
        )
        if task is None:
            raise NotFoundError("Task", task_id)
        return task

    def create(self, db: Session, payload: TaskCreate, actor: str) -> Task:
        self._ensure_project(db, payload.project_id)
        self._ensure_skills_exist(db, [item.skill_id for item in payload.required_skills])
        values = payload.model_dump(exclude={"required_skills"})
        task = Task(**values)
        task.skill_requirements = [
            TaskSkillRequirement(**item.model_dump()) for item in payload.required_skills
        ]
        db.add(task)
        try:
            db.flush()
            record_audit(
                db,
                actor,
                "created",
                task,
                new_value=self._snapshot_with_skills(task),
            )
            db.commit()
            return self.get(db, task.id)
        except IntegrityError as exc:
            db.rollback()
            logger.info("Constraint conflict while creating task")
            raise ConflictError("Task conflicts with existing data.") from exc

    def update(self, db: Session, task_id: UUID, payload: TaskUpdate, actor: str) -> Task:
        task = self.get(db, task_id)
        values = payload.model_dump(exclude_unset=True, exclude={"required_skills"})
        if "project_id" in values:
            self._ensure_project(db, values["project_id"])
        required_skills = payload.required_skills
        if required_skills is not None:
            self._ensure_skills_exist(db, [item.skill_id for item in required_skills])
        previous = self._snapshot_with_skills(task)
        for key, value in values.items():
            setattr(task, key, value)
        if required_skills is not None:
            current_by_skill = {item.skill_id: item for item in task.skill_requirements}
            requested_by_skill = {item.skill_id: item for item in required_skills}
            for skill_id, item in current_by_skill.items():
                if skill_id not in requested_by_skill:
                    task.skill_requirements.remove(item)
                else:
                    item.proficiency_level = requested_by_skill[skill_id].proficiency_level
            task.skill_requirements.extend(
                TaskSkillRequirement(**item.model_dump())
                for item in required_skills
                if item.skill_id not in current_by_skill
            )
        try:
            db.flush()
            record_audit(
                db,
                actor,
                "updated",
                task,
                previous_value=previous,
                new_value=self._snapshot_with_skills(task),
            )
            db.commit()
            return self.get(db, task.id)
        except IntegrityError as exc:
            db.rollback()
            logger.info("Constraint conflict while updating task")
            raise ConflictError("Task conflicts with existing data.") from exc

    def delete(self, db: Session, task_id: UUID, actor: str) -> None:
        task = self.get(db, task_id)
        previous = self._snapshot_with_skills(task)
        try:
            record_audit(
                db,
                actor,
                "deleted",
                task,
                previous_value=previous,
                new_value=None,
                snapshot_current=False,
            )
            db.delete(task)
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            logger.info("Task deletion restricted by historical or related records")
            raise ConflictError(
                "Task cannot be deleted while historical records reference it."
            ) from exc

    @staticmethod
    def to_read(task: Task) -> TaskRead:
        return TaskRead(
            id=task.id,
            project_id=task.project_id,
            title=task.title,
            description=task.description,
            duration=task.duration,
            release_time=task.release_time,
            required_skills=[
                {"skill_id": item.skill_id, "proficiency_level": item.proficiency_level}
                for item in task.skill_requirements
            ],
            priority=task.priority,
            status=task.status,
            source=task.source,
            created_at=task.created_at,
        )

    @staticmethod
    def _snapshot_with_skills(task: Task) -> dict[str, Any]:
        values = snapshot(task)
        values["required_skills"] = [
            {"skill_id": str(item.skill_id), "proficiency_level": item.proficiency_level}
            for item in task.skill_requirements
        ]
        return values

    @staticmethod
    def _ensure_project(db: Session, project_id: UUID) -> None:
        if db.get(Project, project_id) is None:
            raise NotFoundError("Project", project_id)

    @staticmethod
    def _ensure_skills_exist(db: Session, skill_ids: list[UUID]) -> None:
        if not skill_ids:
            return
        found = set(db.scalars(select(Skill.id).where(Skill.id.in_(skill_ids))))
        missing = [str(skill_id) for skill_id in skill_ids if skill_id not in found]
        if missing:
            raise DomainValidationError(
                "SKILL_NOT_FOUND", "One or more task skills do not exist.", {"skill_ids": missing}
            )


class DependencyService:
    def list_for_task(self, db: Session, task_id: UUID) -> list[TaskDependency]:
        self._ensure_task(db, task_id)
        return list(
            db.scalars(
                select(TaskDependency)
                .where(TaskDependency.successor_task_id == task_id)
                .order_by(TaskDependency.predecessor_task_id)
            )
        )

    def create(
        self, db: Session, successor_id: UUID, predecessor_id: UUID, actor: str
    ) -> TaskDependency:
        db.scalars(select(Task.id).order_by(Task.id).with_for_update()).all()
        self._ensure_task(db, successor_id)
        self._ensure_task(db, predecessor_id)
        if successor_id == predecessor_id:
            raise DomainValidationError("TASK_DEPENDENCY_CYCLE", "A task cannot depend on itself.")
        if self._would_create_cycle(db, predecessor_id, successor_id):
            raise DomainValidationError(
                "TASK_DEPENDENCY_CYCLE",
                "The dependency would create a cycle in the task graph.",
            )
        dependency = TaskDependency(
            predecessor_task_id=predecessor_id,
            successor_task_id=successor_id,
        )
        db.add(dependency)
        try:
            db.flush()
            record_audit(db, actor, "dependency_created", dependency)
            db.commit()
            return dependency
        except IntegrityError as exc:
            db.rollback()
            logger.info("Dependency conflicts with existing data")
            raise ConflictError("This task dependency already exists.") from exc

    def delete(self, db: Session, successor_id: UUID, predecessor_id: UUID, actor: str) -> None:
        dependency = db.get(TaskDependency, (predecessor_id, successor_id))
        if dependency is None:
            raise NotFoundError("Task dependency", f"{predecessor_id}->{successor_id}")
        record_audit(
            db,
            actor,
            "dependency_deleted",
            dependency,
            previous_value=snapshot(dependency),
            new_value=None,
            snapshot_current=False,
        )
        db.delete(dependency)
        db.commit()

    @staticmethod
    def _ensure_task(db: Session, task_id: UUID) -> None:
        if db.get(Task, task_id) is None:
            raise NotFoundError("Task", task_id)

    @staticmethod
    def _would_create_cycle(db: Session, predecessor_id: UUID, successor_id: UUID) -> bool:
        edges = db.execute(
            select(TaskDependency.predecessor_task_id, TaskDependency.successor_task_id)
        )
        graph: dict[UUID, list[UUID]] = defaultdict(list)
        for source, target in edges:
            graph[source].append(target)
        pending = [successor_id]
        visited: set[UUID] = set()
        while pending:
            node = pending.pop()
            if node == predecessor_id:
                return True
            if node not in visited:
                visited.add(node)
                pending.extend(graph[node])
        return False


task_service = TaskService()
dependency_service = DependencyService()
