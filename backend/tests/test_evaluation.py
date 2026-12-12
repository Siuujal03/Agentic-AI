from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal
from uuid import uuid4

import pytest
from app.evaluation.baselines import solve_heuristic
from app.evaluation.datasets import generate_synthetic_dataset
from app.evaluation.metrics import (
    feasibility_rate,
    portfolio_tardiness_ratio,
    reassignment_nervousness,
    replanning_latency,
    workload_imbalance_deviation,
)
from app.evaluation.statistics import paired_permutation_comparison, summarize_metric
from app.main import app
from app.models import ExperimentMetric
from app.scheduling.optimizer import SolverAssignment
from app.scheduling.validator import validate_schedule
from app.schemas.experiments import (
    BenchmarkInstanceInput,
    ExperimentRunRequest,
    MetricResult,
)
from app.schemas.scheduling import (
    ObjectiveWeights,
    ProblemProject,
    ProblemTask,
    ProblemWorker,
    ProjectScheduleMetrics,
    SchedulingProblemSnapshot,
    TimeWindow,
)
from app.services.experiments import ExperimentService
from sqlalchemy.orm import Session

HOUR = 3600
ORIGIN = datetime(2026, 1, 1, tzinfo=UTC)


def _weights() -> ObjectiveWeights:
    return ObjectiveWeights(alpha=1, beta=0, gamma=0, delta=0)


def _small_problem() -> SchedulingProblemSnapshot:
    project_id, task_a, task_b, worker_a, worker_b, skill_a, skill_b = (uuid4() for _ in range(7))
    return SchedulingProblemSnapshot(
        planning_start=ORIGIN,
        objective_weights=_weights(),
        projects=[ProblemProject(project_id=project_id, deadline_seconds=8 * HOUR)],
        tasks=[
            ProblemTask(
                task_id=task_a,
                project_id=project_id,
                duration_seconds=HOUR,
                release_seconds=0,
                required_skill_levels={skill_a: 2},
                predecessor_task_ids=[],
                compatibility_q={worker_a: 0.8, worker_b: 0.2},
            ),
            ProblemTask(
                task_id=task_b,
                project_id=project_id,
                duration_seconds=2 * HOUR,
                release_seconds=0,
                required_skill_levels={skill_b: 2},
                predecessor_task_ids=[],
                compatibility_q={worker_a: 0.2, worker_b: 0.8},
            ),
        ],
        workers=[
            ProblemWorker(
                worker_id=worker_a,
                capacity_seconds=8 * HOUR,
                skill_levels={skill_a: 3},
                availability=[TimeWindow(start_seconds=0, end_seconds=8 * HOUR)],
            ),
            ProblemWorker(
                worker_id=worker_b,
                capacity_seconds=8 * HOUR,
                skill_levels={skill_b: 3},
                availability=[TimeWindow(start_seconds=0, end_seconds=8 * HOUR)],
            ),
        ],
        frozen_tasks=[],
        previous_assignments=[],
    )


def test_hand_calculated_research_metric_values() -> None:
    problem = _small_problem()
    task_a, task_b = problem.tasks
    worker_a, worker_b = problem.workers
    assignments = [
        SolverAssignment(task_a.task_id, worker_a.worker_id, 0, HOUR),
        SolverAssignment(task_b.task_id, worker_b.worker_id, 0, 2 * HOUR),
    ]

    feasibility = feasibility_rate([(True, False), (False, False), (True, True)])
    workload = workload_imbalance_deviation(problem.tasks, problem.workers, assignments)
    second_project_id = uuid4()
    tardiness = portfolio_tardiness_ratio(
        [
            ProblemProject(project_id=problem.projects[0].project_id, deadline_seconds=10 * HOUR),
            ProblemProject(project_id=second_project_id, deadline_seconds=20 * HOUR),
        ],
        [
            ProjectScheduleMetrics(
                project_id=problem.projects[0].project_id,
                completion_time=ORIGIN,
                completion_seconds=15 * HOUR,
                tardiness_seconds=5 * HOUR,
            ),
            ProjectScheduleMetrics(
                project_id=second_project_id,
                completion_time=ORIGIN,
                completion_seconds=20 * HOUR,
                tardiness_seconds=0,
            ),
        ],
    )
    revised = [
        SolverAssignment(task_a.task_id, worker_b.worker_id, 0, HOUR),
        SolverAssignment(task_b.task_id, worker_b.worker_id, HOUR, 3 * HOUR),
    ]
    nervousness = reassignment_nervousness(
        [str(task_a.task_id), str(task_b.task_id)],
        [str(worker_a.worker_id), str(worker_b.worker_id)],
        assignments,
        revised,
    )
    latency = replanning_latency(1_000_000_000, 1_250_000_000)

    assert feasibility.value == 50
    assert workload.value == pytest.approx(0.5)
    assert tardiness.value == pytest.approx(0.5)
    assert nervousness.value == pytest.approx(0.5)
    assert latency.value == pytest.approx(250)


