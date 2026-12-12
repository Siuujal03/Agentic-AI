from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from app.api.routes.scheduling import get_scheduling_service
from app.main import app
from app.scheduling.optimizer import ScheduleOptimizer, SolverAssignment
from app.scheduling.validator import validate_schedule
from app.schemas.matching import MatchingPairResult, MatchingRunResponse
from app.schemas.scheduling import (
    FrozenTaskFix,
    ObjectiveWeights,
    PreviousTaskAssignment,
    ProblemProject,
    ProblemTask,
    ProblemWorker,
    ScheduleSolveRequest,
    SchedulingProblemSnapshot,
    TimeWindow,
)
from app.services.scheduling import SchedulingService

from tests.http_client import HTTPXTestClient

ORIGIN = datetime(2026, 1, 1, tzinfo=UTC)
HOUR = 3600


def _weights(
    alpha: str = "1", beta: str = "0", gamma: str = "0", delta: str = "0"
) -> ObjectiveWeights:
    return ObjectiveWeights(
        alpha=Decimal(alpha),
        beta=Decimal(beta),
        gamma=Decimal(gamma),
        delta=Decimal(delta),
    )


def _problem(
    tasks: list[ProblemTask],
    workers: list[ProblemWorker],
    deadline_seconds: int = 24 * HOUR,
    frozen: list[FrozenTaskFix] | None = None,
    weights: ObjectiveWeights | None = None,
) -> SchedulingProblemSnapshot:
    project_ids = {task.project_id for task in tasks}
    if not project_ids:
        project_ids = {uuid4()}
    return SchedulingProblemSnapshot(
        planning_start=ORIGIN,
        objective_weights=weights or _weights(),
        projects=[
            ProblemProject(project_id=project_id, deadline_seconds=deadline_seconds)
            for project_id in project_ids
        ],
        tasks=tasks,
        workers=workers,
        frozen_tasks=frozen or [],
        previous_assignments=[],
    )


def _task(
    task_id: UUID,
    project_id: UUID,
    duration: int,
    skills: dict[UUID, int] | None = None,
    release: int = 0,
    predecessors: list[UUID] | None = None,
    q: dict[UUID, float] | None = None,
) -> ProblemTask:
    return ProblemTask(
        task_id=task_id,
        project_id=project_id,
        duration_seconds=duration,
        release_seconds=release,
        required_skill_levels=skills or {},
        predecessor_task_ids=predecessors or [],
        compatibility_q=q or {},
    )


def _worker(
    worker_id: UUID,
    capacity: int = 24 * HOUR,
    skills: dict[UUID, int] | None = None,
    windows: list[tuple[int, int]] | None = None,
) -> ProblemWorker:
    return ProblemWorker(
        worker_id=worker_id,
        capacity_seconds=capacity,
        skill_levels=skills or {},
        availability=[
            TimeWindow(start_seconds=start, end_seconds=end)
            for start, end in (windows if windows is not None else [(0, 24 * HOUR)])
        ],
    )


def _solve(problem: SchedulingProblemSnapshot):
    return ScheduleOptimizer().solve(problem, time_limit_seconds=10)


def test_single_task_matches_hand_computed_paper_objective() -> None:
    project_id, task_id, worker_id, skill_id = (uuid4() for _ in range(4))
    task = _task(
        task_id,
        project_id,
        HOUR,
        skills={skill_id: 3},
        q={worker_id: 0.75},
    )
    worker = _worker(worker_id, skills={skill_id: 4}, windows=[(0, 2 * HOUR)])
    problem = _problem(
        [task],
        [worker],
        deadline_seconds=2 * HOUR,
        weights=_weights("0.5", "0.1", "0.2", "0.2"),
    )

    solved = _solve(problem)
    validation = validate_schedule(problem, list(solved.assignments))

    assert solved.status == "OPTIMAL"
    assert validation.valid
    assert len(solved.assignments) == 1
    assert solved.assignments[0].start_seconds == 0
    assert solved.assignments[0].end_seconds == HOUR
    assert validation.portfolio_makespan_seconds == HOUR
    assert validation.project_metrics[0].tardiness_seconds == 0
    assert validation.objective_breakdown is not None
    assert validation.objective_breakdown.total_workload_deviation_seconds == 0
    assert validation.objective_breakdown.compatibility_mismatch == pytest.approx(0.25)
    assert validation.objective_breakdown.total == pytest.approx(1800.05)


