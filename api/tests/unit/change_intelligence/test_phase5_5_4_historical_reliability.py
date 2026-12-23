"""Phase 5.5.4 historical reliability risk evaluator tests."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.risk import (
    HistoricalReliabilityEvaluator,
    RepositoryRiskEvaluatorRegistry,
)
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.analysis.risk.historical_reliability import (
    affected_component_identifiers,
    event_associates_with_components,
)
from app.change_intelligence.analysis.risk.thresholds import (
    RepositoryRiskEvaluatorThresholds,
)
from app.change_intelligence.api.dependencies import (
    get_change_intelligence_providers,
    get_historical_reliability_provider,
    get_repository_risk_evaluator_registry,
)
from app.change_intelligence.providers.mock_historical_reliability import (
    HR_COMPONENT_AUTH,
    HR_COMPONENT_BILLING,
    HR_COMPONENT_PAYMENTS,
    HR_COMPONENT_UNRELATED,
    HR_DUPLICATE_REPOSITORY_ID,
    HR_EMPTY_CLEAN_REPOSITORY_ID,
    HR_INSUFFICIENT_REPOSITORY_ID,
    HR_MISSING_REPOSITORY_ID,
    HR_PARTIAL_REPOSITORY_ID,
    HR_RICH_REPOSITORY_ID,
    HR_STALE_REPOSITORY_ID,
    HR_UNRELATED_REPOSITORY_ID,
    MockHistoricalReliabilityProvider,
    normalize_events,
)
from app.change_intelligence.schemas.historical_reliability import (
    HistoricalAssociationKind,
    HistoricalEventOutcome,
    HistoricalEventStatus,
    HistoricalEventType,
    HistoricalEvidenceProvenance,
    HistoricalReliabilityAvailability,
    HistoricalReliabilityEvent,
)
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
    DimensionEvidenceStatus,
    RiskAssessmentRequest,
    RiskConfidence,
    RiskDimension,
)
from datetime import UTC, datetime


def _request(**kwargs) -> RiskAssessmentRequest:
    base = dict(
        repository_id=HR_RICH_REPOSITORY_ID,
        head_revision="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        include_historical_reliability=True,
    )
    base.update(kwargs)
    return RiskAssessmentRequest(**base)


def _impact_for_paths(*paths: str) -> UnifiedImpactAnalysisResult:
    now = datetime.now(tz=UTC)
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
    coverage = ImpactCoverage(
        languages_supported=["python"],
        incomplete_coverage=False,
    )
    summary = BaseHeadChangeSummary(
        repository_id=HR_RICH_REPOSITORY_ID,
        base_revision="base",
        head_revision="head",
        modified_files=list(paths),
        explanation="historical reliability fixture impact",
    )
    impact_envelope = RepositoryImpactAnalysisResult(
        analysis_id="impact:hr-test",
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
        analysis_id="unified:hr-test",
        status=ImpactAnalysisStatus.PARTIAL,
        analyzed_at=now,
        repository_id=HR_RICH_REPOSITORY_ID,
        base_revision="base",
        head_revision="head",
        change_summary=summary,
        impact=impact_envelope,
        findings=findings,
        traversal=TraversalReport(
            completeness=TraversalCompleteness.COMPLETE,
            max_depth_configured=8,
            max_nodes_configured=500,
            nodes_visited=len(paths),
            max_depth_reached=0,
        ),
        coverage=coverage,
        explanation="fixture",
    )


@pytest.fixture
def provider() -> MockHistoricalReliabilityProvider:
    return MockHistoricalReliabilityProvider()


@pytest.fixture
def evaluator() -> HistoricalReliabilityEvaluator:
    return HistoricalReliabilityEvaluator()


@pytest.mark.asyncio
async def test_all_event_types_present(
    provider: MockHistoricalReliabilityProvider,
) -> None:
    result = await provider.get_reliability_for_repository(HR_RICH_REPOSITORY_ID)
    types = {e.event_type for e in result.events}
    assert HistoricalEventType.HISTORICAL_CI_FAILURE in types
    assert HistoricalEventType.DEPLOYMENT_FAILURE in types
    assert HistoricalEventType.ROLLBACK in types
    assert HistoricalEventType.PRODUCTION_INCIDENT in types
    assert all(e.provenance == HistoricalEvidenceProvenance.FIXTURE for e in result.events)


@pytest.mark.asyncio
async def test_associated_vs_unrelated_components(
    provider: MockHistoricalReliabilityProvider,
    evaluator: HistoricalReliabilityEvaluator,
) -> None:
    history = await provider.get_reliability_for_repository(HR_RICH_REPOSITORY_ID)
    impact = _impact_for_paths(HR_COMPONENT_AUTH, HR_COMPONENT_BILLING, HR_COMPONENT_PAYMENTS)
    components = affected_component_identifiers(impact)
    associated = [
        e for e in history.events if event_associates_with_components(e, components)
    ]
    unrelated_only = [
        e
        for e in history.events
        if e.component_identifiers == [HR_COMPONENT_UNRELATED]
    ]
    assert associated
    assert unrelated_only
    assert all(e not in associated for e in unrelated_only)
    # Repository-only events excluded
    assert all(
        e.association_kind != HistoricalAssociationKind.REPOSITORY_ONLY
        for e in associated
    )

    scored = evaluator.evaluate_dimension(
        RiskEvaluationInput(
            request=_request(),
            impact=impact,
            historical_reliability=history,
        )
    )
    assert scored.scored and scored.score is not None and scored.score > 0
    assert any("do not imply" in lim.lower() for lim in scored.limitations)

    unrelated_history = await provider.get_reliability_for_repository(
        HR_UNRELATED_REPOSITORY_ID
    )
    cleanish = evaluator.evaluate_dimension(
        RiskEvaluationInput(
            request=_request(repository_id=HR_UNRELATED_REPOSITORY_ID),
            impact=impact,
            historical_reliability=unrelated_history,
        )
    )
    # Unrelated events → clean score 0 when sample sufficient
    assert cleanish.scored
    assert cleanish.score == 0.0


@pytest.mark.asyncio
async def test_recency_weights_recent_higher_than_older(
    provider: MockHistoricalReliabilityProvider,
    evaluator: HistoricalReliabilityEvaluator,
) -> None:
    history = await provider.get_reliability_for_repository(HR_RICH_REPOSITORY_ID)
    # Auth-only recent CI failure + recent incident (module) vs payments older rollback.
    auth_impact = _impact_for_paths(HR_COMPONENT_AUTH)
    # Inject module id via symbol on a finding so MODULE_ID association matches.
    from app.change_intelligence.schemas.impact import CodeSymbol, SymbolKind

    auth_impact = auth_impact.model_copy(
        update={
            "findings": [
                ImpactFinding(
                    finding_id="f:auth",
                    impacted_path=HR_COMPONENT_AUTH,
                    impacted_symbol=CodeSymbol(
                        symbol_id="s:auth",
                        file_path=HR_COMPONENT_AUTH,
                        name="Auth",
                        kind=SymbolKind.CLASS,
                        module_id="services.auth",
                    ),
                    relationship_kind=ImpactRelationshipKind.CHANGED_COMPONENT,
                    confidence=ImpactConfidence.HIGH,
                    explanation="auth",
                    impact_effect=ImpactEffectKind.DIRECT,
                    depth=0,
                )
            ]
        }
    )
    payments_impact = _impact_for_paths(HR_COMPONENT_PAYMENTS)

    auth_result = evaluator.evaluate_dimension(
        RiskEvaluationInput(
            request=_request(),
            impact=auth_impact,
            historical_reliability=history,
        )
    )
    payments_result = evaluator.evaluate_dimension(
        RiskEvaluationInput(
            request=_request(),
            impact=payments_impact,
            historical_reliability=history,
        )
    )
    assert auth_result.scored and payments_result.scored
    assert auth_result.score is not None and payments_result.score is not None
    # Recent CI + recent incident for auth should exceed older-only rollback for payments.
    assert auth_result.score > payments_result.score


@pytest.mark.asyncio
async def test_insufficient_sample_and_missing_provider(
    provider: MockHistoricalReliabilityProvider,
    evaluator: HistoricalReliabilityEvaluator,
) -> None:
    impact = _impact_for_paths(HR_COMPONENT_AUTH)
    insuf = await provider.get_reliability_for_repository(HR_INSUFFICIENT_REPOSITORY_ID)
    insuf_result = evaluator.evaluate_dimension(
        RiskEvaluationInput(
            request=_request(repository_id=HR_INSUFFICIENT_REPOSITORY_ID),
            impact=impact,
            historical_reliability=insuf,
        )
    )
    assert insuf_result.scored is False
    assert insuf_result.status == DimensionEvidenceStatus.INSUFFICIENT_EVIDENCE
    assert any(f.code == "insufficient_sample" for f in insuf_result.factors)

    missing_ctx = RiskEvaluationInput(request=_request(), impact=impact)
    assert evaluator.evaluate_dimension(missing_ctx).scored is False

    missing = await provider.get_reliability_for_repository(HR_MISSING_REPOSITORY_ID)
    missing_result = evaluator.evaluate_dimension(
        RiskEvaluationInput(
            request=_request(repository_id=HR_MISSING_REPOSITORY_ID),
            impact=impact,
            historical_reliability=missing,
        )
    )
    assert missing_result.scored is False
    assert missing_result.status == DimensionEvidenceStatus.UNAVAILABLE


@pytest.mark.asyncio
async def test_incomplete_stale_and_clean_history(
    provider: MockHistoricalReliabilityProvider,
    evaluator: HistoricalReliabilityEvaluator,
) -> None:
    impact = _impact_for_paths(HR_COMPONENT_AUTH, HR_COMPONENT_BILLING)
    partial = await provider.get_reliability_for_repository(HR_PARTIAL_REPOSITORY_ID)
    partial_result = evaluator.evaluate_dimension(
        RiskEvaluationInput(
            request=_request(repository_id=HR_PARTIAL_REPOSITORY_ID),
            impact=impact,
            historical_reliability=partial,
        )
    )
    assert partial_result.scored
    assert partial_result.status == DimensionEvidenceStatus.PARTIAL
    assert any(f.code == "incomplete_historical_feed" for f in partial_result.factors)

    stale = await provider.get_reliability_for_repository(HR_STALE_REPOSITORY_ID)
    stale_result = evaluator.evaluate_dimension(
        RiskEvaluationInput(
            request=_request(repository_id=HR_STALE_REPOSITORY_ID),
            impact=_impact_for_paths(HR_COMPONENT_BILLING),
            historical_reliability=stale,
        )
    )
    assert stale_result.scored
    assert stale_result.confidence == RiskConfidence.LOW
    assert any(f.code == "stale_historical_feed" for f in stale_result.factors)

    clean = await provider.get_reliability_for_repository(HR_EMPTY_CLEAN_REPOSITORY_ID)
    clean_result = evaluator.evaluate_dimension(
        RiskEvaluationInput(
            request=_request(repository_id=HR_EMPTY_CLEAN_REPOSITORY_ID),
            impact=impact,
            historical_reliability=clean,
        )
    )
    assert clean_result.scored
    assert clean_result.score == 0.0


@pytest.mark.asyncio
async def test_duplicates_deterministic_and_provenance(
    provider: MockHistoricalReliabilityProvider,
    evaluator: HistoricalReliabilityEvaluator,
) -> None:
    history = await provider.get_reliability_for_repository(HR_DUPLICATE_REPOSITORY_ID)
    assert history.duplicate_events_collapsed >= 1
    assert len(history.events) == 1
    impact = _impact_for_paths(HR_COMPONENT_AUTH)
    first = evaluator.evaluate_dimension(
        RiskEvaluationInput(
            request=_request(repository_id=HR_DUPLICATE_REPOSITORY_ID),
            impact=impact,
            historical_reliability=history,
        )
    )
    second = evaluator.evaluate_dimension(
        RiskEvaluationInput(
            request=_request(repository_id=HR_DUPLICATE_REPOSITORY_ID),
            impact=impact,
            historical_reliability=history,
        )
    )
    assert first.score == second.score
    assert first.explanation == second.explanation
    assert first.evidence
    assert all(ev.reference for ev in first.evidence)


def test_normalize_events_collapses_duplicates() -> None:
    base = HistoricalReliabilityEvent(
        event_id="a",
        event_type=HistoricalEventType.ROLLBACK,
        status=HistoricalEventStatus.RESOLVED,
        outcome=HistoricalEventOutcome.ROLLBACK,
        repository_id="r",
        component_identifiers=[HR_COMPONENT_AUTH],
        association_kind=HistoricalAssociationKind.EXACT_PATH,
        occurred_at=datetime(2026, 3, 1, tzinfo=UTC),
        source_id="same-src",
        provenance=HistoricalEvidenceProvenance.FIXTURE,
    )
    dup = base.model_copy(update={"event_id": "b"})
    normalized, collapsed = normalize_events([base, dup])
    assert collapsed == 1
    assert len(normalized) == 1


@pytest.mark.asyncio
async def test_score_boundaries_and_no_impact_unscored(
    provider: MockHistoricalReliabilityProvider,
    evaluator: HistoricalReliabilityEvaluator,
) -> None:
    history = await provider.get_reliability_for_repository(HR_RICH_REPOSITORY_ID)
    no_impact = evaluator.evaluate_dimension(
        RiskEvaluationInput(request=_request(), historical_reliability=history)
    )
    assert no_impact.scored is False

    inflated = RepositoryRiskEvaluatorThresholds(
        hr_production_incident_points=90.0,
        hr_ci_failure_points=90.0,
        hr_deployment_failure_points=90.0,
        hr_rollback_points=90.0,
        hr_recent_multiplier=1.0,
        hr_medium_multiplier=1.0,
        hr_older_multiplier=1.0,
    )
    result = HistoricalReliabilityEvaluator().evaluate_dimension(
        RiskEvaluationInput(
            request=_request(),
            impact=_impact_for_paths(
                HR_COMPONENT_AUTH, HR_COMPONENT_BILLING, HR_COMPONENT_PAYMENTS
            ),
            historical_reliability=history,
            thresholds=inflated,
        )
    )
    assert result.scored and result.score is not None
    assert result.score <= 100.0
    assert result.score >= 90.0


def test_registry_and_di_wire_historical() -> None:
    registry = get_repository_risk_evaluator_registry()
    dims = {e.dimension for e in registry.evaluators()}
    assert RiskDimension.HISTORICAL_RELIABILITY not in dims
    assert len(dims) == 7
    assert len(RepositoryRiskEvaluatorRegistry().evaluators()) == 7

    from app.change_intelligence.api.dependencies import build_change_intelligence_providers

    providers = build_change_intelligence_providers()
    assert providers.historical_reliability is not None
    hr = get_historical_reliability_provider(providers)
    assert isinstance(hr, MockHistoricalReliabilityProvider)
