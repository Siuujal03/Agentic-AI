from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from app.core.errors import ConflictError
from app.models import AuditLog, Schedule
from app.schemas.planning import ProposedAssignment
from app.services.schedules import schedule_service
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.http_client import HTTPXTestClient

ACTOR = {"X-Actor": "test-user"}


def create_project(client: HTTPXTestClient, name: str = "Project Alpha") -> dict:
    response = client.post("/api/projects", json={"name": name}, headers=ACTOR)
    assert response.status_code == 201
    return response.json()


def test_settings_endpoint_exposes_runtime_status_without_credentials(
    client: HTTPXTestClient,
) -> None:
    response = client.get("/api/settings")

    assert response.status_code == 200
    settings = response.json()
    assert settings["database"]["status"] == "connected"
    assert settings["solver"]["name"] == "CBC"
    assert settings["solver"]["time_resolution_seconds"] == 1
    assert "database_url" not in response.text.lower()
    assert "gemini_api_key" not in response.text.lower()


def test_prd_graph_validation_recomputes_clarification_status(client: HTTPXTestClient) -> None:
    graph = {
        "project": {
            "name": "Validated Project",
            "description": "A project description.",
            "deadline": "2027-06-01",
            "deadline_origin": "explicit",
            "deadline_evidence": "Due June 1.",
            "priority": 1,
            "priority_origin": "explicit",
            "priority_evidence": "Priority 1.",
        },
        "tasks": [
            {
                "task_id": "TASK-1",
                "title": "Implement feature",
                "estimated_duration": 2,
                "duration_origin": "explicit",
                "duration_evidence": "Two hours.",
                "required_skills": [],
                "skills_origin": "explicit",
                "skills_evidence": "No specific skill was required.",
                "dependencies": [],
                "dependencies_origin": "explicit",
                "dependencies_evidence": "No dependencies were specified.",
                "priority": 1,
                "priority_origin": "explicit",
                "priority_evidence": "Priority 1.",
            }
        ],
    }

    response = client.post("/api/prd/validate", json=graph)

    assert response.status_code == 200
    assert response.json()["status"] == "complete"
    assert response.json()["is_schedulable"] is True


def test_project_worker_skill_and_task_crud_relationships(client: HTTPXTestClient) -> None:
    project = create_project(client)
    project_id = project["id"]
    assert client.get(f"/api/projects/{project_id}").status_code == 200
    assert client.get("/api/projects?offset=0&limit=10").json()["total"] == 1

    worker_response = client.post(
        "/api/workers",
        json={
            "name": "Worker One",
            "role": "Engineer",
            "capacity": "40",
            "availability_status": "available",
        },
        headers=ACTOR,
    )
    assert worker_response.status_code == 201
    worker_id = worker_response.json()["id"]

    skill_response = client.post(
        "/api/skills",
        json={"name": "Python", "description": "Python development"},
        headers=ACTOR,
    )
    assert skill_response.status_code == 201
    skill_id = skill_response.json()["id"]

    assert client.put(
        f"/api/workers/{worker_id}/skills",
        json=[{"skill_id": skill_id, "proficiency_level": 4}],
        headers=ACTOR,
    ).json() == [{"worker_id": worker_id, "skill_id": skill_id, "proficiency_level": 4}]
    assert client.put(f"/api/workers/{worker_id}/skills", json=[], headers=ACTOR).json() == []

    task_response = client.post(
        "/api/tasks",
        json={
            "project_id": project_id,
            "title": "Build API",
            "duration": "8",
            "required_skills": [{"skill_id": skill_id, "proficiency_level": 3}],
        },
        headers=ACTOR,
    )
    assert task_response.status_code == 201
    task = task_response.json()
    assert task["required_skills"] == [{"skill_id": skill_id, "proficiency_level": 3}]
    assert client.get(f"/api/tasks/{task['id']}").json()["project_id"] == project_id
    assert client.get(f"/api/tasks?project_id={project_id}").json()["total"] == 1

    update_response = client.put(
        f"/api/tasks/{task['id']}",
        json={"status": "ready", "required_skills": []},
        headers=ACTOR,
    )
    assert update_response.status_code == 200
    assert update_response.json()["status"] == "ready"
    assert update_response.json()["required_skills"] == []

    assert (
        client.put(
            f"/api/workers/{worker_id}",
            json={"capacity": "32"},
            headers=ACTOR,
        ).json()["capacity"]
        == "32.00"
    )
    assert (
        client.put(
            f"/api/skills/{skill_id}", json={"description": "Updated"}, headers=ACTOR
        ).status_code
        == 200
    )


