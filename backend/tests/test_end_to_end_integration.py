from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
from app.api.routes.workflows import get_workflow_service
from app.main import app
from app.services.matching import MatchingService
from app.services.scheduling import SchedulingService
from app.services.workflows import WorkflowService
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from tests.http_client import HTTPXTestClient

PLANNING_START = datetime(2027, 1, 15, 8, tzinfo=UTC)
OBJECTIVE_WEIGHTS = {"alpha": 0.25, "beta": 0.25, "gamma": 0.25, "delta": 0.25}


class DeterministicProvider:
    def __init__(self, graphs: list[dict[str, Any]]) -> None:
        self.graphs = graphs
        self.structured_calls = 0

    async def generate_structured_output(self, prompt: str, output_schema: type) -> Any:
        _ = prompt
        graph = self.graphs[self.structured_calls]
        self.structured_calls += 1
        return output_schema.model_validate(graph)

    async def generate_text(self, prompt: str) -> str:
        _ = prompt
        return "Review the recorded scheduling constraints."

    def get_provider_name(self) -> str:
        return "deterministic-test-provider"

    def get_model_name(self) -> str:
        return "deterministic-e2e-v1"

    async def health_check(self) -> bool:
        return True

    async def close(self) -> None:
        return None


class DeterministicEncoder:
    model_name = "test/e2e-encoder"
    model_revision = "e2e-v1"
    encoder_version = "1"
    dimension = 384

    def encode(self, texts: list[str]) -> np.ndarray:
        vectors = np.zeros((len(texts), self.dimension), dtype=np.float32)
        for index, text in enumerate(texts):
            vectors[index, sum(text.encode("utf-8")) % self.dimension] = 1
        return vectors


def _graph(project_name: str, task_prefix: str, deadline: str) -> dict[str, Any]:
    predecessor_id = f"{task_prefix}-DATA"
    return {
        "project": {
            "name": project_name,
            "description": f"Delivery work for {project_name}.",
            "deadline": deadline,
            "deadline_origin": "explicit",
            "deadline_evidence": f"The project is due on {deadline}.",
            "priority": 2,
            "priority_origin": "explicit",
            "priority_evidence": "The project is priority 2.",
        },
        "tasks": [
            {
                "task_id": predecessor_id,
                "title": f"{task_prefix} data work",
                "description": "Complete the data engineering task.",
                "estimated_duration": 1,
                "duration_origin": "explicit",
                "duration_evidence": "Allocate one hour.",
                "release_time": None,
                "release_time_origin": "unknown",
                "required_skills": [
                    {
                        "name": "Data Engineering",
                        "proficiency_level": 4,
                        "level_origin": "explicit",
                        "evidence": "Data engineering proficiency level 4 is required.",
                    }
                ],
                "skills_origin": "explicit",
                "skills_evidence": "Data engineering is required.",
                "dependencies": [],
                "dependencies_origin": "explicit",
                "dependencies_evidence": "No predecessor is listed.",
                "priority": 1,
                "priority_origin": "explicit",
                "priority_evidence": "Task priority is 1.",
                "assumptions": [],
                "missing_information": [],
            },
            {
                "task_id": f"{task_prefix}-PLATFORM",
                "title": f"{task_prefix} platform work",
                "description": "Complete the platform engineering task.",
                "estimated_duration": 1,
                "duration_origin": "explicit",
                "duration_evidence": "Allocate one hour.",
                "release_time": None,
                "release_time_origin": "unknown",
                "required_skills": [
                    {
                        "name": "Platform Engineering",
                        "proficiency_level": 3,
                        "level_origin": "explicit",
                        "evidence": "Platform engineering proficiency level 3 is required.",
                    }
                ],
                "skills_origin": "explicit",
                "skills_evidence": "Platform engineering is required.",
                "dependencies": [predecessor_id],
                "dependencies_origin": "explicit",
                "dependencies_evidence": f"This task follows {predecessor_id}.",
                "priority": 1,
                "priority_origin": "explicit",
                "priority_evidence": "Task priority is 1.",
                "assumptions": [],
                "missing_information": [],
            },
        ],
    }


