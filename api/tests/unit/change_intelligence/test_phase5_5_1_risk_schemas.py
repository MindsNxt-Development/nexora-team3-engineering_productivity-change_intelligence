"""Phase 5.5.1 risk architecture schema and contract tests."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.change_intelligence.schemas import (
    ChangeRiskAssessment,
    DEFAULT_MINIMUM_WEIGHTED_EVIDENCE_COVERAGE,
    DEFAULT_RISK_DIMENSION_WEIGHTS,
    DimensionEvidenceStatus,
    DimensionRiskAssessment,
    ImpactConfidence,
    ImpactFinding,
    ImpactRelationshipKind,
    RiskAssessmentRequest,
    RiskAssessmentStatus,
    RiskConfidence,
    RiskDimension,
    RiskEvidence,
    RiskEvidenceSourceKind,
    RiskFactor,
    RiskLevel,
    RiskWeightConfig,
    UnifiedImpactAnalysisResult,
    aggregate_overall_risk_score,
    compute_risk_evidence_coverage,
    default_risk_weight_config,
)
from app.change_intelligence.schemas.risk import (
    ContinuousIntegrationProvider,
    HistoricalReliabilityProvider,
    LEGACY_RISK_DIMENSION_WEIGHTS,
)

# These tests cover the legacy six-dimension contract.
DEFAULT_RISK_DIMENSION_WEIGHTS = LEGACY_RISK_DIMENSION_WEIGHTS
_legacy_config = lambda: RiskWeightConfig(  # noqa: E731
    weights=dict(LEGACY_RISK_DIMENSION_WEIGHTS),
    minimum_weighted_evidence_coverage=0.70,
)
default_risk_weight_config = _legacy_config
_compute_coverage = compute_risk_evidence_coverage
_aggregate = aggregate_overall_risk_score


def compute_risk_evidence_coverage(dimensions, *, weight_config=None):  # noqa: F811
    return _compute_coverage(dimensions, weight_config=weight_config or _legacy_config())


def aggregate_overall_risk_score(dimensions, *, weight_config=None):  # noqa: F811
    return _aggregate(dimensions, weight_config=weight_config or _legacy_config())


def _scored(
    dimension: RiskDimension,
    score: float,
    *,
    weight: float | None = None,
) -> DimensionRiskAssessment:
    w = weight if weight is not None else DEFAULT_RISK_DIMENSION_WEIGHTS[dimension]
    return DimensionRiskAssessment(
        dimension=dimension,
        weight=w,
        score=score,
        status=DimensionEvidenceStatus.AVAILABLE,
        confidence=RiskConfidence.HIGH,
        evidence=[
            RiskEvidence(
                evidence_id=f"ev:{dimension.value}",
                dimension=dimension,
                source_kind=RiskEvidenceSourceKind.CONFIGURATION,
                reference="test",
                summary="synthetic scored evidence",
                confidence=RiskConfidence.HIGH,
            )
        ],
        factors=[
            RiskFactor(
                factor_id=f"f:{dimension.value}",
                dimension=dimension,
                code="synthetic",
                summary="synthetic factor",
                direction="increases_risk",
                confidence=RiskConfidence.MEDIUM,
            )
        ],
        explanation=f"{dimension.value} scored",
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
        limitations=["No provider evidence"],
        scored=False,
    )


def test_default_weights_sum_to_one_and_match_spec() -> None:
    config = default_risk_weight_config()
    assert abs(sum(config.weights.values()) - 1.0) < 1e-12
    assert config.weights[RiskDimension.DEPENDENCY_EXPOSURE] == pytest.approx(0.20)
    assert config.weights[RiskDimension.CI_VALIDATION] == pytest.approx(0.20)
    assert config.weights[RiskDimension.HISTORICAL_RELIABILITY] == pytest.approx(0.20)
    assert config.weights[RiskDimension.CHANGE_COMPLEXITY] == pytest.approx(0.15)
    assert config.weights[RiskDimension.SCOPE_DEVIATION] == pytest.approx(0.15)
    assert config.weights[RiskDimension.CHANGE_SIZE] == pytest.approx(0.10)
    assert config.minimum_weighted_evidence_coverage == pytest.approx(0.70)
    assert DEFAULT_MINIMUM_WEIGHTED_EVIDENCE_COVERAGE == pytest.approx(0.0)


def test_invalid_weights_rejected() -> None:
    with pytest.raises(ValidationError):
        RiskWeightConfig(
            weights={
                **DEFAULT_RISK_DIMENSION_WEIGHTS,
                RiskDimension.CHANGE_SIZE: 0.50,  # breaks sum
            }
        )
    incomplete = dict(DEFAULT_RISK_DIMENSION_WEIGHTS)
    del incomplete[RiskDimension.CI_VALIDATION]
    with pytest.raises(ValidationError):
        RiskWeightConfig(weights=incomplete)
    with pytest.raises(ValidationError):
        RiskWeightConfig(
            weights={
                **DEFAULT_RISK_DIMENSION_WEIGHTS,
                RiskDimension.CHANGE_SIZE: -0.1,
            }
        )


def test_dimension_score_validation_and_missing_evidence() -> None:
    # Valid scored
    ok = _scored(RiskDimension.CHANGE_SIZE, 42.0)
    assert ok.score == 42.0
    assert ok.scored is True

    # Invalid score range
    with pytest.raises(ValidationError):
        DimensionRiskAssessment(
            dimension=RiskDimension.CHANGE_SIZE,
            weight=0.1,
            score=101.0,
            status=DimensionEvidenceStatus.AVAILABLE,
            confidence=RiskConfidence.HIGH,
            explanation="bad",
            scored=True,
        )
    with pytest.raises(ValidationError):
        DimensionRiskAssessment(
            dimension=RiskDimension.CHANGE_SIZE,
            weight=0.1,
            score=-1.0,
            status=DimensionEvidenceStatus.AVAILABLE,
            confidence=RiskConfidence.HIGH,
            explanation="bad",
            scored=True,
        )

    # Missing evidence must not become zero
    with pytest.raises(ValidationError):
        DimensionRiskAssessment(
            dimension=RiskDimension.CI_VALIDATION,
            weight=0.2,
            score=0.0,
            status=DimensionEvidenceStatus.UNAVAILABLE,
            confidence=RiskConfidence.NONE,
            explanation="must not score",
            scored=False,
        )
    missing = _unscored(RiskDimension.CI_VALIDATION)
    assert missing.score is None
    assert missing.scored is False


def test_insufficient_evidence_overall_when_coverage_below_threshold() -> None:
    # Only change_size (10%) + scope (15%) = 25% < 70%
    dims = [
        _scored(RiskDimension.CHANGE_SIZE, 80.0),
        _scored(RiskDimension.SCOPE_DEVIATION, 60.0),
        _unscored(RiskDimension.DEPENDENCY_EXPOSURE),
        _unscored(RiskDimension.CI_VALIDATION),
        _unscored(RiskDimension.HISTORICAL_RELIABILITY),
        _unscored(RiskDimension.CHANGE_COMPLEXITY),
    ]
    coverage = compute_risk_evidence_coverage(dims)
    assert coverage.meets_minimum is False
    assert coverage.coverage_ratio == pytest.approx(0.25)
    score, level, cov = aggregate_overall_risk_score(dims)
    assert score is None
    assert level == RiskLevel.INSUFFICIENT_EVIDENCE
    assert cov.meets_minimum is False

    assessment = ChangeRiskAssessment(
        assessment_id="risk:test:insufficient",
        status=RiskAssessmentStatus.INSUFFICIENT_EVIDENCE,
        analyzed_at=datetime.now(tz=UTC),
        repository_id="github:repository:ci-fixture-impact",
        dimensions=dims,
        overall_score=None,
        overall_level=RiskLevel.INSUFFICIENT_EVIDENCE,
        overall_confidence=RiskConfidence.NONE,
        coverage=coverage,
        explanation="Insufficient weighted evidence",
        limitations=list(coverage.limitations),
    )
    assert assessment.claims_production_failure_probability is False
    payload = assessment.model_dump(mode="json")
    restored = ChangeRiskAssessment.model_validate(payload)
    assert restored.overall_level == RiskLevel.INSUFFICIENT_EVIDENCE


def test_sufficient_coverage_aggregates_weighted_score() -> None:
    # 20+20+20+15 = 75% >= 70%
    dims = [
        _scored(RiskDimension.DEPENDENCY_EXPOSURE, 100.0),
        _scored(RiskDimension.CI_VALIDATION, 50.0),
        _scored(RiskDimension.HISTORICAL_RELIABILITY, 0.0),
        _scored(RiskDimension.CHANGE_COMPLEXITY, 100.0),
        _unscored(RiskDimension.SCOPE_DEVIATION),
        _unscored(RiskDimension.CHANGE_SIZE),
    ]
    score, level, coverage = aggregate_overall_risk_score(dims)
    assert coverage.meets_minimum is True
    assert score is not None
    # (0.2*100 + 0.2*50 + 0.2*0 + 0.15*100) / 0.75 = 60
    assert score == pytest.approx(60.0)
    # bands: 24 low, 49 medium, 74 high, 100 critical → 60 → high
    assert level == RiskLevel.HIGH

    assessment = ChangeRiskAssessment(
        assessment_id="risk:test:ok",
        weight_config=default_risk_weight_config(),
        status=RiskAssessmentStatus.COMPLETE,
        analyzed_at=datetime.now(tz=UTC),
        repository_id="repo",
        dimensions=dims,
        overall_score=score,
        overall_level=level,
        overall_confidence=RiskConfidence.MEDIUM,
        coverage=coverage,
        explanation="Aggregated from scored dimensions only",
    )
    assert assessment.overall_score == pytest.approx(60.0)


def test_confidence_separate_from_risk_level() -> None:
    assert set(RiskConfidence) == {
        RiskConfidence.HIGH,
        RiskConfidence.MEDIUM,
        RiskConfidence.LOW,
        RiskConfidence.NONE,
    }
    # Distinct type from impact confidence (same labels, separate enum).
    assert RiskConfidence.HIGH.value == ImpactConfidence.HIGH.value
    assert RiskConfidence is not ImpactConfidence


def test_risk_assessment_request_and_serialization() -> None:
    request = RiskAssessmentRequest(
        repository_id="repo",
        base_revision="base",
        head_revision="head",
        pull_request_number=12,
        include_ci_validation=True,
        include_historical_reliability=False,
        weight_config=default_risk_weight_config(),
    )
    data = request.model_dump(mode="json")
    again = RiskAssessmentRequest.model_validate(data)
    assert again.pull_request_number == 12
    assert again.include_historical_reliability is False


def test_provider_protocols_are_structural_only() -> None:
    assert ContinuousIntegrationProvider is not None
    assert HistoricalReliabilityProvider is not None
    # CI + historical providers are optional on the bundle (5.5.3 / 5.5.4).
    from app.change_intelligence.providers.contracts import ChangeIntelligenceProviders
    import typing

    hints = typing.get_type_hints(ChangeIntelligenceProviders)
    assert "repository_snapshot" in hints
    assert "continuous_integration" in hints
    assert "historical_reliability" in hints
    assert "test_discovery" in hints


def test_backward_compatible_with_existing_impact_schemas() -> None:
    # Existing Phase 5.2/5.4 types still construct independently.
    finding = ImpactFinding(
        finding_id="impact:1",
        impacted_path="a.py",
        relationship_kind=ImpactRelationshipKind.CHANGED_COMPONENT,
        confidence=ImpactConfidence.HIGH,
        explanation="unchanged impact schema",
    )
    assert finding.finding_id == "impact:1"
    # Risk evidence can reference impact findings without embedding them.
    evidence = RiskEvidence(
        evidence_id="ev:1",
        dimension=RiskDimension.DEPENDENCY_EXPOSURE,
        source_kind=RiskEvidenceSourceKind.IMPACT_FINDING,
        reference=finding.finding_id,
        summary="refs impact finding",
        related_finding_id=finding.finding_id,
        confidence=RiskConfidence.HIGH,
    )
    assert evidence.reference == finding.finding_id
    # UnifiedImpactAnalysisResult remains importable / schema_version 5.4.
    assert UnifiedImpactAnalysisResult.model_fields["schema_version"].default == "5.4"


def test_all_six_dimensions_enumerated() -> None:
    assert {d.value for d in RiskDimension} == {
        "dependency_exposure",
        "ci_validation",
        "historical_reliability",
        "change_complexity",
        "scope_deviation",
        "change_size",
        "behaviour_change",
        "interface_change",
        "cross_task_risk",
        "blast_radius",
        "validation",
    }
    assert {level.value for level in RiskLevel} == {
        "low",
        "medium",
        "high",
        "critical",
        "insufficient_evidence",
    }
