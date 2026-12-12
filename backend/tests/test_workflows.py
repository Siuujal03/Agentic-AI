from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import numpy as np
from app.api.routes.workflows import get_workflow_service
from app.llm.provider import StructuredOutputError
from app.main import app
from app.models import (
    Assignment,
    Project,
    Schedule,
    Skill,
    Worker,
    WorkerAvailability,
    WorkerSkill,
    WorkflowRun,
)
from app.schemas.prd import ParsedTaskGraph
from app.schemas.scheduling import (
    ObjectiveWeights,
    ProblemProject,
    ProblemTask,
    ProblemWorker,
    ScheduledAssignment,
    ScheduleSolveResponse,
    SchedulingProblemSnapshot,
    TimeWindow,
)
from app.schemas.workflow import WorkflowDecisionRequest, WorkflowStartRequest
from app.services.matching import MatchingService
from app.services.scheduling import SchedulingService
from app.services.workflow_checkpointer import open_workflow_checkpointer
from app.services.workflow_graph import _after_policy
from app.services.workflow_nodes import WorkflowNodes
from app.services.workflows import WorkflowService
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from tests.http_client import HTTPXTestClient

PLANNING_START = datetime(2027, 2, 1, tzinfo=UTC)


class FakeEncoder:
    model_name = "test/workflow-encoder"
    model_revision = "test-revision"
    encoder_version = "test-version"
    dimension = 384

    def encode(self, texts: list[str]) -> np.ndarray:
        return np.ones((len(texts), self.dimension), dtype=np.float32)


class MockProvider:
    def __init__(
        self,
        graph: dict[str, Any],
        malformed: bool = False,
    ) -> None:
        self.graph = graph
        self.malformed = malformed
        self.structured_calls = 0

    async def generate_structured_output(self, prompt: str, output_schema: type) -> Any:
        self.structured_calls += 1
        if self.malformed:
            raise StructuredOutputError("mock structured output failure")
        try:
            return output_schema.model_validate(self.graph)
        except ValidationError as exc:
            raise StructuredOutputError("mock schema validation failure") from exc

    async def generate_text(self, prompt: str) -> str:
        return "Review worker eligibility, availability, and project constraints."

    def get_provider_name(self) -> str:
        return "mock"

    def get_model_name(self) -> str:
        return "mock-model"

    async def health_check(self) -> bool:
        return True

    async def close(self) -> None:
        return None


def _parsed_graph(task_duration: int = 2) -> dict[str, Any]:
    return {
        "project": {
            "name": "Workflow Test Project",
            "description": "A project used to test orchestration.",
            "deadline": "2027-03-01",
            "deadline_origin": "explicit",
            "deadline_evidence": "The project is due on 2027-03-01.",
            "priority": 2,
            "priority_origin": "explicit",
            "priority_evidence": "The project is priority 2.",
        },
        "tasks": [
            {
                "task_id": "TASK-1",
                "title": "Build the feature",
                "description": "Implement the requested feature.",
                "estimated_duration": task_duration,
                "duration_origin": "explicit",
                "duration_evidence": "Two hours are allocated.",
                "release_time": None,
                "release_time_origin": "unknown",
                "required_skills": [
                    {
                        "name": "Python",
                        "proficiency_level": 3,
                        "level_origin": "explicit",
                        "evidence": "Python proficiency level 3 is required.",
                    }
                ],
                "skills_origin": "explicit",
                "skills_evidence": "Python is required.",
                "dependencies": [],
                "dependencies_origin": "explicit",
                "dependencies_evidence": "No predecessor is listed.",
                "priority": 1,
                "priority_origin": "explicit",
                "priority_evidence": "Task priority is 1.",
                "assumptions": [],
                "missing_information": [],
            }
        ],
    }


def _incomplete_graph() -> dict[str, Any]:
    graph = _parsed_graph()
    graph["project"]["deadline"] = None
    graph["project"]["deadline_origin"] = "unknown"
    graph["project"]["deadline_evidence"] = None
    graph["tasks"][0]["estimated_duration"] = None
    graph["tasks"][0]["duration_origin"] = "unknown"
    graph["tasks"][0]["duration_evidence"] = None
    return graph