def _assert_status(response: Any, expected: int) -> dict[str, Any]:
    assert response.status_code == expected, response.text
    return response.json() if response.content else {}


def test_full_workforce_orchestration_api_flow(
    engine: Engine,
    client: HTTPXTestClient,
) -> None:
    provider = DeterministicProvider(
        [
            _graph("Project Alpha", "ALPHA", "2027-01-30"),
            _graph("Project Beta", "BETA", "2027-01-30"),
        ]
    )
    matcher = MatchingService(encoder=DeterministicEncoder())
    workflow_service = WorkflowService(
        provider=provider,
        checkpointer=InMemorySaver(),
        matcher=matcher,
        scheduler=SchedulingService(matcher=matcher),
    )
    previous_provider = getattr(app.state, "llm_provider", None)
    app.state.llm_provider = provider
    app.dependency_overrides[get_workflow_service] = lambda: workflow_service
    planning_end = PLANNING_START + timedelta(days=10)

    async def run_scenario() -> None:
        from httpx import AsyncClient

        async with AsyncClient(transport=client.transport, base_url="http://testserver") as http:
            headers = {"X-Actor": "integration-test"}
            projects = []
            for name in ("Project Alpha", "Project Beta"):
                projects.append(
                    _assert_status(
                        await http.post(
                            "/api/projects",
                            headers=headers,
                            json={
                                "name": name,
                                "description": f"Delivery project for {name}.",
                                "start_date": PLANNING_START.isoformat(),
                                "deadline": (PLANNING_START + timedelta(days=15)).isoformat(),
                                "priority": 2,
                                "status": "planned",
                            },
                        ),
                        201,
                    )
                )
            alpha_id, beta_id = (item["id"] for item in projects)

            data_skill = _assert_status(
                await http.post(
                    "/api/skills",
                    headers=headers,
                    json={"name": "Data Engineering", "description": "Data engineering"},
                ),
                201,
            )
            platform_skill = _assert_status(
                await http.post(
                    "/api/skills",
                    headers=headers,
                    json={"name": "Platform Engineering", "description": "Platform engineering"},
                ),
                201,
            )
            workers: dict[str, str] = {}
            for name, skills, availability_start, availability_end in [
                (
                    "Ada",
                    [(data_skill["id"], 5), (platform_skill["id"], 1)],
                    PLANNING_START,
                    planning_end,
                ),
                (
                    "Ben",
                    [(data_skill["id"], 1), (platform_skill["id"], 5)],
                    PLANNING_START,
                    PLANNING_START + timedelta(days=2),
                ),
                (
                    "Cy",
                    [(data_skill["id"], 1), (platform_skill["id"], 4)],
                    PLANNING_START + timedelta(hours=1),
                    planning_end,
                ),
            ]:
                worker = _assert_status(
                    await http.post(
                        "/api/workers",
                        headers=headers,
                        json={
                            "name": name,
                            "role": "Engineer",
                            "capacity": 16,
                            "availability_status": "available",
                        },
                    ),
                    201,
                )
                workers[name] = worker["id"]
                _assert_status(
                    await http.put(
                        f"/api/workers/{worker['id']}/skills",
                        headers=headers,
                        json=[
                            {"skill_id": skill_id, "proficiency_level": level}
                            for skill_id, level in skills
                        ],
                    ),
                    200,
                )
                _assert_status(
                    await http.post(
                        f"/api/workers/{worker['id']}/availability",
                        headers=headers,
                        json={
                            "start_time": availability_start.isoformat(),
                            "end_time": availability_end.isoformat(),
                            "availability_type": "available",
                        },
                    ),
                    201,
                )

            parsed_graphs = []
            for name in ("Project Alpha", "Project Beta"):
                parsed = _assert_status(
                    await http.post(
                        "/api/prd/parse",
                        data={
                            "project_description": f"Plan workforce delivery for {name}.",
                            "prd_text": (
                                "Complete one data engineering task followed by one platform "
                                "engineering task."
                            ),
                        },
                    ),
                    200,
                )
                assert parsed["status"] == "complete"
                graph = {key: value for key, value in parsed.items() if key != "is_schedulable"}
                validated = _assert_status(
                    await http.post("/api/prd/validate", json=graph),
                    200,
                )
                assert validated["is_schedulable"] is True
                parsed_graphs.append(
                    {key: value for key, value in validated.items() if key != "is_schedulable"}
                )
            assert provider.structured_calls == 2

            def start_payload(index: int, target_id: str, additional_ids: list[str]) -> dict:
                return {
                    "project_description": f"Project {index + 1} integration plan.",
                    "planning_start": PLANNING_START.isoformat(),
                    "objective_weights": OBJECTIVE_WEIGHTS,
                    "time_limit_seconds": 10,
                    "target_project_id": target_id,
                    "additional_project_ids": additional_ids,
                    "corrected_task_graph": parsed_graphs[index],
                }

            alpha_workflow = _assert_status(
                await http.post(
                    "/api/workflows/start",
                    headers=headers,
                    json=start_payload(0, alpha_id, []),
                ),
                202,
            )
            assert alpha_workflow["status"] == "awaiting_approval"
            alpha_schedule_id = alpha_workflow["schedule_id"]
            rejected = _assert_status(
                await http.post(
                    f"/api/workflows/{alpha_workflow['id']}/reject",
                    headers=headers,
                    json={
                        "comment": (
                            "Hold the single-project draft until the shared portfolio is ready."
                        )
                    },
                ),
                200,
            )
            assert rejected["human_decision"] == "rejected"

            beta_workflow = _assert_status(
                await http.post(
                    "/api/workflows/start",
                    headers=headers,
                    json=start_payload(1, beta_id, [alpha_id]),
                ),
                202,
            )
            assert beta_workflow["status"] == "awaiting_approval"
            initial_schedule_id = beta_workflow["schedule_id"]
            initial = _assert_status(
                await http.get(f"/api/scheduling/{initial_schedule_id}"),
                200,
            )
            assert set(initial["validation"]["checked_constraints"])
            assert initial["validation"]["valid"] is True
            assert len(initial["assignments"]) == 4
            assert initial["objective_formulation"] == "paper_eq20_v1"

            for project_id in (alpha_id, beta_id):
                matches = _assert_status(
                    await http.get(f"/api/matching/{project_id}"),
                    200,
                )
                assert len(matches["task_ids"]) == 2
                assert len(matches["worker_ids"]) == 3
                assert len(matches["eligibility_matrix"]) == 2
                task_page = _assert_status(
                    await http.get(f"/api/tasks?project_id={project_id}&limit=100"),
                    200,
                )
                data_task_id = next(
                    item["id"] for item in task_page["items"] if "data work" in item["title"]
                )
                data_task_index = next(
                    index
                    for index, task_id in enumerate(matches["task_ids"])
                    if task_id == data_task_id
                )
                data_eligibility = dict(
                    zip(
                        matches["worker_ids"],
                        matches["eligibility_matrix"][data_task_index],
                        strict=True,
                    )
                )
                assert data_eligibility[workers["Ada"]] is True
                assert data_eligibility[workers["Ben"]] is False
                assert data_eligibility[workers["Cy"]] is False

            beta_approved = _assert_status(
                await http.post(
                    f"/api/workflows/{beta_workflow['id']}/approve",
                    headers=headers,
                    json={"comment": "Validated shared portfolio approved."},
                ),
                200,
            )
            assert beta_approved["human_decision"] == "approved"
            assert beta_approved["model_provider"] == "deterministic-test-provider"
            _assert_status(
                await http.post(
                    f"/api/scheduling/{initial_schedule_id}/validate",
                    headers=headers,
                ),
                200,
            )

            tasks_by_title: dict[str, dict[str, Any]] = {}
            for project_id in (alpha_id, beta_id):
                page = _assert_status(
                    await http.get(f"/api/tasks?project_id={project_id}&limit=100"),
                    200,
                )
                tasks_by_title.update({item["title"]: item for item in page["items"]})
            assignments_by_task = {item["task_id"]: item for item in initial["assignments"]}
            data_tasks = [task for task in tasks_by_title.values() if "data work" in task["title"]]
            data_tasks.sort(key=lambda task: assignments_by_task[str(task["id"])]["start_time"])
            completed_task = data_tasks[0]
            active_task = data_tasks[1]
            completed_assignment = assignments_by_task[str(completed_task["id"])]
            active_assignment = assignments_by_task[str(active_task["id"])]

            completed_result = _assert_status(
                await http.post(
                    "/api/events",
                    headers=headers,
                    json={
                        "event_type": "task_completed",
                        "schedule_id": initial_schedule_id,
                        "task_id": completed_task["id"],
                        "worker_id": completed_assignment["worker_id"],
                        "actual_start_time": completed_assignment["start_time"],
                        "event_timestamp": completed_assignment["end_time"],
                    },
                ),
                202,
            )
            assert completed_result["replanning_run"] is None
            active_result = _assert_status(
                await http.post(
                    "/api/events",
                    headers=headers,
                    json={
                        "event_type": "task_started",
                        "schedule_id": initial_schedule_id,
                        "task_id": active_task["id"],
                        "worker_id": active_assignment["worker_id"],
                        "event_timestamp": active_assignment["start_time"],
                    },
                ),
                202,
            )
            assert active_result["replanning_run"] is None

            revised_task = tasks_by_title["BETA platform work"]
            revised_assignment = assignments_by_task[str(revised_task["id"])]
            absence_time = datetime.fromisoformat(
                revised_assignment["start_time"].replace("Z", "+00:00")
            )
            unavailable_until = absence_time + timedelta(hours=3)
            simulated = _assert_status(
                await http.post(
                    "/api/events",
                    headers=headers,
                    json={
                        "event_type": "worker_absent",
                        "schedule_id": initial_schedule_id,
                        "worker_id": revised_assignment["worker_id"],
                        "event_timestamp": absence_time.isoformat(),
                        "unavailable_until": unavailable_until.isoformat(),
                        "is_simulated": True,
                    },
                ),
                202,
            )
            simulation_run = simulated["replanning_run"]
            assert simulation_run["is_simulated"] is True
            assert simulation_run["status"] == "simulated"
            assert simulation_run["new_schedule_id"] is None
            assert simulation_run["validation_status"] is True
            assert simulation_run["scenario_result"]["schedule_persisted"] is False
            assert simulation_run["scenario_result"]["schedule_result"]["validation"]["valid"]

            operational_absence = _assert_status(
                await http.post(
                    "/api/events",
                    headers=headers,
                    json={
                        "event_type": "worker_absent",
                        "schedule_id": initial_schedule_id,
                        "worker_id": revised_assignment["worker_id"],
                        "event_timestamp": absence_time.isoformat(),
                        "unavailable_until": unavailable_until.isoformat(),
                        "is_simulated": False,
                    },
                ),
                202,
            )
            replan = operational_absence["replanning_run"]
            assert replan is not None
            assert replan["is_simulated"] is False
            assert replan["status"] == "awaiting_approval"
            assert replan["validation_status"] is True
            assert replan["new_schedule_id"] is not None
            replan_workflow = _assert_status(
                await http.get(f"/api/workflows/{replan['workflow_run_id']}"),
                200,
            )
            frozen = replan_workflow["state"]["frozen_tasks"]
            frozen_by_task = {item["task_id"]: item for item in frozen}
            assert frozen_by_task[str(completed_task["id"])]["status"] == "completed"
            assert frozen_by_task[str(active_task["id"])]["status"] == "active"

            revised = _assert_status(
                await http.get(f"/api/scheduling/{replan['new_schedule_id']}"),
                200,
            )
            assert revised["validation"]["valid"] is True
            revised_assignments = {item["task_id"]: item for item in revised["assignments"]}
            for task in (completed_task, active_task):
                before = assignments_by_task[str(task["id"])]
                after = revised_assignments[str(task["id"])]
                assert after["worker_id"] == before["worker_id"]
                assert after["start_time"] == before["start_time"]

            approval = _assert_status(
                await http.post(
                    f"/api/workflows/{replan['workflow_run_id']}/approve",
                    headers=headers,
                    json={"comment": "Validated absence recovery approved."},
                ),
                200,
            )
            assert approval["human_decision"] == "approved"
            approved_replan = _assert_status(
                await http.get(f"/api/replanning/{replan['id']}"),
                200,
            )
            assert approved_replan["status"] == "approved"
            assert approved_replan["approval_status"] == "approved"

            histories = _assert_status(
                await http.get("/api/schedules?limit=100"),
                200,
            )["items"]
            statuses = {item["id"]: item["status"] for item in histories}
            assert statuses[alpha_schedule_id] == "rejected"
            assert statuses[initial_schedule_id] == "superseded"
            assert statuses[replan["new_schedule_id"]] == "approved"
            assert revised["schedule_id"] == replan["new_schedule_id"]
            assert revised["schedule_id"] != initial_schedule_id

            experiment = _assert_status(
                await http.post(
                    "/api/experiments/run",
                    json={
                        "experiment_name": "deterministic full workflow integration",
                        "dataset_name": "stored-schedule-inputs-v1",
                        "dataset_label": "benchmark_import",
                        "seed": 73,
                        "repetitions": 1,
                        "scenarios": ["replanning_with_stability"],
                        "baselines": ["proposed_hybrid"],
                        "objective_weights": OBJECTIVE_WEIGHTS,
                        "solver_time_limit_seconds": 10,
                        "reassignment_penalty_weight": 0,
                        "assume_independent_instances": False,
                        "source_schedule_ids": [initial_schedule_id, replan["new_schedule_id"]],
                    },
                ),
                201,
            )
            assert experiment["status"] == "completed"
            assert experiment["model_provider"] == "deterministic-test-provider"
            assert experiment["model_name"] == "deterministic-e2e-v1"
            assert {item["schedule_id"] for item in experiment["schedule_sources"]} == {
                initial_schedule_id,
                replan["new_schedule_id"],
            }
            assert all(
                len(item["input_snapshot_sha256"]) == 64
                and len(item["result_payload_sha256"]) == 64
                for item in experiment["schedule_sources"]
            )
            metrics = _assert_status(
                await http.get(f"/api/experiments/{experiment['id']}/metrics"),
                200,
            )
            proposed = [
                item for item in metrics["summaries"] if item["baseline"] == "proposed_hybrid"
            ]
            assert {item["metric_name"] for item in proposed} == {
                "schedule_feasibility_rate",
                "workload_imbalance_deviation",
                "portfolio_tardiness_ratio",
                "reassignment_nervousness",
                "replanning_latency",
            }
            assert all(item["status"] == "computed" for item in proposed)
            listed = _assert_status(await http.get("/api/experiments?limit=100"), 200)
            assert any(item["id"] == experiment["id"] for item in listed["items"])

            simulated_events = _assert_status(
                await http.get("/api/events?is_simulated=true&limit=100"),
                200,
            )
            real_events = _assert_status(
                await http.get("/api/events?is_simulated=false&limit=100"),
                200,
            )
            assert any(
                item["id"] == simulated["events"][0]["id"] for item in simulated_events["items"]
            )
            assert any(
                item["id"] == operational_absence["events"][0]["id"]
                for item in real_events["items"]
            )
            assert not any(
                item["id"] == simulated["events"][0]["id"] for item in real_events["items"]
            )
            assert provider.structured_calls == 2

    try:
        asyncio.run(run_scenario())
    finally:
        app.dependency_overrides.pop(get_workflow_service, None)
        if previous_provider is None:
            del app.state.llm_provider
        else:
            app.state.llm_provider = previous_provider

    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        from app.models import AgentExecution, WorkflowNodeLog

        parses = list(
            db.scalars(select(AgentExecution).where(AgentExecution.agent_name == "prd_parser"))
        )
        assert len(parses) == 2
        assert all(
            item.model_provider == "deterministic-test-provider"
            and item.model_name == "deterministic-e2e-v1"
            for item in parses
        )
        logs = list(db.scalars(select(WorkflowNodeLog)))
        assert logs
