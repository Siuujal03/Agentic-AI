from __future__ import annotations

from collections import defaultdict, deque
from datetime import timedelta
from uuid import UUID

from app.scheduling.optimizer import SolverAssignment
from app.schemas.scheduling import (
    ObjectiveBreakdown,
    ProjectScheduleMetrics,
    ScheduleValidationIssue,
    ScheduleValidationResult,
    SchedulingProblemSnapshot,
    WorkerWorkload,
)

CHECKED_CONSTRAINTS = [
    "exactly_one_worker_per_task",
    "skill_eligibility",
    "task_precedence_and_acyclicity",
    "release_times",
    "worker_non_overlap",
    "availability_intervals",
    "worker_capacity",
    "project_completion_and_tardiness",
    "frozen_completed_and_active_tasks",
    "paper_eq20_objective",
]


def _has_precedence_cycle(problem: SchedulingProblemSnapshot) -> bool:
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
    return visited != len(task_ids)


def validate_schedule(
    problem: SchedulingProblemSnapshot,
    proposed_assignments: list[SolverAssignment],
) -> ScheduleValidationResult:
    issues: list[ScheduleValidationIssue] = []
    tasks = {task.task_id: task for task in problem.tasks}
    workers = {worker.worker_id: worker for worker in problem.workers}
    projects = {project.project_id: project for project in problem.projects}
    frozen = {item.task_id: item for item in problem.frozen_tasks}
    assigned: dict[UUID, SolverAssignment] = {}

    for assignment in proposed_assignments:
        if assignment.task_id not in tasks:
            issues.append(
                ScheduleValidationIssue(
                    code="UNKNOWN_TASK",
                    message="The schedule contains a task outside the scheduling input.",
                    task_id=assignment.task_id,
                    worker_id=assignment.worker_id,
                )
            )
            continue
        if assignment.task_id in assigned:
            issues.append(
                ScheduleValidationIssue(
                    code="DUPLICATE_TASK_ASSIGNMENT",
                    message="A task has more than one worker assignment.",
                    task_id=assignment.task_id,
                )
            )
            continue
        assigned[assignment.task_id] = assignment

    for task_id in tasks.keys() - assigned.keys():
        issues.append(
            ScheduleValidationIssue(
                code="TASK_UNASSIGNED",
                message="Every non-cancelled task must be assigned exactly once.",
                task_id=task_id,
            )
        )
    if _has_precedence_cycle(problem):
        issues.append(
            ScheduleValidationIssue(
                code="PRECEDENCE_CYCLE",
                message="The task precedence graph contains a cycle.",
            )
        )

    worker_assignments: dict[UUID, list[tuple[int, int, UUID]]] = defaultdict(list)
    worker_loads = {worker_id: 0 for worker_id in workers}
    for task_id, assignment in assigned.items():
        task = tasks[task_id]
        worker = workers.get(assignment.worker_id)
        if worker is None:
            issues.append(
                ScheduleValidationIssue(
                    code="UNKNOWN_WORKER",
                    message="The assignment references a worker outside the scheduling input.",
                    task_id=task_id,
                    worker_id=assignment.worker_id,
                )
            )
            continue
        if assignment.start_seconds < 0:
            issues.append(
                ScheduleValidationIssue(
                    code="NEGATIVE_START",
                    message="Task start time must be at or after the planning origin.",
                    task_id=task_id,
                    worker_id=assignment.worker_id,
                )
            )
        if assignment.start_seconds < task.release_seconds:
            issues.append(
                ScheduleValidationIssue(
                    code="RELEASE_TIME_VIOLATION",
                    message="Task starts before its release time.",
                    task_id=task_id,
                    worker_id=assignment.worker_id,
                )
            )
        expected_end = assignment.start_seconds + task.duration_seconds
        if assignment.end_seconds != expected_end:
            issues.append(
                ScheduleValidationIssue(
                    code="DURATION_MISMATCH",
                    message="Assignment end time does not equal start plus task duration.",
                    task_id=task_id,
                    worker_id=assignment.worker_id,
                )
            )
        for skill_id, required_level in task.required_skill_levels.items():
            if worker.skill_levels.get(skill_id, 0) < required_level:
                issues.append(
                    ScheduleValidationIssue(
                        code="SKILL_INELIGIBLE",
                        message=(
                            f"Worker does not meet required proficiency for skill {skill_id}."
                        ),
                        task_id=task_id,
                        worker_id=assignment.worker_id,
                    )
                )
        if not any(
            window.start_seconds <= assignment.start_seconds and expected_end <= window.end_seconds
            for window in worker.availability
        ):
            issues.append(
                ScheduleValidationIssue(
                    code="AVAILABILITY_VIOLATION",
                    message="The full task does not fit in one available interval.",
                    task_id=task_id,
                    worker_id=assignment.worker_id,
                )
            )
        fixed = frozen.get(task_id)
        if fixed is not None and (
            assignment.worker_id != fixed.worker_id
            or assignment.start_seconds != fixed.start_seconds
        ):
            issues.append(
                ScheduleValidationIssue(
                    code="FROZEN_TASK_CHANGED",
                    message="A completed or active task differs from its actual snapshot.",
                    task_id=task_id,
                    worker_id=assignment.worker_id,
                )
            )
        worker_assignments[assignment.worker_id].append(
            (assignment.start_seconds, expected_end, task_id)
        )
        worker_loads[assignment.worker_id] += task.duration_seconds

    for task_id, task in tasks.items():
        assignment = assigned.get(task_id)
        if assignment is None:
            continue
        for predecessor_id in task.predecessor_task_ids:
            predecessor = tasks.get(predecessor_id)
            predecessor_assignment = assigned.get(predecessor_id)
            if predecessor is None or predecessor_assignment is None:
                issues.append(
                    ScheduleValidationIssue(
                        code="PREDECESSOR_MISSING",
                        message="A required predecessor is missing from the schedule input.",
                        task_id=task_id,
                    )
                )
                continue
            predecessor_end = predecessor_assignment.start_seconds + predecessor.duration_seconds
            if assignment.start_seconds < predecessor_end:
                issues.append(
                    ScheduleValidationIssue(
                        code="PRECEDENCE_VIOLATION",
                        message="Task starts before its predecessor finishes.",
                        task_id=task_id,
                    )
                )

    for worker_id, intervals in worker_assignments.items():
        intervals.sort()
        for previous, current in zip(intervals, intervals[1:], strict=False):
            if previous[1] > current[0]:
                issues.append(
                    ScheduleValidationIssue(
                        code="WORKER_OVERLAP",
                        message="A worker has overlapping task assignments.",
                        task_id=current[2],
                        worker_id=worker_id,
                    )
                )
    for worker_id, workload in worker_loads.items():
        if workload > workers[worker_id].capacity_seconds:
            issues.append(
                ScheduleValidationIssue(
                    code="CAPACITY_EXCEEDED",
                    message=(
                        f"Worker workload {workload}s exceeds capacity "
                        f"{workers[worker_id].capacity_seconds}s."
                    ),
                    worker_id=worker_id,
                )
            )

    project_ends = {project_id: 0 for project_id in projects}
    for task_id, assignment in assigned.items():
        task = tasks.get(task_id)
        if task is not None and task.project_id in project_ends:
            project_ends[task.project_id] = max(
                project_ends[task.project_id],
                assignment.start_seconds + task.duration_seconds,
            )
    project_metrics = [
        ProjectScheduleMetrics(
            project_id=project_id,
            completion_time=problem.planning_start + timedelta(seconds=end_seconds),
            completion_seconds=end_seconds,
            tardiness_seconds=max(
                0,
                end_seconds - projects[project_id].deadline_seconds,
            ),
        )
        for project_id, end_seconds in sorted(project_ends.items(), key=lambda item: str(item[0]))
    ]
    makespan = max(project_ends.values(), default=0)
    worker_workloads = [
        WorkerWorkload(
            worker_id=worker_id,
            workload_seconds=worker_loads[worker_id],
            capacity_seconds=worker.capacity_seconds,
        )
        for worker_id, worker in sorted(workers.items(), key=lambda item: str(item[0]))
    ]
    mean_load = (
        sum(task.duration_seconds for task in problem.tasks) / len(workers) if workers else 0
    )
    deviation_sum = sum(abs(load - mean_load) for load in worker_loads.values())
    compatibility_mismatch = sum(
        (1 - task.compatibility_q.get(assignment.worker_id, 0.0))
        for task_id, assignment in assigned.items()
        if task_id in tasks
    )
    tardiness_sum = sum(item.tardiness_seconds for item in project_metrics)
    previous_workers = {item.task_id: item.worker_id for item in problem.previous_assignments}
    frozen_task_ids = set(frozen)
    reassignment_vector_changes = sum(
        abs(int(assignment.worker_id == worker_id) - int(previous_workers[task_id] == worker_id))
        for task_id, assignment in assigned.items()
        if task_id in previous_workers and task_id not in frozen_task_ids
        for worker_id in workers
    )
    weights = problem.objective_weights
    weighted_makespan = float(weights.alpha) * makespan
    weighted_deviation = float(weights.beta) * deviation_sum
    weighted_mismatch = float(weights.gamma) * compatibility_mismatch
    weighted_tardiness = float(weights.delta) * tardiness_sum
    weighted_reassignment = float(problem.reassignment_penalty_weight) * reassignment_vector_changes
    checked_constraints = CHECKED_CONSTRAINTS.copy()
    if problem.reassignment_penalty_weight > 0:
        checked_constraints.append("reassignment_penalty_extension")
    objective_breakdown = ObjectiveBreakdown(
        makespan_seconds=makespan,
        total_workload_deviation_seconds=deviation_sum,
        compatibility_mismatch=compatibility_mismatch,
        total_tardiness_seconds=tardiness_sum,
        weighted_makespan=weighted_makespan,
        weighted_workload_imbalance=weighted_deviation,
        weighted_compatibility_mismatch=weighted_mismatch,
        weighted_tardiness=weighted_tardiness,
        reassignment_vector_change_count=reassignment_vector_changes,
        weighted_reassignment_penalty=weighted_reassignment,
        total=(
            weighted_makespan
            + weighted_deviation
            + weighted_mismatch
            + weighted_tardiness
            + weighted_reassignment
        ),
    )
    return ScheduleValidationResult(
        valid=not issues,
        checked_constraints=checked_constraints,
        issues=issues,
        project_metrics=project_metrics,
        worker_workloads=worker_workloads,
        portfolio_makespan_seconds=makespan,
        objective_breakdown=objective_breakdown,
    )