def _seed_worker(db: Session, *, eligible: bool = True, available: bool = True) -> None:
    skill = Skill(name="Python", description="Python programming")
    worker = Worker(
        name="Worker One",
        role="Engineer",
        capacity=Decimal("8"),
        availability_status="available" if available else "unavailable",
    )
    db.add_all([skill, worker])
    db.flush()
    if eligible:
        db.add(WorkerSkill(worker_id=worker.id, skill_id=skill.id, proficiency_level=4))
    db.add(
        WorkerAvailability(
            worker_id=worker.id,
            start_time=PLANNING_START,
            end_time=PLANNING_START + timedelta(days=30),
            availability_type="available",
        )
    )
    db.commit()


def _service(
    provider: MockProvider,
    *,
    matcher: MatchingService | None = None,
    scheduler: SchedulingService | None = None,
) -> WorkflowService:
    return WorkflowService(
        provider=provider,
        checkpointer=InMemorySaver(),
        matcher=matcher or MatchingService(encoder=FakeEncoder()),
        scheduler=scheduler or SchedulingService(),
    )


def _request(graph: dict[str, Any]) -> WorkflowStartRequest:
    return WorkflowStartRequest(
        project_description="A workforce feature project.",
        planning_start=PLANNING_START,
        objective_weights=ObjectiveWeights(alpha=1, beta=0, gamma=0, delta=0),
        time_limit_seconds=5,
    )


def _seed(factory: sessionmaker[Session], *, eligible: bool = True, available: bool = True) -> None:
    with factory() as db:
        _seed_worker(db, eligible=eligible, available=available)


