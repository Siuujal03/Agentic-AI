from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from app.scheduling.optimizer import SolverAssignment
from app.schemas.scheduling import (
    ObjectiveWeights,
    ProblemTask,
    ProblemWorker,
    SchedulingProblemSnapshot,
)

HeuristicName = Literal["fcfs", "earliest_deadline_first", "greedy_skill_based"]


@dataclass(frozen=True)
class HeuristicResult:
    assignments: tuple[SolverAssignment, ...]
    explanation: str | None = None


def _is_eligible(task: ProblemTask, worker: ProblemWorker) -> bool:
    return all(
        worker.skill_levels.get(skill_id, 0) >= level
        for skill_id, level in task.required_skill_levels.items()
    )


def _earliest_available_start(
    worker: ProblemWorker,
    earliest: int,
    duration: int,
    reservations: list[tuple[int, int]],
) -> int | None:
    for window in sorted(worker.availability, key=lambda item: item.start_seconds):
        start = max(earliest, window.start_seconds)
        if start + duration > window.end_seconds:
            continue
        for reserved_start, reserved_end in sorted(reservations):
            if reserved_end <= start:
                continue
            if start + duration <= reserved_start:
                break
            start = max(start, reserved_end)
            if start + duration > window.end_seconds:
                break
        if start + duration <= window.end_seconds:
            return start
    return None


def _task_priority(
    name: HeuristicName,
    task: ProblemTask,
    problem: SchedulingProblemSnapshot,
) -> tuple[object, ...]:
    project_deadlines = {
        project.project_id: project.deadline_seconds for project in problem.projects
    }
    if name == "earliest_deadline_first":
        return (
            project_deadlines[task.project_id],
            task.release_seconds,
            str(task.task_id),
        )
    if name == "greedy_skill_based":
        eligible = [worker for worker in problem.workers if _is_eligible(task, worker)]
        best_score = max(
            (task.compatibility_q.get(worker.worker_id, 0.0) for worker in eligible),
            default=0.0,
        )
        return (
            -best_score,
            -len(task.required_skill_levels),
            task.release_seconds,
            str(task.task_id),
        )
    return (task.release_seconds, str(task.task_id))


def solve_heuristic(
    problem: SchedulingProblemSnapshot,
    name: HeuristicName,
) -> HeuristicResult:
    tasks = {item.task_id: item for item in problem.tasks}
    workers = {item.worker_id: item for item in problem.workers}
    predecessors = {task_id: set(task.predecessor_task_ids) for task_id, task in tasks.items()}
    frozen = {item.task_id: item for item in problem.frozen_tasks}
    assigned: dict[UUID, SolverAssignment] = {}
    reservations: dict[UUID, list[tuple[int, int]]] = defaultdict(list)
    loads: dict[UUID, int] = dict.fromkeys(workers, 0)

    for task_id, fixed in frozen.items():
        task = tasks.get(task_id)
        if task is None or fixed.worker_id not in workers:
            continue
        end = fixed.start_seconds + task.duration_seconds
        assigned[task_id] = SolverAssignment(task_id, fixed.worker_id, fixed.start_seconds, end)
        reservations[fixed.worker_id].append((fixed.start_seconds, end))
        loads[fixed.worker_id] += task.duration_seconds

    pending = set(tasks) - set(assigned)
    while pending:
        ready = [tasks[task_id] for task_id in pending if predecessors[task_id].issubset(assigned)]
        if not ready:
            break
        task = min(ready, key=lambda item: _task_priority(name, item, problem))
        predecessor_finish = max(
            (assigned[pred].end_seconds for pred in predecessors[task.task_id] if pred in assigned),
            default=0,
        )
        earliest = max(task.release_seconds, predecessor_finish)
        candidates: list[tuple[tuple[object, ...], ProblemWorker, int]] = []
        for worker in workers.values():
            if not _is_eligible(task, worker):
                continue
            if loads[worker.worker_id] + task.duration_seconds > worker.capacity_seconds:
                continue
            start = _earliest_available_start(
                worker,
                earliest,
                task.duration_seconds,
                reservations[worker.worker_id],
            )
            if start is None:
                continue
            score = task.compatibility_q.get(worker.worker_id, 0.0)
            if name == "greedy_skill_based":
                key = (-score, start, loads[worker.worker_id], str(worker.worker_id))
            else:
                key = (start, loads[worker.worker_id], str(worker.worker_id))
            candidates.append((key, worker, start))

        if candidates:
            _, worker, start = min(candidates, key=lambda candidate: candidate[0])
            end = start + task.duration_seconds
            assigned[task.task_id] = SolverAssignment(task.task_id, worker.worker_id, start, end)
            reservations[worker.worker_id].append((start, end))
            loads[worker.worker_id] += task.duration_seconds
        pending.remove(task.task_id)

    if pending:
        return HeuristicResult(
            assignments=tuple(assigned.values()),
            explanation=(
                f"The {name} heuristic could not schedule {len(pending)} task(s) "
                "within eligibility, availability, and capacity constraints."
            ),
        )
    return HeuristicResult(assignments=tuple(assigned.values()))


def ablate_objective_component(
    problem: SchedulingProblemSnapshot,
    component: Literal["workload", "skill_compatibility", "stability"],
) -> SchedulingProblemSnapshot:
    if component == "stability":
        return problem.model_copy(
            update={
                "reassignment_penalty_weight": 0,
                "objective_formulation": "paper_eq20_v1",
            }
        )

    weights = problem.objective_weights.model_dump()
    field = "beta" if component == "workload" else "gamma"
    weights[field] = 0
    remaining = sum(weights.values())
    if remaining <= 0:
        raise ValueError(f"Cannot ablate {component}: all remaining objective weights are zero.")
    normalized = {key: value / remaining for key, value in weights.items()}
    return problem.model_copy(update={"objective_weights": ObjectiveWeights(**normalized)})
