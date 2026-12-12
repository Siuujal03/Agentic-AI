from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass
from importlib.metadata import version
from uuid import UUID

from ortools.linear_solver import pywraplp

from app.schemas.scheduling import (
    ProblemTask,
    ProblemWorker,
    SchedulingProblemSnapshot,
    TimeWindow,
)


@dataclass(frozen=True)
class SolverAssignment:
    task_id: UUID
    worker_id: UUID
    start_seconds: int
    end_seconds: int


@dataclass(frozen=True)
class SolverResult:
    status: str
    solver_name: str
    solver_version: str
    wall_time_ms: int
    assignments: tuple[SolverAssignment, ...]
    explanation: str | None = None


class SolverUnavailableError(RuntimeError):
    pass


def _cyclic_task_ids(problem: SchedulingProblemSnapshot) -> list[UUID]:
    task_ids = {task.task_id for task in problem.tasks}
    successors: dict[UUID, list[UUID]] = defaultdict(list)
    indegree = {task_id: 0 for task_id in task_ids}
    for task in problem.tasks:
        for predecessor_id in task.predecessor_task_ids:
            if predecessor_id not in task_ids:
                continue
            successors[predecessor_id].append(task.task_id)
            indegree[task.task_id] += 1
    ready = deque(task_id for task_id, degree in indegree.items() if degree == 0)
    visited = 0
    while ready:
        task_id = ready.popleft()
        visited += 1
        for successor_id in successors[task_id]:
            indegree[successor_id] -= 1
            if indegree[successor_id] == 0:
                ready.append(successor_id)
    return (
        [task_id for task_id, degree in indegree.items() if degree > 0]
        if visited < len(task_ids)
        else []
    )


def _is_eligible(task: ProblemTask, worker: ProblemWorker) -> bool:
    return all(
        worker.skill_levels.get(skill_id, 0) >= required_level
        for skill_id, required_level in task.required_skill_levels.items()
    )


def _preflight(
    problem: SchedulingProblemSnapshot,
) -> tuple[list[str], dict[tuple[UUID, UUID], list[TimeWindow]]]:
    failures: list[str] = []
    cyclic = _cyclic_task_ids(problem)
    if cyclic:
        failures.append(
            "Task precedence graph contains a cycle involving: "
            + ", ".join(sorted(map(str, cyclic)))
            + "."
        )

    frozen_by_task = {item.task_id: item for item in problem.frozen_tasks}
    workers_by_id = {worker.worker_id: worker for worker in problem.workers}
    candidates: dict[tuple[UUID, UUID], list[TimeWindow]] = {}
    eligible_by_task: dict[UUID, list[UUID]] = {}
    for task in problem.tasks:
        eligible_workers = [worker for worker in problem.workers if _is_eligible(task, worker)]
        eligible_by_task[task.task_id] = [worker.worker_id for worker in eligible_workers]
        if not eligible_workers:
            failures.append(f"Task {task.task_id} has no worker meeting every skill level.")
            continue

        frozen = frozen_by_task.get(task.task_id)
        if frozen is not None:
            worker = workers_by_id.get(frozen.worker_id)
            if worker is None or not _is_eligible(task, worker):
                failures.append(
                    f"Frozen task {task.task_id} is assigned to a missing or ineligible worker."
                )
                continue
            matching_windows = [
                window
                for window in worker.availability
                if window.start_seconds <= frozen.start_seconds
                and frozen.start_seconds + task.duration_seconds <= window.end_seconds
            ]
            if not matching_windows:
                failures.append(
                    f"Frozen task {task.task_id} does not fit an available interval "
                    "for its recorded worker."
                )
            candidates[(task.task_id, frozen.worker_id)] = matching_windows
            continue

        has_window = False
        for worker in eligible_workers:
            fitting_windows = [
                window
                for window in worker.availability
                if max(window.start_seconds, task.release_seconds) + task.duration_seconds
                <= window.end_seconds
            ]
            candidates[(task.task_id, worker.worker_id)] = fitting_windows
            has_window = has_window or bool(fitting_windows)
        if not has_window:
            failures.append(
                f"Task {task.task_id} has no eligible worker availability interval "
                "that fits its duration and release time."
            )

    forced_loads: dict[UUID, int] = defaultdict(int)
    for task in problem.tasks:
        frozen = frozen_by_task.get(task.task_id)
        if frozen is not None:
            forced_loads[frozen.worker_id] += task.duration_seconds
        elif len(eligible_by_task.get(task.task_id, [])) == 1:
            forced_loads[eligible_by_task[task.task_id][0]] += task.duration_seconds
    for worker in problem.workers:
        if forced_loads[worker.worker_id] > worker.capacity_seconds:
            failures.append(
                f"Worker {worker.worker_id} is the only eligible worker for "
                f"{forced_loads[worker.worker_id]} seconds of work, exceeding the "
                f"{worker.capacity_seconds}-second capacity."
            )
    return failures, candidates