def test_metric_edge_cases_are_explicitly_undefined_or_missing() -> None:
    project_id = uuid4()
    no_workers = workload_imbalance_deviation([], [], [])
    zero_deadline = portfolio_tardiness_ratio(
        [ProblemProject(project_id=project_id, deadline_seconds=0)],
        [
            ProjectScheduleMetrics(
                project_id=project_id,
                completion_time=ORIGIN,
                completion_seconds=0,
                tardiness_seconds=0,
            )
        ],
    )
    no_remaining = reassignment_nervousness([], [str(uuid4())], [], [])
    no_evaluated_schedules = feasibility_rate([(True, True)])
    invalid_clock = replanning_latency(2_000, 1_000)

    assert no_workers.status == "undefined"
    assert zero_deadline.status == "undefined"
    assert no_remaining.status == "undefined"
    assert no_evaluated_schedules.status == "undefined"
    assert invalid_clock.status == "missing"


def test_summary_and_significance_do_not_overstate_small_samples() -> None:
    results = [
        MetricResult(name="m", value=float(value), unit="hours", status="computed")
        for value in (1, 2, 3)
    ]
    summary = summarize_metric("fcfs", "m", results, seed=3, cluster_ids=["a", "b", "c"])
    significance = paired_permutation_comparison("a", "b", [1, 2, 3], [2, 3, 4], seed=3)

    assert summary.mean == 2
    assert summary.confidence_interval is not None
    assert significance["status"] == "not_run"


def test_feasibility_summary_uses_schedule_counts_not_trial_average() -> None:
    results = [
        feasibility_rate([(True, False)]),
        feasibility_rate([(False, False)] * 9),
    ]
    summary = summarize_metric(
        "hybrid",
        "schedule_feasibility_rate",
        results,
        seed=3,
        cluster_ids=["one-schedule", "nine-schedules"],
    )

    assert summary.mean == 10
    assert summary.numerator == 1
    assert summary.denominator == 10


def test_reassignment_metric_does_not_count_start_time_only_changes() -> None:
    task_id, worker_id = uuid4(), uuid4()
    result = reassignment_nervousness(
        [str(task_id)],
        [str(worker_id)],
        [SolverAssignment(task_id, worker_id, 0, HOUR)],
        [SolverAssignment(task_id, worker_id, HOUR, 2 * HOUR)],
    )

    assert result.value == 0


def test_synthetic_dataset_is_reproducible_and_labeled() -> None:
    kwargs = {
        "scenarios": ["single_project"],
        "seed": 42,
        "objective_weights": _weights(),
        "reassignment_penalty_weight": Decimal(0),
    }
    first = generate_synthetic_dataset(**kwargs)
    second = generate_synthetic_dataset(**kwargs)

    assert first[0].label.startswith("Synthetic")
    assert first[0].problem.model_dump(mode="json") == second[0].problem.model_dump(mode="json")
    assert first[0].instance_id == second[0].instance_id


