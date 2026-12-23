"""Phase 5.5.3 CI validation risk evaluator tests."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.risk import (
    CiValidationEvaluator,
    RepositoryRiskEvaluatorRegistry,
)
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.api.dependencies import (
    get_continuous_integration_provider,
    get_change_intelligence_providers,
    get_repository_risk_evaluator_registry,
)
from app.change_intelligence.providers.mock_continuous_integration import (
    CI_ALL_PASSED_PR,
    CI_DUPLICATE_CHECKS_PR,
    CI_EMPTY_PR,
    CI_FIXTURE_REPOSITORY_ID,
    CI_HEAD_SHA,
    CI_MIXED_STATUSES_PR,
    CI_NO_REQUIRED_CONFIG_PR,
    CI_OPTIONAL_FAILED_PR,
    CI_PENDING_PR,
    CI_REQUIRED_FAILED_PR,
    CI_STALE_COMMIT_PR,
    MockContinuousIntegrationProvider,
    normalize_checks,
)
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationCheckEvidence,
    ContinuousIntegrationCheckRequirement,
    ContinuousIntegrationCheckStatus,
    ContinuousIntegrationRequirementProvenance,
    ContinuousIntegrationValidationAvailability,
    ContinuousIntegrationValidationResult,
)
from app.change_intelligence.schemas.risk import (
    DimensionEvidenceStatus,
    RiskAssessmentRequest,
    RiskConfidence,
    RiskDimension,
)


def _request(**kwargs) -> RiskAssessmentRequest:
    base = dict(
        repository_id=CI_FIXTURE_REPOSITORY_ID,
        head_revision=CI_HEAD_SHA,
        include_ci_validation=True,
    )
    base.update(kwargs)
    return RiskAssessmentRequest(**base)


@pytest.fixture
def provider() -> MockContinuousIntegrationProvider:
    return MockContinuousIntegrationProvider()


@pytest.fixture
def evaluator() -> CiValidationEvaluator:
    return CiValidationEvaluator()


@pytest.mark.asyncio
async def test_all_supported_statuses_represented(
    provider: MockContinuousIntegrationProvider,
) -> None:
    result = await provider.get_validation_for_pull_request(
        CI_FIXTURE_REPOSITORY_ID, CI_MIXED_STATUSES_PR
    )
    statuses = {c.status for c in result.checks}
    assert ContinuousIntegrationCheckStatus.PASSED in statuses
    assert ContinuousIntegrationCheckStatus.CANCELLED in statuses
    assert ContinuousIntegrationCheckStatus.SKIPPED in statuses
    assert ContinuousIntegrationCheckStatus.MISSING in statuses


@pytest.mark.asyncio
async def test_required_failure_scores_higher_than_optional(
    provider: MockContinuousIntegrationProvider,
    evaluator: CiValidationEvaluator,
) -> None:
    required = await provider.get_validation_for_pull_request(
        CI_FIXTURE_REPOSITORY_ID, CI_REQUIRED_FAILED_PR
    )
    optional = await provider.get_validation_for_pull_request(
        CI_FIXTURE_REPOSITORY_ID, CI_OPTIONAL_FAILED_PR
    )
    req_score = evaluator.evaluate_dimension(
        RiskEvaluationInput(request=_request(pull_request_number=CI_REQUIRED_FAILED_PR), ci_validation=required)
    )
    opt_score = evaluator.evaluate_dimension(
        RiskEvaluationInput(request=_request(pull_request_number=CI_OPTIONAL_FAILED_PR), ci_validation=optional)
    )
    assert req_score.scored and opt_score.scored
    assert req_score.score is not None and opt_score.score is not None
    assert req_score.score > opt_score.score


@pytest.mark.asyncio
async def test_all_passed_low_score(
    provider: MockContinuousIntegrationProvider,
    evaluator: CiValidationEvaluator,
) -> None:
    validation = await provider.get_validation_for_pull_request(
        CI_FIXTURE_REPOSITORY_ID, CI_ALL_PASSED_PR
    )
    result = evaluator.evaluate_dimension(
        RiskEvaluationInput(request=_request(pull_request_number=CI_ALL_PASSED_PR), ci_validation=validation)
    )
    assert result.scored
    assert result.score == 0.0
    assert "not prove production" in " ".join(result.limitations).lower() or any(
        "deployment safety" in lim.lower() for lim in result.limitations
    )


@pytest.mark.asyncio
async def test_pending_incomplete_and_missing_required_config(
    provider: MockContinuousIntegrationProvider,
    evaluator: CiValidationEvaluator,
) -> None:
    pending = await provider.get_validation_for_pull_request(
        CI_FIXTURE_REPOSITORY_ID, CI_PENDING_PR
    )
    pending_result = evaluator.evaluate_dimension(
        RiskEvaluationInput(request=_request(pull_request_number=CI_PENDING_PR), ci_validation=pending)
    )
    assert pending_result.scored
    assert pending_result.status == DimensionEvidenceStatus.PARTIAL
    assert any("pending" in f.code for f in pending_result.factors) or any(
        "incomplete" in lim.lower() for lim in pending_result.limitations
    )

    no_config = await provider.get_validation_for_pull_request(
        CI_FIXTURE_REPOSITORY_ID, CI_NO_REQUIRED_CONFIG_PR
    )
    assert no_config.required_checks_configured is False
    no_config_result = evaluator.evaluate_dimension(
        RiskEvaluationInput(
            request=_request(pull_request_number=CI_NO_REQUIRED_CONFIG_PR),
            ci_validation=no_config,
        )
    )
    assert no_config_result.scored
    assert any(
        f.code == "missing_required_check_configuration" for f in no_config_result.factors
    )
    assert no_config_result.confidence in {RiskConfidence.MEDIUM, RiskConfidence.LOW}


@pytest.mark.asyncio
async def test_missing_provider_data_and_empty_checks_unscored(
    provider: MockContinuousIntegrationProvider,
    evaluator: CiValidationEvaluator,
) -> None:
    missing_ctx = RiskEvaluationInput(request=_request(), ci_validation=None)
    assert evaluator.evaluate_dimension(missing_ctx).scored is False

    empty = await provider.get_validation_for_pull_request(
        CI_FIXTURE_REPOSITORY_ID, CI_EMPTY_PR
    )
    empty_result = evaluator.evaluate_dimension(
        RiskEvaluationInput(request=_request(pull_request_number=CI_EMPTY_PR), ci_validation=empty)
    )
    assert empty_result.scored is False
    assert empty_result.status == DimensionEvidenceStatus.UNAVAILABLE

    unknown = await provider.get_validation_for_pull_request(
        CI_FIXTURE_REPOSITORY_ID, 9999
    )
    assert unknown.availability == ContinuousIntegrationValidationAvailability.UNAVAILABLE
    unknown_result = evaluator.evaluate_dimension(
        RiskEvaluationInput(request=_request(pull_request_number=9999), ci_validation=unknown)
    )
    assert unknown_result.scored is False


@pytest.mark.asyncio
async def test_stale_commit_and_duplicates_deterministic(
    provider: MockContinuousIntegrationProvider,
    evaluator: CiValidationEvaluator,
) -> None:
    stale = await provider.get_validation_for_pull_request(
        CI_FIXTURE_REPOSITORY_ID, CI_STALE_COMMIT_PR
    )
    assert stale.stale_check_count >= 1
    stale_result = evaluator.evaluate_dimension(
        RiskEvaluationInput(request=_request(pull_request_number=CI_STALE_COMMIT_PR), ci_validation=stale)
    )
    assert stale_result.scored
    assert stale_result.score is not None and stale_result.score >= 10
    assert stale_result.confidence in {RiskConfidence.LOW, RiskConfidence.MEDIUM}

    dup = await provider.get_validation_for_pull_request(
        CI_FIXTURE_REPOSITORY_ID, CI_DUPLICATE_CHECKS_PR
    )
    assert dup.duplicate_checks_collapsed >= 1
    # Latest duplicate is PASSED for unit-tests
    unit = next(c for c in dup.checks if c.name == "unit-tests")
    assert unit.status == ContinuousIntegrationCheckStatus.PASSED
    first = evaluator.evaluate_dimension(
        RiskEvaluationInput(request=_request(pull_request_number=CI_DUPLICATE_CHECKS_PR), ci_validation=dup)
    )
    second = evaluator.evaluate_dimension(
        RiskEvaluationInput(request=_request(pull_request_number=CI_DUPLICATE_CHECKS_PR), ci_validation=dup)
    )
    assert first.score == second.score
    assert first.explanation == second.explanation


def test_normalize_checks_keeps_latest() -> None:
    older = ContinuousIntegrationCheckEvidence(
        check_id="old",
        name="unit-tests",
        status=ContinuousIntegrationCheckStatus.FAILED,
        repository_id=CI_FIXTURE_REPOSITORY_ID,
        requirement=ContinuousIntegrationCheckRequirement.REQUIRED,
        requirement_provenance=ContinuousIntegrationRequirementProvenance.CONFIGURED_LIST,
        completed_at=None,
    )
    newer = ContinuousIntegrationCheckEvidence(
        check_id="new",
        name="unit-tests",
        status=ContinuousIntegrationCheckStatus.PASSED,
        repository_id=CI_FIXTURE_REPOSITORY_ID,
        requirement=ContinuousIntegrationCheckRequirement.REQUIRED,
        requirement_provenance=ContinuousIntegrationRequirementProvenance.CONFIGURED_LIST,
    )
    normalized, collapsed = normalize_checks([older, newer])
    assert collapsed == 1
    assert len(normalized) == 1
    assert normalized[0].status == ContinuousIntegrationCheckStatus.PASSED


@pytest.mark.asyncio
async def test_mixed_statuses_missing_not_pass_or_fail(
    provider: MockContinuousIntegrationProvider,
    evaluator: CiValidationEvaluator,
) -> None:
    mixed = await provider.get_validation_for_pull_request(
        CI_FIXTURE_REPOSITORY_ID, CI_MIXED_STATUSES_PR
    )
    result = evaluator.evaluate_dimension(
        RiskEvaluationInput(request=_request(pull_request_number=CI_MIXED_STATUSES_PR), ci_validation=mixed)
    )
    assert result.scored
    assert any("missing" in lim.lower() for lim in result.limitations)
    assert any("cancelled" in f.code or "skipped" in f.code or "missing" in f.code for f in result.factors)
    assert result.evidence


def test_registry_and_di_wire_ci() -> None:
    registry = get_repository_risk_evaluator_registry()
    dims = {e.dimension for e in registry.evaluators()}
    assert RiskDimension.VALIDATION in dims
    assert RiskDimension.HISTORICAL_RELIABILITY not in dims

    from app.change_intelligence.api.dependencies import build_change_intelligence_providers

    providers = build_change_intelligence_providers()
    assert providers.continuous_integration is not None
    ci = get_continuous_integration_provider(providers)
    assert isinstance(ci, MockContinuousIntegrationProvider)


@pytest.mark.asyncio
async def test_score_boundaries_with_custom_thresholds(
    provider: MockContinuousIntegrationProvider,
) -> None:
    from app.change_intelligence.analysis.risk.thresholds import (
        RepositoryRiskEvaluatorThresholds,
    )

    validation = await provider.get_validation_for_pull_request(
        CI_FIXTURE_REPOSITORY_ID, CI_REQUIRED_FAILED_PR
    )
    inflated = RepositoryRiskEvaluatorThresholds(ci_required_failed_points=95.0)
    result = CiValidationEvaluator().evaluate_dimension(
        RiskEvaluationInput(
            request=_request(pull_request_number=CI_REQUIRED_FAILED_PR),
            ci_validation=validation,
            thresholds=inflated,
        )
    )
    assert result.scored and result.score is not None
    assert result.score >= 95.0
    assert result.score <= 100.0
