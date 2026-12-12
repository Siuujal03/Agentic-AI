from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import NAMESPACE_URL, UUID, uuid5

import numpy as np

from app.schemas.experiments import (
    BenchmarkInstanceInput,
    ScenarioName,
)
from app.schemas.scheduling import (
    ObjectiveWeights,
    ProblemProject,
    ProblemTask,
    ProblemWorker,
    SchedulingProblemSnapshot,
    TimeWindow,
)

HOUR = 3600


@dataclass(frozen=True)
class EvaluationInstance:
    instance_id: str
    label: str
    scenario: ScenarioName
    problem: SchedulingProblemSnapshot
    replanning_problem: SchedulingProblemSnapshot | None
    event_type: str | None


def _id(seed: int, scenario: str, kind: str, index: int) -> UUID:
    return uuid5(NAMESPACE_URL, f"workforce-evaluation:{seed}:{scenario}:{kind}:{index}")


def _snapshot(
    planning_start: datetime,
    objective_weights: ObjectiveWeights,
    projects: list[ProblemProject],
    tasks: list[ProblemTask],
    workers: list[ProblemWorker],
    penalty: Decimal,
) -> SchedulingProblemSnapshot:
    extension = "paper_eq20_v1_with_reassignment_penalty_v1" if penalty > 0 else "paper_eq20_v1"
    return SchedulingProblemSnapshot(
        planning_start=planning_start,
        objective_weights=objective_weights,
        projects=projects,
        tasks=tasks,
        workers=workers,
        frozen_tasks=[],
        previous_assignments=[],
        reassignment_penalty_weight=penalty,
        objective_formulation=extension,
    )