def test_synthetic_dataset_includes_all_replanning_scenarios() -> None:
    scenarios = [
        "single_project",
        "multiple_projects_shared_workers",
        "different_skill_requirements",
        "worker_availability",
        "high_project_contention",
        "tight_project_deadlines",
        "worker_absence",
        "task_delay",
        "new_project_insertion",
        "replanning_with_stability",
    ]
    instances = generate_synthetic_dataset(
        scenarios,
        11,
        _weights(),
        reassignment_penalty_weight=Decimal("0.25"),
    )
    replans = {item.scenario: item for item in instances if item.replanning_problem}

    assert len(instances) == len(scenarios)
    assert set(replans) == {
        "worker_absence",
        "task_delay",
        "new_project_insertion",
        "replanning_with_stability",
    }
    assert replans["worker_absence"].event_type == "worker_absent"
    assert replans["new_project_insertion"].event_type == "new_project_introduced"
    assert (
        replans["replanning_with_stability"].replanning_problem.tasks[0].release_seconds
        > replans["replanning_with_stability"].problem.tasks[0].release_seconds
    )
    assert len(replans["new_project_insertion"].replanning_problem.projects) == (
        len(replans["new_project_insertion"].problem.projects) + 1
    )


@pytest.mark.parametrize(
    "baseline",
    ["fcfs", "earliest_deadline_first", "greedy_skill_based"],
)
def test_heuristic_baselines_return_independently_validated_schedules(
    baseline: Literal["fcfs", "earliest_deadline_first", "greedy_skill_based"],
) -> None:
    problem = _small_problem()
    result = solve_heuristic(problem, baseline)
    validation = validate_schedule(problem, list(result.assignments))

    assert validation.valid
    assert len(result.assignments) == len(problem.tasks)


def test_experiment_runner_persists_trial_metrics(engine) -> None:
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        request = ExperimentRunRequest(
            experiment_name="evaluation smoke",
            dataset_name="synthetic-msrcpsp-v1",
            seed=7,
            repetitions=1,
            scenarios=["single_project"],
            baselines=["proposed_hybrid"],
            objective_weights=_weights(),
            solver_time_limit_seconds=5,
        )
        result = ExperimentService().run(db, request, "ollama", "local-test-model")

        assert result.status == "completed"
        assert result.model_provider == "ollama"
        assert result.model_name == "local-test-model"
        assert result.configuration["llm_invoked"] is False
        assert len(result.trials) == 1
        assert result.trials[0].feasible is True
        assert result.trials[0].metrics["schedule_feasibility_rate"]["value"] == 100
        assert db.query(ExperimentMetric).count() >= 1


def test_optimizer_ablation_trials_remain_hard_feasible(engine) -> None:
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        request = ExperimentRunRequest(
            experiment_name="objective ablations",
            scenarios=["single_project"],
            baselines=[
                "without_workload_balancing",
                "without_skill_compatibility",
                "without_stability_extension",
            ],
            objective_weights=ObjectiveWeights(
                alpha=Decimal("0.4"),
                beta=Decimal("0.2"),
                gamma=Decimal("0.2"),
                delta=Decimal("0.2"),
            ),
            solver_time_limit_seconds=5,
        )
        result = ExperimentService().run(db, request, "ollama", "local-test-model")

    assert len(result.trials) == 3
    assert all(trial.feasible is True for trial in result.trials)


def test_stability_extension_is_separate_and_configurable(engine) -> None:
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        request = ExperimentRunRequest(
            experiment_name="stability extension",
            scenarios=["replanning_with_stability"],
            baselines=["proposed_hybrid", "without_stability_extension"],
            objective_weights=ObjectiveWeights(
                alpha=Decimal("0.4"),
                beta=Decimal("0.2"),
                gamma=Decimal("0.2"),
                delta=Decimal("0.2"),
            ),
            reassignment_penalty_weight=Decimal("0.25"),
            solver_time_limit_seconds=5,
        )
        result = ExperimentService().run(db, request, "ollama", "local-test-model")

    by_baseline = {trial.baseline: trial for trial in result.trials}
    proposed_payload = by_baseline["proposed_hybrid"].result_payload
    no_stability_payload = by_baseline["without_stability_extension"].result_payload
    assert proposed_payload is not None
    assert no_stability_payload is not None
    assert proposed_payload["objective_formulation"] == (
        "paper_eq20_v1_with_reassignment_penalty_v1"
    )
    assert no_stability_payload["objective_formulation"] == "paper_eq20_v1"
    assert by_baseline["proposed_hybrid"].metrics["reassignment_nervousness"]["value"] == 0


