"""Module 10 — Validation & CI Evidence.

Evidence interpretation only: no risk scoring, no recommendation changes, no
test execution, no live CI, no readiness decision.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.change_intelligence.analysis.risk import CiValidationEvaluator
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.analysis.validation_evidence import (
    assess_validation_evidence,
)
from app.change_intelligence.api.dependencies import (
    create_validation_evidence_service,
    get_validation_evidence_service,
)
from app.change_intelligence.providers.mock_continuous_integration import (
    CI_ALL_PASSED_PR,
    CI_DUPLICATE_CHECKS_PR,
    CI_FIXTURE_REPOSITORY_ID,
    CI_HEAD_SHA,
    MockContinuousIntegrationProvider,
)
from app.change_intelligence.providers.mock_validation_evidence_fixtures import (
    VE_HEAD,
    VE_OTHER_REPO,
    VE_OTHER_SHA,
    VE_PR,
    VE_REPO,
    Availability,
    FailingContinuousIntegrationProvider,
    FixtureContinuousIntegrationProvider,
    Requirement,
    Status,
    all_status_checks,
    ci_check,
    ci_validation,
    clean_checks,
    duplicate_identity_checks,
    duplicate_identity_same_result_checks,
    mismatch_checks,
    recommendation,
    recommendations_result,
    rerun_conflict_checks,
    traceability_check_executions,
    traceability_checks,
    traceability_configurations,
    traceability_links,
    traceability_recommendations,
    traceability_test_executions,
    unknown_requirement_checks,
)
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationCheckRequirement,
)
from app.change_intelligence.schemas.risk import RiskAssessmentRequest
from app.change_intelligence.schemas.test_pipeline import (
    TestPipelineStatus,
    TestRecommendationPipelineResult,
)
from app.change_intelligence.schemas.validation_evidence import (
    CheckConfigurationRecord,
    CheckExecutionRecord,
    RecommendationTraceabilityStatus as Trace,
    RecommendationValidationLink,
    RecommendationValidationTrace,
    TestExecutionRecord,
    ValidationConfigurationBasis,
    ValidationConfigurationStatus,
    ValidationEvidenceAssessor,
    ValidationEvidenceCompleteness,
    ValidationEvidenceIssueCode as Code,
    ValidationEvidenceRequest,
    ValidationEvidenceResult,
    ValidationExecutionBasis,
    ValidationExecutionStatus,
    ValidationIdentityStatus,
    ValidationObservedResult as Observed,
    ValidationProviderStatus,
)
from app.change_intelligence.services.validation_evidence import (
    ValidationEvidenceService,
)

APP_ROOT = Path(__file__).resolve().parents[3] / "app" / "change_intelligence"
MODULE10_SOURCES = [
    APP_ROOT / "schemas" / "validation_evidence.py",
    APP_ROOT / "analysis" / "validation_evidence.py",
    APP_ROOT / "services" / "validation_evidence.py",
    APP_ROOT / "providers" / "mock_validation_evidence_fixtures.py",
]


def _request(**kwargs) -> ValidationEvidenceRequest:
    base = dict(repository_id=VE_REPO, revision=VE_HEAD, pull_request_number=VE_PR)
    base.update(kwargs)
    return ValidationEvidenceRequest(**base)


def _assess(checks=None, *, validation=None, **kwargs) -> ValidationEvidenceResult:
    envelope = validation if validation is not None else ci_validation(checks or [])
    return assess_validation_evidence(_request(**kwargs), ci_validation=envelope)


def _by_name(result: ValidationEvidenceResult, name: str):
    found = [c for c in result.checks if c.name == name]
    assert len(found) == 1, found
    return found[0]


def _trace(result: ValidationEvidenceResult, rec_id: str) -> RecommendationValidationTrace:
    return next(t for t in result.recommendation_traces if t.recommendation_id == rec_id)


def _codes(result: ValidationEvidenceResult) -> set[Code]:
    return {issue.code for issue in result.issues}


def _traceability_request(**kwargs) -> ValidationEvidenceRequest:
    return _request(
        recommendations=recommendations_result(traceability_recommendations()),
        check_configurations=traceability_configurations(),
        check_executions=traceability_check_executions(),
        test_executions=traceability_test_executions(),
        recommendation_links=traceability_links(),
        **kwargs,
    )


def _traceability_result() -> ValidationEvidenceResult:
    return assess_validation_evidence(
        _traceability_request(), ci_validation=ci_validation(traceability_checks())
    )


# --------------------------------------------------------------------- 1. statuses


def test_all_supported_ci_result_statuses_preserved():
    result = _assess(all_status_checks())
    expected = {
        "unit-tests": Observed.PASSED,
        "lint": Observed.FAILED,
        "docs": Observed.PASSED,
        "bench": Observed.FAILED,
        "integration": Observed.PENDING,
        "e2e": Observed.CANCELLED,
        "perf": Observed.SKIPPED,
        "security": Observed.MISSING,
    }
    for name, observed in expected.items():
        check = _by_name(result, name)
        assert check.observed_result == observed
        assert check.source_status == observed.value


def test_unavailable_result_for_expected_checks_when_provider_unavailable():
    validation = ci_validation(
        [], availability=Availability.UNAVAILABLE, required_configured=True
    )
    result = _assess(validation=validation)
    assert result.provider_status == ValidationProviderStatus.UNAVAILABLE
    assert result.evidence_completeness == ValidationEvidenceCompleteness.UNAVAILABLE
    for name in ("unit-tests", "lint"):
        check = _by_name(result, name)
        assert check.observed_result == Observed.UNAVAILABLE
        assert check.synthesized_from_configuration
        assert check.result_observed is False
    assert Code.PROVIDER_UNAVAILABLE in _codes(result)


# --------------------------------------------------------- 2–3. requirement


def test_required_versus_optional_classification_preserved():
    result = _assess(all_status_checks())
    assert _by_name(result, "lint").requirement == Requirement.REQUIRED
    assert _by_name(result, "bench").requirement == Requirement.OPTIONAL
    assert result.summary.by_requirement == {"optional": 5, "required": 3}


def test_unknown_requirement_is_not_upgraded_even_when_failed():
    validation = ci_validation(unknown_requirement_checks(), required_configured=False)
    result = _assess(validation=validation)
    failed = _by_name(result, "integration")
    assert failed.observed_result == Observed.FAILED
    assert failed.requirement == ContinuousIntegrationCheckRequirement.UNKNOWN
    assert Code.UNKNOWN_REQUIREMENT in failed.issue_codes
    assert Code.REQUIREMENT_CONFIGURATION_MISSING in _codes(result)
    assert failed.configuration_status == ValidationConfigurationStatus.UNKNOWN


# ---------------------------------------------------- 4. configured vs executed


def test_configuration_does_not_imply_execution():
    result = _traceability_result()
    auth = _by_name(result, "auth-suite")
    assert auth.configuration_status == ValidationConfigurationStatus.CONFIGURED
    assert auth.configuration_basis == ValidationConfigurationBasis.CONFIGURATION_RECORD
    assert auth.execution_status == ValidationExecutionStatus.NOT_EXECUTED
    assert auth.execution_basis == ValidationExecutionBasis.EXPLICIT_EXECUTION_RECORD


def test_configured_check_without_any_record_is_not_executed_or_passed():
    config = CheckConfigurationRecord(
        configuration_id="cfg:contract",
        repository_id=VE_REPO,
        check_name="contract-tests",
        source_reference="workflow:ci.yml#contract",
    )
    result = _assess(clean_checks(), check_configurations=[config])
    contract = _by_name(result, "contract-tests")
    assert contract.configuration_status == ValidationConfigurationStatus.CONFIGURED
    assert contract.execution_status == ValidationExecutionStatus.UNKNOWN
    assert contract.observed_result == Observed.MISSING
    assert contract.synthesized_from_configuration


def test_execution_from_provider_conclusion_rules():
    result = _assess(all_status_checks())
    assert _by_name(result, "unit-tests").execution_status == ValidationExecutionStatus.EXECUTED
    assert _by_name(result, "lint").execution_status == ValidationExecutionStatus.EXECUTED
    assert _by_name(result, "perf").execution_status == ValidationExecutionStatus.NOT_EXECUTED
    assert _by_name(result, "e2e").execution_status == ValidationExecutionStatus.EXECUTED
    assert _by_name(result, "integration").execution_status == ValidationExecutionStatus.UNKNOWN
    assert _by_name(result, "security").execution_status == ValidationExecutionStatus.UNKNOWN
    cancelled_unstarted = _assess(
        [ci_check("c", "c", Status.CANCELLED, started=False)]
    )
    assert cancelled_unstarted.checks[0].execution_status == ValidationExecutionStatus.UNKNOWN


def test_explicit_execution_record_overrides_conclusion_and_conflicts_flagged():
    records = [
        CheckExecutionRecord(
            execution_id="exec:a",
            check_id="chk-unit",
            repository_id=VE_REPO,
            revision=VE_HEAD,
            execution_status=ValidationExecutionStatus.EXECUTED,
            source_reference="ci-run:a",
        ),
        CheckExecutionRecord(
            execution_id="exec:b",
            check_id="chk-unit",
            repository_id=VE_REPO,
            revision=VE_HEAD,
            execution_status=ValidationExecutionStatus.NOT_EXECUTED,
            source_reference="ci-run:b",
        ),
    ]
    result = _assess(clean_checks(), check_executions=records)
    unit = _by_name(result, "unit-tests")
    assert unit.execution_status == ValidationExecutionStatus.UNKNOWN
    assert Code.CONFLICTING_RESULTS in unit.issue_codes


# ----------------------------------------------------- 5. executed vs observed


def test_executed_and_observed_are_independent():
    result = _assess(all_status_checks())
    pending = _by_name(result, "integration")
    assert pending.result_observed is True  # a pending record was received
    assert pending.execution_status == ValidationExecutionStatus.UNKNOWN
    missing = _by_name(result, "security")
    assert missing.result_observed is False
    skipped = _by_name(result, "perf")
    assert skipped.result_observed is True
    assert skipped.execution_status == ValidationExecutionStatus.NOT_EXECUTED


# ------------------------------------------ 6–8. recommendation traceability


def test_explicit_recommendation_traceability_is_covered():
    trace = _trace(_traceability_result(), "rec:executed")
    assert trace.status == Trace.COVERED
    assert (trace.recommended, trace.explicit_relationship, trace.configured) == (
        True,
        True,
        True,
    )
    assert trace.executed and trace.observed and trace.covered
    assert "link:executed" in trace.relationship_ids
    assert "test_execution:texec:login" in trace.relationship_ids
    assert {t.target_reference for t in trace.targets} == {"chk-unit", "texec:login"}


def test_configured_but_not_executed_recommendation():
    trace = _trace(_traceability_result(), "rec:configured-not-run")
    assert trace.status == Trace.LINKED_NOT_EXECUTED
    assert trace.configured and not trace.executed and not trace.covered


def test_recommendation_without_execution_evidence():
    result = _traceability_result()
    trace = _trace(result, "rec:no-evidence")
    assert trace.status == Trace.NO_EXECUTION_EVIDENCE
    assert not trace.explicit_relationship and not trace.covered
    assert Code.RECOMMENDATION_WITHOUT_EXECUTION_EVIDENCE in trace.issue_codes


def test_ambiguous_relationship_to_duplicate_check_identity():
    trace = _trace(_traceability_result(), "rec:ambiguous")
    assert trace.status == Trace.AMBIGUOUS
    assert not trace.covered
    assert Code.AMBIGUOUS_RECOMMENDATION_RELATIONSHIP in trace.issue_codes
    assert len(trace.targets) == 2


def test_ambiguous_when_linked_evidence_conflicts():
    rec = recommendation("rec:x", test_case_id="tc:x")
    test_exec = TestExecutionRecord(
        test_execution_id="texec:x",
        repository_id=VE_REPO,
        revision=VE_HEAD,
        test_case_id="tc:x",
        execution_status=ValidationExecutionStatus.EXECUTED,
        result=Observed.FAILED,
        source_reference="junit:x",
    )
    link = RecommendationValidationLink(
        link_id="link:x",
        repository_id=VE_REPO,
        recommendation_id="rec:x",
        check_id="chk-unit",
        source_reference="map:x",
    )
    result = _assess(
        clean_checks(),
        recommendations=recommendations_result([rec]),
        test_executions=[test_exec],
        recommendation_links=[link],
    )
    assert _trace(result, "rec:x").status == Trace.AMBIGUOUS


def test_pending_linked_check_is_execution_unknown():
    trace = _trace(_traceability_result(), "rec:pending")
    assert trace.status == Trace.LINKED_EXECUTION_UNKNOWN
    assert trace.explicit_relationship and not trace.executed and not trace.covered


def test_unresolved_link_target_and_orphan_link():
    rec = recommendation("rec:y", test_case_id="tc:y")
    links = [
        RecommendationValidationLink(
            link_id="link:y",
            repository_id=VE_REPO,
            recommendation_id="rec:y",
            check_id="chk-does-not-exist",
            source_reference="map:y",
        ),
        RecommendationValidationLink(
            link_id="link:orphan",
            repository_id=VE_REPO,
            recommendation_id="rec:not-supplied",
            check_id="chk-unit",
            source_reference="map:orphan",
        ),
    ]
    result = _assess(
        clean_checks(),
        recommendations=recommendations_result([rec]),
        recommendation_links=links,
    )
    trace = _trace(result, "rec:y")
    assert trace.status == Trace.UNRESOLVED
    assert "check:chk-does-not-exist" in trace.unresolved_references
    assert Code.ORPHAN_RELATIONSHIP in _codes(result)


def test_link_with_inconsistent_test_identity_is_unresolved():
    rec = recommendation("rec:z", test_case_id="tc:z")
    link = RecommendationValidationLink(
        link_id="link:z",
        repository_id=VE_REPO,
        recommendation_id="rec:z",
        test_case_id="tc:other",
        check_id="chk-unit",
        source_reference="map:z",
    )
    result = _assess(
        clean_checks(),
        recommendations=recommendations_result([rec]),
        recommendation_links=[link],
    )
    assert _trace(result, "rec:z").status == Trace.UNRESOLVED


def test_file_level_evidence_does_not_cover_test_case_recommendation():
    rec = recommendation("rec:case", test_case_id="tc:case")
    file_exec = TestExecutionRecord(
        test_execution_id="texec:file",
        repository_id=VE_REPO,
        revision=VE_HEAD,
        test_file_id="tf:tests/test_auth.py",
        execution_status=ValidationExecutionStatus.EXECUTED,
        result=Observed.PASSED,
        source_reference="junit:file",
    )
    result = _assess(
        clean_checks(),
        recommendations=recommendations_result([rec]),
        test_executions=[file_exec],
    )
    assert _trace(result, "rec:case").status == Trace.NO_EXECUTION_EVIDENCE


def test_file_scope_recommendation_matches_exact_file_identifier():
    rec = recommendation("rec:file", test_case_id=None)
    file_exec = TestExecutionRecord(
        test_execution_id="texec:file",
        repository_id=VE_REPO,
        revision=VE_HEAD,
        test_file_id="tf:tests/test_auth.py",
        execution_status=ValidationExecutionStatus.EXECUTED,
        result=Observed.PASSED,
        source_reference="junit:file",
    )
    result = _assess(
        clean_checks(),
        recommendations=recommendations_result([rec]),
        test_executions=[file_exec],
    )
    assert _trace(result, "rec:file").status == Trace.COVERED


# ------------------------------------------------- 9–10. duplicates/conflicts


def test_duplicate_check_identity_preserved_and_conflict_reported():
    result = _assess(duplicate_identity_checks())
    units = [c for c in result.checks if c.check_id == "chk-unit"]
    assert len(units) == 2  # nothing silently discarded
    assert {c.observed_result for c in units} == {Observed.PASSED, Observed.FAILED}
    for unit in units:
        assert Code.DUPLICATE_CHECK_IDENTITY in unit.issue_codes
        assert Code.CONFLICTING_RESULTS in unit.issue_codes
    assert len({c.assessment_id for c in result.checks}) == len(result.checks)


def test_duplicate_identity_with_same_result_is_duplicate_not_conflict():
    result = _assess(duplicate_identity_same_result_checks())
    assert Code.DUPLICATE_CHECK_IDENTITY in _codes(result)
    assert Code.CONFLICTING_RESULTS not in _codes(result)


def test_rerun_with_conflicting_results_preserved_without_choosing_winner():
    result = _assess(rerun_conflict_checks())
    attempts = [c for c in result.checks if c.name == "unit-tests"]
    assert len(attempts) == 2
    assert all(Code.CONFLICTING_RESULTS in c.issue_codes for c in attempts)
    assert Code.DUPLICATE_CHECK_IDENTITY not in _codes(result)


def test_upstream_collapsed_duplicates_reported_as_limitation():
    import asyncio

    validation = asyncio.run(
        MockContinuousIntegrationProvider().get_validation_for_pull_request(
            CI_FIXTURE_REPOSITORY_ID, CI_DUPLICATE_CHECKS_PR
        )
    )
    result = assess_validation_evidence(
        ValidationEvidenceRequest(
            repository_id=CI_FIXTURE_REPOSITORY_ID,
            revision=CI_HEAD_SHA,
            pull_request_number=CI_DUPLICATE_CHECKS_PR,
        ),
        ci_validation=validation,
    )
    assert Code.DUPLICATE_CHECK_IDENTITY in _codes(result)


# ------------------------------------------------- 11–13. provider/incomplete


@pytest.mark.asyncio
async def test_unavailable_provider_is_not_a_pass():
    service = ValidationEvidenceService(FixtureContinuousIntegrationProvider())
    result = await service.assess(_request())
    assert result.provider_status == ValidationProviderStatus.UNAVAILABLE
    assert result.evidence_completeness == ValidationEvidenceCompleteness.UNAVAILABLE
    assert result.summary.by_observed_result.get("passed", 0) == 0


@pytest.mark.asyncio
async def test_failed_provider_reported_explicitly():
    service = ValidationEvidenceService(FailingContinuousIntegrationProvider())
    result = await service.assess(_request())
    assert result.provider_status == ValidationProviderStatus.FAILED
    assert Code.PROVIDER_FAILED in _codes(result)
    assert any("ProviderUnavailableError" in lim for lim in result.limitations)
    assert result.evidence_completeness == ValidationEvidenceCompleteness.UNAVAILABLE


@pytest.mark.asyncio
async def test_no_provider_configured():
    result = await ValidationEvidenceService(None).assess(_request())
    assert result.provider_status == ValidationProviderStatus.NOT_CONFIGURED
    assert Code.PROVIDER_NOT_CONFIGURED in _codes(result)


def test_incomplete_provider_response():
    partial = _assess(
        validation=ci_validation(clean_checks(), availability=Availability.PARTIAL)
    )
    assert partial.provider_status == ValidationProviderStatus.PARTIAL
    assert Code.INCOMPLETE_PROVIDER_RESPONSE in _codes(partial)
    assert partial.evidence_completeness == ValidationEvidenceCompleteness.PARTIAL
    empty = _assess(validation=ci_validation([]))
    assert Code.INCOMPLETE_PROVIDER_RESPONSE in _codes(empty)


def test_missing_result_and_unobserved_required_check():
    result = _assess([ci_check("chk-unit", "unit-tests", Status.PASSED)])
    lint = _by_name(result, "lint")
    assert lint.synthesized_from_configuration
    assert lint.observed_result == Observed.MISSING
    assert Code.REQUIRED_CHECK_NOT_OBSERVED in _codes(result)
    full = _assess(all_status_checks())
    assert Code.MISSING_RESULT in _by_name(full, "security").issue_codes
    assert full.evidence_completeness == ValidationEvidenceCompleteness.PARTIAL


def test_clean_evidence_is_complete_and_failed_result_still_complete_evidence():
    clean = _assess(clean_checks())
    assert clean.evidence_completeness == ValidationEvidenceCompleteness.COMPLETE
    assert clean.issues == []
    failed = _assess(
        [
            ci_check("chk-unit", "unit-tests", Status.FAILED),
            ci_check("chk-lint", "lint", Status.PASSED),
        ]
    )
    # Completeness describes the evidence, not a pass/fail verdict.
    assert failed.evidence_completeness == ValidationEvidenceCompleteness.COMPLETE
    assert _by_name(failed, "unit-tests").observed_result == Observed.FAILED


# ------------------------------------------- 14–15. repository / revision


def test_same_repository_and_revision_matched():
    result = _assess(clean_checks())
    assert all(c.identity_status == ValidationIdentityStatus.MATCHED for c in result.checks)


def test_repository_revision_and_missing_revision_mismatches():
    result = _assess(mismatch_checks())
    assert _by_name(result, "lint").identity_status == ValidationIdentityStatus.REPOSITORY_MISMATCH
    assert _by_name(result, "docs").identity_status == ValidationIdentityStatus.REVISION_MISMATCH
    assert _by_name(result, "types").identity_status == ValidationIdentityStatus.REVISION_MISSING
    assert {Code.REPOSITORY_MISMATCH, Code.REVISION_MISMATCH, Code.MISSING_REVISION} <= _codes(
        result
    )


def test_envelope_identity_mismatch():
    result = _assess(
        validation=ci_validation(clean_checks(), repository_id=VE_OTHER_REPO, head=VE_OTHER_SHA)
    )
    envelope_codes = {i.code for i in result.issues if i.subject_kind.value == "envelope"}
    assert Code.REPOSITORY_MISMATCH in envelope_codes


def test_mismatched_evidence_never_reported_as_covered():
    result = _traceability_result()
    repo = _trace(result, "rec:repo-mismatch")
    rev = _trace(result, "rec:revision-mismatch")
    assert repo.status == Trace.UNRESOLVED and not repo.covered
    assert Code.REPOSITORY_MISMATCH in repo.issue_codes
    assert rev.status == Trace.UNRESOLVED and not rev.covered
    assert Code.REVISION_MISMATCH in rev.issue_codes


def test_mismatched_link_and_recommendation_not_covered():
    rec = recommendation("rec:m", test_case_id="tc:m", revision=VE_OTHER_SHA)
    link = RecommendationValidationLink(
        link_id="link:m",
        repository_id=VE_REPO,
        recommendation_id="rec:m",
        check_id="chk-unit",
        source_reference="map:m",
    )
    result = _assess(
        clean_checks(),
        recommendations=recommendations_result([rec], revision=VE_OTHER_SHA),
        recommendation_links=[link],
    )
    trace = _trace(result, "rec:m")
    assert trace.status == Trace.UNRESOLVED and not trace.covered
    bad_link = RecommendationValidationLink(
        link_id="link:other-repo",
        repository_id=VE_OTHER_REPO,
        recommendation_id="rec:n",
        check_id="chk-unit",
        source_reference="map:n",
    )
    result2 = _assess(
        clean_checks(),
        recommendations=recommendations_result([recommendation("rec:n", test_case_id="tc:n")]),
        recommendation_links=[bad_link],
    )
    assert _trace(result2, "rec:n").status == Trace.UNRESOLVED


def test_missing_source_identity_and_execution_identifier():
    check = ci_check("chk-unit", "unit-tests", Status.PASSED, external_id=None, url=None)
    result = _assess([check, ci_check("chk-lint", "lint", Status.PASSED)])
    unit = _by_name(result, "unit-tests")
    assert Code.MISSING_SOURCE_IDENTITY in unit.issue_codes
    assert Code.MISSING_EXECUTION_IDENTIFIER in unit.issue_codes


def test_mismatched_supplementary_records_are_not_applied():
    config = CheckConfigurationRecord(
        configuration_id="cfg:other",
        repository_id=VE_OTHER_REPO,
        check_name="unit-tests",
        configured=False,
        source_reference="x",
    )
    execution = CheckExecutionRecord(
        execution_id="exec:old",
        check_id="chk-unit",
        repository_id=VE_REPO,
        revision=VE_OTHER_SHA,
        execution_status=ValidationExecutionStatus.NOT_EXECUTED,
        source_reference="y",
    )
    result = _assess(clean_checks(), check_configurations=[config], check_executions=[execution])
    unit = _by_name(result, "unit-tests")
    assert unit.configuration_status == ValidationConfigurationStatus.CONFIGURED
    assert unit.execution_status == ValidationExecutionStatus.EXECUTED
    assert {Code.REPOSITORY_MISMATCH, Code.REVISION_MISMATCH} <= _codes(result)


# ------------------------------------------------------- 16. determinism


@pytest.mark.asyncio
async def test_deterministic_repeated_execution():
    first = _traceability_result().model_dump(mode="json")
    second = _traceability_result().model_dump(mode="json")
    assert first == second
    reversed_request = _traceability_request()
    reversed_request = reversed_request.model_copy(
        update={
            "recommendation_links": list(reversed(reversed_request.recommendation_links)),
            "test_executions": list(reversed(reversed_request.test_executions)),
        }
    )
    third = assess_validation_evidence(
        reversed_request, ci_validation=ci_validation(list(reversed(traceability_checks())))
    ).model_dump(mode="json")
    assert third["recommendation_traces"] == first["recommendation_traces"]
    assert third["issues"] == first["issues"]
    assert [c["check_id"] for c in third["checks"]] == [c["check_id"] for c in first["checks"]]


# ------------------------------------------------------- 17. provenance


def test_source_provenance_preserved():
    result = _assess(all_status_checks())
    unit = _by_name(result, "unit-tests")
    assert unit.check_id == "chk-unit"
    assert unit.source_url == "https://example.invalid/checks/chk-unit"
    assert unit.execution_id == "run-chk-unit"
    assert unit.workflow_name == "ci"
    assert unit.started_at is not None and unit.completed_at is not None
    assert unit.revision == VE_HEAD and unit.pull_request_number == VE_PR
    assert result.ci_validation_reference == f"{VE_REPO}:{VE_PR}"
    trace = _trace(_traceability_result(), "rec:executed")
    sources = {t.source_reference for t in trace.targets}
    assert "junit:unit-tests#test_login" in sources


# -------------------------------------------- 18–19. no inference / coverage


def test_no_inference_from_filenames_or_check_names():
    # rec:no-evidence's file is literally "tests/unit-tests.py" and a passing
    # "unit-tests" check exists — still no association.
    trace = _trace(_traceability_result(), "rec:no-evidence")
    assert trace.status == Trace.NO_EXECUTION_EVIDENCE
    assert trace.targets == []


def test_passing_checks_do_not_imply_recommendation_coverage():
    recs = recommendations_result(
        [recommendation("rec:a", test_case_id="tc:a"), recommendation("rec:b", test_case_id=None)]
    )
    result = _assess(clean_checks(), recommendations=recs)
    assert result.evidence_completeness == ValidationEvidenceCompleteness.PARTIAL
    assert all(t.status == Trace.NO_EXECUTION_EVIDENCE for t in result.recommendation_traces)
    assert not any(t.covered for t in result.recommendation_traces)
    text = " ".join(result.limitations).lower()
    assert "not line, branch, or behavioural code coverage" in text
    dumped = result.model_dump_json().lower()
    assert "line_coverage" not in dumped and "branch_coverage" not in dumped


def test_covered_requires_full_chain_by_contract():
    with pytest.raises(ValueError):
        RecommendationValidationTrace(
            recommendation_id="r",
            repository_id=VE_REPO,
            revision=VE_HEAD,
            test_file_id="tf",
            test_file_path="t.py",
            status=Trace.COVERED,
            explicit_relationship=True,
            configured=False,
            executed=False,
            observed=True,
            covered=True,
            explanation="x",
        )


# ------------------------------------------------- 20–21. no mutation


def test_no_mutation_of_phase56_recommendations():
    recs = recommendations_result(traceability_recommendations())
    before = recs.model_dump(mode="json")
    request = _traceability_request().model_copy(update={"recommendations": recs})
    result = assess_validation_evidence(request, ci_validation=ci_validation(traceability_checks()))
    assert recs.model_dump(mode="json") == before
    trace_fields = set(RecommendationValidationTrace.model_fields)
    assert not {"score", "priority", "priority_label", "confidence"} & trace_fields
    assert [t.recommendation_id for t in result.recommendation_traces] == [
        r.recommendation_id for r in recs.recommendations
    ]


@pytest.mark.asyncio
async def test_no_mutation_of_phase55_risk_scores():
    provider = MockContinuousIntegrationProvider()
    validation = await provider.get_validation_for_pull_request(
        CI_FIXTURE_REPOSITORY_ID, CI_ALL_PASSED_PR
    )
    risk_request = RiskAssessmentRequest(
        repository_id=CI_FIXTURE_REPOSITORY_ID,
        head_revision=CI_HEAD_SHA,
        include_ci_validation=True,
        pull_request_number=CI_ALL_PASSED_PR,
    )
    evaluator = CiValidationEvaluator()
    before_input = validation.model_dump(mode="json")
    risk_before = evaluator.evaluate_dimension(
        RiskEvaluationInput(request=risk_request, ci_validation=validation)
    ).model_dump(mode="json")
    assess_validation_evidence(
        ValidationEvidenceRequest(
            repository_id=CI_FIXTURE_REPOSITORY_ID,
            revision=CI_HEAD_SHA,
            pull_request_number=CI_ALL_PASSED_PR,
        ),
        ci_validation=validation,
    )
    risk_after = evaluator.evaluate_dimension(
        RiskEvaluationInput(request=risk_request, ci_validation=validation)
    ).model_dump(mode="json")
    assert validation.model_dump(mode="json") == before_input
    assert risk_after == risk_before
    assert "score" not in ValidationEvidenceResult.model_fields


# --------------------------------------------- service / DI / boundaries


@pytest.mark.asyncio
async def test_service_reuses_supplied_evidence_without_calling_provider():
    provider = FixtureContinuousIntegrationProvider()
    service = ValidationEvidenceService(provider)
    result = await service.assess(_request(ci_validation=ci_validation(clean_checks())))
    assert provider.calls == []
    assert result.provider_status == ValidationProviderStatus.AVAILABLE
    assert result.checks[0].provider == "supplied_ci_validation"


@pytest.mark.asyncio
async def test_service_fetches_by_pull_request_and_by_revision():
    envelope = ci_validation(clean_checks())
    provider = FixtureContinuousIntegrationProvider(
        by_pull_request={(VE_REPO, VE_PR): envelope},
        by_revision={(VE_REPO, VE_HEAD): envelope},
    )
    service = ValidationEvidenceService(provider)
    by_pr = await service.assess(_request())
    by_rev = await service.assess(_request(pull_request_number=None))
    assert [c[0] for c in provider.calls] == ["pull_request", "revision"]
    assert by_pr.evidence_completeness == ValidationEvidenceCompleteness.COMPLETE
    assert by_rev.summary.checks_total == 2


@pytest.mark.asyncio
async def test_service_fetch_disabled():
    provider = FixtureContinuousIntegrationProvider()
    result = await ValidationEvidenceService(provider).assess(
        _request(fetch_ci_validation=False)
    )
    assert provider.calls == []
    assert result.provider_status == ValidationProviderStatus.NOT_CONFIGURED


@pytest.mark.asyncio
async def test_service_consumes_pipeline_result_recommendations():
    pipeline = TestRecommendationPipelineResult(
        result_id="pipeline:x",
        repository_id=VE_REPO,
        base_revision="1" * 40,
        revision=VE_HEAD,
        status=TestPipelineStatus.COMPLETE,
        recommendations=recommendations_result(traceability_recommendations()),
        explanation="fixture",
    )
    service = create_validation_evidence_service(
        continuous_integration=FixtureContinuousIntegrationProvider()
    )
    result = await service.assess(
        _traceability_request(ci_validation=ci_validation(traceability_checks())).model_copy(
            update={"recommendations": None, "pipeline_result": pipeline}
        )
    )
    assert _trace(result, "rec:executed").status == Trace.COVERED
    empty_pipeline = pipeline.model_copy(update={"recommendations": None})
    missing = await service.assess(
        _request(ci_validation=ci_validation(clean_checks()), pipeline_result=empty_pipeline)
    )
    assert Code.RECOMMENDATIONS_UNAVAILABLE in _codes(missing)


@pytest.mark.asyncio
async def test_dependency_injection_defaults():
    service = create_validation_evidence_service()
    assert isinstance(service, ValidationEvidenceAssessor)
    injected = get_validation_evidence_service(MockContinuousIntegrationProvider())
    assert isinstance(injected, ValidationEvidenceService)
    result = await service.assess(
        ValidationEvidenceRequest(
            repository_id=CI_FIXTURE_REPOSITORY_ID,
            revision=CI_HEAD_SHA,
            pull_request_number=CI_ALL_PASSED_PR,
        )
    )
    assert result.provider_status == ValidationProviderStatus.AVAILABLE
    assert result.checks


def test_no_public_http_route_added():
    from app.main import app

    paths = [getattr(route, "path", "") for route in app.routes]
    assert not any("validation-evidence" in p or "validation_evidence" in p for p in paths)


def test_module_does_not_execute_code_or_call_network():
    forbidden = {"subprocess", "socket", "httpx", "requests", "urllib", "aiohttp", "os"}
    for source in MODULE10_SOURCES:
        tree = ast.parse(source.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                names = {(node.module or "").split(".")[0]}
            else:
                continue
            assert not names & forbidden, (source.name, names)
        text = source.read_text()
        for token in ("exec(", "eval(", "pytest.main", "anthropic", "openai"):
            assert token not in text, (source.name, token)


def test_supplementary_contract_validation():
    with pytest.raises(ValueError):
        TestExecutionRecord(
            test_execution_id="t",
            repository_id=VE_REPO,
            execution_status=ValidationExecutionStatus.EXECUTED,
        )
    with pytest.raises(ValueError):
        RecommendationValidationLink(link_id="l", repository_id=VE_REPO, check_id="c")
    with pytest.raises(ValueError):
        RecommendationValidationLink(
            link_id="l", repository_id=VE_REPO, recommendation_id="r"
        )