def test_workload_deviation_is_sum_of_absolute_differences_from_paper_mean() -> None:
    project_id, task_a_id, task_b_id, worker_a_id, worker_b_id, skill_a, skill_b = (
        uuid4() for _ in range(7)
    )
    problem = _problem(
        [
            _task(task_a_id, project_id, HOUR, {skill_a: 1}),
            _task(task_b_id, project_id, 2 * HOUR, {skill_b: 1}),
        ],
        [
            _worker(worker_a_id, skills={skill_a: 1}),
            _worker(worker_b_id, skills={skill_b: 1}),
        ],
        weights=_weights(alpha="0", beta="1"),
    )

    solved = _solve(problem)
    validation = validate_schedule(problem, list(solved.assignments))

    assert solved.status == "OPTIMAL"
    assert validation.valid
    assert validation.objective_breakdown is not None
    assert validation.objective_breakdown.total_workload_deviation_seconds == 3600
    assert validation.objective_breakdown.total == 3600


def test_precedence_release_and_worker_non_overlap_are_satisfied() -> None:
    project_id, first_id, second_id, worker_id = (uuid4() for _ in range(4))
    problem = _problem(
        [
            _task(first_id, project_id, HOUR, release=HOUR),
            _task(second_id, project_id, HOUR, predecessors=[first_id]),
        ],
        [_worker(worker_id, capacity=2 * HOUR, windows=[(0, 3 * HOUR)])],
        deadline_seconds=3 * HOUR,
    )

    solved = _solve(problem)
    validation = validate_schedule(problem, list(solved.assignments))
    starts = {item.task_id: item.start_seconds for item in solved.assignments}

    assert solved.status == "OPTIMAL"
    assert validation.valid
    assert starts[first_id] >= HOUR
    assert starts[second_id] >= starts[first_id] + HOUR
    assert validation.portfolio_makespan_seconds == 3 * HOUR


def test_availability_selector_keeps_task_inside_one_interval() -> None:
    project_id, task_id, worker_id = (uuid4() for _ in range(3))
    problem = _problem(
        [_task(task_id, project_id, HOUR)],
        [_worker(worker_id, windows=[(0, HOUR), (2 * HOUR, 3 * HOUR)])],
        deadline_seconds=3 * HOUR,
    )

    solved = _solve(problem)
    validation = validate_schedule(problem, list(solved.assignments))

    assert solved.status == "OPTIMAL"
    assert solved.assignments[0].start_seconds == 0
    assert validation.valid


@pytest.mark.parametrize(
    ("task", "worker", "explanation"),
    [
        (
            lambda project, task, worker, skill: _task(task, project, HOUR, skills={skill: 4}),
            lambda worker, skill: _worker(worker, skills={skill: 3}),
            "no worker meeting every skill level",
        ),
        (
            lambda project, task, worker, skill: _task(task, project, 2 * HOUR),
            lambda worker, skill: _worker(worker, windows=[(0, HOUR)]),
            "no eligible worker availability interval",
        ),
        (
            lambda project, task, worker, skill: _task(task, project, HOUR),
            lambda worker, skill: _worker(worker, capacity=HOUR - 1),
            "exceeding the",
        ),
    ],
)
def test_preflight_returns_explanations_for_skill_calendar_and_capacity_infeasibility(
    task, worker, explanation: str
) -> None:
    project_id, task_id, worker_id, skill_id = (uuid4() for _ in range(4))
    problem = _problem(
        [task(project_id, task_id, worker_id, skill_id)],
        [worker(worker_id, skill_id)],
    )

    solved = _solve(problem)

    assert solved.status == "INFEASIBLE"
    assert solved.assignments == ()
    assert explanation in (solved.explanation or "")


def test_precedence_cycle_is_reported_as_infeasible_before_solving() -> None:
    project_id, task_a_id, task_b_id, worker_id = (uuid4() for _ in range(4))
    problem = _problem(
        [
            _task(task_a_id, project_id, HOUR, predecessors=[task_b_id]),
            _task(task_b_id, project_id, HOUR, predecessors=[task_a_id]),
        ],
        [_worker(worker_id, capacity=2 * HOUR)],
    )

    solved = _solve(problem)
    validation = validate_schedule(
        problem,
        [
            SolverAssignment(task_a_id, worker_id, 0, HOUR),
            SolverAssignment(task_b_id, worker_id, HOUR, 2 * HOUR),
        ],
    )

    assert solved.status == "INFEASIBLE"
    assert "contains a cycle" in (solved.explanation or "")
    assert "PRECEDENCE_CYCLE" in {issue.code for issue in validation.issues}


