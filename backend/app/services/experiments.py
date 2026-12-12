from __future__ import annotations

import csv
import hashlib
import io
import json
import time
import zipfile
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from importlib.metadata import version
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import DomainValidationError, NotFoundError
from app.evaluation.baselines import HeuristicName, ablate_objective_component, solve_heuristic
from app.evaluation.datasets import (
    EvaluationInstance,
    generate_synthetic_dataset,
    import_benchmark_instances,
)
from app.evaluation.metrics import (
    feasibility_rate,
    portfolio_tardiness_ratio,
    reassignment_nervousness,
    replanning_latency,
    workload_imbalance_deviation,
)
from app.evaluation.statistics import paired_permutation_comparison, summarize_metric
from app.matching.embeddings import EMBEDDING_MODEL_NAME, EMBEDDING_MODEL_REVISION
from app.models import (
    Experiment,
    ExperimentMetric,
    ExperimentScheduleSource,
    ExperimentTrial,
    ReplanningRun,
    Schedule,
    ScheduleEvent,
)
from app.scheduling.optimizer import (
    ScheduleOptimizer,
    SolverAssignment,
    SolverResult,
    SolverUnavailableError,
)
from app.scheduling.validator import validate_schedule
from app.schemas.experiments import (
    BaselineName,
    BenchmarkInstanceInput,
    ExperimentComparisonRead,
    ExperimentMetricsRead,
    ExperimentRead,
    ExperimentRunRequest,
    ExperimentTrialRead,
    MetricResult,
    MetricSummary,
)
from app.schemas.scheduling import (
    PreviousTaskAssignment,
    SchedulingProblemSnapshot,
)

METRIC_NAMES = (
    "schedule_feasibility_rate",
    "workload_imbalance_deviation",
    "portfolio_tardiness_ratio",
    "reassignment_nervousness",
    "replanning_latency",
)
NOT_APPLICABLE_BASELINES = {
    "without_llm_parsing",
    "without_agentic_orchestration",
}