def test_infeasible_schedule_is_not_reported_as_feasible(engine) -> None:
    project_id, task_id, worker_id = uuid4(), uuid4(), uuid4()
    problem = SchedulingProblemSnapshot(
        planning_start=ORIGIN,
        objective_weights=_weights(),
        projects=[ProblemProject(project_id=project_id, deadline_seconds=8 * HOUR)],
        tasks=[
            ProblemTask(
                task_id=task_id,
                project_id=project_id,
                duration_seconds=HOUR,
                release_seconds=0,
                required_skill_levels={},
                predecessor_task_ids=[],
                compatibility_q={worker_id: 0.5},
            )
        ],
        workers=[
            ProblemWorker(
                worker_id=worker_id,
                capacity_seconds=8 * HOUR,
                skill_levels={},
                availability=[],
            )
        ],
        frozen_tasks=[],
        previous_assignments=[],
    )
    request = ExperimentRunRequest(
        experiment_name="infeasible instance",
        dataset_name="local-benchmark",
        dataset_label="benchmark_import",
        scenarios=["single_project"],
        baselines=["proposed_hybrid"],
        objective_weights=_weights(),
        benchmark_instances=[
            BenchmarkInstanceInput(
                instance_id="infeasible-1",
                label="Explicit infeasible case",
                scenario="single_project",
                problem=problem,
            )
        ],
    )

    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        result = ExperimentService().run(db, request, "ollama", "local-test-model")

    trial = result.trials[0]
    assert trial.solver_status == "INFEASIBLE"
    assert trial.feasible is None
    assert trial.metrics["schedule_feasibility_rate"]["status"] == "undefined"


def test_experiment_api_run_metrics_compare_and_json_export(client) -> None:
    class SelectedProvider:
        def get_provider_name(self) -> str:
            return "ollama"

        def get_model_name(self) -> str:
            return "test-model"

    previous_provider = getattr(app.state, "llm_provider", None)
    app.state.llm_provider = SelectedProvider()
    request = {
        "experiment_name": "api evaluation",
        "dataset_name": "synthetic-msrcpsp-v1",
        "seed": 19,
        "repetitions": 1,
        "scenarios": ["single_project"],
        "baselines": ["proposed_hybrid"],
        "objective_weights": {
            "alpha": 1,
            "beta": 0,
            "gamma": 0,
            "delta": 0,
        },
        "solver_time_limit_seconds": 5,
    }
    try:
        first = client.post("/api/experiments/run", json=request)
        second = client.post(
            "/api/experiments/run",
            json={**request, "experiment_name": "api evaluation repeat"},
        )
        assert first.status_code == 201
        assert second.status_code == 201
        first_id = first.json()["id"]
        second_id = second.json()["id"]

        metrics = client.get(f"/api/experiments/{first_id}/metrics")
        comparison = client.get(
            "/api/experiments/compare",
            params={"experiment_ids": [first_id, second_id]},
        )
        exported = client.get(f"/api/experiments/{first_id}/export?format=json")
        zip_export = client.get(f"/api/experiments/{first_id}/export?format=zip")

        assert metrics.status_code == 200
        assert comparison.status_code == 200
        assert exported.status_code == 200
        assert exported.json()["trials"][0]["feasible"] is True
        assert zip_export.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_export.content)) as archive:
            assert "trials.csv" in archive.namelist()
            assert "baseline_comparison.csv" in archive.namelist()
            assert any(name.endswith(".png") for name in archive.namelist())
    finally:
        if previous_provider is None:
            del app.state.llm_provider
        else:
            app.state.llm_provider = previous_provider
