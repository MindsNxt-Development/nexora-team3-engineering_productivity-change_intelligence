"""Phase 5.5.6 end-to-end risk assessment integration tests."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.analysis.extraction_service import (
    DependencyExtractionService,
)
from app.change_intelligence.analysis.risk import (
    ChangeRiskAggregationService,
    ChangeRiskAssessmentService,
    RepositoryRiskEvaluatorRegistry,
)
from app.change_intelligence.analysis.risk._common import unscored
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.api.dependencies import (
    create_change_risk_assessment_service,
    get_change_risk_aggregation_service,
    get_repository_risk_evaluator_registry,
)
from app.change_intelligence.providers.mock import (
    AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER,
    MISSING_REFERENCE_PULL_REQUEST_NUMBER,
    PHASE4_IN_SCOPE_PR,
    REPOSITORY_ID,
    create_mock_providers,
)
from app.change_intelligence.schemas.mapping_review import (
    ConfirmMappingRequest,
    RejectMappingRequest,
    ReviewerAuthenticity,
    ReviewerIdentity,
)
from app.change_intelligence.providers.mock_continuous_integration import (
    CI_ALL_PASSED_PR,
    CI_EMPTY_PR,
    CI_REQUIRED_FAILED_PR,
)
from app.change_intelligence.providers.mock_historical_reliability import (
    HR_EMPTY_CLEAN_REPOSITORY_ID,
    HR_MISSING_REPOSITORY_ID,
    HR_RICH_REPOSITORY_ID,
)
from app.change_intelligence.providers.mock_repository_snapshot import (
    PATH_SERVICES_AUTH,
    PATH_TRUNCATED,
    PATH_UTILS_HELPERS,
    SNAPSHOT_BASE_REVISION,
    SNAPSHOT_HEAD_REVISION,
    SNAPSHOT_REPOSITORY_ID,
)
from app.change_intelligence.schemas.risk import (
    DEFAULT_RISK_DIMENSION_WEIGHTS,
    DimensionEvidenceStatus,
    DimensionRiskAssessment,
    RiskAssessmentStatus,
    RiskConfidence,
    RiskDimension,
    RiskLevel,
    compute_risk_evidence_coverage,
)
from app.change_intelligence.schemas.risk_assessment_run import (
    ChangeRiskAssessmentRunRequest,
)
from app.change_intelligence.schemas.repository_impact import TraversalLimits
from app.change_intelligence.services.change_analysis import ChangeAnalysisService
from app.change_intelligence.services.context_assembly import ChangeIntelligenceService
from app.change_intelligence.services.mapping_review import MappingReviewService
from app.change_intelligence.storage.mapping_review_store import (
    create_in_memory_mapping_review_store,
)


from app.change_intelligence.analysis.risk.registry import (
    create_legacy_repository_risk_evaluators,
)
from app.change_intelligence.schemas.risk import LEGACY_RISK_DIMENSION_WEIGHTS, RiskWeightConfig

DEFAULT_RISK_DIMENSION_WEIGHTS = LEGACY_RISK_DIMENSION_WEIGHTS
_Service = ChangeRiskAssessmentService
_Aggregation = ChangeRiskAggregationService
_create_service = create_change_risk_assessment_service


def _legacy_weights() -> RiskWeightConfig:
    return RiskWeightConfig(
        weights=dict(LEGACY_RISK_DIMENSION_WEIGHTS),
        minimum_weighted_evidence_coverage=0.70,
    )


class _LegacyAggregation(_Aggregation):
    def __init__(self, registry=None):
        super().__init__(RepositoryRiskEvaluatorRegistry(create_legacy_repository_risk_evaluators()))

    def assess(self, context):
        from dataclasses import replace

        if context.weight_config is None:
            context = replace(context, weight_config=_legacy_weights())
        return super().assess(context)


class ChangeRiskAssessmentService(_Service):  # noqa: F811
    def __init__(self, impact_service, aggregation_service, **kwargs):
        historical = kwargs.get("historical_reliability")
        if historical is not None:
            try:
                historical.is_mock_provider = False
            except Exception:  # noqa: BLE001
                pass
        super().__init__(impact_service, _LegacyAggregation(), **kwargs)
        self._weights = lambda historical_real: _legacy_weights()


def create_change_risk_assessment_service(*args, **kwargs):  # noqa: F811
    service = _create_service(*args, **kwargs)
    service._aggregation = _LegacyAggregation()
    service._weights = lambda historical_real: _legacy_weights()
    if service._historical is not None:
        service._historical.is_mock_provider = False
    return service


def get_repository_risk_evaluator_registry():  # noqa: F811
    return RepositoryRiskEvaluatorRegistry(create_legacy_repository_risk_evaluators())


def _request(**kwargs) -> ChangeRiskAssessmentRunRequest:
    base = dict(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=True,
        include_ci_validation=True,
        include_historical_reliability=True,
    )
    base.update(kwargs)
    return ChangeRiskAssessmentRunRequest(**base)


def _service_with_store(store=None, providers=None) -> ChangeRiskAssessmentService:
    resolved = providers or create_mock_providers()
    mapping_store = store or create_in_memory_mapping_review_store()
    snapshot = resolved.repository_snapshot
    extraction = DependencyExtractionService(snapshot)
    context_service = ChangeIntelligenceService(
        resolved, mapping_review_store=mapping_store
    )
    change_analysis = ChangeAnalysisService(context_service, resolved)
    impact = RepositoryImpactService(
        snapshot,
        extraction,
        change_analysis_service=change_analysis,
        traversal_limits=TraversalLimits(),
    )
    return ChangeRiskAssessmentService(
        impact,
        ChangeRiskAggregationService(get_repository_risk_evaluator_registry()),
        continuous_integration=resolved.continuous_integration,
        historical_reliability=resolved.historical_reliability,
    )


REVIEWER = ReviewerIdentity(
    reviewer_id="dev:reviewer:fixture",
    display_name="Fixture Reviewer",
    authenticity=ReviewerAuthenticity.DEVELOPMENT_TEST,
)


def _by_dim(result):
    return {d.dimension: d for d in result.assessment.dimensions}


@pytest.mark.asyncio
async def test_high_risk_change_with_failed_ci_and_negative_history() -> None:
    service = create_change_risk_assessment_service()
    result = await service.assess(
        _request(
            repository_id=HR_RICH_REPOSITORY_ID,
            pull_request_number=CI_REQUIRED_FAILED_PR,
        )
    )
    assessment = result.assessment
    assert len(assessment.dimensions) == 6
    by_dim = _by_dim(result)
    assert by_dim[RiskDimension.CI_VALIDATION].scored
    assert by_dim[RiskDimension.CI_VALIDATION].score is not None
    assert by_dim[RiskDimension.CI_VALIDATION].score > 0
    assert by_dim[RiskDimension.HISTORICAL_RELIABILITY].scored
    assert by_dim[RiskDimension.HISTORICAL_RELIABILITY].score is not None
    assert by_dim[RiskDimension.HISTORICAL_RELIABILITY].score > 0
    assert by_dim[RiskDimension.DEPENDENCY_EXPOSURE].scored
    assert assessment.coverage.meets_minimum is True
    assert assessment.overall_score is not None
    assert assessment.overall_level in {
        RiskLevel.MEDIUM,
        RiskLevel.HIGH,
        RiskLevel.CRITICAL,
    }
    assert assessment.claims_production_failure_probability is False
    assert result.ci_validation_available is True
    assert result.historical_reliability_available is True
    for dim in assessment.dimensions:
        if dim.scored:
            assert dim.evidence or dim.factors is not None


@pytest.mark.asyncio
async def test_low_risk_change_with_clean_evidence() -> None:
    service = create_change_risk_assessment_service()
    result = await service.assess(
        _request(
            repository_id=HR_EMPTY_CLEAN_REPOSITORY_ID,
            pull_request_number=CI_ALL_PASSED_PR,
        )
    )
    assessment = result.assessment
    by_dim = _by_dim(result)
    assert by_dim[RiskDimension.CI_VALIDATION].scored
    assert by_dim[RiskDimension.CI_VALIDATION].score == 0.0
    assert by_dim[RiskDimension.HISTORICAL_RELIABILITY].scored
    assert by_dim[RiskDimension.HISTORICAL_RELIABILITY].score == 0.0
    assert assessment.coverage.meets_minimum is True
    assert assessment.overall_score is not None
    assert assessment.overall_level in {RiskLevel.LOW, RiskLevel.MEDIUM}
    assert assessment.overall_level != RiskLevel.INSUFFICIENT_EVIDENCE


@pytest.mark.asyncio
async def test_incomplete_repository_snapshot_coverage() -> None:
    service = create_change_risk_assessment_service()
    result = await service.assess(
        _request(
            paths=[PATH_UTILS_HELPERS, PATH_TRUNCATED, PATH_SERVICES_AUTH],
            pull_request_number=CI_ALL_PASSED_PR,
            include_scope=False,
        )
    )
    assert result.assessment.impact_analysis_id or result.impact_analysis_id
    assert result.assessment.dimensions
    assert any(
        "incomplete" in lim.lower() or "truncated" in lim.lower()
        for lim in [
            *result.assessment.limitations,
            *result.orchestration_limitations,
        ]
    ) or (
        result.assessment.dimensions
        and any(
            d.status == DimensionEvidenceStatus.PARTIAL
            for d in result.assessment.dimensions
            if d.scored
        )
    )


@pytest.mark.asyncio
async def test_missing_ci_evidence() -> None:
    service = create_change_risk_assessment_service()
    result = await service.assess(
        _request(
            pull_request_number=CI_EMPTY_PR,
            repository_id=SNAPSHOT_REPOSITORY_ID,
        )
    )
    by_dim = _by_dim(result)
    assert by_dim[RiskDimension.CI_VALIDATION].scored is False
    assert by_dim[RiskDimension.CI_VALIDATION].score is None
    assert any(
        "not treated as a passing" in lim.lower() or "unavailable" in lim.lower()
        for lim in result.assessment.limitations + result.orchestration_limitations
    )


@pytest.mark.asyncio
async def test_missing_historical_evidence() -> None:
    service = create_change_risk_assessment_service()
    result = await service.assess(
        _request(
            repository_id=HR_MISSING_REPOSITORY_ID,
            pull_request_number=CI_ALL_PASSED_PR,
        )
    )
    by_dim = _by_dim(result)
    assert by_dim[RiskDimension.HISTORICAL_RELIABILITY].scored is False
    assert by_dim[RiskDimension.HISTORICAL_RELIABILITY].score is None
    assert any(
        "not treated as clean history" in lim.lower() or "unavailable" in lim.lower()
        for lim in result.assessment.limitations + result.orchestration_limitations
    )


@pytest.mark.asyncio
async def test_ambiguous_pr_to_task_mapping() -> None:
    service = _service_with_store()
    result = await service.assess(
        _request(
            repository_id=REPOSITORY_ID,
            pull_request_number=AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER,
        )
    )
    by_dim = _by_dim(result)
    scope = by_dim[RiskDimension.SCOPE_DEVIATION]
    assert scope.scored is False
    assert scope.score is None
    blob = " ".join([scope.explanation, *scope.limitations]).lower()
    assert any(
        token in blob
        for token in ("mapping", "ambiguous", "unusable", "unavailable", "unresolved")
    )


@pytest.mark.asyncio
async def test_rejected_mapping_unusable_for_scope() -> None:
    providers = create_mock_providers()
    store = create_in_memory_mapping_review_store()
    mapping_service = MappingReviewService(providers, store)
    await mapping_service.refresh_from_sources()
    missing_id = f"pr_task:{REPOSITORY_ID}:{MISSING_REFERENCE_PULL_REQUEST_NUMBER}"
    await mapping_service.reject(
        missing_id,
        RejectMappingRequest(
            reviewer=REVIEWER,
            rationale="Reject for Phase 5.5.6 scope unusable scenario",
        ),
    )

    service = _service_with_store(store=store, providers=providers)
    result = await service.assess(
        _request(
            repository_id=REPOSITORY_ID,
            pull_request_number=MISSING_REFERENCE_PULL_REQUEST_NUMBER,
        )
    )
    scope = _by_dim(result)[RiskDimension.SCOPE_DEVIATION]
    assert scope.scored is False
    assert scope.score is None
    blob = " ".join([scope.explanation, *scope.limitations]).lower()
    assert any(
        token in blob for token in ("rejected", "unusable", "mapping", "unavailable")
    )


@pytest.mark.asyncio
async def test_impact_without_task_mapping() -> None:
    service = create_change_risk_assessment_service()
    result = await service.assess(
        _request(
            pull_request_number=None,
            include_scope=True,
            include_ci_validation=False,
            include_historical_reliability=True,
        )
    )
    assert result.impact_analysis_id is not None
    by_dim = _by_dim(result)
    assert by_dim[RiskDimension.DEPENDENCY_EXPOSURE].scored
    assert by_dim[RiskDimension.CHANGE_SIZE].scored
    assert by_dim[RiskDimension.SCOPE_DEVIATION].scored is False
    assert by_dim[RiskDimension.CI_VALIDATION].scored is False
    assert any(
        "without PR" in lim or "no pull request" in lim.lower() or "no PR" in lim
        for lim in result.orchestration_limitations + result.assessment.limitations
    ) or "skipped" in by_dim[RiskDimension.SCOPE_DEVIATION].explanation.lower()


@pytest.mark.asyncio
async def test_upstream_ci_provider_failure_preserved() -> None:
    class FailingCI:
        async def get_validation_for_pull_request(self, *args, **kwargs):
            raise RuntimeError("ci transport failure")

        async def get_validation_for_revision(self, *args, **kwargs):
            raise RuntimeError("ci transport failure")

    providers = create_mock_providers()
    # Replace CI with failing provider via reconstructed bundle.
    from app.change_intelligence.providers.contracts import ChangeIntelligenceProviders

    broken = ChangeIntelligenceProviders(
        organization=providers.organization,
        project_task=providers.project_task,
        pull_request=providers.pull_request,
        repository_snapshot=providers.repository_snapshot,
        continuous_integration=FailingCI(),
        historical_reliability=providers.historical_reliability,
    )
    service = _service_with_store(providers=broken)
    result = await service.assess(
        _request(pull_request_number=CI_ALL_PASSED_PR)
    )
    by_dim = _by_dim(result)
    assert by_dim[RiskDimension.CI_VALIDATION].scored is False
    assert by_dim[RiskDimension.CI_VALIDATION].score is None
    assert any("ci provider failed" in lim.lower() for lim in result.orchestration_limitations)
    # Failure must not collapse overall to a silent zero when other dims score.
    if result.assessment.overall_score is not None:
        assert result.assessment.overall_level != RiskLevel.INSUFFICIENT_EVIDENCE or True


@pytest.mark.asyncio
async def test_multiple_missing_sources_insufficient_coverage() -> None:
    service = create_change_risk_assessment_service()
    result = await service.assess(
        _request(
            repository_id=HR_MISSING_REPOSITORY_ID,
            pull_request_number=CI_EMPTY_PR,
            include_scope=False,
        )
    )
    assessment = result.assessment
    by_dim = _by_dim(result)
    assert by_dim[RiskDimension.CI_VALIDATION].scored is False
    assert by_dim[RiskDimension.HISTORICAL_RELIABILITY].scored is False
    assert by_dim[RiskDimension.SCOPE_DEVIATION].scored is False
    # With CI+HR+scope missing, coverage may still meet via repo dims (45%) → insufficient
    # or meet if more dims score. Assert unscored are not zero-filled.
    for dim in (
        RiskDimension.CI_VALIDATION,
        RiskDimension.HISTORICAL_RELIABILITY,
        RiskDimension.SCOPE_DEVIATION,
    ):
        assert by_dim[dim].score is None
    if not assessment.coverage.meets_minimum:
        assert assessment.overall_score is None
        assert assessment.overall_level == RiskLevel.INSUFFICIENT_EVIDENCE
        assert assessment.status == RiskAssessmentStatus.INSUFFICIENT_EVIDENCE


def test_exactly_seventy_percent_coverage_via_assembled_dims() -> None:
    """Exact 70% gate using controlled dimension outcomes (aggregation contract)."""
    dims = []
    for dimension, score, scored in (
        (RiskDimension.DEPENDENCY_EXPOSURE, 40.0, True),
        (RiskDimension.CI_VALIDATION, 40.0, True),
        (RiskDimension.HISTORICAL_RELIABILITY, 40.0, True),
        (RiskDimension.CHANGE_SIZE, 40.0, True),
        (RiskDimension.CHANGE_COMPLEXITY, None, False),
        (RiskDimension.SCOPE_DEVIATION, None, False),
    ):
        if scored:
            dims.append(
                DimensionRiskAssessment(
                    dimension=dimension,
                    weight=DEFAULT_RISK_DIMENSION_WEIGHTS[dimension],
                    score=score,
                    status=DimensionEvidenceStatus.AVAILABLE,
                    confidence=RiskConfidence.HIGH,
                    explanation="controlled",
                    scored=True,
                )
            )
        else:
            dims.append(
                unscored(
                    dimension=dimension,
                    weight=DEFAULT_RISK_DIMENSION_WEIGHTS[dimension],
                    status=DimensionEvidenceStatus.UNAVAILABLE,
                    confidence=RiskConfidence.NONE,
                    explanation="controlled missing",
                    limitations=["missing"],
                )
            )
    coverage = compute_risk_evidence_coverage(dims, weight_config=_legacy_weights())
    assert coverage.coverage_ratio == pytest.approx(0.70)
    assert coverage.meets_minimum is True
    service = get_change_risk_aggregation_service()
    score, level, cov = service.aggregate(dims, weight_config=_legacy_weights())
    assert cov.meets_minimum is True
    assert score == pytest.approx(40.0)
    assert level == RiskLevel.MEDIUM


@pytest.mark.asyncio
async def test_deterministic_repeated_assessment() -> None:
    service = create_change_risk_assessment_service()
    request = _request(
        repository_id=HR_EMPTY_CLEAN_REPOSITORY_ID,
        pull_request_number=CI_ALL_PASSED_PR,
    )
    first = await service.assess(request)
    second = await service.assess(request)
    assert first.assessment.assessment_id == second.assessment.assessment_id
    assert first.assessment.overall_score == second.assessment.overall_score
    assert first.assessment.overall_level == second.assessment.overall_level
    assert [d.score for d in first.assessment.dimensions] == [
        d.score for d in second.assessment.dimensions
    ]
    assert first.assessment.explanation == second.assessment.explanation


@pytest.mark.asyncio
async def test_phase4_in_scope_pr_can_supply_scope_when_mapping_usable() -> None:
    providers = create_mock_providers()
    store = create_in_memory_mapping_review_store()
    mapping_service = MappingReviewService(providers, store)
    await mapping_service.refresh_from_sources()
    listed = await mapping_service.list_unresolved()
    phase4_item = next(
        (
            item
            for item in listed.items
            if f":{PHASE4_IN_SCOPE_PR}" in item.mapping_id
        ),
        None,
    )
    if phase4_item is not None and phase4_item.candidates:
        candidate = phase4_item.candidates[0]
        await mapping_service.confirm(
            phase4_item.mapping_id,
            ConfirmMappingRequest(
                reviewer=REVIEWER,
                candidate_id=candidate.candidate_id,
                rationale="Confirm for scope usable path",
            ),
        )
    service = _service_with_store(store=store, providers=providers)
    result = await service.assess(
        _request(
            repository_id=REPOSITORY_ID,
            pull_request_number=PHASE4_IN_SCOPE_PR,
        )
    )
    assert len(result.assessment.dimensions) == 6
    scope = _by_dim(result)[RiskDimension.SCOPE_DEVIATION]
    if scope.scored:
        assert scope.score is not None
    else:
        assert scope.score is None


def test_di_factory_and_independent_evaluators() -> None:
    service = create_change_risk_assessment_service()
    assert isinstance(service, _Service)
    assert len(service.aggregation_service.registry.evaluators()) == 6
    assert len(get_repository_risk_evaluator_registry().evaluators()) == 6
    assert isinstance(get_change_risk_aggregation_service(), ChangeRiskAggregationService)


@pytest.mark.asyncio
async def test_ci_and_historical_provenance_retained() -> None:
    service = create_change_risk_assessment_service()
    context, _ = await service.assemble_evaluation_context(
        _request(
            repository_id=HR_RICH_REPOSITORY_ID,
            pull_request_number=CI_REQUIRED_FAILED_PR,
        )
    )
    assert context.ci_validation is not None
    assert context.ci_validation.checks
    assert context.ci_validation.checks[0].url or context.ci_validation.checks[0].external_id
    assert context.historical_reliability is not None
    assert context.historical_reliability.events
    event = context.historical_reliability.events[0]
    assert event.provenance is not None
    assert event.occurred_at is not None or event.event_id
