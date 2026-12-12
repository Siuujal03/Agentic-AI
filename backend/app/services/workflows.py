from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ApplicationError, ConflictError, NotFoundError
from app.llm.provider import LLMProvider
from app.models import AuditLog, ReplanningRun, WorkflowNodeLog, WorkflowRun
from app.schemas.scheduling import (
    FrozenTaskInput,
    ObjectiveWeights,
    PreviousTaskAssignment,
)
from app.schemas.workflow import (
    WorkflowDecisionRequest,
    WorkflowNodeLogRead,
    WorkflowRunRead,
    WorkflowStartRequest,
    WorkflowState,
    WorkflowStatus,
)
from app.services.matching import MatchingService, matching_service
from app.services.prd_parser import _redact_credentials
from app.services.scheduling import SchedulingService, scheduling_service
from app.services.workflow_graph import build_workflow_graph
from app.services.workflow_materialization import WorkflowGraphMaterializer
from app.services.workflow_nodes import WorkflowNodes

logger = logging.getLogger(__name__)


class WorkflowService:
    def __init__(
        self,
        provider: LLMProvider,
        checkpointer: BaseCheckpointSaver,
        matcher: MatchingService = matching_service,
        scheduler: SchedulingService = scheduling_service,
        materializer: WorkflowGraphMaterializer | None = None,
    ) -> None:
        self.provider = provider
        self.checkpointer = checkpointer
        self.matcher = matcher
        self.scheduler = scheduler
        self.materializer = materializer

    async def start(
        self,
        db: Session,
        request: WorkflowStartRequest,
        actor: str,
    ) -> WorkflowRunRead:
        run_id = uuid4()
        project_reference = _hash(request.project_description)
        prd_reference = _hash(request.prd_text) if request.prd_text else None
        input_reference = _reference(
            {
                "project_description_reference": project_reference,
                "prd_text_reference": prd_reference,
                "target_project_id": request.target_project_id,
                "additional_project_ids": request.additional_project_ids,
                "planning_start": request.planning_start,
                "objective_weights": request.objective_weights.model_dump(mode="json"),
                "time_limit_seconds": request.time_limit_seconds,
                "corrected_task_graph_reference": (
                    _reference(
                        request.corrected_task_graph.model_dump(
                            mode="json", exclude={"is_schedulable"}
                        )
                    )
                    if request.corrected_task_graph is not None
                    else None
                ),
            }
        )
        run = WorkflowRun(
            id=run_id,
            status="running",
            input_reference=input_reference,
            model_provider=self.provider.get_provider_name(),
            model_name=self.provider.get_model_name(),
            created_by=actor,
            state_json={},
        )
        db.add(run)
        db.add(
            AuditLog(
                actor=actor,
                action="workflow_started",
                entity_type="WorkflowRun",
                entity_id=str(run_id),
                new_value={"input_reference": input_reference},
            )
        )
        db.commit()
        state: WorkflowState = {
            "workflow_run_id": str(run_id),
            "input_reference": input_reference,
            "project_description_reference": project_reference,
            "prd_text_reference": prd_reference,
            "target_project_id": (
                str(request.target_project_id) if request.target_project_id is not None else None
            ),
            "additional_project_ids": [str(item) for item in request.additional_project_ids],
            "planning_start": request.planning_start.isoformat(),
            "objective_weights": request.objective_weights.model_dump(mode="json"),
            "time_limit_seconds": request.time_limit_seconds,
            "status": "running",
        }
        if request.corrected_task_graph is not None:
            state["corrected_task_graph"] = _redact_credentials(
                request.corrected_task_graph.model_dump(
                    mode="json", exclude={"is_schedulable"}
                )
            )
        run.state_json = {**state}
        db.commit()
        nodes = WorkflowNodes(
            db=db,
            provider=self.provider,
            actor=actor,
            workflow_run_id=run_id,
            project_description=request.project_description,
            prd_text=request.prd_text,
            matcher=self.matcher,
            scheduler=self.scheduler,
            materializer=self.materializer,
        )
        graph = build_workflow_graph(nodes, self.checkpointer)
        config: RunnableConfig = _graph_config(run_id)
        try:
            await graph.ainvoke(state, config=config)
        except Exception as exc:
            logger.exception("Workflow graph execution failed for run %s", run_id)
            self._mark_graph_failed(db, run_id, exc)
        db.expire_all()
        persisted = db.get(WorkflowRun, run_id)
        if persisted is None:
            raise RuntimeError("The workflow run disappeared during execution.")
        return _run_read(persisted)

    async def start_replanning(
        self,
        db: Session,
        *,
        replanning_run_id: UUID,
        previous_schedule_id: UUID,
        project_ids: list[UUID],
        planning_start: datetime,
        replanning_at: datetime,
        objective_weights: ObjectiveWeights,
        time_limit_seconds: float,
        frozen_tasks: list[FrozenTaskInput],
        previous_assignments: list[PreviousTaskAssignment],
        affected_task_ids: list[UUID],
        reassignment_penalty_weight: Decimal,
        event_ids: list[UUID],
        actor: str,
    ) -> WorkflowRunRead:
        run_id = uuid4()
        input_reference = _reference(
            {
                "mode": "replanning",
                "replanning_run_id": replanning_run_id,
                "previous_schedule_id": previous_schedule_id,
                "event_ids": event_ids,
                "project_ids": project_ids,
            }
        )
        state: WorkflowState = {
            "workflow_run_id": str(run_id),
            "workflow_mode": "replanning",
            "input_reference": input_reference,
            "project_ids": [str(item) for item in project_ids],
            "planning_start": planning_start.isoformat(),
            "objective_weights": objective_weights.model_dump(mode="json"),
            "time_limit_seconds": time_limit_seconds,
            "previous_schedule_id": str(previous_schedule_id),
            "replanning_run_id": str(replanning_run_id),
            "replanning_event_ids": [str(item) for item in event_ids],
            "replanning_at": replanning_at.isoformat(),
            "frozen_tasks": [item.model_dump(mode="json") for item in frozen_tasks],
            "previous_assignments": [item.model_dump(mode="json") for item in previous_assignments],
            "reassignment_penalty_weight": str(reassignment_penalty_weight),
            "replanning_affected_task_ids": [str(item) for item in affected_task_ids],
            "status": "running",
        }
        run = WorkflowRun(
            id=run_id,
            status="running",
            input_reference=input_reference,
            model_provider=self.provider.get_provider_name(),
            model_name=self.provider.get_model_name(),
            created_by=actor,
            state_json=state,
        )
        db.add(run)
        db.flush()
        replanning_run = db.get(ReplanningRun, replanning_run_id)
        if replanning_run is None:
            raise NotFoundError("Replanning run", replanning_run_id)
        replanning_run.workflow_run_id = run_id
        db.add(
            AuditLog(
                actor=actor,
                action="replanning_workflow_started",
                entity_type="WorkflowRun",
                entity_id=str(run_id),
                new_value={
                    "replanning_run_id": str(replanning_run_id),
                    "input_reference": input_reference,
                },
            )
        )
        db.commit()
        nodes = WorkflowNodes(
            db=db,
            provider=self.provider,
            actor=actor,
            workflow_run_id=run_id,
            project_description="",
            prd_text=None,
            matcher=self.matcher,
            scheduler=self.scheduler,
            materializer=self.materializer,
        )
        graph = build_workflow_graph(nodes, self.checkpointer)
        try:
            await graph.ainvoke(state, config=_graph_config(run_id))
        except Exception as exc:
            logger.exception("Replanning workflow failed for run %s", run_id)
            self._mark_graph_failed(db, run_id, exc)
        db.expire_all()
        persisted = db.get(WorkflowRun, run_id)
        if persisted is None:
            raise RuntimeError("The replanning workflow run disappeared during execution.")
        return _run_read(persisted)

    def get(self, db: Session, run_id: UUID) -> WorkflowRunRead:
        run = db.get(WorkflowRun, run_id)
        if run is None:
            raise NotFoundError("Workflow run", run_id)
        return _run_read(run)

    def get_logs(self, db: Session, run_id: UUID) -> list[WorkflowNodeLogRead]:
        if db.get(WorkflowRun, run_id) is None:
            raise NotFoundError("Workflow run", run_id)
        logs = db.scalars(
            select(WorkflowNodeLog)
            .where(WorkflowNodeLog.workflow_run_id == run_id)
            .order_by(WorkflowNodeLog.sequence)
        )
        return [WorkflowNodeLogRead.model_validate(item) for item in logs]

    async def decide(
        self,
        db: Session,
        run_id: UUID,
        decision: str,
        request: WorkflowDecisionRequest,
        actor: str,
    ) -> WorkflowRunRead:
        run = db.scalar(select(WorkflowRun).where(WorkflowRun.id == run_id).with_for_update())
        if run is None:
            raise NotFoundError("Workflow run", run_id)
        if run.status != "awaiting_approval":
            raise ConflictError(
                "This workflow is not waiting for human approval.",
                {"status": run.status},
            )
        if run.schedule_id is None:
            raise ConflictError("The workflow has no schedule awaiting approval.")
        run.status = "running"
        run.current_node = "human_approval"
        db.commit()

        nodes = WorkflowNodes(
            db=db,
            provider=self.provider,
            actor=actor,
            workflow_run_id=run_id,
            project_description="",
            prd_text=None,
            matcher=self.matcher,
            scheduler=self.scheduler,
            materializer=self.materializer,
        )
        graph = build_workflow_graph(nodes, self.checkpointer)
        command = Command(
            resume={
                "decision": decision,
                "approver": actor,
                "comment": request.comment,
            }
        )
        try:
            await graph.ainvoke(command, config=_graph_config(run_id))
        except Exception as exc:
            logger.exception("Workflow decision continuation failed for run %s", run_id)
            db.rollback()
            persisted = db.get(WorkflowRun, run_id)
            if persisted is not None and persisted.status == "running":
                persisted.status = "awaiting_approval"
                persisted.error_message = (
                    "The decision could not be processed; retry after reviewing workflow logs."
                )
                db.commit()
            self._record_continuation_failure(db, run_id, actor, exc)
            raise ApplicationError(
                "WORKFLOW_RESUME_FAILED",
                "The workflow could not resume from its human approval checkpoint.",
                500,
            ) from exc
        db.expire_all()
        persisted = db.get(WorkflowRun, run_id)
        if persisted is None:
            raise RuntimeError("The workflow run disappeared during decision processing.")
        return _run_read(persisted)

    @staticmethod
    def _mark_graph_failed(db: Session, run_id: UUID, error: Exception) -> None:
        db.rollback()
        run = db.get(WorkflowRun, run_id)
        if run is None:
            return
        if run.status in {"awaiting_approval", "awaiting_clarification", "needs_intervention"}:
            return
        run.status = "failed"
        run.error_message = "The workflow graph stopped unexpectedly."
        run.completed_at = datetime.now(UTC)
        db.add(
            WorkflowNodeLog(
                workflow_run_id=run_id,
                sequence=_next_log_sequence(db, run_id),
                node_name="workflow_graph",
                model_provider=None,
                model_name=None,
                input_reference=_reference({"workflow_run_id": str(run_id)}),
                status="failed",
                error_message=f"Unexpected graph error ({type(error).__name__}).",
                started_at=datetime.now(UTC),
                completed_at=datetime.now(UTC),
            )
        )
        db.add(
            AuditLog(
                actor=run.created_by,
                action="workflow_failed",
                entity_type="WorkflowRun",
                entity_id=str(run_id),
                new_value={"exception_type": type(error).__name__},
            )
        )
        db.commit()

    @staticmethod
    def _record_continuation_failure(
        db: Session, run_id: UUID, actor: str, error: Exception
    ) -> None:
        db.add(
            AuditLog(
                actor=actor,
                action="workflow_decision_resume_failed",
                entity_type="WorkflowRun",
                entity_id=str(run_id),
                new_value={"exception_type": type(error).__name__},
            )
        )
        db.commit()


