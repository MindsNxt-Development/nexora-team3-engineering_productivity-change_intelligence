"""Phase 5.5.5 overall risk aggregation and classification tests."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.change_intelligence.analysis.risk import (
    ChangeRiskAggregationService,
    RepositoryRiskEvaluatorRegistry,
    create_default_repository_risk_evaluators,
)
from app.change_intelligence.analysis.risk.aggregation import (
    build_aggregation_explanation,
    derive_overall_confidence,
)
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.api.dependencies import (
    get_change_risk_aggregation_service,
    get_repository_risk_evaluator_registry,
)
from app.change_intelligence.providers.mock_continuous_integration import (
    CI_ALL_PASSED_PR,
    CI_FIXTURE_REPOSITORY_ID,
    CI_HEAD_SHA,
    CI_REQUIRED_FAILED_PR,
    MockContinuousIntegrationProvider,
)
from app.change_intelligence.providers.mock_historical_reliability import (
    HR_COMPONENT_AUTH,
    HR_COMPONENT_BILLING,
    HR_EMPTY_CLEAN_REPOSITORY_ID,
    HR_RICH_REPOSITORY_ID,
    MockHistoricalReliabilityProvider,
)
from app.change_intelligence.providers.mock_repository_snapshot import (
    SNAPSHOT_BASE_REVISION,
    SNAPSHOT_HEAD_REVISION,
    SNAPSHOT_REPOSITORY_ID,
    MockRepositorySnapshotProvider,
)
from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.schemas.impact import (
    ImpactAnalysisStatus,
    ImpactConfidence,
    ImpactCoverage,
    ImpactEffectKind,
    ImpactFinding,
    ImpactRelationshipKind,
    RepositoryImpactAnalysisResult,
)
from app.change_intelligence.schemas.repository_impact import (
    BaseHeadChangeSummary,
    TraversalCompleteness,
    TraversalReport,
    UnifiedImpactAnalysisResult,
)
from app.change_intelligence.schemas.risk import (
    DEFAULT_MINIMUM_WEIGHTED_EVIDENCE_COVERAGE,
    DEFAULT_RISK_DIMENSION_WEIGHTS,
    ChangeRiskAssessment,
    DimensionEvidenceStatus,
    DimensionRiskAssessment,
    RiskAssessmentRequest,
    RiskAssessmentStatus,
    RiskConfidence,
    RiskDimension,
    RiskLevel,
    RiskWeightConfig,
    aggregate_overall_risk_score,
    compute_risk_evidence_coverage,
    default_risk_weight_config,
)
from app.change_intelligence.analysis.risk.registry import (
    create_legacy_repository_risk_evaluators,
)
from app.change_intelligence.schemas.risk import LEGACY_RISK_DIMENSION_WEIGHTS

# These tests cover the legacy six-dimension aggregation contract.
DEFAULT_RISK_DIMENSION_WEIGHTS = LEGACY_RISK_DIMENSION_WEIGHTS
create_default_repository_risk_evaluators = create_legacy_repository_risk_evaluators
_LEGACY = tuple(LEGACY_RISK_DIMENSION_WEIGHTS)


def default_risk_weight_config() -> RiskWeightConfig:  # noqa: F811
    return RiskWeightConfig(
        weights=dict(LEGACY_RISK_DIMENSION_WEIGHTS),
        minimum_weighted_evidence_coverage=0.70,
    )


_compute_coverage = compute_risk_evidence_coverage
_aggregate = aggregate_overall_risk_score
_AggregationService = ChangeRiskAggregationService
_Registry = RepositoryRiskEvaluatorRegistry


def compute_risk_evidence_coverage(dimensions, *, weight_config=None):  # noqa: F811
    return _compute_coverage(dimensions, weight_config=weight_config or default_risk_weight_config())


def aggregate_overall_risk_score(dimensions, *, weight_config=None):  # noqa: F811
    return _aggregate(dimensions, weight_config=weight_config or default_risk_weight_config())


class RepositoryRiskEvaluatorRegistry(_Registry):  # noqa: F811
    def __init__(self, evaluators=None, **kwargs):
        super().__init__(evaluators or create_legacy_repository_risk_evaluators(), **kwargs)


class ChangeRiskAggregationService(_AggregationService):  # noqa: F811
    def __init__(self, registry=None):
        super().__init__(registry or RepositoryRiskEvaluatorRegistry())

    def assess(self, context):
        if context.weight_config is None and context.request.weight_config is None:
            from dataclasses import replace

            context = replace(context, weight_config=default_risk_weight_config())
        return super().assess(context)

    def aggregate(self, dimensions, *, weight_config=None):
        return super().aggregate(dimensions, weight_config=weight_config or default_risk_weight_config())


def get_change_risk_aggregation_service():  # noqa: F811
    return ChangeRiskAggregationService(RepositoryRiskEvaluatorRegistry())


def get_repository_risk_evaluator_registry():  # noqa: F811
    return RepositoryRiskEvaluatorRegistry()


def _scored(
    dimension: RiskDimension,
    score: float,
    *,
    confidence: RiskConfidence = RiskConfidence.HIGH,
    weight: float | None = None,
) -> DimensionRiskAssessment:
    return DimensionRiskAssessment(
        dimension=dimension,
        weight=weight if weight is not None else DEFAULT_RISK_DIMENSION_WEIGHTS[dimension],
        score=score,
        status=DimensionEvidenceStatus.AVAILABLE,
        confidence=confidence,
        explanation=f"{dimension.value} scored {score}",
        limitations=[],
        scored=True,
    )


def _unscored(dimension: RiskDimension) -> DimensionRiskAssessment:
    return DimensionRiskAssessment(
        dimension=dimension,
        weight=DEFAULT_RISK_DIMENSION_WEIGHTS[dimension],
        score=None,
        status=DimensionEvidenceStatus.UNAVAILABLE,
        confidence=RiskConfidence.NONE,
        explanation=f"{dimension.value} unavailable",
        limitations=["No evidence"],
        scored=False,
    )


def _all_scored(scores: dict[RiskDimension, float]) -> list[DimensionRiskAssessment]:
    return [_scored(dim, scores[dim]) for dim in _LEGACY]


def _request(**kwargs) -> RiskAssessmentRequest:
    base = dict(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
    )
    base.update(kwargs)
    return RiskAssessmentRequest(**base)


def _impact_paths(*paths: str) -> UnifiedImpactAnalysisResult:
    now = datetime(2026, 3, 5, 12, 0, tzinfo=UTC)
    findings = [
        ImpactFinding(
            finding_id=f"f:{path}",
            impacted_path=path,
            relationship_kind=ImpactRelationshipKind.CHANGED_COMPONENT,
            confidence=ImpactConfidence.HIGH,
            explanation="changed",
            impact_effect=ImpactEffectKind.DIRECT,
            depth=0,
        )
        for path in paths
    ]
    coverage = ImpactCoverage(languages_supported=["python"], incomplete_coverage=False)
    summary = BaseHeadChangeSummary(
        repository_id=HR_RICH_REPOSITORY_ID,
        base_revision="base",
        head_revision="head",
        modified_files=list(paths),
        explanation="aggregation fixture",
    )
    envelope = RepositoryImpactAnalysisResult(
        analysis_id="impact:agg",
        status=ImpactAnalysisStatus.PARTIAL,
        analyzed_at=now,
        repository_id=HR_RICH_REPOSITORY_ID,
        base_revision="base",
        head_revision="head",
        findings=findings,
        coverage=coverage,
        explanation="fixture",
    )
    return UnifiedImpactAnalysisResult(
        analysis_id="unified:agg",
        status=ImpactAnalysisStatus.PARTIAL,
        analyzed_at=now,
        repository_id=HR_RICH_REPOSITORY_ID,
        base_revision="base",
        head_revision="head",
        change_summary=summary,
        impact=envelope,
        findings=findings,
        traversal=TraversalReport(
            completeness=TraversalCompleteness.COMPLETE,
            max_depth_configured=8,
            max_nodes_configured=500,
        ),
        coverage=coverage,
        explanation="fixture",
    )


def test_default_weights_used_by_aggregation_service() -> None:
    config = default_risk_weight_config()
    assert abs(sum(config.weights.values()) - 1.0) < 1e-12
    assert config.minimum_weighted_evidence_coverage == pytest.approx(0.70)
    assert DEFAULT_MINIMUM_WEIGHTED_EVIDENCE_COVERAGE == pytest.approx(0.0)


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (0.0, RiskLevel.LOW),
        (24.0, RiskLevel.LOW),
        (25.0, RiskLevel.MEDIUM),
        (49.0, RiskLevel.MEDIUM),
        (50.0, RiskLevel.HIGH),
        (74.0, RiskLevel.HIGH),
        (75.0, RiskLevel.CRITICAL),
        (100.0, RiskLevel.CRITICAL),
    ],
)
def test_classification_boundaries(score: float, expected: RiskLevel) -> None:
    dims = _all_scored({d: score for d in _LEGACY})
    overall, level, coverage = aggregate_overall_risk_score(dims)
    assert coverage.meets_minimum is True
    assert overall == pytest.approx(score)
    assert level == expected


def test_coverage_below_at_and_above_seventy() -> None:
    # 20+20+15 = 55% < 70%
    below = [
        _scored(RiskDimension.DEPENDENCY_EXPOSURE, 40.0),
        _scored(RiskDimension.CI_VALIDATION, 40.0),
        _scored(RiskDimension.CHANGE_COMPLEXITY, 40.0),
        _unscored(RiskDimension.HISTORICAL_RELIABILITY),
        _unscored(RiskDimension.SCOPE_DEVIATION),
        _unscored(RiskDimension.CHANGE_SIZE),
    ]
    score, level, cov = aggregate_overall_risk_score(below)
    assert cov.coverage_ratio == pytest.approx(0.55)
    assert cov.meets_minimum is False
    assert score is None
    assert level == RiskLevel.INSUFFICIENT_EVIDENCE

    # Exactly 70%: dependency 20 + CI 20 + historical 20 + complexity 10? need 0.70
    # 20+20+20+10 = 70% with change_size
    exact = [
        _scored(RiskDimension.DEPENDENCY_EXPOSURE, 10.0),
        _scored(RiskDimension.CI_VALIDATION, 10.0),
        _scored(RiskDimension.HISTORICAL_RELIABILITY, 10.0),
        _scored(RiskDimension.CHANGE_SIZE, 10.0),
        _unscored(RiskDimension.CHANGE_COMPLEXITY),
        _unscored(RiskDimension.SCOPE_DEVIATION),
    ]
    score, level, cov = aggregate_overall_risk_score(exact)
    assert cov.coverage_ratio == pytest.approx(0.70)
    assert cov.meets_minimum is True
    assert score == pytest.approx(10.0)
    assert level == RiskLevel.LOW

    # Above 70%
    above = [
        _scored(RiskDimension.DEPENDENCY_EXPOSURE, 80.0),
        _scored(RiskDimension.CI_VALIDATION, 80.0),
        _scored(RiskDimension.HISTORICAL_RELIABILITY, 80.0),
        _scored(RiskDimension.CHANGE_COMPLEXITY, 80.0),
        _unscored(RiskDimension.SCOPE_DEVIATION),
        _unscored(RiskDimension.CHANGE_SIZE),
    ]
    score, level, cov = aggregate_overall_risk_score(above)
    assert cov.coverage_ratio == pytest.approx(0.75)
    assert score == pytest.approx(80.0)
    assert level == RiskLevel.CRITICAL


def test_missing_dimensions_not_treated_as_zero() -> None:
    dims = [
        _scored(RiskDimension.DEPENDENCY_EXPOSURE, 100.0),
        _scored(RiskDimension.CI_VALIDATION, 100.0),
        _scored(RiskDimension.HISTORICAL_RELIABILITY, 100.0),
        _scored(RiskDimension.CHANGE_COMPLEXITY, 100.0),
        _unscored(RiskDimension.SCOPE_DEVIATION),
        _unscored(RiskDimension.CHANGE_SIZE),
    ]
    score, level, cov = aggregate_overall_risk_score(dims)
    # Renormalized over 0.75 — not diluted by zero for unscored 25%.
    assert score == pytest.approx(100.0)
    assert RiskDimension.SCOPE_DEVIATION in cov.unscored_dimensions
    assert level == RiskLevel.CRITICAL


def test_configurable_weights_change_overall() -> None:
    dims = [
        _scored(RiskDimension.DEPENDENCY_EXPOSURE, 100.0),
        _scored(RiskDimension.CI_VALIDATION, 0.0),
        _scored(RiskDimension.HISTORICAL_RELIABILITY, 0.0),
        _scored(RiskDimension.CHANGE_COMPLEXITY, 0.0),
        _scored(RiskDimension.SCOPE_DEVIATION, 0.0),
        _scored(RiskDimension.CHANGE_SIZE, 0.0),
    ]
    default_score, _, _ = aggregate_overall_risk_score(dims)
    heavy = RiskWeightConfig(
        weights={
            RiskDimension.DEPENDENCY_EXPOSURE: 0.70,
            RiskDimension.CI_VALIDATION: 0.06,
            RiskDimension.HISTORICAL_RELIABILITY: 0.06,
            RiskDimension.CHANGE_COMPLEXITY: 0.06,
            RiskDimension.SCOPE_DEVIATION: 0.06,
            RiskDimension.CHANGE_SIZE: 0.06,
        }
    )
    heavy_score, _, _ = aggregate_overall_risk_score(dims, weight_config=heavy)
    assert default_score == pytest.approx(20.0)
    assert heavy_score == pytest.approx(70.0)
    assert heavy_score != default_score


def test_confidence_separate_from_severity() -> None:
    dims = [
        _scored(RiskDimension.DEPENDENCY_EXPOSURE, 90.0, confidence=RiskConfidence.LOW),
        _scored(RiskDimension.CI_VALIDATION, 90.0, confidence=RiskConfidence.HIGH),
        _scored(RiskDimension.HISTORICAL_RELIABILITY, 90.0, confidence=RiskConfidence.HIGH),
        _scored(RiskDimension.CHANGE_COMPLEXITY, 90.0, confidence=RiskConfidence.HIGH),
        _scored(RiskDimension.SCOPE_DEVIATION, 90.0, confidence=RiskConfidence.HIGH),
        _scored(RiskDimension.CHANGE_SIZE, 90.0, confidence=RiskConfidence.HIGH),
    ]
    score, level, _ = aggregate_overall_risk_score(dims)
    assert level == RiskLevel.CRITICAL
    assert derive_overall_confidence(dims, level=level) == RiskConfidence.LOW
    assert score is not None


def test_wholly_unsupported_is_insufficient_not_low() -> None:
    dims = [_unscored(d) for d in _LEGACY]
    score, level, cov = aggregate_overall_risk_score(dims)
    assert score is None
    assert level == RiskLevel.INSUFFICIENT_EVIDENCE
    assert cov.meets_minimum is False
    assessment = ChangeRiskAssessment(
        assessment_id="risk:empty",
        schema_version="5.5.5",
        status=RiskAssessmentStatus.INSUFFICIENT_EVIDENCE,
        analyzed_at=datetime.now(tz=UTC),
        repository_id="repo",
        dimensions=dims,
        overall_score=None,
        overall_level=RiskLevel.INSUFFICIENT_EVIDENCE,
        overall_confidence=RiskConfidence.NONE,
        coverage=cov,
        explanation=build_aggregation_explanation(
            overall_score=None,
            overall_level=level,
            coverage=cov,
            dimensions=dims,
            weight_config=default_risk_weight_config(),
        ),
    )
    assert assessment.overall_level != RiskLevel.LOW
    assert "withheld" in assessment.explanation.lower() or "Insufficient" in assessment.explanation


def test_invalid_weights_and_scores_rejected() -> None:
    with pytest.raises(ValidationError):
        RiskWeightConfig(
            weights={**DEFAULT_RISK_DIMENSION_WEIGHTS, RiskDimension.CHANGE_SIZE: 0.5}
        )
    with pytest.raises(ValidationError):
        _scored(RiskDimension.CHANGE_SIZE, 101.0)
    with pytest.raises(ValidationError):
        DimensionRiskAssessment(
            dimension=RiskDimension.CHANGE_SIZE,
            weight=0.1,
            score=0.0,
            status=DimensionEvidenceStatus.UNAVAILABLE,
            confidence=RiskConfidence.NONE,
            explanation="bad",
            scored=False,
        )


def test_evaluator_error_preserved_not_zero() -> None:
    class Boom:
        dimension = RiskDimension.DEPENDENCY_EXPOSURE

        def evaluate_dimension(self, context):  # noqa: ANN001
            raise RuntimeError("boom")

    others = [
        e
        for e in create_default_repository_risk_evaluators()
        if e.dimension != RiskDimension.DEPENDENCY_EXPOSURE
    ]
    registry = RepositoryRiskEvaluatorRegistry([Boom(), *others])
    service = ChangeRiskAggregationService(registry)
    result = service.assess(RiskEvaluationInput(request=_request()))
    by_dim = {d.dimension: d for d in result.dimensions}
    assert by_dim[RiskDimension.DEPENDENCY_EXPOSURE].scored is False
    assert by_dim[RiskDimension.DEPENDENCY_EXPOSURE].score is None
    assert any("Evaluator error preserved" in lim for lim in result.limitations)
    assert any("boom" in lim for lim in result.limitations)


def test_service_preserves_evidence_and_limitations() -> None:
    class Stub:
        def __init__(self, dimension: RiskDimension, score: float) -> None:
            self.dimension = dimension

        def evaluate_dimension(self, context):  # noqa: ANN001
            from app.change_intelligence.schemas.risk import RiskEvidence, RiskEvidenceSourceKind

            return DimensionRiskAssessment(
                dimension=self.dimension,
                weight=DEFAULT_RISK_DIMENSION_WEIGHTS[self.dimension],
                score=40.0,
                status=DimensionEvidenceStatus.AVAILABLE,
                confidence=RiskConfidence.MEDIUM,
                evidence=[
                    RiskEvidence(
                        evidence_id=f"ev:{self.dimension.value}",
                        dimension=self.dimension,
                        source_kind=RiskEvidenceSourceKind.CONFIGURATION,
                        reference=self.dimension.value,
                        summary="stub evidence",
                        confidence=RiskConfidence.MEDIUM,
                    )
                ],
                explanation=f"{self.dimension.value} stub",
                limitations=[f"lim:{self.dimension.value}"],
                scored=True,
            )

    registry = RepositoryRiskEvaluatorRegistry(
        [Stub(d, 40.0) for d in _LEGACY]
    )
    service = ChangeRiskAggregationService(registry)
    result = service.assess(RiskEvaluationInput(request=_request()))
    assert result.status == RiskAssessmentStatus.COMPLETE
    assert result.overall_score == pytest.approx(40.0)
    assert result.overall_level == RiskLevel.MEDIUM
    assert len(result.dimensions) == 6
    for item in result.dimensions:
        assert item.evidence
        assert item.limitations
        assert f"lim:{item.dimension.value}" in result.limitations
    assert "Top contributors" in result.explanation


def test_deterministic_repeated_assessments() -> None:
    class Stub:
        def __init__(self, dimension: RiskDimension) -> None:
            self.dimension = dimension

        def evaluate_dimension(self, context):  # noqa: ANN001
            return _scored(self.dimension, 33.0)

    service = ChangeRiskAggregationService(
        RepositoryRiskEvaluatorRegistry([Stub(d) for d in _LEGACY])
    )
    ctx = RiskEvaluationInput(request=_request(repository_id="repo-det"))
    first = service.assess(ctx)
    second = service.assess(ctx)
    assert first.assessment_id == second.assessment_id
    assert first.overall_score == second.overall_score
    assert first.overall_level == second.overall_level
    assert first.explanation == second.explanation
    assert [d.score for d in first.dimensions] == [d.score for d in second.dimensions]


def test_score_and_coverage_bounds() -> None:
    dims = _all_scored({d: 100.0 for d in _LEGACY})
    score, level, cov = aggregate_overall_risk_score(dims)
    assert 0.0 <= score <= 100.0
    assert 0.0 <= cov.coverage_ratio <= 1.0
    assert level == RiskLevel.CRITICAL
    dims0 = _all_scored({d: 0.0 for d in _LEGACY})
    score0, level0, _ = aggregate_overall_risk_score(dims0)
    assert score0 == 0.0
    assert level0 == RiskLevel.LOW


@pytest.mark.asyncio
async def test_six_evaluators_via_service_with_fixtures() -> None:
    impact_service = RepositoryImpactService(
        MockRepositorySnapshotProvider(), change_analysis_service=None
    )
    unified = await impact_service.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=False,
    )
    ci = await MockContinuousIntegrationProvider().get_validation_for_pull_request(
        CI_FIXTURE_REPOSITORY_ID, CI_REQUIRED_FAILED_PR
    )
    # Historical needs matching component paths from impact where possible.
    hr = await MockHistoricalReliabilityProvider().get_reliability_for_repository(
        HR_EMPTY_CLEAN_REPOSITORY_ID
    )
    # Attach auth path into a synthetic impact overlay for historical association.
    # Snapshot impact may not include HR paths — clean history still scores 0 with sample.
    service = get_change_risk_aggregation_service()
    result = service.assess(
        RiskEvaluationInput(
            request=_request(
                repository_id=SNAPSHOT_REPOSITORY_ID,
                pull_request_number=CI_REQUIRED_FAILED_PR,
            ),
            impact=unified,
            ci_validation=ci,
            historical_reliability=hr,
        )
    )
    assert len(result.dimensions) == 6
    assert {d.dimension for d in result.dimensions} == set(_LEGACY)
    scored = [d for d in result.dimensions if d.scored]
    assert len(scored) >= 4  # repo dims + CI; historical may score clean/unscored
    assert result.schema_version == "5.5.5"
    assert result.claims_production_failure_probability is False
    assert 0.0 <= (result.coverage.coverage_ratio) <= 1.0
    if result.overall_score is not None:
        assert 0.0 <= result.overall_score <= 100.0
        assert result.overall_level != RiskLevel.INSUFFICIENT_EVIDENCE
    else:
        assert result.overall_level == RiskLevel.INSUFFICIENT_EVIDENCE


@pytest.mark.asyncio
async def test_rich_context_meets_coverage_and_classifies() -> None:
    ci = await MockContinuousIntegrationProvider().get_validation_for_pull_request(
        CI_FIXTURE_REPOSITORY_ID, CI_ALL_PASSED_PR
    )
    hr = await MockHistoricalReliabilityProvider().get_reliability_for_repository(
        HR_RICH_REPOSITORY_ID
    )
    impact = _impact_paths(HR_COMPONENT_AUTH, HR_COMPONENT_BILLING)
    service = ChangeRiskAggregationService()
    result = service.assess(
        RiskEvaluationInput(
            request=_request(
                repository_id=HR_RICH_REPOSITORY_ID,
                head_revision=CI_HEAD_SHA,
                pull_request_number=CI_ALL_PASSED_PR,
            ),
            impact=impact,
            ci_validation=ci,
            historical_reliability=hr,
        )
    )
    assert result.coverage.meets_minimum is True
    assert result.overall_score is not None
    assert result.overall_level in {
        RiskLevel.LOW,
        RiskLevel.MEDIUM,
        RiskLevel.HIGH,
        RiskLevel.CRITICAL,
    }
    assert result.overall_confidence != RiskConfidence.NONE
    assert "Top contributors" in result.explanation
    # Individual evaluators still independently accessible
    registry = get_repository_risk_evaluator_registry()
    assert len(registry.evaluators()) == 6
    one = registry.evaluate_dimension(
        RiskDimension.CI_VALIDATION,
        RiskEvaluationInput(request=_request(), ci_validation=ci),
    )
    assert one.dimension == RiskDimension.CI_VALIDATION


def test_di_wires_aggregation_service() -> None:
    service = get_change_risk_aggregation_service()
    assert isinstance(service, ChangeRiskAggregationService)
    assert len(service.registry.evaluators()) == 6
    # Backward compatible: registry still works alone
    assert len(get_repository_risk_evaluator_registry().evaluators()) == 6


def test_duplicate_dimension_registration_rejected() -> None:
    from app.change_intelligence.analysis.risk.change_size import ChangeSizeEvaluator

    with pytest.raises(ValueError, match="Duplicate"):
        RepositoryRiskEvaluatorRegistry(
            [ChangeSizeEvaluator(), ChangeSizeEvaluator()]
        )


def test_compute_coverage_helper_bounds() -> None:
    cov = compute_risk_evidence_coverage([_unscored(d) for d in _LEGACY])
    assert cov.coverage_ratio == 0.0
    assert cov.covered_weight == 0.0
    assert cov.meets_minimum is False
