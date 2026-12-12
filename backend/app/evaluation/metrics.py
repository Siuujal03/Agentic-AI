from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from app.scheduling.optimizer import SolverAssignment
from app.schemas.experiments import MetricResult
from app.schemas.scheduling import (
    ProblemProject,
    ProblemTask,
    ProblemWorker,
    ProjectScheduleMetrics,
)


def feasibility_rate(
    outcomes: Sequence[tuple[bool, bool]],
) -> MetricResult:
    """Return percent feasible among generated schedules without manual overrides."""
    evaluated = [feasible for feasible, overridden in outcomes if not overridden]
    if not evaluated:
        return MetricResult(
            name="schedule_feasibility_rate",
            value=None,
            unit="percent",
            status="undefined",
            reason="No schedules were evaluated without manual override.",
        )
    feasible_count = sum(evaluated)
    return MetricResult(
        name="schedule_feasibility_rate",
        value=100.0 * feasible_count / len(evaluated),
        unit="percent",
        status="computed",
        numerator=feasible_count,
        denominator=len(evaluated),
    )


def workload_imbalance_deviation(
    tasks: Sequence[ProblemTask],
    workers: Sequence[ProblemWorker],
    assignments: Sequence[SolverAssignment],
) -> MetricResult:
    """Compute mean |L_w - L_bar| in hours using the report's Eq. (9) and (13)."""
    if not workers:
        return MetricResult(
            name="workload_imbalance_deviation",
            value=None,
            unit="hours",
            status="undefined",
            reason="The workforce is empty, so |W| is zero.",
        )
    if len({worker.worker_id for worker in workers}) != len(workers):
        return MetricResult(
            name="workload_imbalance_deviation",
            value=None,
            unit="hours",
            status="missing",
            reason="Worker identifiers are not unique.",
        )

    durations = {task.task_id: task.duration_seconds for task in tasks}
    worker_ids = {worker.worker_id for worker in workers}
    loads = dict.fromkeys(worker_ids, 0)
    for assignment in assignments:
        if assignment.task_id not in durations or assignment.worker_id not in loads:
            return MetricResult(
                name="workload_imbalance_deviation",
                value=None,
                unit="hours",
                status="missing",
                reason="An assignment refers to an unknown task or worker.",
            )
        loads[assignment.worker_id] += durations[assignment.task_id]

    mean_load = Decimal(sum(durations.values())) / Decimal(len(workers))
    mean_absolute_deviation = sum(
        (abs(Decimal(load) - mean_load) for load in loads.values()),
        start=Decimal(0),
    ) / Decimal(len(workers))
    return MetricResult(
        name="workload_imbalance_deviation",
        value=float(mean_absolute_deviation / Decimal(3600)),
        unit="hours",
        status="computed",
    )


def portfolio_tardiness_ratio(
    projects: Sequence[ProblemProject],
    project_metrics: Sequence[ProjectScheduleMetrics],
) -> MetricResult:
    """Compute sum_p (tau_p / D_p); D_p is relative to the planning origin, in seconds."""
    if not projects:
        return MetricResult(
            name="portfolio_tardiness_ratio",
            value=None,
            unit="ratio",
            status="undefined",
            reason="No projects were supplied.",
        )
    metrics_by_project = {item.project_id: item for item in project_metrics}
    if len({project.project_id for project in projects}) != len(projects):
        return MetricResult(
            name="portfolio_tardiness_ratio",
            value=None,
            unit="ratio",
            status="missing",
            reason="Project identifiers are not unique.",
        )
    missing = [item.project_id for item in projects if item.project_id not in metrics_by_project]
    if missing:
        return MetricResult(
            name="portfolio_tardiness_ratio",
            value=None,
            unit="ratio",
            status="missing",
            reason="Project tardiness is missing for one or more projects.",
        )
    zero_or_negative = [item.project_id for item in projects if item.deadline_seconds <= 0]
    if zero_or_negative:
        return MetricResult(
            name="portfolio_tardiness_ratio",
            value=None,
            unit="ratio",
            status="undefined",
            reason=(
                "The report's tau_p / D_p term is undefined for zero or negative "
                "deadline offsets: " + ", ".join(sorted(map(str, zero_or_negative)))
            ),
        )
    value = sum(
        metrics_by_project[project.project_id].tardiness_seconds / project.deadline_seconds
        for project in projects
    )
    return MetricResult(
        name="portfolio_tardiness_ratio",
        value=float(value),
        unit="ratio",
        status="computed",
    )


def reassignment_nervousness(
    remaining_task_ids: Sequence[str],
    worker_ids: Sequence[str],
    previous_assignments: Sequence[SolverAssignment],
    revised_assignments: Sequence[SolverAssignment],
) -> MetricResult:
    """Compute Eq. (14) as worker-task vector Hamming distance / (|T_rem| |W|)."""
    if not remaining_task_ids:
        return MetricResult(
            name="reassignment_nervousness",
            value=None,
            unit="proportion",
            status="undefined",
            reason="T_rem is empty, so the report's normalization denominator is zero.",
        )
    if not worker_ids:
        return MetricResult(
            name="reassignment_nervousness",
            value=None,
            unit="proportion",
            status="undefined",
            reason="The workforce is empty, so |W| is zero.",
        )
    if len(set(remaining_task_ids)) != len(remaining_task_ids) or len(set(worker_ids)) != len(
        worker_ids
    ):
        return MetricResult(
            name="reassignment_nervousness",
            value=None,
            unit="proportion",
            status="missing",
            reason="Task and worker identifiers must be unique.",
        )
    previous = {str(item.task_id): str(item.worker_id) for item in previous_assignments}
    revised = {str(item.task_id): str(item.worker_id) for item in revised_assignments}
    if len(previous) != len(previous_assignments) or len(revised) != len(revised_assignments):
        return MetricResult(
            name="reassignment_nervousness",
            value=None,
            unit="proportion",
            status="missing",
            reason="An assignment list contains duplicate task identifiers.",
        )
    vector_changes = sum(
        int(previous.get(task_id) == worker_id) != int(revised.get(task_id) == worker_id)
        for task_id in remaining_task_ids
        for worker_id in worker_ids
    )
    denominator = len(remaining_task_ids) * len(worker_ids)
    return MetricResult(
        name="reassignment_nervousness",
        value=vector_changes / denominator,
        unit="proportion",
        status="computed",
    )


def replanning_latency(started_ns: int, validated_ns: int) -> MetricResult:
    """Compute monotonic elapsed milliseconds from event detection to validation."""
    elapsed_ns = validated_ns - started_ns
    if started_ns < 0 or elapsed_ns < 0:
        return MetricResult(
            name="replanning_latency",
            value=None,
            unit="milliseconds",
            status="missing",
            reason="The monotonic timer values are invalid or out of order.",
        )
    return MetricResult(
        name="replanning_latency",
        value=elapsed_ns / 1_000_000,
        unit="milliseconds",
        status="computed",
    )