def test_previous_assignment_changes_are_modeled_but_not_penalized_in_eq20() -> None:
    project_id, task_id, prior_worker_id, better_worker_id = (uuid4() for _ in range(4))
    problem = _problem(
        [
            _task(
                task_id,
                project_id,
                HOUR,
                q={prior_worker_id: 0.0, better_worker_id: 1.0},
            )
        ],
        [
            _worker(prior_worker_id),
            _worker(better_worker_id),
        ],
        weights=_weights(alpha="0", gamma="1"),
    ).model_copy(
        update={
            "previous_assignments": [
                PreviousTaskAssignment(task_id=task_id, worker_id=prior_worker_id)
            ]
        }
    )

    solved = _solve(problem)
    validation = validate_schedule(problem, list(solved.assignments))

    assert solved.status == "OPTIMAL"
    assert solved.assignments[0].worker_id == better_worker_id
    assert validation.objective_breakdown is not None
    assert validation.objective_breakdown.total == 0


def test_reassignment_penalty_is_a_separate_objective_extension() -> None:
    project_id, task_id, prior_worker_id, better_worker_id = (uuid4() for _ in range(4))
    previous_assignments = [PreviousTaskAssignment(task_id=task_id, worker_id=prior_worker_id)]
    baseline = _problem(
        [
            _task(
                task_id,
                project_id,
                HOUR,
                q={prior_worker_id: 0.8, better_worker_id: 1.0},
            )
        ],
        [_worker(prior_worker_id), _worker(better_worker_id)],
        weights=_weights(alpha="0", gamma="1"),
    ).model_copy(update={"previous_assignments": previous_assignments})
    extension = baseline.model_copy(
        update={
            "reassignment_penalty_weight": Decimal("0.2"),
            "objective_formulation": "paper_eq20_v1_with_reassignment_penalty_v1",
        }
    )

    baseline_solution = _solve(baseline)
    extension_solution = _solve(extension)
    alternative_validation = validate_schedule(
        extension,
        [SolverAssignment(task_id, better_worker_id, 0, HOUR)],
    )

    assert baseline_solution.assignments[0].worker_id == better_worker_id
    assert extension_solution.assignments[0].worker_id == prior_worker_id
    assert alternative_validation.valid
    assert alternative_validation.objective_breakdown is not None
    assert alternative_validation.objective_breakdown.reassignment_vector_change_count == 2
    assert (
        alternative_validation.objective_breakdown.weighted_reassignment_penalty
        == pytest.approx(0.4)
    )
    assert alternative_validation.objective_breakdown.total == pytest.approx(0.4)


def test_completed_and_active_tasks_are_fixed_during_replanning() -> None:
    project_id, frozen_id, remaining_id, worker_id = (uuid4() for _ in range(4))
    problem = _problem(
        [
            _task(frozen_id, project_id, HOUR),
            _task(remaining_id, project_id, HOUR),
        ],
        [_worker(worker_id, capacity=2 * HOUR, windows=[(0, 3 * HOUR)])],
        deadline_seconds=3 * HOUR,
        frozen=[
            FrozenTaskFix(
                task_id=frozen_id,
                worker_id=worker_id,
                status="completed",
                start_seconds=HOUR,
            )
        ],
    )

    solved = _solve(problem)
    assignments = {item.task_id: item for item in solved.assignments}
    validation = validate_schedule(problem, list(solved.assignments))

    assert solved.status == "OPTIMAL"
    assert assignments[frozen_id].worker_id == worker_id
    assert assignments[frozen_id].start_seconds == HOUR
    assert validation.valid


def test_tardiness_matches_paper_bound_when_deadline_is_missed() -> None:
    project_id, task_id, worker_id = (uuid4() for _ in range(3))
    problem = _problem(
        [_task(task_id, project_id, HOUR)],
        [_worker(worker_id, windows=[(0, 2 * HOUR)])],
        deadline_seconds=HOUR // 2,
        weights=_weights(alpha="0", delta="1"),
    )

    solved = _solve(problem)
    validation = validate_schedule(problem, list(solved.assignments))

    assert solved.status == "OPTIMAL"
    assert validation.valid
    assert validation.project_metrics[0].tardiness_seconds == HOUR // 2
    assert validation.objective_breakdown is not None
    assert validation.objective_breakdown.total == HOUR // 2