def _graph_config(run_id: UUID) -> RunnableConfig:
    return {
        "configurable": {"thread_id": str(run_id)},
        "recursion_limit": 32,
    }


def _hash(value: str) -> str:
    return f"sha256:{hashlib.sha256(value.encode('utf-8')).hexdigest()}"


def _reference(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _next_log_sequence(db: Session, run_id: UUID) -> int:
    previous = db.scalar(
        select(WorkflowNodeLog.sequence)
        .where(WorkflowNodeLog.workflow_run_id == run_id)
        .order_by(WorkflowNodeLog.sequence.desc())
        .limit(1)
    )
    return (previous or 0) + 1


def _run_read(run: WorkflowRun) -> WorkflowRunRead:
    return WorkflowRunRead(
        id=run.id,
        status=_workflow_status(run.status),
        current_node=run.current_node,
        project_id=run.project_id,
        schedule_id=run.schedule_id,
        input_reference=run.input_reference,
        model_provider=run.model_provider,
        model_name=run.model_name,
        created_by=run.created_by,
        error_message=run.error_message,
        state=run.state_json,
        human_decision=run.human_decision,
        decided_by=run.decided_by,
        decided_at=run.decided_at,
        created_at=run.created_at,
        updated_at=run.updated_at,
        completed_at=run.completed_at,
    )


def _workflow_status(value: str) -> WorkflowStatus:
    if value == "running":
        return "running"
    if value == "awaiting_clarification":
        return "awaiting_clarification"
    if value == "awaiting_approval":
        return "awaiting_approval"
    if value == "needs_intervention":
        return "needs_intervention"
    if value == "approved":
        return "approved"
    if value == "rejected":
        return "rejected"
    if value == "completed":
        return "completed"
    if value == "failed":
        return "failed"
    raise RuntimeError(f"Unknown persisted workflow status '{value}'.")