def test_workflow_pauses_then_approves_transactionally(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    provider = MockProvider(_parsed_graph())
    service = _service(provider)
    _seed(factory)

    async def run_workflow():
        with factory() as db:
            pending = await service.start(db, _request(_parsed_graph()), "planner")
            assert pending.status == "awaiting_approval"
            assert pending.schedule_id is not None
            assert pending.project_id is not None
            logs = service.get_logs(db, pending.id)
            assert [entry.node_name for entry in logs][-1] == "human_approval"
            assert logs[-1].status == "interrupted"

            schedule_id = pending.schedule_id
            approved = await service.decide(
                db,
                pending.id,
                "approved",
                WorkflowDecisionRequest(comment="Looks good."),
                "manager",
            )
            assert approved.status == "completed"
            assert approved.human_decision == "approved"
            schedule = db.get(Schedule, schedule_id)
            assert schedule is not None
            assert schedule.status == "approved"
            assert schedule.approved_by == "manager"
            assignments = list(
                db.scalars(select(Assignment).where(Assignment.schedule_id == schedule_id))
            )
            assert assignments
            assert all(item.assignment_status == "scheduled" for item in assignments)
            assert provider.structured_calls == 1

    asyncio.run(run_workflow())


def test_workflow_uses_human_corrected_graph_without_calling_llm(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    provider = MockProvider(_parsed_graph())
    service = _service(provider)
    _seed(factory)
    corrected = _parsed_graph(task_duration=3)
    request = _request(corrected).model_copy(
        update={"corrected_task_graph": ParsedTaskGraph.model_validate(corrected)}
    )

    async def run_workflow():
        with factory() as db:
            pending = await service.start(db, request, "planner")
            assert pending.status == "awaiting_approval"
            assert Decimal(pending.state["parsed_graph"]["tasks"][0]["estimated_duration"]) == 3
            parser_log = next(
                item
                for item in service.get_logs(db, pending.id)
                if item.node_name == "requirement_parser"
            )
            assert parser_log.model_provider is None
            assert provider.structured_calls == 0

    asyncio.run(run_workflow())


def test_workflow_rejection_retains_proposed_schedule_history(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    provider = MockProvider(_parsed_graph())
    service = _service(provider)
    _seed(factory)

    async def run_workflow():
        with factory() as db:
            pending = await service.start(db, _request(_parsed_graph()), "planner")
            schedule_id = pending.schedule_id
            assert pending.status == "awaiting_approval"
            rejected = await service.decide(
                db,
                pending.id,
                "rejected",
                WorkflowDecisionRequest(comment="Please revise scope."),
                "manager",
            )
            assert rejected.status == "rejected"
            assert rejected.human_decision == "rejected"
            schedule = db.get(Schedule, schedule_id)
            assert schedule is not None
            assert schedule.status == "rejected"
            assert schedule.approved_at is None
            assert db.scalar(select(Project).where(Project.id == pending.project_id)) is not None

    asyncio.run(run_workflow())


def test_parser_failure_requests_clarification_without_materializing(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    provider = MockProvider(_parsed_graph(), malformed=True)
    service = _service(provider)

    async def run_workflow():
        with factory() as db:
            result = await service.start(db, _request(_parsed_graph()), "planner")
            assert result.status == "awaiting_clarification"
            assert result.project_id is None
            assert result.state["clarification_questions"]
            assert provider.structured_calls == 3
            assert db.scalar(select(Project).where(Project.name == "Workflow Test Project")) is None

    asyncio.run(run_workflow())


def test_cyclic_task_graph_is_rejected_before_materialization(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    cyclic = _parsed_graph()
    second = dict(cyclic["tasks"][0])
    second.update(task_id="TASK-2", title="Second task", dependencies=["TASK-1"])
    cyclic["tasks"][0]["dependencies"] = ["TASK-2"]
    cyclic["tasks"].append(second)
    provider = MockProvider(cyclic)
    service = _service(provider)

    async def run_workflow():
        with factory() as db:
            result = await service.start(db, _request(cyclic), "planner")
            assert result.status == "rejected"
            assert result.state["error_code"] == "TASK_GRAPH_CYCLE"
            assert result.project_id is None
            assert db.scalar(select(Project)) is None

    asyncio.run(run_workflow())


def test_missing_worker_skill_escalates_without_scheduling(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    provider = MockProvider(_parsed_graph())
    service = _service(provider)
    _seed(factory, eligible=False)

    async def run_workflow():
        with factory() as db:
            result = await service.start(db, _request(_parsed_graph()), "planner")
            assert result.status == "needs_intervention"
            assert result.state["manager_intervention_required"] is True
            assert result.state["ineligible_task_ids"]
            assert result.schedule_id is None
            assert result.state["conflict_explanation"]
            assert db.scalar(select(Schedule)) is None

    asyncio.run(run_workflow())


def test_solver_infeasibility_escalates_to_manager(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    provider = MockProvider(_parsed_graph())
    service = _service(provider)
    _seed(factory, available=False)

    async def run_workflow():
        with factory() as db:
            result = await service.start(db, _request(_parsed_graph()), "planner")
            assert result.status == "needs_intervention"
            assert result.schedule_id is not None
            assert result.state["schedule_result"]["solver_status"] == "INFEASIBLE"
            schedule = db.get(Schedule, result.schedule_id)
            assert schedule is not None
            assert schedule.status == "infeasible"

    asyncio.run(run_workflow())


def test_schedule_and_node_logs_are_persisted_with_hashed_references(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    provider = MockProvider(_parsed_graph())
    service = _service(provider)
    _seed(factory)

    async def run_workflow():
        with factory() as db:
            result = await service.start(db, _request(_parsed_graph()), "planner")
            assert "A workforce feature project." not in str(result.state)
            logs = service.get_logs(db, result.id)
            assert logs
            assert all(entry.input_reference.startswith("sha256:") for entry in logs)
            assert all(
                entry.output_reference is None or entry.output_reference.startswith("sha256:")
                for entry in logs
            )
            assert db.get(WorkflowRun, result.id) is not None
            assert len(logs) >= 8

    asyncio.run(run_workflow())


def test_independent_validator_rejects_bad_candidate(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    provider = MockProvider(_parsed_graph())
    run_id = UUID("f0382a8b-25a0-4b89-a2fa-0c78559f3dc6")
    schedule_id = UUID("d82f141e-9997-42d2-a7f5-73d6fa849320")
    project_id = UUID("e5bcb9ac-1f54-48e8-891f-e94022b054c1")
    task_id = UUID("b1efaa76-5414-4d33-b504-5b58d5768db1")
    worker_id = UUID("1d928aaf-3532-45f2-8e88-361394614fc3")
    problem = SchedulingProblemSnapshot(
        planning_start=PLANNING_START,
        objective_weights=ObjectiveWeights(alpha=1, beta=0, gamma=0, delta=0),
        projects=[ProblemProject(project_id=project_id, deadline_seconds=86_400)],
        tasks=[
            ProblemTask(
                task_id=task_id,
                project_id=project_id,
                duration_seconds=3600,
                release_seconds=0,
                required_skill_levels={},
                predecessor_task_ids=[],
                compatibility_q={worker_id: 1.0},
            )
        ],
        workers=[
            ProblemWorker(
                worker_id=worker_id,
                capacity_seconds=8 * 3600,
                skill_levels={},
                availability=[TimeWindow(start_seconds=0, end_seconds=86_400)],
            )
        ],
        frozen_tasks=[],
        previous_assignments=[],
    )
    result = ScheduleSolveResponse(
        schedule_id=schedule_id,
        created_at=PLANNING_START,
        schedule_status="draft",
        solver_status="FEASIBLE",
        solver_name="test",
        solver_version="test",
        solver_wall_time_ms=1,
        solver_time_limit_seconds=5,
        objective_formulation="paper_eq20_v1",
        objective_weights=problem.objective_weights,
        planning_start=PLANNING_START,
        assignments=[
            ScheduledAssignment(
                task_id=task_id,
                project_id=project_id,
                worker_id=worker_id,
                start_time=PLANNING_START,
                end_time=PLANNING_START + timedelta(minutes=30),
                duration_seconds=1800,
            )
        ],
    )
    state = {
        "workflow_run_id": str(run_id),
        "schedule_id": str(schedule_id),
        "schedule_result": result.model_dump(mode="json"),
        "problem_snapshot": problem.model_dump(mode="json"),
    }

    async def run_validation():
        with factory() as db:
            db.add(
                WorkflowRun(
                    id=run_id,
                    status="running",
                    input_reference="sha256:test",
                    created_by="planner",
                    state_json={},
                )
            )
            db.add(
                Schedule(
                    id=schedule_id,
                    status="draft",
                    input_snapshot=problem.model_dump(mode="json"),
                    result_payload=result.model_dump(mode="json"),
                )
            )
            db.commit()
            nodes = WorkflowNodes(
                db=db,
                provider=provider,
                actor="planner",
                workflow_run_id=run_id,
                project_description="",
                prd_text=None,
            )
            validation = await nodes.validate_schedule(state)
            assert validation["validation_result"]["valid"] is False
            assert validation["validation_result"]["issues"]
            assert db.get(Schedule, schedule_id).status == "draft"

    asyncio.run(run_validation())


def test_policy_node_blocks_schedule_not_in_approved_validation_state(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    provider = MockProvider(_parsed_graph())
    run_id = UUID("2fc3643c-c824-42fd-9e83-0bba9a775e25")
    task_id, project_id, worker_id = (
        UUID("a18f8fb7-81bf-4aed-9839-a360cf41d6a5"),
        UUID("789e3c04-df3f-4b4d-8ea0-59a9e90c5d61"),
        UUID("60d53bfe-9ca4-46da-a884-264f5fa6711b"),
    )
    problem = SchedulingProblemSnapshot(
        planning_start=PLANNING_START,
        objective_weights=ObjectiveWeights(alpha=1, beta=0, gamma=0, delta=0),
        projects=[ProblemProject(project_id=project_id, deadline_seconds=86_400)],
        tasks=[
            ProblemTask(
                task_id=task_id,
                project_id=project_id,
                duration_seconds=3600,
                release_seconds=0,
                required_skill_levels={},
                predecessor_task_ids=[],
                compatibility_q={worker_id: 1.0},
            )
        ],
        workers=[
            ProblemWorker(
                worker_id=worker_id,
                capacity_seconds=8 * 3600,
                skill_levels={},
                availability=[TimeWindow(start_seconds=0, end_seconds=86_400)],
            )
        ],
        frozen_tasks=[],
        previous_assignments=[],
    )
    result = ScheduleSolveResponse(
        schedule_id=UUID("3da08647-8df9-4cec-a7fa-58bcfb16121c"),
        created_at=PLANNING_START,
        schedule_status="draft",
        solver_status="FEASIBLE",
        solver_name="test",
        solver_version="test",
        solver_wall_time_ms=1,
        solver_time_limit_seconds=5,
        objective_formulation="paper_eq20_v1",
        objective_weights=problem.objective_weights,
        planning_start=PLANNING_START,
    )
    state = {
        "workflow_run_id": str(run_id),
        "schedule_result": result.model_dump(mode="json"),
        "problem_snapshot": problem.model_dump(mode="json"),
        "validation_result": {"valid": True},
    }

    async def run_policy():
        with factory() as db:
            db.add(
                WorkflowRun(
                    id=run_id,
                    status="running",
                    input_reference="sha256:test",
                    created_by="planner",
                    state_json={},
                )
            )
            db.commit()
            nodes = WorkflowNodes(
                db=db,
                provider=provider,
                actor="planner",
                workflow_run_id=run_id,
                project_description="",
                prd_text=None,
            )
            output = await nodes.validate_policy(state)
            assert output["policy_result"]["passed"] is False
            assert output["policy_result"]["violations"]
            assert _after_policy({**state, **output}) == "approval"

    asyncio.run(run_policy())


def test_workflow_http_start_logs_and_approval(
    engine: Engine,
    client: HTTPXTestClient,
) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    _seed(factory)
    service = _service(MockProvider(_parsed_graph()))
    app.dependency_overrides[get_workflow_service] = lambda: service
    payload = _request(_parsed_graph()).model_dump(mode="json")

    async def send_requests():
        from httpx import AsyncClient

        async with AsyncClient(
            transport=client.transport,
            base_url="http://testserver",
        ) as http:
            response = await http.post(
                "/api/workflows/start",
                json=payload,
                headers={"X-Actor": "planner"},
            )
            assert response.status_code == 202
            workflow = response.json()
            run_id = workflow["id"]
            logs = await http.get(f"/api/workflows/{run_id}/logs")
            assert logs.status_code == 200
            assert logs.json()[-1]["status"] == "interrupted"
            approved = await http.post(
                f"/api/workflows/{run_id}/approve",
                json={"comment": "Approved from API."},
                headers={"X-Actor": "manager"},
            )
            assert approved.status_code == 200
            assert approved.json()["status"] == "completed"
            fetched = await http.get(f"/api/workflows/{run_id}")
            assert fetched.status_code == 200
            assert fetched.json()["human_decision"] == "approved"

    asyncio.run(send_requests())


def test_sqlite_checkpoint_lifecycle_uses_in_memory_saver() -> None:
    async def open_saver():
        async with open_workflow_checkpointer("sqlite://") as saver:
            assert isinstance(saver, InMemorySaver)

    asyncio.run(open_saver())


def test_workflow_redacts_credentials_in_corrected_task_graph_state(engine: Engine) -> None:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    provider = MockProvider(_parsed_graph())
    service = _service(provider)
    _seed(factory)
    corrected = _parsed_graph()
    corrected["project"]["description"] = "API_KEY=workflow-secret-token"
    request = _request(corrected).model_copy(
        update={"corrected_task_graph": ParsedTaskGraph.model_validate(corrected)}
    )

    async def run_workflow():
        with factory() as db:
            result = await service.start(db, request, "planner")
            persisted = db.get(WorkflowRun, result.id)
            assert persisted is not None
            assert "workflow-secret-token" not in str(persisted.state_json)
            assert (
                persisted.state_json["corrected_task_graph"]["project"]["description"]
                == "API_KEY=[REDACTED]"
            )

    asyncio.run(run_workflow())