def test_validator_independently_flags_skill_release_overlap_availability_and_capacity() -> None:
    project_id, first_id, second_id, worker_id, skill_id = (uuid4() for _ in range(5))
    problem = _problem(
        [
            _task(first_id, project_id, HOUR, {skill_id: 4}, release=HOUR),
            _task(second_id, project_id, HOUR, predecessors=[first_id]),
        ],
        [
            _worker(
                worker_id,
                capacity=HOUR,
                skills={skill_id: 2},
                windows=[(HOUR, 2 * HOUR)],
            )
        ],
    )

    result = validate_schedule(
        problem,
        [
            SolverAssignment(first_id, worker_id, 0, HOUR),
            SolverAssignment(second_id, worker_id, 0, HOUR),
        ],
    )
    codes = {issue.code for issue in result.issues}

    assert not result.valid
    assert {
        "SKILL_INELIGIBLE",
        "RELEASE_TIME_VIOLATION",
        "PRECEDENCE_VIOLATION",
        "WORKER_OVERLAP",
        "AVAILABILITY_VIOLATION",
        "CAPACITY_EXCEEDED",
    }.issubset(codes)


def test_validator_flags_frozen_change_and_missing_task_assignment() -> None:
    project_id, frozen_id, missing_id, worker_id, other_worker_id = (uuid4() for _ in range(5))
    problem = _problem(
        [_task(frozen_id, project_id, HOUR), _task(missing_id, project_id, HOUR)],
        [
            _worker(worker_id, windows=[(0, 2 * HOUR)]),
            _worker(other_worker_id, windows=[(0, 2 * HOUR)]),
        ],
        frozen=[
            FrozenTaskFix(
                task_id=frozen_id,
                worker_id=worker_id,
                status="active",
                start_seconds=0,
            )
        ],
    )

    result = validate_schedule(
        problem,
        [SolverAssignment(frozen_id, other_worker_id, HOUR, 2 * HOUR)],
    )

    assert not result.valid
    assert {issue.code for issue in result.issues} >= {
        "TASK_UNASSIGNED",
        "FROZEN_TASK_CHANGED",
    }


def test_validator_rejects_multiple_workers_for_one_task() -> None:
    project_id, task_id, worker_a_id, worker_b_id = (uuid4() for _ in range(4))
    problem = _problem(
        [_task(task_id, project_id, HOUR)],
        [_worker(worker_a_id), _worker(worker_b_id)],
    )

    result = validate_schedule(
        problem,
        [
            SolverAssignment(task_id, worker_a_id, 0, HOUR),
            SolverAssignment(task_id, worker_b_id, HOUR, 2 * HOUR),
        ],
    )

    assert not result.valid
    assert "DUPLICATE_TASK_ASSIGNMENT" in {issue.code for issue in result.issues}


def test_weights_must_be_normalized_and_time_resolution_is_explicit() -> None:
    with pytest.raises(ValueError, match="sum to 1"):
        ObjectiveWeights(alpha=1, beta=1, gamma=0, delta=0)

    request = ScheduleSolveRequest(
        project_ids=[uuid4()],
        planning_start=ORIGIN,
        objective_weights=_weights(),
    )
    assert request.model_dump()["time_limit_seconds"] == 60


class FixedMatcher:
    def __init__(self, task_id: UUID, worker_id: UUID, project_id: UUID) -> None:
        self.task_id = task_id
        self.worker_id = worker_id
        self.project_id = project_id

    def run(self, _db, project_id: UUID) -> MatchingRunResponse:
        assert project_id == self.project_id
        return MatchingRunResponse(
            matching_run_id=uuid4(),
            project_id=project_id,
            created_at=ORIGIN,
            execution_time_seconds=0.01,
            embedding_model="test-embedding-model",
            model_revision="test-revision",
            encoder_version="test-encoder",
            embedding_dimension=384,
            task_ids=[self.task_id],
            worker_ids=[self.worker_id],
            eligibility_matrix=[[True]],
            compatibility_matrix=[[0.6]],
            matches=[
                MatchingPairResult(
                    task_id=self.task_id,
                    worker_id=self.worker_id,
                    eligible=True,
                    cosine_similarity=0.6,
                    missing_skills=[],
                    proficiency_gaps=[],
                    explanation="Eligible.",
                )
            ],
        )


