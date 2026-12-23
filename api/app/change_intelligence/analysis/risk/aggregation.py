"""Phase 5.5.5 — overall change risk aggregation and classification.

Invokes the six independent dimension evaluators, computes weighted evidence
coverage, and produces a unified ``ChangeRiskAssessment``. Missing / unscored
dimensions never become zero risk. Insufficient coverage never becomes Low.
"""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha1

from app.change_intelligence.analysis.risk._common import unscored
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.analysis.risk.registry import (
    RepositoryRiskEvaluatorRegistry,
    create_default_repository_risk_evaluators,
)
from app.change_intelligence.analysis.risk.thresholds import (
    default_repository_risk_evaluator_thresholds,
)
from app.change_intelligence.schemas.risk import (
    ChangeRiskAssessment,
    DimensionEvidenceStatus,
    DimensionRiskAssessment,
    RiskAssessmentStatus,
    RiskConfidence,
    RiskDimension,
    RiskEvidenceCoverage,
    RiskLevel,
    RiskWeightConfig,
    aggregate_overall_risk_score,
    default_risk_weight_config,
)

_CONFIDENCE_RANK: dict[RiskConfidence, int] = {
    RiskConfidence.NONE: 0,
    RiskConfidence.LOW: 1,
    RiskConfidence.MEDIUM: 2,
    RiskConfidence.HIGH: 3,
}


def derive_overall_confidence(
    dimensions: list[DimensionRiskAssessment],
    *,
    level: RiskLevel,
) -> RiskConfidence:
    """Overall confidence is the weakest among scored dimensions (deterministic).

    Severity (RiskLevel) stays separate — confidence never upgrades a level.
    """
    if level == RiskLevel.INSUFFICIENT_EVIDENCE:
        return RiskConfidence.NONE
    scored = [item for item in dimensions if item.scored]
    if not scored:
        return RiskConfidence.NONE
    weakest = min(scored, key=lambda item: _CONFIDENCE_RANK[item.confidence])
    return weakest.confidence


def build_aggregation_explanation(
    *,
    overall_score: float | None,
    overall_level: RiskLevel,
    coverage: RiskEvidenceCoverage,
    dimensions: list[DimensionRiskAssessment],
    weight_config: RiskWeightConfig,
) -> str:
    """Explain top contributing dimensions and coverage gaps."""
    by_dim = {item.dimension: item for item in dimensions}
    contributions: list[tuple[float, str, float]] = []
    for dimension in coverage.scored_dimensions:
        item = by_dim[dimension]
        assert item.score is not None
        weight = weight_config.weights[dimension]
        weighted = weight * item.score
        contributions.append((weighted, dimension.value, item.score))
    contributions.sort(key=lambda row: (-row[0], row[1]))

    if overall_level == RiskLevel.INSUFFICIENT_EVIDENCE:
        missing = ", ".join(
            f"{d.value} ({by_dim[d].unscored_reason or 'unscored'})" if d in by_dim else d.value
            for d in coverage.unscored_dimensions
        ) or "none"
        return (
            "Overall score withheld because Scope Validation or Impact Analysis failed. "
            f"Unscored factors: {missing}. "
            "Not a production failure probability."
        )

    top = "; ".join(
        f"{name}={score:.0f} (weighted {weighted:.1f})"
        for weighted, name, score in contributions[:3]
    )
    missing = ", ".join(d.value for d in coverage.unscored_dimensions) or "none"
    policy = ""
    if RiskDimension.BEHAVIOUR_CHANGE in weight_config.weights:
        policy = (
            "Overall = 0.6 × the highest scored factor + 0.4 × the weighted average "
            "of scored factors, with weights renormalised over scored factors. "
        )
    return (
        f"Overall risk score {overall_score:.0f}/100 → {overall_level.value} "
        f"(coverage {coverage.coverage_ratio:.0%}). "
        f"{policy}"
        f"Top contributors: {top or 'none'}. "
        f"Unscored dimensions limiting coverage: {missing}. "
        "Not a production failure probability."
    )


