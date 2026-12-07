"""Deterministic Module 10 validation-evidence fixtures.

Builds Phase 5.5.3 ``ContinuousIntegrationValidationResult`` records directly
(without ``normalize_checks``) so duplicate and conflicting check records are
preserved for Module 10 to report. The Phase 5.5.3 mock provider is unchanged.

No live GitHub, CI, or network access. Nothing here executes tests.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.change_intelligence.providers.errors import ProviderUnavailableError
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationCheckEvidence,
    ContinuousIntegrationCheckRequirement,
    ContinuousIntegrationCheckStatus,
    ContinuousIntegrationRequirementProvenance,
    ContinuousIntegrationValidationAvailability,
    ContinuousIntegrationValidationResult,
)
from app.change_intelligence.schemas.context import SourceSystem
from app.change_intelligence.schemas.test_impact import TestImpactType
from app.change_intelligence.schemas.test_prioritization import (
    PrioritizedTestRecommendation,
    TestPrioritizationResult,
    TestPrioritizationStatus,
    TestPriorityLabel,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestRecommendationConfidence,
    TestRecommendationPriority,
    TestRelationshipScope,
)
from app.change_intelligence.schemas.validation_evidence import (
    CheckConfigurationRecord,
    CheckExecutionRecord,
    RecommendationValidationLink,
    TestExecutionRecord,
    ValidationExecutionStatus,
    ValidationObservedResult,
)

FIXTURE_TIME = datetime(2026, 3, 5, 12, 0, tzinfo=UTC)
VE_REPO = "github:repository:validation-evidence-fixture"
VE_OTHER_REPO = "github:repository:validation-evidence-other"
VE_BASE = "1" * 40
VE_HEAD = "2" * 40
VE_OTHER_SHA = "3" * 40
VE_PR = 1001

Status = ContinuousIntegrationCheckStatus
Requirement = ContinuousIntegrationCheckRequirement
Provenance = ContinuousIntegrationRequirementProvenance
Availability = ContinuousIntegrationValidationAvailability

REQUIRED_NAMES = ["unit-tests", "lint"]


def ci_check(
    check_id: str,
    name: str,
    status: ContinuousIntegrationCheckStatus,
    *,
    requirement: ContinuousIntegrationCheckRequirement = Requirement.REQUIRED,
    provenance: ContinuousIntegrationRequirementProvenance = Provenance.CONFIGURED_LIST,
    repository_id: str = VE_REPO,
    commit_sha: str | None = VE_HEAD,
    started: bool = True,
    completed_at: datetime | None = FIXTURE_TIME,
    external_id: str | None = "auto",
    url: str | None = "auto",
    workflow_name: str | None = "ci",
) -> ContinuousIntegrationCheckEvidence:
    return ContinuousIntegrationCheckEvidence(
        check_id=check_id,
        name=name,
        status=status,
        repository_id=repository_id,
        pull_request_number=VE_PR,
        commit_sha=commit_sha,
        expected_commit_sha=VE_HEAD,
        started_at=FIXTURE_TIME if started else None,
        completed_at=completed_at,
        url=f"https://example.invalid/checks/{check_id}" if url == "auto" else url,
        external_id=f"run-{check_id}" if external_id == "auto" else external_id,
        requirement=requirement,
        requirement_provenance=provenance,
        workflow_name=workflow_name,
        explanation=f"{name} -> {status.value}",
    )


def ci_validation(
    checks: list[ContinuousIntegrationCheckEvidence],
    *,
    availability: ContinuousIntegrationValidationAvailability = Availability.AVAILABLE,
    required_configured: bool = True,
    required_names: list[str] | None = None,
    repository_id: str = VE_REPO,
    head: str | None = VE_HEAD,
    limitations: list[str] | None = None,
) -> ContinuousIntegrationValidationResult:
    return ContinuousIntegrationValidationResult(
        repository_id=repository_id,
        pull_request_number=VE_PR,
        head_commit_sha=head,
        availability=availability,
        checks=list(checks),
        required_checks_configured=required_configured,
        required_check_names=(
            list(REQUIRED_NAMES if required_names is None else required_names)
            if required_configured
            else []
        ),
        analyzed_at=FIXTURE_TIME,
        limitations=list(limitations or []),
        explanation=f"Module 10 fixture: {len(checks)} check(s)",
    )


# ---------------------------------------------------------------- check sets


def all_status_checks() -> list[ContinuousIntegrationCheckEvidence]:
    """Required/optional pass/fail plus pending, cancelled, skipped, missing."""
    return [
        ci_check("chk-unit", "unit-tests", Status.PASSED),
        ci_check("chk-lint", "lint", Status.FAILED),
        ci_check("chk-docs", "docs", Status.PASSED, requirement=Requirement.OPTIONAL),
        ci_check("chk-bench", "bench", Status.FAILED, requirement=Requirement.OPTIONAL),
        ci_check(
            "chk-integration",
            "integration",
            Status.PENDING,
            requirement=Requirement.OPTIONAL,
            completed_at=None,
        ),
        ci_check(
            "chk-e2e", "e2e", Status.CANCELLED, requirement=Requirement.OPTIONAL
        ),
        ci_check(
            "chk-perf",
            "perf",
            Status.SKIPPED,
            requirement=Requirement.OPTIONAL,
            started=False,
        ),
        ci_check(
            "chk-security",
            "security",
            Status.MISSING,
            commit_sha=None,
            started=False,
            completed_at=None,
            external_id=None,
            url=None,
        ),
    ]


def clean_checks() -> list[ContinuousIntegrationCheckEvidence]:
    return [
        ci_check("chk-unit", "unit-tests", Status.PASSED),
        ci_check("chk-lint", "lint", Status.PASSED),
    ]


def duplicate_identity_checks() -> list[ContinuousIntegrationCheckEvidence]:
    """Same check_id twice with conflicting results."""
    return [
        ci_check("chk-unit", "unit-tests", Status.FAILED),
        ci_check("chk-unit", "unit-tests", Status.PASSED),
        ci_check("chk-lint", "lint", Status.PASSED),
    ]


def duplicate_identity_same_result_checks() -> list[ContinuousIntegrationCheckEvidence]:
    return [
        ci_check("chk-unit", "unit-tests", Status.PASSED),
        ci_check("chk-unit", "unit-tests", Status.PASSED),
        ci_check("chk-lint", "lint", Status.PASSED),
    ]


def rerun_conflict_checks() -> list[ContinuousIntegrationCheckEvidence]:
    """Different check_ids, same name/workflow/revision, conflicting results."""
    return [
        ci_check(
            "chk-unit-attempt-1",
            "unit-tests",
            Status.FAILED,
            completed_at=datetime(2026, 3, 5, 11, 0, tzinfo=UTC),
        ),
        ci_check("chk-unit-attempt-2", "unit-tests", Status.PASSED),
        ci_check("chk-lint", "lint", Status.PASSED),
    ]


def mismatch_checks() -> list[ContinuousIntegrationCheckEvidence]:
    return [
        ci_check("chk-unit", "unit-tests", Status.PASSED),
        ci_check("chk-lint", "lint", Status.PASSED, repository_id=VE_OTHER_REPO),
        ci_check(
            "chk-docs",
            "docs",
            Status.PASSED,
            requirement=Requirement.OPTIONAL,
            commit_sha=VE_OTHER_SHA,
        ),
        ci_check(
            "chk-types",
            "types",
            Status.PASSED,
            requirement=Requirement.OPTIONAL,
            commit_sha=None,
        ),
    ]


def unknown_requirement_checks() -> list[ContinuousIntegrationCheckEvidence]:
    return [
        ci_check(
            "chk-unit",
            "unit-tests",
            Status.PASSED,
            requirement=Requirement.UNKNOWN,
            provenance=Provenance.NOT_CONFIGURED,
        ),
        ci_check(
            "chk-integration",
            "integration",
            Status.FAILED,
            requirement=Requirement.UNKNOWN,
            provenance=Provenance.NOT_CONFIGURED,
        ),
    ]


# --------------------------------------------------------- recommendations


def recommendation(
    recommendation_id: str,
    *,
    test_case_id: str | None,
    test_file_id: str = "tf:tests/test_auth.py",
    test_file_path: str = "tests/test_auth.py",
    repository_id: str = VE_REPO,
    revision: str = VE_HEAD,
    score: int = 100,
    priority: TestRecommendationPriority = TestRecommendationPriority.P0,
) -> PrioritizedTestRecommendation:
    scope = (
        TestRelationshipScope.FILE
        if test_case_id is None
        else TestRelationshipScope.TEST_CASE
    )
    return PrioritizedTestRecommendation(
        recommendation_id=recommendation_id,
        repository_id=repository_id,
        base_revision=VE_BASE,
        revision=revision,
        test_file_id=test_file_id,
        test_file_path=test_file_path,
        test_case_id=test_case_id,
        test_name=None if test_case_id is None else test_case_id.split("::")[-1],
        scope=scope,
        score=score,
        priority=priority,
        priority_label=TestPriorityLabel.CRITICAL,
        impact_type=TestImpactType.DIRECT,
        confidence=TestRecommendationConfidence.HIGH,
        score_explanation=f"Score {score}",
        priority_explanation=f"{priority.value}",
        explanation="fixture recommendation",
    )


def recommendations_result(
    items: list[PrioritizedTestRecommendation],
    *,
    repository_id: str = VE_REPO,
    revision: str = VE_HEAD,
) -> TestPrioritizationResult:
    return TestPrioritizationResult(
        result_id="testpri:validation-evidence",
        repository_id=repository_id,
        base_revision=VE_BASE,
        revision=revision,
        status=(
            TestPrioritizationStatus.COMPLETE if items else TestPrioritizationStatus.EMPTY
        ),
        recommendations=list(items),
        explanation="fixture recommendations",
    )


def traceability_recommendations() -> list[PrioritizedTestRecommendation]:
    """One recommendation per traceability scenario."""
    return [
        # Executed with explicit link to an executed check + test record.
        recommendation("rec:executed", test_case_id="tc:test_login"),
        # Configured but not executed (linked check explicitly not executed).
        recommendation("rec:configured-not-run", test_case_id="tc:test_logout"),
        # No execution evidence at all; its file name matches a check name.
        recommendation(
            "rec:no-evidence",
            test_case_id="tc:test_unit_tests",
            test_file_id="tf:tests/unit-tests.py",
            test_file_path="tests/unit-tests.py",
        ),
        # Ambiguous: link to a check_id that resolves to duplicate records.
        recommendation("rec:ambiguous", test_case_id="tc:test_refresh"),
        # Repository mismatch on the linked test execution.
        recommendation("rec:repo-mismatch", test_case_id="tc:test_session"),
        # Revision mismatch on the linked test execution.
        recommendation("rec:revision-mismatch", test_case_id="tc:test_token"),
        # Linked to a pending check (execution unknown).
        recommendation("rec:pending", test_case_id="tc:test_profile"),
    ]


def traceability_checks() -> list[ContinuousIntegrationCheckEvidence]:
    return [
        ci_check("chk-unit", "unit-tests", Status.PASSED),
        ci_check("chk-lint", "lint", Status.PASSED),
        ci_check(
            "chk-auth-suite",
            "auth-suite",
            Status.SKIPPED,
            requirement=Requirement.OPTIONAL,
            started=False,
        ),
        ci_check(
            "chk-dup", "dup-suite", Status.PASSED, requirement=Requirement.OPTIONAL
        ),
        ci_check(
            "chk-dup", "dup-suite", Status.FAILED, requirement=Requirement.OPTIONAL
        ),
        ci_check(
            "chk-profile",
            "profile-suite",
            Status.PENDING,
            requirement=Requirement.OPTIONAL,
            completed_at=None,
            started=False,
        ),
    ]


def traceability_configurations() -> list[CheckConfigurationRecord]:
    return [
        CheckConfigurationRecord(
            configuration_id="cfg:auth-suite",
            repository_id=VE_REPO,
            check_name="auth-suite",
            check_id="chk-auth-suite",
            source_reference="workflow:.github/workflows/ci.yml#auth-suite",
        ),
    ]


def traceability_check_executions() -> list[CheckExecutionRecord]:
    return [
        CheckExecutionRecord(
            execution_id="exec:auth-suite",
            check_id="chk-auth-suite",
            repository_id=VE_REPO,
            revision=VE_HEAD,
            execution_status=ValidationExecutionStatus.NOT_EXECUTED,
            run_id="run:auth-suite:1",
            source_reference="ci-run:auth-suite:1",
        ),
    ]


def traceability_test_executions() -> list[TestExecutionRecord]:
    return [
        TestExecutionRecord(
            test_execution_id="texec:login",
            repository_id=VE_REPO,
            revision=VE_HEAD,
            test_case_id="tc:test_login",
            check_id="chk-unit",
            execution_status=ValidationExecutionStatus.EXECUTED,
            result=ValidationObservedResult.PASSED,
            source_reference="junit:unit-tests#test_login",
        ),
        TestExecutionRecord(
            test_execution_id="texec:session",
            repository_id=VE_OTHER_REPO,
            revision=VE_HEAD,
            test_case_id="tc:test_session",
            execution_status=ValidationExecutionStatus.EXECUTED,
            result=ValidationObservedResult.PASSED,
            source_reference="junit:other#test_session",
        ),
        TestExecutionRecord(
            test_execution_id="texec:token",
            repository_id=VE_REPO,
            revision=VE_OTHER_SHA,
            test_case_id="tc:test_token",
            execution_status=ValidationExecutionStatus.EXECUTED,
            result=ValidationObservedResult.PASSED,
            source_reference="junit:unit-tests@old#test_token",
        ),
    ]


def traceability_links() -> list[RecommendationValidationLink]:
    return [
        RecommendationValidationLink(
            link_id="link:executed",
            repository_id=VE_REPO,
            revision=VE_HEAD,
            recommendation_id="rec:executed",
            check_id="chk-unit",
            source_reference="ci-test-map:unit-tests",
        ),
        RecommendationValidationLink(
            link_id="link:configured-not-run",
            repository_id=VE_REPO,
            revision=VE_HEAD,
            recommendation_id="rec:configured-not-run",
            check_id="chk-auth-suite",
            source_reference="ci-test-map:auth-suite",
        ),
        RecommendationValidationLink(
            link_id="link:ambiguous",
            repository_id=VE_REPO,
            revision=VE_HEAD,
            recommendation_id="rec:ambiguous",
            check_id="chk-dup",
            source_reference="ci-test-map:dup-suite",
        ),
        RecommendationValidationLink(
            link_id="link:pending",
            repository_id=VE_REPO,
            revision=VE_HEAD,
            test_case_id="tc:test_profile",
            check_id="chk-profile",
            source_reference="ci-test-map:profile-suite",
        ),
    ]


# ---------------------------------------------------------------- providers


class FixtureContinuousIntegrationProvider:
    """Returns fixture envelopes verbatim (no duplicate collapsing)."""

    def __init__(
        self,
        *,
        by_pull_request: dict[tuple[str, int], ContinuousIntegrationValidationResult]
        | None = None,
        by_revision: dict[tuple[str, str], ContinuousIntegrationValidationResult]
        | None = None,
    ) -> None:
        self._by_pr = dict(by_pull_request or {})
        self._by_revision = dict(by_revision or {})
        self.calls: list[tuple[str, str, object]] = []

    async def get_validation_for_pull_request(
        self,
        repository_id: str,
        pull_request_number: int,
        *,
        expected_commit_sha: str | None = None,
    ) -> ContinuousIntegrationValidationResult:
        self.calls.append(("pull_request", repository_id, pull_request_number))
        result = self._by_pr.get((repository_id, pull_request_number))
        if result is None:
            return _unavailable(repository_id, expected_commit_sha)
        return result.model_copy(deep=True)

    async def get_validation_for_revision(
        self, repository_id: str, revision: str
    ) -> ContinuousIntegrationValidationResult:
        self.calls.append(("revision", repository_id, revision))
        result = self._by_revision.get((repository_id, revision))
        if result is None:
            return _unavailable(repository_id, revision)
        return result.model_copy(deep=True)


class FailingContinuousIntegrationProvider:
    """Raises on every call to exercise explicit provider-failure handling."""

    async def get_validation_for_pull_request(
        self,
        repository_id: str,
        pull_request_number: int,
        *,
        expected_commit_sha: str | None = None,
    ) -> ContinuousIntegrationValidationResult:
        raise ProviderUnavailableError(SourceSystem.GITHUB, "fixture CI provider down")

    async def get_validation_for_revision(
        self, repository_id: str, revision: str
    ) -> ContinuousIntegrationValidationResult:
        raise ProviderUnavailableError(SourceSystem.GITHUB, "fixture CI provider down")


def _unavailable(
    repository_id: str, head: str | None
) -> ContinuousIntegrationValidationResult:
    return ContinuousIntegrationValidationResult(
        repository_id=repository_id,
        pull_request_number=None,
        head_commit_sha=head,
        availability=Availability.UNAVAILABLE,
        checks=[],
        required_checks_configured=False,
        analyzed_at=FIXTURE_TIME,
        limitations=["No fixture CI evidence for this request"],
        explanation="CI validation evidence unavailable",
    )