def test_scheduling_api_persists_gets_and_revalidates_without_changing_history(
    client: HTTPXTestClient, engine
) -> None:
    actor = {"X-Actor": "scheduler-test"}
    project_response = client.post(
        "/api/projects",
        headers=actor,
        json={
            "name": "Solver project",
            "deadline": "2026-01-01T02:00:00Z",
        },
    )
    assert project_response.status_code == 201
    project_id = UUID(project_response.json()["id"])

    skill_response = client.post(
        "/api/skills",
        headers=actor,
        json={"name": "Python", "description": "Python development"},
    )
    assert skill_response.status_code == 201
    skill_id = UUID(skill_response.json()["id"])

    worker_response = client.post(
        "/api/workers",
        headers=actor,
        json={"name": "Ada", "capacity": "2"},
    )
    assert worker_response.status_code == 201
    worker_id = UUID(worker_response.json()["id"])
    assert (
        client.put(
            f"/api/workers/{worker_id}/skills",
            headers=actor,
            json=[{"skill_id": str(skill_id), "proficiency_level": 4}],
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/workers/{worker_id}/availability",
            headers=actor,
            json={
                "start_time": "2026-01-01T00:00:00Z",
                "end_time": "2026-01-01T02:00:00Z",
                "availability_type": "available",
            },
        ).status_code
        == 201
    )

    task_response = client.post(
        "/api/tasks",
        headers=actor,
        json={
            "project_id": str(project_id),
            "title": "Build service",
            "duration": "1",
            "required_skills": [{"skill_id": str(skill_id), "proficiency_level": 3}],
        },
    )
    assert task_response.status_code == 201
    task_id = UUID(task_response.json()["id"])

    scheduling_service = SchedulingService(matcher=FixedMatcher(task_id, worker_id, project_id))
    app.dependency_overrides[get_scheduling_service] = lambda: scheduling_service
    try:
        solve_payload = {
            "project_ids": [str(project_id)],
            "planning_start": "2026-01-01T00:00:00Z",
            "objective_weights": {
                "alpha": "0",
                "beta": "0",
                "gamma": "1",
                "delta": "0",
            },
        }
        solved = client.post(
            "/api/scheduling/solve",
            headers=actor,
            json=solve_payload,
        )
        schedule_id = solved.json()["schedule_id"]
        fetched = client.get(f"/api/scheduling/{schedule_id}")
        revalidated = client.post(
            f"/api/scheduling/{schedule_id}/validate",
            headers=actor,
        )
        second_solved = client.post(
            "/api/scheduling/solve",
            headers=actor,
            json=solve_payload,
        )
        assert (
            client.put(
                f"/api/tasks/{task_id}",
                headers=actor,
                json={"status": "completed"},
            ).status_code
            == 200
        )
        negative_frozen_start = client.post(
            "/api/scheduling/solve",
            headers=actor,
            json={
                "project_ids": [str(project_id)],
                "planning_start": "2026-01-01T00:00:00Z",
                "objective_weights": {
                    "alpha": "0",
                    "beta": "0",
                    "gamma": "1",
                    "delta": "0",
                },
                "frozen_tasks": [
                    {
                        "task_id": str(task_id),
                        "worker_id": str(worker_id),
                        "status": "completed",
                        "actual_start_time": "2025-12-31T23:59:59Z",
                    }
                ],
            },
        )
    finally:
        app.dependency_overrides.pop(get_scheduling_service, None)

    assert solved.status_code == 201
    assert solved.json()["schedule_status"] == "validated"
    assert solved.json()["solver_status"] == "OPTIMAL"
    assert solved.json()["objective_formulation"] == "paper_eq20_v1"
    assert solved.json()["objective_breakdown"]["compatibility_mismatch"] == pytest.approx(0.2)
    assert fetched.status_code == 200
    assert fetched.json()["assignments"][0]["task_id"] == str(task_id)
    assert revalidated.status_code == 200
    assert revalidated.json()["validation"]["valid"] is True
    assert second_solved.status_code == 201
    assert negative_frozen_start.status_code == 422
    assert negative_frozen_start.json()["error"]["code"] == "SCHEDULE_FROZEN_START_BEFORE_ORIGIN"

    from sqlalchemy.orm import Session

    with Session(engine) as db:
        from app.models import Schedule

        schedule = db.get(Schedule, UUID(schedule_id))
        assert schedule is not None
        assert schedule.status == "validated"
        assert schedule.objective_formulation == "paper_eq20_v1"
        assert schedule.solver_status == "OPTIMAL"
        second_schedule = db.get(Schedule, UUID(second_solved.json()["schedule_id"]))
        assert second_schedule is not None
        assert second_schedule.series_id == schedule.series_id
        assert (schedule.version, second_schedule.version) == (1, 2)