def _int_solution_value(value: float) -> int:
    rounded = round(value)
    if abs(value - rounded) > 1e-5:
        raise ValueError(f"Solver returned a non-integral second value: {value}.")
    return int(rounded)


class ScheduleOptimizer:
    solver_name = "CBC"

    def solve(self, problem: SchedulingProblemSnapshot, time_limit_seconds: float) -> SolverResult:
        started = time.perf_counter()
        solver = pywraplp.Solver.CreateSolver(self.solver_name)
        if solver is None:
            raise SolverUnavailableError(
                "The installed OR-Tools package does not provide the CBC MIP backend."
            )
        solver_version = f"OR-Tools {version('ortools')}; {solver.SolverVersion()}"
        solver.SetTimeLimit(max(1, int(time_limit_seconds * 1000)))

        failures, candidate_windows = _preflight(problem)
        if failures:
            return SolverResult(
                status="INFEASIBLE",
                solver_name=self.solver_name,
                solver_version=solver_version,
                wall_time_ms=int((time.perf_counter() - started) * 1000),
                assignments=(),
                explanation=" ".join(failures),
            )

        tasks = {task.task_id: task for task in problem.tasks}
        workers = {worker.worker_id: worker for worker in problem.workers}
        projects = {project.project_id: project for project in problem.projects}
        frozen = {item.task_id: item for item in problem.frozen_tasks}
        all_work_seconds = sum(task.duration_seconds for task in problem.tasks)
        horizon_end = max(
            [window.end_seconds for worker in problem.workers for window in worker.availability]
            + [
                item.start_seconds + tasks[item.task_id].duration_seconds
                for item in problem.frozen_tasks
            ]
            + [0]
        )

        start_bounds: dict[UUID, tuple[int, int]] = {}
        for task in problem.tasks:
            fixed = frozen.get(task.task_id)
            if fixed is not None:
                start_bounds[task.task_id] = (fixed.start_seconds, fixed.start_seconds)
                continue
            possible_starts = [
                max(window.start_seconds, task.release_seconds)
                for worker in problem.workers
                for window in candidate_windows.get((task.task_id, worker.worker_id), [])
            ]
            latest_starts = [
                window.end_seconds - task.duration_seconds
                for worker in problem.workers
                for window in candidate_windows.get((task.task_id, worker.worker_id), [])
            ]
            start_bounds[task.task_id] = (min(possible_starts), max(latest_starts))

        starts = {
            task_id: solver.IntVar(lower, upper, f"s_{task_id.hex}")
            for task_id, (lower, upper) in start_bounds.items()
        }
        assignments = {
            (task_id, worker_id): solver.BoolVar(f"x_{task_id.hex}_{worker_id.hex}")
            for task_id in tasks
            for worker_id in workers
        }
        for task in problem.tasks:
            solver.Add(starts[task.task_id] >= task.release_seconds)
            fixed = frozen.get(task.task_id)
            for worker_id, worker in workers.items():
                eligible = _is_eligible(task, worker)
                if not eligible:
                    solver.Add(assignments[(task.task_id, worker_id)] == 0)
                if fixed is not None:
                    solver.Add(
                        assignments[(task.task_id, worker_id)] == int(worker_id == fixed.worker_id)
                    )

        for task in problem.tasks:
            for worker_id in workers:
                selected_windows = candidate_windows.get((task.task_id, worker_id), [])
                selectors = []
                earliest, latest = start_bounds[task.task_id]
                for index, window in enumerate(selected_windows):
                    selector = solver.BoolVar(f"y_{task.task_id.hex}_{worker_id.hex}_{index}")
                    start_m = max(0, window.start_seconds - earliest)
                    end_m = max(
                        0,
                        latest + task.duration_seconds - window.end_seconds,
                    )
                    solver.Add(
                        starts[task.task_id] >= window.start_seconds - start_m * (1 - selector)
                    )
                    solver.Add(
                        starts[task.task_id] + task.duration_seconds
                        <= window.end_seconds + end_m * (1 - selector)
                    )
                    selectors.append(selector)
                solver.Add(solver.Sum(selectors) == assignments[(task.task_id, worker_id)])

        for task in problem.tasks:
            eligible_vars = [assignments[(task.task_id, worker_id)] for worker_id in workers]
            solver.Add(solver.Sum(eligible_vars) == 1)

        for task in problem.tasks:
            for predecessor_id in task.predecessor_task_ids:
                predecessor = tasks.get(predecessor_id)
                if predecessor is not None:
                    solver.Add(
                        starts[task.task_id]
                        >= starts[predecessor_id] + predecessor.duration_seconds
                    )

        task_ids = sorted(tasks, key=str)
        for left_index, left_id in enumerate(task_ids):
            left = tasks[left_id]
            left_lower, left_upper = start_bounds[left_id]
            for right_id in task_ids[left_index + 1 :]:
                right = tasks[right_id]
                right_lower, right_upper = start_bounds[right_id]
                big_m = max(
                    0,
                    left_upper + left.duration_seconds - right_lower,
                    right_upper + right.duration_seconds - left_lower,
                )
                for worker_id in workers:
                    if not candidate_windows.get((left_id, worker_id)) or not candidate_windows.get(
                        (right_id, worker_id)
                    ):
                        continue
                    order = solver.BoolVar(f"z_{left_id.hex}_{right_id.hex}_{worker_id.hex}")
                    left_x = assignments[(left_id, worker_id)]
                    right_x = assignments[(right_id, worker_id)]
                    solver.Add(
                        starts[left_id] + left.duration_seconds
                        <= starts[right_id] + big_m * (1 - order) + big_m * (2 - left_x - right_x)
                    )
                    solver.Add(
                        starts[right_id] + right.duration_seconds
                        <= starts[left_id] + big_m * order + big_m * (2 - left_x - right_x)
                    )

        workloads = {}
        deviations = {}
        for worker_id, worker in workers.items():
            workload_upper = min(worker.capacity_seconds, all_work_seconds)
            workload = solver.IntVar(0, workload_upper, f"L_{worker_id.hex}")
            load_expression = solver.Sum(
                task.duration_seconds * assignments[(task.task_id, worker_id)]
                for task in problem.tasks
            )
            solver.Add(workload == load_expression)
            solver.Add(workload <= worker.capacity_seconds)
            deviation = solver.NumVar(0, all_work_seconds, f"u_{worker_id.hex}")
            mean_load = all_work_seconds / len(workers) if workers else 0
            solver.Add(deviation >= workload - mean_load)
            solver.Add(deviation >= mean_load - workload)
            workloads[worker_id] = workload
            deviations[worker_id] = deviation

        project_completion = {}
        tardiness = {}
        for project_id, project in projects.items():
            completion = solver.IntVar(0, horizon_end, f"C_{project_id.hex}")
            project_tasks = [task for task in problem.tasks if task.project_id == project_id]
            if not project_tasks:
                solver.Add(completion == 0)
            for task in project_tasks:
                solver.Add(completion >= starts[task.task_id] + task.duration_seconds)
            project_completion[project_id] = completion
            tardiness_upper = max(0, horizon_end - project.deadline_seconds)
            tardy = solver.IntVar(0, tardiness_upper, f"T_{project_id.hex}")
            solver.Add(tardy >= completion - project.deadline_seconds)
            tardiness[project_id] = tardy

        makespan = solver.IntVar(0, horizon_end, "Cmax")
        for completion in project_completion.values():
            solver.Add(makespan >= completion)

        previous_assignments = {
            item.task_id: item.worker_id for item in problem.previous_assignments
        }
        assignment_changes = []
        for task_id, previous_worker_id in previous_assignments.items():
            if task_id not in tasks or task_id in frozen:
                continue
            for worker_id in workers:
                change = solver.NumVar(0, 1, f"v_{task_id.hex}_{worker_id.hex}")
                previous_value = int(worker_id == previous_worker_id)
                current = assignments[(task_id, worker_id)]
                solver.Add(change >= current - previous_value)
                solver.Add(change >= previous_value - current)
                assignment_changes.append(change)

        weights = problem.objective_weights
        objective = solver.Objective()
        objective.SetCoefficient(makespan, float(weights.alpha))
        for deviation in deviations.values():
            objective.SetCoefficient(deviation, float(weights.beta))
        for task in problem.tasks:
            for worker_id in workers:
                q_value = task.compatibility_q.get(worker_id, 0.0)
                objective.SetCoefficient(
                    assignments[(task.task_id, worker_id)],
                    float(weights.gamma) * (1.0 - q_value),
                )
        for tardy in tardiness.values():
            objective.SetCoefficient(tardy, float(weights.delta))
        for change in assignment_changes:
            objective.SetCoefficient(change, float(problem.reassignment_penalty_weight))
        objective.SetMinimization()

        status_code = solver.Solve()
        status = {
            pywraplp.Solver.OPTIMAL: "OPTIMAL",
            pywraplp.Solver.FEASIBLE: "FEASIBLE",
            pywraplp.Solver.INFEASIBLE: "INFEASIBLE",
            pywraplp.Solver.UNBOUNDED: "UNBOUNDED",
            pywraplp.Solver.ABNORMAL: "ABNORMAL",
            pywraplp.Solver.MODEL_INVALID: "MODEL_INVALID",
            pywraplp.Solver.NOT_SOLVED: "NOT_SOLVED",
        }.get(status_code, "ABNORMAL")
        wall_time_ms = max(int(solver.WallTime()), int((time.perf_counter() - started) * 1000))
        if status not in {"OPTIMAL", "FEASIBLE"}:
            return SolverResult(
                status=status,
                solver_name=self.solver_name,
                solver_version=solver_version,
                wall_time_ms=wall_time_ms,
                assignments=(),
                explanation=(
                    "The MILP solver returned "
                    f"{status}. No validated incumbent solution is available."
                ),
            )
        if not solver.VerifySolution(1e-6, True):
            return SolverResult(
                status="ABNORMAL",
                solver_name=self.solver_name,
                solver_version=solver_version,
                wall_time_ms=wall_time_ms,
                assignments=(),
                explanation="OR-Tools returned an incumbent that failed its solution check.",
            )

        solution_assignments: list[SolverAssignment] = []
        for task in problem.tasks:
            selected_workers = [
                worker_id
                for worker_id in workers
                if assignments[(task.task_id, worker_id)].solution_value() > 0.5
            ]
            if len(selected_workers) != 1:
                return SolverResult(
                    status="ABNORMAL",
                    solver_name=self.solver_name,
                    solver_version=solver_version,
                    wall_time_ms=wall_time_ms,
                    assignments=(),
                    explanation=(
                        f"Solver incumbent assigned task {task.task_id} to "
                        f"{len(selected_workers)} workers."
                    ),
                )
            start_seconds = _int_solution_value(starts[task.task_id].solution_value())
            solution_assignments.append(
                SolverAssignment(
                    task_id=task.task_id,
                    worker_id=selected_workers[0],
                    start_seconds=start_seconds,
                    end_seconds=start_seconds + task.duration_seconds,
                )
            )
        return SolverResult(
            status=status,
            solver_name=self.solver_name,
            solver_version=solver_version,
            wall_time_ms=wall_time_ms,
            assignments=tuple(solution_assignments),
        )