_PLAIN_FACTOR = {
    RiskDimension.BEHAVIOUR_CHANGE: "Existing behaviour of modified code changed",
    RiskDimension.INTERFACE_CHANGE: "A public interface was renamed, removed, or changed",
    RiskDimension.CROSS_TASK_RISK: "The change affects other tasks",
    RiskDimension.BLAST_RADIUS: "Many product-code dependents rely on the changed symbols",
    RiskDimension.SCOPE_DEVIATION: "Part of the change is outside the linked task",
    RiskDimension.VALIDATION: "The change is weakly validated by CI or tests",
    RiskDimension.CHANGE_SIZE: "The production change is large",
    RiskDimension.HISTORICAL_RELIABILITY: "This code has a history of failures",
}


def top_risk_reasons(
    dimensions: list[DimensionRiskAssessment],
    coverage: RiskEvidenceCoverage,
    weight_config: RiskWeightConfig,
) -> list[str]:
    """Plain-language reasons from the three highest weighted contributions."""
    by_dim = {item.dimension: item for item in dimensions}
    ranked: list[tuple[float, RiskDimension]] = []
    for dimension in coverage.scored_dimensions:
        item = by_dim[dimension]
        if item.score is None or item.score <= 0:
            continue
        ranked.append((weight_config.weights[dimension] * item.score, dimension))
    ranked.sort(key=lambda row: (-row[0], row[1].value))
    reasons: list[str] = []
    for _weighted, dimension in ranked[:3]:
        item = by_dim[dimension]
        label = _PLAIN_FACTOR.get(dimension, dimension.value.replace("_", " "))
        detail = ""
        scored_factors = [factor for factor in item.factors if factor.direction == "increases_risk"]
        if scored_factors:
            detail = ": " + _plain_detail(scored_factors[0].summary)
        reasons.append(f"{label}{detail} ({item.score:.0f}/100)")
    return reasons


def _plain_detail(summary: str) -> str:
    import re

    text = summary.split(";")[0]
    text = re.sub(r"\s*\+\d+(?:\.\d+)?(?:\s*points)?", "", text)
    text = re.sub(r"\s*×.*$", "", text)
    return text.strip()


def assessment_id_for(context: RiskEvaluationInput) -> str:
    """Deterministic assessment id from request + evidence presence flags."""
    request = context.request
    digest = sha1(
        "|".join(
            [
                request.repository_id,
                request.base_revision or "",
                request.head_revision or "",
                str(request.pull_request_number or ""),
                request.task_id or "",
                request.impact_analysis_id or "",
                "1" if context.impact is not None else "0",
                "1" if context.ci_validation is not None else "0",
                "1" if context.historical_reliability is not None else "0",
            ]
        ).encode()
    ).hexdigest()[:20]
    return f"risk:{digest}"