class ExperimentService:
    def __init__(self, optimizer: ScheduleOptimizer | None = None) -> None:
        self.optimizer = optimizer or ScheduleOptimizer()

    def run(
        self,
        db: Session,
        request: ExperimentRunRequest,
        model_provider: str | None,
        model_name: str | None,
    ) -> ExperimentRead:
        source_schedules = self._source_schedules(db, request.source_schedule_ids)
        if request.benchmark_instances is not None:
            benchmark_instances = request.benchmark_instances
        elif source_schedules:
            benchmark_instances = self._instances_from_schedules(db, source_schedules)
        else:
            benchmark_instances = None
        instances = (
            import_benchmark_instances(benchmark_instances)
            if benchmark_instances is not None
            else generate_synthetic_dataset(
                request.scenarios,
                request.seed,
                request.objective_weights,
                request.reassignment_penalty_weight,
            )
        )
        source_schedule_metadata = self._validate_source_snapshots(
            request.source_schedule_ids,
            source_schedules,
            benchmark_instances,
        )
        fingerprint = self._dataset_fingerprint(instances)
        now = datetime.now(UTC)
        experiment = Experiment(
            id=uuid4(),
            experiment_name=request.experiment_name,
            model_provider=model_provider,
            model_name=model_name,
            objective_formulation="paper_eq20_v1",
            dataset_name=request.dataset_name,
            configuration={
                "dataset_label": request.dataset_label,
                "dataset_fingerprint": fingerprint,
                "source_schedule_ids": [str(item) for item in request.source_schedule_ids],
                "source_schedules": source_schedule_metadata,
                "seed": request.seed,
                "repetitions": request.repetitions,
                "assume_independent_instances": request.assume_independent_instances,
                "scenarios": [item.scenario for item in instances],
                "baselines": list(request.baselines),
                "objective_weights": request.objective_weights.model_dump(mode="json"),
                "solver": {
                    "name": "CBC",
                    "time_limit_seconds": request.solver_time_limit_seconds,
                    "ortools_version": version("ortools"),
                    "baseline_implementation_version": "evaluation-baselines-v1",
                },
                "objective_formulation": "paper_eq20_v1",
                "operational_extensions": {
                    "reassignment_penalty_weight": str(request.reassignment_penalty_weight),
                    "applies_to": "replanning only",
                },
                "embedding_model": {
                    "name": EMBEDDING_MODEL_NAME,
                    "revision": EMBEDDING_MODEL_REVISION,
                    "sentence_transformers_version": version("sentence-transformers"),
                    "used_by_scheduling_trials": False,
                },
                "prompt_version": "prd-task-graph-v1",
                "llm_invoked": False,
                "agentic_orchestration_invoked": False,
                "evaluation_scope": "structured optimizer and validator benchmark",
                "stability_extension_evaluated": request.reassignment_penalty_weight > 0,
                "limitations": [
                    "Structured instances bypass PRD parsing and agentic orchestration.",
                    "The LLM parser and orchestration ablations are recorded as not applicable.",
                    "Model provider metadata records the configured provider, not a model call.",
                    (
                        "The reassignment-penalty extension is disabled at zero weight."
                        if request.reassignment_penalty_weight == 0
                        else "The reassignment-penalty extension is applied only during replanning."
                    ),
                ],
            },
            seed=request.seed,
            status="running",
            started_at=now,
        )
        db.add(experiment)
        db.flush()
        db.add_all(
            ExperimentScheduleSource(
                experiment_id=experiment.id,
                schedule_id=UUID(item["schedule_id"]),
                input_snapshot_sha256=item["input_snapshot_sha256"],
                result_payload_sha256=item["result_payload_sha256"],
                schedule_status_at_experiment_start=item["schedule_status_at_experiment_start"],
                objective_formulation=item["objective_formulation"],
                objective_weights=item["objective_weights"],
                solver_configuration=item["solver_configuration"],
                solver_status=item["solver_status"],
            )
            for item in source_schedule_metadata
        )
        db.commit()

        trial_rows: list[ExperimentTrial] = []
        try:
            for instance in instances:
                for repetition in range(request.repetitions):
                    for baseline in request.baselines:
                        trial = self._run_trial(
                            instance=instance,
                            baseline=baseline,
                            repetition=repetition,
                            request=request,
                            experiment_id=experiment.id,
                        )
                        db.add(trial)
                        db.commit()
                        trial_rows.append(trial)
        except SolverUnavailableError as exc:
            db.rollback()
            failed = db.get(Experiment, experiment.id)
            if failed is not None:
                failed.status = "failed"
                failed.completed_at = datetime.now(UTC)
                failed.configuration = {
                    **failed.configuration,
                    "failure": str(exc),
                }
                db.commit()
            raise

        summaries = self._summaries(
            experiment_id=experiment.id,
            trials=trial_rows,
            seed=request.seed,
        )
        for summary in summaries:
            if summary.mean is not None:
                db.add(
                    ExperimentMetric(
                        experiment_id=experiment.id,
                        metric_name=f"{summary.baseline}:{summary.metric_name}",
                        metric_value=Decimal(str(summary.mean)),
                        metric_unit=summary.unit,
                    )
                )
        experiment.status = "completed"
        experiment.completed_at = datetime.now(UTC)
        db.commit()
        db.refresh(experiment)
        return self._read(experiment, trial_rows)

    @staticmethod
    def _source_schedules(db: Session, schedule_ids: list[UUID]) -> list[Schedule]:
        if not schedule_ids:
            return []
        schedules = list(db.scalars(select(Schedule).where(Schedule.id.in_(schedule_ids))))
        by_id = {item.id: item for item in schedules}
        missing = [item for item in schedule_ids if item not in by_id]
        if missing:
            raise NotFoundError("Schedule", [str(item) for item in missing])
        missing_snapshots = [str(item.id) for item in schedules if item.input_snapshot is None]
        if missing_snapshots:
            raise DomainValidationError(
                "EXPERIMENT_SOURCE_SNAPSHOT_MISSING",
                "Every source schedule must contain its persisted input snapshot.",
                {"schedule_ids": missing_snapshots},
            )
        return [by_id[item] for item in schedule_ids]

    @staticmethod
    def _instances_from_schedules(
        db: Session,
        schedules: list[Schedule],
    ) -> list[BenchmarkInstanceInput]:
        from app.schemas.scheduling import SchedulingProblemSnapshot

        snapshots = {
            item.id: SchedulingProblemSnapshot.model_validate(item.input_snapshot)
            for item in schedules
        }
        if len(schedules) == 1:
            schedule = schedules[0]
            problem = snapshots[schedule.id]
            scenario = (
                "multiple_projects_shared_workers"
                if len(problem.projects) > 1
                else "single_project"
            )
            return [
                BenchmarkInstanceInput(
                    instance_id=f"schedule-{schedule.id}",
                    label=f"Persisted schedule {schedule.id}",
                    scenario=scenario,
                    problem=problem,
                )
            ]

        selected_ids = {item.id for item in schedules}
        replan = db.scalar(
            select(ReplanningRun).where(
                ReplanningRun.previous_schedule_id.in_(selected_ids),
                ReplanningRun.new_schedule_id.in_(selected_ids),
                ReplanningRun.is_simulated.is_(False),
                ReplanningRun.status == "approved",
            )
        )
        if replan is None or replan.previous_schedule_id == replan.new_schedule_id:
            raise DomainValidationError(
                "EXPERIMENT_SOURCE_SCHEDULE_PAIR_INVALID",
                "Two source schedules must be the approved previous/revised versions of one "
                "operational replanning run.",
                {"schedule_ids": [str(item) for item in selected_ids]},
            )
        event_ids = [UUID(item) for item in replan.event_ids]
        event_types = set(
            db.scalars(select(ScheduleEvent.event_type).where(ScheduleEvent.id.in_(event_ids)))
        )
        if len(event_types) != 1:
            raise DomainValidationError(
                "EXPERIMENT_SOURCE_EVENT_AMBIGUOUS",
                "The source replanning run must have exactly one triggering event type to "
                "populate a reproducible benchmark instance.",
                {"event_types": sorted(event_types)},
            )
        return [
            BenchmarkInstanceInput(
                instance_id=f"replan-{replan.id}",
                label=(
                    f"Persisted schedule revision {replan.previous_schedule_id} -> "
                    f"{replan.new_schedule_id}"
                ),
                scenario="replanning_with_stability",
                problem=snapshots[replan.previous_schedule_id],
                replanning_problem=snapshots[replan.new_schedule_id],
                event_type=next(iter(event_types)),
            )
        ]

    @staticmethod
    def _validate_source_snapshots(
        schedule_ids: list[UUID],
        schedules: list[Schedule],
        instances: list[BenchmarkInstanceInput] | None,
    ) -> list[dict[str, Any]]:
        if not schedule_ids:
            return []
        if instances is None:
            raise DomainValidationError(
                "EXPERIMENT_SOURCE_INSTANCES_MISSING",
                "Source schedules require reproducible benchmark instances.",
            )

        def fingerprint(problem: Any) -> str:
            value = problem.model_dump(mode="json")
            serialized = json.dumps(value, sort_keys=True, separators=(",", ":"))
            return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

        supplied_snapshots = {
            fingerprint(problem)
            for instance in instances
            for problem in (instance.problem, instance.replanning_problem)
            if problem is not None
        }
        metadata: list[dict[str, Any]] = []
        for schedule in schedules:
            from app.schemas.scheduling import SchedulingProblemSnapshot

            problem = SchedulingProblemSnapshot.model_validate(schedule.input_snapshot)
            snapshot_hash = fingerprint(problem)
            if snapshot_hash not in supplied_snapshots:
                raise DomainValidationError(
                    "EXPERIMENT_SOURCE_SNAPSHOT_MISMATCH",
                    "Each source schedule's exact input snapshot must appear in the benchmark "
                    "instances.",
                    {"schedule_id": str(schedule.id)},
                )
            result_hash = hashlib.sha256(
                json.dumps(
                    schedule.result_payload or {},
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                ).encode("utf-8")
            ).hexdigest()
            metadata.append(
                {
                    "schedule_id": str(schedule.id),
                    "schedule_status_at_experiment_start": schedule.status,
                    "input_snapshot_sha256": snapshot_hash,
                    "result_payload_sha256": result_hash,
                    "objective_formulation": schedule.objective_formulation,
                    "objective_weights": schedule.objective_weights,
                    "solver_configuration": schedule.solver_configuration,
                    "solver_status": schedule.solver_status,
                }
            )
        return metadata

    def list(self, db: Session, offset: int, limit: int) -> tuple[list[ExperimentRead], int]:
        total = db.scalar(select(func.count(Experiment.id))) or 0
        items = list(
            db.scalars(
                select(Experiment)
                .options(
                    selectinload(Experiment.metrics),
                    selectinload(Experiment.schedule_sources),
                )
                .order_by(Experiment.started_at.desc(), Experiment.id)
                .offset(offset)
                .limit(limit)
            ).unique()
        )
        return [self._read(item, []) for item in items], total

    def get(self, db: Session, experiment_id: UUID) -> ExperimentRead:
        experiment = db.scalar(
            select(Experiment)
            .options(
                selectinload(Experiment.metrics),
                selectinload(Experiment.trials),
                selectinload(Experiment.schedule_sources),
            )
            .where(Experiment.id == experiment_id)
        )
        if experiment is None:
            raise NotFoundError("Experiment", experiment_id)
        return self._read(experiment, sorted(experiment.trials, key=lambda row: row.created_at))

    def metrics(self, db: Session, experiment_id: UUID) -> ExperimentMetricsRead:
        experiment = db.get(Experiment, experiment_id)
        if experiment is None:
            raise NotFoundError("Experiment", experiment_id)
        trials = list(
            db.scalars(
                select(ExperimentTrial)
                .where(ExperimentTrial.experiment_id == experiment_id)
                .order_by(ExperimentTrial.created_at)
            )
        )
        summaries = self._summaries(experiment_id, trials, experiment.seed or 0)
        computed_baselines = sorted(
            {item.baseline for item in summaries if item.status == "computed"}
        )
        reference_baseline = (
            "proposed_hybrid"
            if "proposed_hybrid" in computed_baselines
            else (computed_baselines[0] if computed_baselines else None)
        )
        if reference_baseline is not None:
            for index, summary in enumerate(summaries):
                if summary.baseline == reference_baseline or summary.status != "computed":
                    continue
                if not experiment.configuration.get("assume_independent_instances", False):
                    test = {
                        "status": "not_run",
                        "reason": "Independent instance sampling was not confirmed.",
                        "method": None,
                        "sample_count": 0,
                    }
                else:
                    values_a, values_b = self._paired_values(
                        trials,
                        trials,
                        reference_baseline,
                        summary.baseline,
                        summary.metric_name,
                    )
                    test = paired_permutation_comparison(
                        reference_baseline,
                        summary.baseline,
                        values_a,
                        values_b,
                        seed=experiment.seed or 0,
                    )
                summaries[index] = summary.model_copy(
                    update={
                        "significance_test": test,
                        "effect_size": test.get("effect_size"),
                    }
                )
        return ExperimentMetricsRead(
            experiment_id=experiment_id,
            summaries=summaries,
        )

    def compare(self, db: Session, experiment_ids: list[UUID]) -> ExperimentComparisonRead:
        if len(experiment_ids) < 2:
            raise ValueError("At least two experiment IDs are required for comparison.")
        if len(set(experiment_ids)) != len(experiment_ids):
            raise ValueError("Experiment IDs must be unique.")
        experiments: list[Experiment] = []
        trials_by_id: dict[UUID, list[ExperimentTrial]] = {}
        for experiment_id in experiment_ids:
            experiment = db.get(Experiment, experiment_id)
            if experiment is None:
                raise NotFoundError("Experiment", experiment_id)
            experiments.append(experiment)
            trials_by_id[experiment_id] = list(
                db.scalars(
                    select(ExperimentTrial)
                    .where(ExperimentTrial.experiment_id == experiment_id)
                    .order_by(ExperimentTrial.created_at)
                )
            )

        summaries: list[MetricSummary] = []
        reference = experiments[0]
        reference_summaries = self._summary_map(
            self._summaries(reference.id, trials_by_id[reference.id], reference.seed or 0)
        )
        for experiment in experiments:
            current_summaries = self._summaries(
                experiment.id,
                trials_by_id[experiment.id],
                experiment.seed or 0,
            )
            for summary in current_summaries:
                original_baseline = summary.baseline
                summary = summary.model_copy(
                    update={"baseline": f"{experiment.id}:{original_baseline}"}
                )
                if experiment.id != reference.id:
                    ref = reference_summaries.get((original_baseline, summary.metric_name))
                    if (
                        ref is not None
                        and experiment.dataset_name == reference.dataset_name
                        and experiment.configuration.get("dataset_label")
                        == reference.configuration.get("dataset_label")
                        and experiment.seed == reference.seed
                        and experiment.configuration.get("repetitions")
                        == reference.configuration.get("repetitions")
                        and experiment.configuration.get("dataset_fingerprint")
                        == reference.configuration.get("dataset_fingerprint")
                        and self._controlled_conditions_match(
                            reference.configuration,
                            experiment.configuration,
                        )
                    ):
                        if reference.configuration.get(
                            "assume_independent_instances", False
                        ) and experiment.configuration.get("assume_independent_instances", False):
                            a_values, b_values = self._paired_values(
                                trials_by_id[reference.id],
                                trials_by_id[experiment.id],
                                original_baseline,
                                original_baseline,
                                summary.metric_name,
                            )
                            test = paired_permutation_comparison(
                                f"{reference.id}:{original_baseline}",
                                f"{experiment.id}:{original_baseline}",
                                a_values,
                                b_values,
                                seed=experiment.seed or 0,
                            )
                        else:
                            test = {
                                "status": "not_run",
                                "reason": "Independent instance sampling was not confirmed.",
                                "method": None,
                                "sample_count": 0,
                            }
                        summary = summary.model_copy(
                            update={
                                "significance_test": test,
                                "effect_size": test.get("effect_size"),
                            }
                        )
                summaries.append(summary)

        caveats = [
            "Comparison is descriptive; differences in objective weights, solver settings, "
            "provider configuration, or dataset invalidate causal attribution.",
            "Paired tests are only attached when the dataset label, seed, and fingerprint match.",
            "Structured benchmark inputs do not exercise the LLM parser or agent orchestration.",
            (
                "Provider/model fields identify the selected configuration; "
                "this runner makes no LLM calls."
            ),
        ]
        return ExperimentComparisonRead(
            experiment_ids=experiment_ids,
            dataset_names=[item.dataset_name for item in experiments],
            summaries=summaries,
            caveats=caveats,
        )

    @staticmethod
    def _controlled_conditions_match(
        config_a: dict[str, Any],
        config_b: dict[str, Any],
    ) -> bool:
        keys = (
            "objective_weights",
            "solver",
            "operational_extensions",
            "embedding_model",
            "prompt_version",
            "llm_invoked",
            "agentic_orchestration_invoked",
            "assume_independent_instances",
        )
        return all(config_a.get(key) == config_b.get(key) for key in keys)

    def export(
        self, db: Session, experiment_id: UUID, output_format: str
    ) -> tuple[bytes, str, str]:
        read = self.get(db, experiment_id)
        raw_trials = [trial.model_dump(mode="json") for trial in read.trials]
        raw_metrics = [
            summary.model_dump(mode="json") for summary in self.metrics(db, experiment_id).summaries
        ]
        metadata = read.model_dump(mode="json", exclude={"trials", "metrics"})

        json_bytes = json.dumps(
            {"experiment": metadata, "trials": raw_trials, "summaries": raw_metrics},
            indent=2,
            sort_keys=True,
        ).encode("utf-8")
        csv_buffer = io.StringIO(newline="")
        writer = csv.DictWriter(
            csv_buffer,
            fieldnames=[
                "instance_id",
                "scenario",
                "baseline",
                "repetition",
                "solver_status",
                "feasible",
                "manual_override",
                "metric",
                "value",
                "unit",
                "metric_status",
                "reason",
                "result_payload",
                "error_message",
            ],
        )
        writer.writeheader()
        for trial in read.trials:
            for name, result in trial.metrics.items():
                writer.writerow(
                    {
                        "instance_id": trial.instance_id,
                        "scenario": trial.scenario,
                        "baseline": trial.baseline,
                        "repetition": trial.repetition,
                        "solver_status": trial.solver_status,
                        "feasible": trial.feasible,
                        "manual_override": trial.manual_override,
                        "metric": name,
                        "value": result.get("value"),
                        "unit": result.get("unit"),
                        "metric_status": result.get("status"),
                        "reason": result.get("reason"),
                        "result_payload": json.dumps(trial.result_payload, sort_keys=True),
                        "error_message": trial.error_message,
                    }
                )
        csv_bytes = csv_buffer.getvalue().encode("utf-8")
        summary_buffer = io.StringIO(newline="")
        summary_writer = csv.DictWriter(
            summary_buffer,
            fieldnames=[
                "baseline",
                "metric_name",
                "unit",
                "status",
                "sample_count",
                "missing_count",
                "undefined_count",
                "mean",
                "standard_deviation",
                "minimum",
                "maximum",
                "confidence_level",
                "confidence_interval",
                "numerator",
                "denominator",
            ],
        )
        summary_writer.writeheader()
        for summary in raw_metrics:
            summary_writer.writerow(
                {
                    key: (
                        json.dumps(summary[key]) if key == "confidence_interval" else summary[key]
                    )
                    for key in summary_writer.fieldnames
                }
            )
        summary_csv = summary_buffer.getvalue().encode("utf-8")

        if output_format == "json":
            return json_bytes, "application/json", f"experiment-{experiment_id}.json"
        if output_format == "csv":
            return csv_bytes, "text/csv; charset=utf-8", f"experiment-{experiment_id}.csv"
        png_files = self._render_charts(raw_metrics, read.trials)
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("experiment.json", json_bytes)
            archive.writestr("trials.csv", csv_bytes)
            archive.writestr("baseline_comparison.csv", summary_csv)
            for filename, image in png_files.items():
                archive.writestr(f"charts/{filename}", image)
        return output.getvalue(), "application/zip", f"experiment-{experiment_id}.zip"

    def _run_trial(
        self,
        instance: EvaluationInstance,
        baseline: BaselineName,
        repetition: int,
        request: ExperimentRunRequest,
        experiment_id: UUID,
    ) -> ExperimentTrial:
        if baseline in NOT_APPLICABLE_BASELINES:
            metrics = {
                name: MetricResult(
                    name=name,
                    value=None,
                    unit=self._metric_unit(name),
                    status="missing",
                    reason=(
                        "Not applicable: structured scheduling instances bypass "
                        "this upstream component."
                    ),
                ).model_dump(mode="json")
                for name in METRIC_NAMES
            }
            return ExperimentTrial(
                experiment_id=experiment_id,
                instance_id=instance.instance_id,
                scenario=instance.scenario,
                baseline=baseline,
                repetition=repetition,
                solver_status="NOT_APPLICABLE",
                feasible=None,
                metrics=metrics,
                error_message=(
                    "The structured evaluation input does not invoke PRD parsing "
                    "or LangGraph orchestration."
                ),
            )

        initial_problem = self._configure_problem(
            instance.problem,
            request,
            baseline,
            replanning=False,
        )
        initial = self._candidate(initial_problem, baseline, request.solver_time_limit_seconds)
        initial_candidate = initial["candidate_generated"]
        initial_validation = initial["validation"]
        final_candidate = initial_candidate
        final_validation = initial_validation
        final_result = initial
        metrics: dict[str, Any] = {}
        feasibility_outcomes: list[tuple[bool, bool]] = []
        if initial_candidate:
            feasibility_outcomes.append((bool(initial_validation.valid), False))

        replan_payload: dict[str, Any] | None = None
        if instance.replanning_problem is not None:
            if initial_candidate and initial_validation.valid:
                started_ns = time.perf_counter_ns()
                previous_assignments = [
                    PreviousTaskAssignment(
                        task_id=item.task_id,
                        worker_id=item.worker_id,
                    )
                    for item in initial["assignments"]
                ]
                replanning_problem = self._configure_problem(
                    instance.replanning_problem.model_copy(
                        update={"previous_assignments": previous_assignments}
                    ),
                    request,
                    baseline,
                    replanning=True,
                )
                revised = self._candidate(
                    replanning_problem,
                    baseline,
                    request.solver_time_limit_seconds,
                )
                validated_ns = time.perf_counter_ns()
                final_candidate = revised["candidate_generated"]
                final_validation = revised["validation"]
                final_result = revised
                if final_candidate:
                    feasibility_outcomes.append((bool(final_validation.valid), False))
                if final_candidate and final_validation.valid:
                    remaining_ids = [
                        str(task.task_id)
                        for task in replanning_problem.tasks
                        if task.task_id
                        not in {fixed.task_id for fixed in replanning_problem.frozen_tasks}
                    ]
                    revision_metric = reassignment_nervousness(
                        remaining_ids,
                        [str(worker.worker_id) for worker in replanning_problem.workers],
                        initial["assignments"],
                        revised["assignments"],
                    )
                    latency_metric = replanning_latency(started_ns, validated_ns)
                else:
                    revision_metric = MetricResult(
                        name="reassignment_nervousness",
                        value=None,
                        unit="proportion",
                        status="missing",
                        reason="A validated revised schedule is required for this metric.",
                    )
                    latency_metric = MetricResult(
                        name="replanning_latency",
                        value=None,
                        unit="milliseconds",
                        status="missing",
                        reason="No revised schedule passed independent validation.",
                    )
                metrics[revision_metric.name] = revision_metric.model_dump(mode="json")
                metrics[latency_metric.name] = latency_metric.model_dump(mode="json")
                replan_payload = {
                    "event_type": instance.event_type,
                    "solver_status": revised["solver_status"],
                    "solver_name": revised["solver_name"],
                    "solver_version": revised["solver_version"],
                    "solver_wall_time_ms": revised["solver_wall_time_ms"],
                    "explanation": revised["explanation"],
                    "objective_value": (
                        revised["validation"].objective_breakdown.total
                        if revised["validation"] is not None
                        and revised["validation"].objective_breakdown is not None
                        else None
                    ),
                    "assignments": self._assignments_dump(revised["assignments"]),
                    "validation": (
                        revised["validation"].model_dump(mode="json")
                        if revised["validation"] is not None
                        else None
                    ),
                    "metrics": {
                        revision_metric.name: revision_metric.model_dump(mode="json"),
                        latency_metric.name: latency_metric.model_dump(mode="json"),
                    },
                }
            else:
                for name in ("reassignment_nervousness", "replanning_latency"):
                    result = MetricResult(
                        name=name,
                        value=None,
                        unit=self._metric_unit(name),
                        status="missing",
                        reason="The initial schedule did not pass independent validation.",
                    )
                    metrics[name] = result.model_dump(mode="json")
                replan_payload = {
                    "event_type": instance.event_type,
                    "solver_status": "NOT_RUN",
                    "explanation": (
                        "Replanning was not attempted because the initial schedule was invalid."
                    ),
                }
        else:
            for name in ("reassignment_nervousness", "replanning_latency"):
                result = MetricResult(
                    name=name,
                    value=None,
                    unit=self._metric_unit(name),
                    status="missing",
                    reason="This instance has no dynamic-replanning event.",
                )
                metrics[name] = result.model_dump(mode="json")

        feasibility = feasibility_rate(feasibility_outcomes)
        metrics[feasibility.name] = feasibility.model_dump(mode="json")
        if final_candidate and final_validation is not None and final_validation.valid:
            workload = workload_imbalance_deviation(
                final_result["problem"].tasks,
                final_result["problem"].workers,
                final_result["assignments"],
            )
            tardiness = portfolio_tardiness_ratio(
                final_result["problem"].projects,
                final_validation.project_metrics,
            )
        else:
            workload = MetricResult(
                name="workload_imbalance_deviation",
                value=None,
                unit="hours",
                status="missing",
                reason="No final schedule passed independent validation.",
            )
            tardiness = MetricResult(
                name="portfolio_tardiness_ratio",
                value=None,
                unit="ratio",
                status="missing",
                reason="No final schedule passed independent validation.",
            )
        metrics[workload.name] = workload.model_dump(mode="json")
        metrics[tardiness.name] = tardiness.model_dump(mode="json")

        return ExperimentTrial(
            experiment_id=experiment_id,
            instance_id=instance.instance_id,
            scenario=instance.scenario,
            baseline=baseline,
            repetition=repetition,
            solver_status=final_result["solver_status"],
            feasible=(
                bool(final_validation.valid)
                if final_candidate and final_validation is not None
                else None
            ),
            metrics=metrics,
            result_payload={
                "label": instance.label,
                "initial": {
                    "solver_status": initial["solver_status"],
                    "solver_name": initial["solver_name"],
                    "solver_version": initial["solver_version"],
                    "solver_wall_time_ms": initial["solver_wall_time_ms"],
                    "explanation": initial["explanation"],
                    "objective_value": (
                        initial_validation.objective_breakdown.total
                        if initial_validation is not None
                        and initial_validation.objective_breakdown is not None
                        else None
                    ),
                    "assignments": self._assignments_dump(initial["assignments"]),
                    "validation": (
                        initial_validation.model_dump(mode="json")
                        if initial_validation is not None
                        else None
                    ),
                },
                "replanning": replan_payload,
                "objective_formulation": final_result["problem"].objective_formulation,
                "baseline_scope": (
                    "optimizer and independent validator only"
                    if baseline == "proposed_hybrid"
                    else baseline
                ),
                "objective_weights": final_result["problem"].objective_weights.model_dump(
                    mode="json"
                ),
            },
            error_message=final_result["explanation"],
        )

    def _candidate(
        self,
        problem: SchedulingProblemSnapshot,
        baseline: BaselineName,
        time_limit_seconds: float,
    ) -> dict[str, Any]:
        heuristic_name: HeuristicName | None
        if baseline == "fcfs":
            heuristic_name = "fcfs"
        elif baseline == "earliest_deadline_first":
            heuristic_name = "earliest_deadline_first"
        elif baseline == "greedy_skill_based":
            heuristic_name = "greedy_skill_based"
        else:
            heuristic_name = None
        if heuristic_name is not None:
            started_ns = time.perf_counter_ns()
            heuristic = solve_heuristic(problem, heuristic_name)
            assignments = list(heuristic.assignments)
            validation = validate_schedule(problem, assignments)
            wall_time_ms = (time.perf_counter_ns() - started_ns) // 1_000_000
            explanation = heuristic.explanation
            if not validation.valid and explanation is None:
                explanation = "Independent validation failed: " + "; ".join(
                    issue.message for issue in validation.issues
                )
            return {
                "problem": problem,
                "solver_status": "HEURISTIC_FEASIBLE" if validation.valid else "HEURISTIC_INVALID",
                "solver_name": heuristic_name,
                "solver_version": "evaluation-baselines-v1",
                "solver_wall_time_ms": wall_time_ms,
                "assignments": assignments,
                "validation": validation,
                "candidate_generated": bool(assignments) or not problem.tasks,
                "explanation": explanation,
            }

        optimized_problem = problem
        if baseline == "without_workload_balancing":
            optimized_problem = ablate_objective_component(problem, "workload")
        elif baseline == "without_skill_compatibility":
            optimized_problem = ablate_objective_component(problem, "skill_compatibility")
        elif baseline == "without_stability_extension":
            optimized_problem = ablate_objective_component(problem, "stability")
        solver_result: SolverResult = self.optimizer.solve(
            optimized_problem,
            time_limit_seconds,
        )
        candidate_generated = solver_result.status in {"OPTIMAL", "FEASIBLE"}
        validation = (
            validate_schedule(optimized_problem, list(solver_result.assignments))
            if candidate_generated
            else None
        )
        explanation = solver_result.explanation
        if validation is not None and not validation.valid and explanation is None:
            explanation = "Independent validation failed: " + "; ".join(
                issue.message for issue in validation.issues
            )
        return {
            "problem": optimized_problem,
            "solver_status": solver_result.status,
            "solver_name": solver_result.solver_name,
            "solver_version": solver_result.solver_version,
            "solver_wall_time_ms": solver_result.wall_time_ms,
            "assignments": list(solver_result.assignments),
            "validation": validation,
            "candidate_generated": candidate_generated,
            "explanation": explanation,
        }

    @staticmethod
    def _configure_problem(
        problem: SchedulingProblemSnapshot,
        request: ExperimentRunRequest,
        baseline: BaselineName,
        replanning: bool,
    ) -> SchedulingProblemSnapshot:
        penalty = (
            request.reassignment_penalty_weight
            if replanning
            and baseline
            not in {
                "without_stability_extension",
                "fcfs",
                "earliest_deadline_first",
                "greedy_skill_based",
            }
            else Decimal(0)
        )
        formulation = (
            "paper_eq20_v1_with_reassignment_penalty_v1" if penalty > 0 else "paper_eq20_v1"
        )
        return problem.model_copy(
            update={
                "objective_weights": request.objective_weights,
                "reassignment_penalty_weight": penalty,
                "objective_formulation": formulation,
            }
        )

    @staticmethod
    def _metric_unit(name: str) -> str:
        return {
            "schedule_feasibility_rate": "percent",
            "workload_imbalance_deviation": "hours",
            "portfolio_tardiness_ratio": "ratio",
            "reassignment_nervousness": "proportion",
            "replanning_latency": "milliseconds",
        }[name]

    @staticmethod
    def _assignments_dump(assignments: list[SolverAssignment]) -> list[dict[str, Any]]:
        return [
            {
                "task_id": str(item.task_id),
                "worker_id": str(item.worker_id),
                "start_seconds": item.start_seconds,
                "end_seconds": item.end_seconds,
            }
            for item in assignments
        ]

    @staticmethod
    def _dataset_fingerprint(instances: list[EvaluationInstance]) -> str:
        def scheduling_data(problem: SchedulingProblemSnapshot) -> dict[str, Any]:
            payload = problem.model_dump(mode="json")
            for key in (
                "objective_weights",
                "reassignment_penalty_weight",
                "objective_formulation",
            ):
                payload.pop(key, None)
            return payload

        payload = [
            {
                "instance_id": item.instance_id,
                "scenario": item.scenario,
                "problem": scheduling_data(item.problem),
                "replanning_problem": (
                    scheduling_data(item.replanning_problem)
                    if item.replanning_problem is not None
                    else None
                ),
            }
            for item in instances
        ]
        serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    @staticmethod
    def _summary_map(
        summaries: list[MetricSummary],
    ) -> dict[tuple[str, str], MetricSummary]:
        return {(item.baseline, item.metric_name): item for item in summaries}

    @classmethod
    def _summaries(
        cls,
        experiment_id: UUID,
        trials: list[ExperimentTrial],
        seed: int,
    ) -> list[MetricSummary]:
        del experiment_id
        grouped: dict[tuple[str, str], list[tuple[MetricResult, str]]] = defaultdict(list)
        for trial in trials:
            for metric_name, raw in trial.metrics.items():
                grouped[(trial.baseline, metric_name)].append(
                    (MetricResult.model_validate(raw), trial.instance_id)
                )
        return [
            summarize_metric(
                baseline,
                metric_name,
                [entry[0] for entry in values],
                seed=seed,
                cluster_ids=[entry[1] for entry in values],
            )
            for (baseline, metric_name), values in sorted(grouped.items())
        ]

    @staticmethod
    def _paired_values(
        reference_trials: list[ExperimentTrial],
        candidate_trials: list[ExperimentTrial],
        baseline_a: str,
        baseline_b: str,
        metric_name: str,
    ) -> tuple[list[float], list[float]]:
        def keyed(
            trials: list[ExperimentTrial],
            baseline: str,
        ) -> dict[tuple[str, str], float]:
            grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
            for trial in trials:
                if trial.baseline != baseline:
                    continue
                result = trial.metrics.get(metric_name)
                if result and result.get("status") == "computed":
                    key = (trial.instance_id, trial.scenario)
                    grouped[key].append(result)
            values: dict[tuple[str, str], float] = {}
            for key, results in grouped.items():
                if metric_name == "schedule_feasibility_rate" and all(
                    result.get("numerator") is not None and result.get("denominator") is not None
                    for result in results
                ):
                    numerator = sum(result["numerator"] for result in results)
                    denominator = sum(result["denominator"] for result in results)
                    values[key] = 100.0 * numerator / denominator
                else:
                    values[key] = sum(float(result["value"]) for result in results) / len(results)
            return values

        reference = keyed(reference_trials, baseline_a)
        candidate = keyed(candidate_trials, baseline_b)
        common = sorted(reference.keys() & candidate.keys())
        return [reference[key] for key in common], [candidate[key] for key in common]

    @staticmethod
    def _read(experiment: Experiment, trials: list[ExperimentTrial]) -> ExperimentRead:
        metrics = [
            {
                "metric_name": item.metric_name,
                "metric_value": float(item.metric_value),
                "metric_unit": item.metric_unit,
            }
            for item in experiment.metrics
        ]
        return ExperimentRead(
            id=experiment.id,
            experiment_name=experiment.experiment_name,
            model_provider=experiment.model_provider,
            model_name=experiment.model_name,
            objective_formulation=experiment.objective_formulation,
            dataset_name=experiment.dataset_name,
            configuration=experiment.configuration,
            seed=experiment.seed,
            status=experiment.status,
            started_at=experiment.started_at,
            completed_at=experiment.completed_at,
            metrics=metrics,
            trials=[ExperimentTrialRead.model_validate(item) for item in trials],
            schedule_sources=[
                {
                    "schedule_id": item.schedule_id,
                    "input_snapshot_sha256": item.input_snapshot_sha256,
                    "result_payload_sha256": item.result_payload_sha256,
                    "schedule_status_at_experiment_start": (
                        item.schedule_status_at_experiment_start
                    ),
                    "objective_formulation": item.objective_formulation,
                    "objective_weights": item.objective_weights,
                    "solver_configuration": item.solver_configuration,
                    "solver_status": item.solver_status,
                }
                for item in experiment.schedule_sources
            ],
        )

    @staticmethod
    def _render_charts(
        summaries: list[dict[str, Any]],
        trials: list[ExperimentTrialRead],
    ) -> dict[str, bytes]:
        try:
            import plotly.graph_objects as go
        except ImportError as exc:
            raise RuntimeError("Plotly is required for PNG chart export.") from exc

        charts: dict[str, bytes] = {}
        for metric_name in METRIC_NAMES:
            values = [item for item in summaries if item["metric_name"] == metric_name]
            if not values:
                continue
            figure = go.Figure(
                data=[
                    go.Bar(
                        x=[item["baseline"] for item in values],
                        y=[item["mean"] for item in values],
                        error_y={
                            "type": "data",
                            "symmetric": False,
                            "array": [
                                (
                                    item["confidence_interval"][1] - item["mean"]
                                    if item["confidence_interval"] is not None
                                    and item["mean"] is not None
                                    else 0
                                )
                                for item in values
                            ],
                            "arrayminus": [
                                (
                                    item["mean"] - item["confidence_interval"][0]
                                    if item["confidence_interval"] is not None
                                    and item["mean"] is not None
                                    else 0
                                )
                                for item in values
                            ],
                        },
                    )
                ]
            )
            figure.update_layout(
                title=f"{metric_name} comparison",
                xaxis_title="Baseline",
                yaxis_title=values[0]["unit"],
                template="plotly_white",
            )
            charts[f"{metric_name}.png"] = figure.to_image(format="png")

        workload_by_baseline: dict[str, list[float]] = defaultdict(list)
        for trial in trials:
            payload = trial.result_payload or {}
            replan = payload.get("replanning")
            validation = (
                replan.get("validation")
                if isinstance(replan, dict)
                else (payload.get("initial") or {}).get("validation")
            )
            if not isinstance(validation, dict):
                continue
            for worker in validation.get("worker_workloads", []):
                workload_by_baseline[trial.baseline].append(
                    float(worker["workload_seconds"]) / 3600
                )
        if workload_by_baseline:
            figure = go.Figure()
            for baseline, workloads in sorted(workload_by_baseline.items()):
                figure.add_trace(
                    go.Box(
                        name=baseline,
                        y=workloads,
                        boxpoints="outliers",
                    )
                )
            figure.update_layout(
                title="Worker workload distribution",
                xaxis_title="Baseline",
                yaxis_title="Workload (hours)",
                template="plotly_white",
            )
            charts["workload_distribution.png"] = figure.to_image(format="png")
        return charts


experiment_service = ExperimentService()