def _generate_one(
    scenario: ScenarioName,
    seed: int,
    objective_weights: ObjectiveWeights,
    penalty: Decimal,
) -> EvaluationInstance:
    scenario_seed = seed + sum((index + 1) * ord(char) for index, char in enumerate(scenario))
    rng = np.random.default_rng(scenario_seed)
    planning_start = datetime(2026, 1, 1, tzinfo=UTC)
    if scenario == "single_project":
        project_count, tasks_per_project, worker_count = 1, 4, 3
    elif scenario == "multiple_projects_shared_workers":
        project_count, tasks_per_project, worker_count = 3, 3, 4
    elif scenario == "high_project_contention":
        project_count, tasks_per_project, worker_count = 4, 3, 3
    else:
        project_count, tasks_per_project, worker_count = 2, 3, 4

    project_ids = [_id(seed, scenario, "project", i) for i in range(project_count)]
    skill_ids = [_id(seed, scenario, "skill", i) for i in range(3)]
    worker_ids = [_id(seed, scenario, "worker", i) for i in range(worker_count)]
    projects = [
        ProblemProject(
            project_id=project_id,
            deadline_seconds=(4 if scenario == "tight_project_deadlines" else 16) * HOUR,
        )
        for project_id in project_ids
    ]

    workers: list[ProblemWorker] = []
    for wi, worker_id in enumerate(worker_ids):
        skill_levels = {
            skill_id: (3 if wi % 3 == si else (1 if (wi + si) % 2 == 0 else 0))
            for si, skill_id in enumerate(skill_ids)
        }
        availability = [TimeWindow(start_seconds=0, end_seconds=24 * HOUR)]
        if scenario == "worker_availability" and wi == worker_count - 1:
            availability = [TimeWindow(start_seconds=6 * HOUR, end_seconds=16 * HOUR)]
        workers.append(
            ProblemWorker(
                worker_id=worker_id,
                capacity_seconds=(8 if scenario != "high_project_contention" else 10) * HOUR,
                skill_levels=skill_levels,
                availability=availability,
            )
        )

    tasks: list[ProblemTask] = []
    for pi, project_id in enumerate(project_ids):
        previous_task: UUID | None = None
        for ti in range(tasks_per_project):
            task_id = _id(seed, scenario, "task", pi * tasks_per_project + ti)
            skill_id = skill_ids[(pi + ti) % len(skill_ids)]
            required = {skill_id: 2 + int((pi + ti) % 3 == 0)}
            compatibility_q = {
                worker_id: round(float(rng.uniform(0.15, 0.95)), 6) for worker_id in worker_ids
            }
            task = ProblemTask(
                task_id=task_id,
                project_id=project_id,
                duration_seconds=int(rng.integers(1, 3)) * HOUR,
                release_seconds=(ti % 2) * HOUR,
                required_skill_levels=required,
                predecessor_task_ids=[previous_task] if previous_task is not None else [],
                compatibility_q=compatibility_q,
            )
            tasks.append(task)
            previous_task = task_id

    if scenario == "tight_project_deadlines":
        projects = [item.model_copy(update={"deadline_seconds": 3 * HOUR}) for item in projects]

    base = _snapshot(
        planning_start,
        objective_weights,
        projects,
        tasks,
        workers,
        penalty=Decimal(0),
    )
    replan: SchedulingProblemSnapshot | None = None
    event_type: str | None = None
    if scenario in {
        "worker_absence",
        "task_delay",
        "new_project_insertion",
        "replanning_with_stability",
    }:
        revised_projects = list(projects)
        revised_tasks = list(tasks)
        revised_workers = list(workers)
        if scenario == "worker_absence":
            event_type = "worker_absent"
            revised_workers[0] = revised_workers[0].model_copy(update={"availability": []})
        elif scenario == "task_delay":
            event_type = "task_delayed"
            revised_tasks[0] = revised_tasks[0].model_copy(update={"release_seconds": 4 * HOUR})
        elif scenario == "new_project_insertion":
            event_type = "new_project_introduced"
            new_project_id = _id(seed, scenario, "inserted-project", 0)
            new_task_id = _id(seed, scenario, "inserted-task", 0)
            revised_projects.append(
                ProblemProject(project_id=new_project_id, deadline_seconds=18 * HOUR)
            )
            revised_tasks.append(
                ProblemTask(
                    task_id=new_task_id,
                    project_id=new_project_id,
                    duration_seconds=HOUR,
                    release_seconds=0,
                    required_skill_levels={skill_ids[0]: 2},
                    predecessor_task_ids=[],
                    compatibility_q={
                        worker_id: round(float(rng.uniform(0.15, 0.95)), 6)
                        for worker_id in worker_ids
                    },
                )
            )
        else:
            event_type = "task_delayed"
            revised_tasks[0] = revised_tasks[0].model_copy(update={"release_seconds": 4 * HOUR})
        replan = _snapshot(
            planning_start,
            objective_weights,
            revised_projects,
            revised_tasks,
            revised_workers,
            penalty=penalty if scenario == "replanning_with_stability" else Decimal(0),
        )

    return EvaluationInstance(
        instance_id=f"synthetic-{seed}-{scenario}",
        label=f"Synthetic {scenario.replace('_', ' ')} instance (seed={seed})",
        scenario=scenario,
        problem=base,
        replanning_problem=replan,
        event_type=event_type,
    )


def generate_synthetic_dataset(
    scenarios: list[ScenarioName],
    seed: int,
    objective_weights: ObjectiveWeights,
    reassignment_penalty_weight: Decimal,
) -> list[EvaluationInstance]:
    return [
        _generate_one(
            scenario,
            seed,
            objective_weights,
            reassignment_penalty_weight,
        )
        for scenario in scenarios
    ]


def import_benchmark_instances(
    instances: list[BenchmarkInstanceInput],
) -> list[EvaluationInstance]:
    return [
        EvaluationInstance(
            instance_id=item.instance_id,
            label=item.label,
            scenario=item.scenario,
            problem=item.problem,
            replanning_problem=item.replanning_problem,
            event_type=item.event_type,
        )
        for item in instances
    ]