class ChangeRiskAggregationService:
    """Orchestrates six dimension evaluators into a unified ChangeRiskAssessment."""

    def __init__(
        self,
        registry: RepositoryRiskEvaluatorRegistry | None = None,
    ) -> None:
        self._registry = registry or RepositoryRiskEvaluatorRegistry(
            create_default_repository_risk_evaluators(),
            thresholds=default_repository_risk_evaluator_thresholds(),
        )

    @property
    def registry(self) -> RepositoryRiskEvaluatorRegistry:
        return self._registry

    def assess(self, context: RiskEvaluationInput) -> ChangeRiskAssessment:
        """Run all evaluators and aggregate into ChangeRiskAssessment."""
        weight_config = context.resolved_weights()
        if context.thresholds is None:
            context = context.with_thresholds(self._registry.thresholds)
        if context.weight_config is None:
            context = RiskEvaluationInput(
                request=context.request,
                impact=context.impact,
                ci_validation=context.ci_validation,
                historical_reliability=context.historical_reliability,
                thresholds=context.thresholds,
                weight_config=weight_config,
                historical_provider_real=context.historical_provider_real,
                other_open_pr_sources=context.other_open_pr_sources,
            )

        dimensions, evaluator_failures = self._evaluate_all_safe(context, weight_config)
        dimensions = self._ensure_all_six(dimensions, weight_config)
        dimensions = [
            item
            if item.scored or item.unscored_reason
            else item.model_copy(update={"unscored_reason": item.explanation})
            for item in dimensions
        ]

        overall_score, overall_level, coverage = aggregate_overall_risk_score(
            dimensions, weight_config=weight_config
        )
        unscored_factors = {
            item.dimension.value: item.unscored_reason or "Unscored"
            for item in dimensions
            if not item.scored
        }
        for item in dimensions:
            if item.scored and item.unscored_reason:
                unscored_factors[f"{item.dimension.value}.ci"] = item.unscored_reason
        overall_confidence = derive_overall_confidence(
            dimensions, level=overall_level
        )

        status = self._resolve_status(
            overall_level=overall_level,
            coverage=coverage,
            evaluator_failures=evaluator_failures,
            dimensions=dimensions,
        )
        limitations = self._collect_limitations(
            dimensions=dimensions,
            coverage=coverage,
            evaluator_failures=evaluator_failures,
        )
        explanation = build_aggregation_explanation(
            overall_score=overall_score,
            overall_level=overall_level,
            coverage=coverage,
            dimensions=dimensions,
            weight_config=weight_config,
        )

        request = context.request
        return ChangeRiskAssessment(
            assessment_id=assessment_id_for(context),
            schema_version="5.5.5",
            status=status,
            analyzed_at=datetime.now(tz=UTC),
            repository_id=request.repository_id,
            base_revision=request.base_revision,
            head_revision=request.head_revision,
            pull_request_number=request.pull_request_number,
            task_id=request.task_id,
            phase4_analysis_id=request.phase4_analysis_id,
            impact_analysis_id=(
                request.impact_analysis_id
                or (context.impact.analysis_id if context.impact else None)
            ),
            weight_config=weight_config,
            dimensions=sorted(dimensions, key=lambda item: item.dimension.value),
            overall_score=overall_score,
            overall_level=overall_level,
            overall_confidence=overall_confidence,
            coverage=coverage,
            explanation=explanation,
            limitations=list(dict.fromkeys(limitations)),
            unscored_factors=unscored_factors,
            top_reasons=top_risk_reasons(dimensions, coverage, weight_config),
            claims_production_failure_probability=False,
        )

    def aggregate(
        self,
        dimensions: list[DimensionRiskAssessment],
        *,
        weight_config: RiskWeightConfig | None = None,
    ) -> tuple[float | None, RiskLevel, RiskEvidenceCoverage]:
        """RiskAggregationContract-compatible pure aggregation helper."""
        return aggregate_overall_risk_score(
            dimensions, weight_config=weight_config or default_risk_weight_config()
        )

    def _evaluate_all_safe(
        self,
        context: RiskEvaluationInput,
        weight_config: RiskWeightConfig,
    ) -> tuple[list[DimensionRiskAssessment], list[str]]:
        results: list[DimensionRiskAssessment] = []
        failures: list[str] = []
        for evaluator in self._registry.evaluators():
            try:
                results.append(evaluator.evaluate_dimension(context))
            except Exception as exc:  # noqa: BLE001 — preserve failure explicitly
                failures.append(f"{evaluator.dimension.value}: {exc}")
                results.append(
                    unscored(
                        dimension=evaluator.dimension,
                        weight=weight_config.weights[evaluator.dimension],
                        status=DimensionEvidenceStatus.UNAVAILABLE,
                        confidence=RiskConfidence.NONE,
                        explanation=(
                            f"Dimension evaluator raised an error and was not scored: "
                            f"{exc}"
                        ),
                        limitations=[
                            f"Evaluator failure for {evaluator.dimension.value}",
                            "Evaluator failure is not treated as zero risk",
                        ],
                        factors=[],
                    )
                )
        return results, failures

    @staticmethod
    def _ensure_all_six(
        dimensions: list[DimensionRiskAssessment],
        weight_config: RiskWeightConfig,
    ) -> list[DimensionRiskAssessment]:
        by_dim = {item.dimension: item for item in dimensions}
        if len(by_dim) != len(dimensions):
            # Duplicate dimensions: keep first occurrence deterministically by sort key.
            ordered = sorted(dimensions, key=lambda item: item.dimension.value)
            by_dim = {}
            for item in ordered:
                by_dim.setdefault(item.dimension, item)
        complete: list[DimensionRiskAssessment] = []
        for dimension in weight_config.weights:
            existing = by_dim.get(dimension)
            if existing is not None:
                # Align weight with active config for aggregation consistency.
                if abs(existing.weight - weight_config.weights[dimension]) > 1e-12:
                    existing = existing.model_copy(
                        update={"weight": weight_config.weights[dimension]}
                    )
                complete.append(existing)
            else:
                complete.append(
                    unscored(
                        dimension=dimension,
                        weight=weight_config.weights[dimension],
                        status=DimensionEvidenceStatus.UNAVAILABLE,
                        confidence=RiskConfidence.NONE,
                        explanation=(
                            f"No evaluator result for {dimension.value}; "
                            "dimension left unscored."
                        ),
                        limitations=[f"Missing evaluator result for {dimension.value}"],
                        unscored_reason=f"Missing evaluator result for {dimension.value}",
                    )
                )
        if RiskDimension.HISTORICAL_RELIABILITY not in weight_config.weights:
            historical = by_dim.get(RiskDimension.HISTORICAL_RELIABILITY)
            if historical is None:
                complete.append(
                    unscored(
                        dimension=RiskDimension.HISTORICAL_RELIABILITY,
                        weight=0.0,
                        status=DimensionEvidenceStatus.UNAVAILABLE,
                        confidence=RiskConfidence.NONE,
                        explanation=(
                            "Historical reliability is excluded from weights and coverage "
                            "because no real historical reliability provider is configured."
                        ),
                        limitations=["Historical reliability: Not configured"],
                        unscored_reason="Not configured",
                    )
                )
        return complete

    @staticmethod
    def _resolve_status(
        *,
        overall_level: RiskLevel,
        coverage: RiskEvidenceCoverage,
        evaluator_failures: list[str],
        dimensions: list[DimensionRiskAssessment],
    ) -> RiskAssessmentStatus:
        if evaluator_failures and not any(item.scored for item in dimensions):
            return RiskAssessmentStatus.FAILED
        if overall_level == RiskLevel.INSUFFICIENT_EVIDENCE:
            return RiskAssessmentStatus.INSUFFICIENT_EVIDENCE
        if coverage.unscored_dimensions or evaluator_failures:
            return RiskAssessmentStatus.PARTIAL
        return RiskAssessmentStatus.COMPLETE

    @staticmethod
    def _collect_limitations(
        *,
        dimensions: list[DimensionRiskAssessment],
        coverage: RiskEvidenceCoverage,
        evaluator_failures: list[str],
    ) -> list[str]:
        limitations: list[str] = [
            "Overall risk is not a production failure probability",
            "Missing or unscored dimensions do not contribute a zero risk score",
        ]
        limitations.extend(coverage.limitations)
        for item in dimensions:
            limitations.extend(item.limitations)
        for failure in evaluator_failures:
            limitations.append(f"Evaluator error preserved: {failure}")
        return limitations


def create_default_change_risk_aggregation_service() -> ChangeRiskAggregationService:
    return ChangeRiskAggregationService()