def test_dependency_crud_rejects_cycles(client: HTTPXTestClient) -> None:
    project_id = create_project(client)["id"]
    task_ids = []
    for title in ("A", "B", "C"):
        response = client.post(
            "/api/tasks",
            json={"project_id": project_id, "title": title, "duration": "1"},
            headers=ACTOR,
        )
        assert response.status_code == 201
        task_ids.append(response.json()["id"])

    first = client.post(
        f"/api/tasks/{task_ids[1]}/dependencies",
        json={"predecessor_task_id": task_ids[0]},
        headers=ACTOR,
    )
    second = client.post(
        f"/api/tasks/{task_ids[2]}/dependencies",
        json={"predecessor_task_id": task_ids[1]},
        headers=ACTOR,
    )
    assert first.status_code == 201
    assert second.status_code == 201

    cycle = client.post(
        f"/api/tasks/{task_ids[0]}/dependencies",
        json={"predecessor_task_id": task_ids[2]},
        headers=ACTOR,
    )
    assert cycle.status_code == 422
    assert cycle.json()["error"]["code"] == "TASK_DEPENDENCY_CYCLE"
    assert len(client.get(f"/api/tasks/{task_ids[1]}/dependencies").json()) == 1

    deleted = client.delete(
        f"/api/tasks/{task_ids[1]}/dependencies/{task_ids[0]}",
        headers=ACTOR,
    )
    assert deleted.status_code == 204


def test_availability_validation_and_historical_delete_protection(
    client: HTTPXTestClient,
) -> None:
    project_id = create_project(client)["id"]
    worker_response = client.post("/api/workers", json={"name": "W", "capacity": 10}, headers=ACTOR)
    worker_id = worker_response.json()["id"]
    start = datetime.now(UTC).replace(microsecond=0)
    end = start + timedelta(hours=8)

    invalid = client.post(
        f"/api/workers/{worker_id}/availability",
        json={
            "start_time": end.isoformat(),
            "end_time": start.isoformat(),
            "availability_type": "available",
        },
        headers=ACTOR,
    )
    assert invalid.status_code == 422

    created = client.post(
        f"/api/workers/{worker_id}/availability",
        json={
            "start_time": start.isoformat(),
            "end_time": end.isoformat(),
            "availability_type": "available",
        },
        headers=ACTOR,
    )
    assert created.status_code == 201
    assert client.get(f"/api/workers/{worker_id}/availability").json()["total"] == 1

    task_response = client.post(
        "/api/tasks",
        json={"project_id": project_id, "title": "Historical", "duration": "2"},
        headers=ACTOR,
    )
    task_id = task_response.json()["id"]
    assert client.delete(f"/api/projects/{project_id}", headers=ACTOR).status_code == 409
    assert client.delete(f"/api/tasks/{task_id}", headers=ACTOR).status_code == 204


def test_request_validation_and_audit_pagination(client: HTTPXTestClient) -> None:
    invalid = client.post(
        "/api/projects",
        json={"name": "", "start_date": "2026-01-01T10:00:00"},
        headers=ACTOR,
    )
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "REQUEST_VALIDATION"

    project = create_project(client)
    project_id = project["id"]
    null_name = client.put(f"/api/projects/{project_id}", json={"name": None}, headers=ACTOR)
    assert null_name.status_code == 422
    unordered_dates = client.put(
        f"/api/projects/{project_id}",
        json={
            "start_date": "2026-03-01T00:00:00Z",
            "deadline": "2026-02-01T00:00:00Z",
        },
        headers=ACTOR,
    )
    assert unordered_dates.status_code == 422
    logs = client.get("/api/audit-logs?offset=0&limit=5")
    assert logs.status_code == 200
    assert logs.json()["total"] == 1
    assert logs.json()["items"][0]["actor"] == "test-user"

    assert client.get("/api/schedules").json()["total"] == 0
    assert client.get("/api/health").json()["status"] == "ok"


