from __future__ import annotations

from collections.abc import Sequence
from itertools import product

import numpy as np

from app.schemas.experiments import MetricResult, MetricSummary

BOOTSTRAP_RESAMPLES = 5000


def _computed_value(metric: MetricResult) -> float:
    if metric.value is None:
        raise ValueError("A computed metric result has no numeric value.")
    return metric.value


def _feasibility_counts(metric: MetricResult) -> tuple[int, int]:
    if metric.numerator is None or metric.denominator is None:
        raise ValueError("A feasibility-rate result is missing its pooled counts.")
    return metric.numerator, metric.denominator


def summarize_metric(
    baseline: str,
    metric_name: str,
    results: Sequence[MetricResult],
    seed: int,
    confidence_level: float = 0.95,
    cluster_ids: Sequence[str] | None = None,
) -> MetricSummary:
    if not 0 < confidence_level < 1:
        raise ValueError("confidence_level must be strictly between zero and one.")
    computed_indices = [i for i, item in enumerate(results) if item.status == "computed"]
    computed = [_computed_value(results[i]) for i in computed_indices]
    missing_count = sum(item.status == "missing" for item in results)
    undefined_count = sum(item.status == "undefined" for item in results)
    if not computed:
        return MetricSummary(
            baseline=baseline,
            metric_name=metric_name,
            unit=results[0].unit if results else "",
            status="undefined",
            sample_count=0,
            missing_count=missing_count,
            undefined_count=undefined_count,
            mean=None,
            standard_deviation=None,
            minimum=None,
            maximum=None,
            reason="No computed values are available for this metric.",
        )

    values = np.asarray(computed, dtype=float)
    count_metrics = metric_name == "schedule_feasibility_rate" and all(
        results[index].numerator is not None and results[index].denominator is not None
        for index in computed_indices
    )
    numerator = (
        sum(_feasibility_counts(results[index])[0] for index in computed_indices)
        if count_metrics
        else None
    )
    denominator = (
        sum(_feasibility_counts(results[index])[1] for index in computed_indices)
        if count_metrics
        else None
    )
    mean = (
        100.0 * numerator / denominator
        if count_metrics and numerator is not None and denominator is not None
        else float(np.mean(values))
    )
    standard_deviation = float(np.std(values, ddof=1)) if len(values) > 1 else None
    interval: tuple[float, float] | None = None
    if cluster_ids is not None and len(cluster_ids) != len(results):
        raise ValueError("cluster_ids must align one-to-one with metric results.")
    if len(values) > 1:
        rng = np.random.default_rng(seed)
        if cluster_ids is None:
            samples = rng.choice(values, size=(BOOTSTRAP_RESAMPLES, len(values)), replace=True)
            means = np.mean(samples, axis=1)
            alpha = (1 - confidence_level) / 2
            low, high = np.quantile(means, [alpha, 1 - alpha])
            interval = (float(low), float(high))
        else:
            clusters: dict[str, list[float]] = {}
            for index in computed_indices:
                clusters.setdefault(cluster_ids[index], []).append(_computed_value(results[index]))
            names = list(clusters)
            if len(names) > 1:
                cluster_samples = rng.choice(
                    len(names), size=(BOOTSTRAP_RESAMPLES, len(names)), replace=True
                )
                if count_metrics:
                    cluster_counts: dict[str, tuple[int, int]] = {}
                    for index in computed_indices:
                        key = cluster_ids[index]
                        current = cluster_counts.get(key, (0, 0))
                        local_numerator, local_denominator = _feasibility_counts(results[index])
                        cluster_counts[key] = (
                            current[0] + local_numerator,
                            current[1] + local_denominator,
                        )
                    means = np.asarray(
                        [
                            100.0
                            * sum(cluster_counts[names[int(index)]][0] for index in sample)
                            / sum(cluster_counts[names[int(index)]][1] for index in sample)
                            for sample in cluster_samples
                        ]
                    )
                else:
                    means = np.asarray(
                        [
                            np.mean(
                                [value for index in sample for value in clusters[names[int(index)]]]
                            )
                            for sample in cluster_samples
                        ]
                    )
                alpha = (1 - confidence_level) / 2
                low, high = np.quantile(means, [alpha, 1 - alpha])
                interval = (float(low), float(high))

    return MetricSummary(
        baseline=baseline,
        metric_name=metric_name,
        unit=results[0].unit if results else "",
        status="computed",
        sample_count=len(values),
        missing_count=missing_count,
        undefined_count=undefined_count,
        mean=mean,
        standard_deviation=standard_deviation,
        minimum=float(np.min(values)),
        maximum=float(np.max(values)),
        confidence_level=confidence_level if interval is not None else None,
        confidence_interval=interval,
        numerator=numerator,
        denominator=denominator,
    )


def paired_permutation_comparison(
    baseline_a: str,
    baseline_b: str,
    values_a: Sequence[float],
    values_b: Sequence[float],
    seed: int,
) -> dict[str, object]:
    if len(values_a) != len(values_b):
        raise ValueError("Paired significance testing requires equal-length samples.")
    if len(values_a) < 5:
        return {
            "status": "not_run",
            "reason": "Fewer than five matched pairs; significance testing is not justified.",
            "method": None,
            "sample_count": len(values_a),
        }

    differences = np.asarray(values_a, dtype=float) - np.asarray(values_b, dtype=float)
    nonzero = differences[differences != 0]
    if len(nonzero) == 0:
        p_value = 1.0
    elif len(nonzero) <= 16:
        observed = abs(float(np.mean(differences)))
        # Zero differences do not affect the sign-flip distribution, but remain in
        # the denominator of the observed paired mean.
        full_signs = product((-1.0, 1.0), repeat=len(nonzero))
        denominator = len(differences)
        extreme = sum(
            abs(float(np.sum(nonzero * signs) / denominator)) >= observed - 1e-12
            for signs in full_signs
        )
        p_value = extreme / (2 ** len(nonzero))
    else:
        rng = np.random.default_rng(seed)
        observed = abs(float(np.mean(differences)))
        signs = rng.choice((-1.0, 1.0), size=(20_000, len(differences)))
        null_means = np.abs(np.mean(signs * differences, axis=1))
        p_value = float((np.count_nonzero(null_means >= observed) + 1) / (len(null_means) + 1))

    sample_std = float(np.std(differences, ddof=1))
    effect_size = float(np.mean(differences) / sample_std) if sample_std > 0 else None
    return {
        "status": "computed",
        "method": "two-sided paired sign-flip permutation test",
        "null_hypothesis": f"Mean paired difference ({baseline_a} - {baseline_b}) is zero.",
        "sample_count": len(differences),
        "p_value": p_value,
        "effect_size": {
            "name": "Cohen's dz",
            "value": effect_size,
            "reason": None if effect_size is not None else "Paired differences have zero variance.",
        },
        "assumption": "Matched pairs are independent; sign-flip exchangeability under the null.",
    }