def test_project_worker_skill_and_availability_update_delete(
    client: HTTPXTestClient,
) -> None:
    project = create_project(client, "Temporary")
    project_id = project["id"]
    updated_project = client.put(
        f"/api/projects/{project_id}",
        json={"name": "Renamed"},
        headers=ACTOR,
    )
    assert updated_project.status_code == 200
    assert updated_project.json()["name"] == "Renamed"

    worker = client.post(
        "/api/workers", json={"name": "Temporary worker", "capacity": 4}, headers=ACTOR
    ).json()
    skill = client.post("/api/skills", json={"name": "Temporary skill"}, headers=ACTOR).json()
    worker_id, skill_id = worker["id"], skill["id"]
    assert (
        client.put(
            f"/api/workers/{worker_id}/skills",
            json=[{"skill_id": skill_id, "proficiency_level": 2}],
            headers=ACTOR,
        ).status_code
        == 200
    )
    assert (
        client.delete(f"/api/workers/{worker_id}/skills/{skill_id}", headers=ACTOR).status_code
        == 204
    )
    assert client.delete(f"/api/skills/{skill_id}", headers=ACTOR).status_code == 204

    start = datetime.now(UTC).replace(microsecond=0)
    availability = client.post(
        f"/api/workers/{worker_id}/availability",
        json={
            "start_time": start.isoformat(),
            "end_time": (start + timedelta(hours=4)).isoformat(),
        },
        headers=ACTOR,
    ).json()
    moved_start = start + timedelta(hours=1)
    updated_availability = client.put(
        f"/api/workers/{worker_id}/availability/{availability['id']}",
        json={
            "start_time": moved_start.isoformat(),
            "end_time": (moved_start + timedelta(hours=5)).isoformat(),
        },
        headers=ACTOR,
    )
    assert updated_availability.status_code == 200
    returned_start = datetime.fromisoformat(
        updated_availability.json()["start_time"].replace("Z", "+00:00")
    )
    assert returned_start == moved_start
    assert (
        client.delete(
            f"/api/workers/{worker_id}/availability/{availability['id']}",
            headers=ACTOR,
        ).status_code
        == 204
    )
    assert client.delete(f"/api/workers/{worker_id}", headers=ACTOR).status_code == 204
    assert client.delete(f"/api/projects/{project_id}", headers=ACTOR).status_code == 204


def test_schedule_commit_preserves_versions_and_shared_project_scope(
    engine, client: HTTPXTestClient
) -> None:
    project_a = create_project(client, "A")["id"]
    project_b = create_project(client, "B")["id"]
    worker_response = client.post(
        "/api/workers", json={"name": "Shared worker", "capacity": 16}, headers=ACTOR
    )
    worker_id = worker_response.json()["id"]
    task_ids = []
    for project_id, title in ((project_a, "A task"), (project_b, "B task")):
        response = client.post(
            "/api/tasks",
            json={"project_id": project_id, "title": title, "duration": "2"},
            headers=ACTOR,
        )
        task_ids.append(response.json()["id"])

    with Session(engine, expire_on_commit=False) as db:
        first = schedule_service.create_schedule_with_assignments(
            db,
            [UUID(project_a), UUID(project_b)],
            [
                ProposedAssignment(
                    task_id=UUID(task_ids[0]),
                    worker_id=UUID(worker_id),
                    start_time=datetime(2026, 1, 1, 9, tzinfo=UTC),
                    end_time=datetime(2026, 1, 1, 11, tzinfo=UTC),
                ),
                ProposedAssignment(
                    task_id=UUID(task_ids[1]),
                    worker_id=UUID(worker_id),
                    start_time=datetime(2026, 1, 1, 11, tzinfo=UTC),
                    end_time=datetime(2026, 1, 1, 13, tzinfo=UTC),
                ),
            ],
            series_id=uuid4(),
            objective_value=Decimal("4.25"),
        )
        first.status = "approved"
        first.approved_at = datetime.now(UTC)
        first.approved_by = "reviewer"
        db.commit()
        second = schedule_service.create_schedule_with_assignments(
            db,
            [UUID(project_a), UUID(project_b)],
            [],
            series_id=first.series_id,
            objective_value=Decimal("4.0"),
        )
        assert (first.version, second.version) == (1, 2)
        assert first.status == "approved"
        assert len(first.assignments) == 2
        assert len(first.projects) == 2

    schedule_page = client.get("/api/schedules").json()
    assert schedule_page["total"] == 2
    assert [item["version"] for item in schedule_page["items"]] == [2, 1]
    latest = next(item for item in schedule_page["items"] if item["version"] == 1)
    assert set(latest["project_ids"]) == {project_a, project_b}


def test_schedule_commit_rolls_back_all_rows_on_assignment_conflict(
    engine, client: HTTPXTestClient
) -> None:
    project_id = UUID(create_project(client)["id"])
    worker_id = UUID(
        client.post("/api/workers", json={"name": "Worker", "capacity": 8}, headers=ACTOR).json()[
            "id"
        ]
    )
    task_id = UUID(
        client.post(
            "/api/tasks",
            json={"project_id": str(project_id), "title": "Task", "duration": "2"},
            headers=ACTOR,
        ).json()["id"]
    )
    assignment = ProposedAssignment(
        task_id=task_id,
        worker_id=worker_id,
        start_time=datetime(2026, 2, 1, 9, tzinfo=UTC),
        end_time=datetime(2026, 2, 1, 11, tzinfo=UTC),
    )

    with Session(engine, expire_on_commit=False) as db:
        with pytest.raises(ConflictError):
            schedule_service.create_schedule_with_assignments(
                db, [project_id], [assignment, assignment]
            )
        assert db.scalar(select(Schedule.id)) is None
        assert db.scalar(select(AuditLog.id).where(AuditLog.entity_type == "Schedule")) is None
