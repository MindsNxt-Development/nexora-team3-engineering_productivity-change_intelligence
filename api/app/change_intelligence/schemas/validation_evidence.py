"""Module 10 — Validation & CI Evidence contracts.

Reports what validation evidence exists for a proposed change. It does not
score risk (Phase 5.5 owns CI risk scoring), does not change test
recommendation priority (Phase 5.6 owns that), and does not decide merge or
deployment readiness.

Reused contracts (not redefined here):

* ``ContinuousIntegrationValidationResult`` / ``ContinuousIntegrationCheckEvidence``
  (Phase 5.5.3) — canonical CI check records, consumed verbatim.
* ``ContinuousIntegrationCheckRequirement`` / ``ContinuousIntegrationRequirementProvenance``
  — required / optional / unknown classification.
* ``TestPrioritizationResult`` / ``TestRecommendationPipelineResult`` (Phase 5.6)
  — recommendation identities only; scores and priorities are never copied or
  changed.

Five concepts are kept separate and never collapsed into one status:

* recommended — a Phase 5.6 recommendation exists;
* configured  — an authoritative source explicitly says the check/test is configured;
* executed    — an authoritative execution record explicitly says it ran;
* observed    — a result/execution record was received and retained;
* covered     — an explicit, verifiable relationship links the recommendation to
  executed validation evidence for the same repository and revision.

"Covered" is traceability coverage only. It is never line, branch, or
behavioural code coverage, and a passing check never implies it.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field, model_validator

from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationCheckRequirement,
    ContinuousIntegrationRequirementProvenance,
    ContinuousIntegrationValidationResult,
)
from app.change_intelligence.schemas.context import CanonicalContext
from app.change_intelligence.schemas.test_pipeline import (
    TestRecommendationPipelineResult,
)
from app.change_intelligence.schemas.test_prioritization import TestPrioritizationResult

# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class ValidationConfigurationStatus(StrEnum):
    """Whether an authoritative source explicitly says a check is configured."""

    CONFIGURED = "configured"
    NOT_CONFIGURED = "not_configured"
    UNKNOWN = "unknown"


class ValidationConfigurationBasis(StrEnum):
    """Which authoritative source established the configuration status."""

    CONFIGURATION_RECORD = "configuration_record"
    REQUIRED_CHECK_CONFIGURATION = "required_check_configuration"
    PROVIDER_REQUIREMENT_PROVENANCE = "provider_requirement_provenance"
    NONE = "none"


class ValidationExecutionStatus(StrEnum):
    """Whether an authoritative record explicitly says the check/test ran."""

    EXECUTED = "executed"
    NOT_EXECUTED = "not_executed"
    UNKNOWN = "unknown"


class ValidationExecutionBasis(StrEnum):
    """Which evidence established the execution status."""

    # A supplied CheckExecutionRecord / TestExecutionRecord.
    EXPLICIT_EXECUTION_RECORD = "explicit_execution_record"
    # A provider conclusion that can only be produced by a run (passed/failed,
    # cancelled after start) or that explicitly states it did not run (skipped).
    PROVIDER_CONCLUSION = "provider_conclusion"
    NONE = "none"


class ValidationObservedResult(StrEnum):
    """Source result preserved as received. Never upgraded to ``passed``."""

    PASSED = "passed"
    FAILED = "failed"
    PENDING = "pending"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"
    MISSING = "missing"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


class ValidationProviderStatus(StrEnum):
    """State of the CI evidence source for this assessment."""

    AVAILABLE = "available"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"
    NOT_CONFIGURED = "not_configured"


class ValidationIdentityStatus(StrEnum):
    """Repository / revision identity check against the assessed change."""

    MATCHED = "matched"
    REPOSITORY_MISMATCH = "repository_mismatch"
    REVISION_MISMATCH = "revision_mismatch"
    REVISION_MISSING = "revision_missing"


class ValidationEvidenceCompleteness(StrEnum):
    """Completeness of the evidence collection — not a pass/fail or readiness verdict."""

    COMPLETE = "complete"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"


class RecommendationTraceabilityStatus(StrEnum):
    """Traceability from one recommendation to validation evidence."""

    # Explicit relationship → executed evidence with an observed result,
    # same repository and revision. The result itself may be passed or failed.
    COVERED = "covered"
    # Explicit relationship → evidence that explicitly did not run.
    LINKED_NOT_EXECUTED = "linked_not_executed"
    # Explicit relationship → evidence whose execution or result is unknown.
    LINKED_EXECUTION_UNKNOWN = "linked_execution_unknown"
    # Relationship target is missing, mismatched, or otherwise unverifiable.
    UNRESOLVED = "unresolved"
    # Relationship resolves to several candidates or to conflicting results.
    AMBIGUOUS = "ambiguous"
    # No explicit relationship or authoritative identifier exists.
    NO_EXECUTION_EVIDENCE = "no_execution_evidence"


class ValidationEvidenceIssueCode(StrEnum):
    PROVIDER_NOT_CONFIGURED = "provider_not_configured"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_FAILED = "provider_failed"
    INCOMPLETE_PROVIDER_RESPONSE = "incomplete_provider_response"
    MISSING_RESULT = "missing_result"
    PENDING_RESULT = "pending_result"
    REQUIRED_CHECK_NOT_OBSERVED = "required_check_not_observed"
    REQUIREMENT_CONFIGURATION_MISSING = "requirement_configuration_missing"
    UNKNOWN_REQUIREMENT = "unknown_requirement"
    DUPLICATE_CHECK_IDENTITY = "duplicate_check_identity"
    CONFLICTING_RESULTS = "conflicting_results"
    REPOSITORY_MISMATCH = "repository_mismatch"
    REVISION_MISMATCH = "revision_mismatch"
    MISSING_REVISION = "missing_revision"
    MISSING_EXECUTION_IDENTIFIER = "missing_execution_identifier"
    MISSING_SOURCE_IDENTITY = "missing_source_identity"
    RECOMMENDATIONS_UNAVAILABLE = "recommendations_unavailable"
    RECOMMENDATION_WITHOUT_EXECUTION_EVIDENCE = (
        "recommendation_without_execution_evidence"
    )
    AMBIGUOUS_RECOMMENDATION_RELATIONSHIP = "ambiguous_recommendation_relationship"
    UNRESOLVED_RELATIONSHIP = "unresolved_relationship"
    ORPHAN_RELATIONSHIP = "orphan_relationship"


class ValidationEvidenceSubjectKind(StrEnum):
    ENVELOPE = "envelope"
    CHECK = "check"
    CONFIGURATION = "configuration"
    CHECK_EXECUTION = "check_execution"
    TEST_EXECUTION = "test_execution"
    RECOMMENDATION = "recommendation"
    RELATIONSHIP = "relationship"


class ValidationTargetKind(StrEnum):
    CHECK = "check"
    CHECK_EXECUTION = "check_execution"
    TEST_EXECUTION = "test_execution"


# ---------------------------------------------------------------------------
# Supplementary authoritative inputs (Phase 5.5.3 has no equivalent)
# ---------------------------------------------------------------------------


class CheckConfigurationRecord(CanonicalContext):
    """An authoritative statement that a CI check is (or is not) configured.

    Matched to observed checks by exact ``check_id`` when given, otherwise by
    exact check ``name`` — never by similarity. A test filename appearing in a
    workflow file is *not* a configuration record for that test.
    """

    configuration_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    check_name: str = Field(min_length=1)
    check_id: str | None = None
    revision: str | None = None
    workflow_name: str | None = None
    configured: bool = True
    source_reference: str | None = None
    explanation: str | None = None


class CheckExecutionRecord(CanonicalContext):
    """An authoritative execution record for one CI check run."""

    execution_id: str = Field(min_length=1)
    check_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    revision: str | None = None
    execution_status: ValidationExecutionStatus
    run_id: str | None = None
    workflow_run_id: str | None = None
    source_reference: str | None = None
    observed_at: datetime | None = None
    explanation: str | None = None


class TestExecutionRecord(CanonicalContext):
    """An authoritative record that a specific test ran (e.g. a test report).

    ``test_case_id`` / ``test_file_id`` must be the Phase 5.6 identifiers
    supplied by the source — they are compared by exact equality only.
    """

    __test__ = False

    test_execution_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    revision: str | None = None
    test_case_id: str | None = None
    test_file_id: str | None = None
    check_id: str | None = None
    execution_id: str | None = None
    execution_status: ValidationExecutionStatus
    result: ValidationObservedResult = ValidationObservedResult.UNKNOWN
    source_reference: str | None = None
    observed_at: datetime | None = None
    explanation: str | None = None

    @model_validator(mode="after")
    def _needs_test_identity(self) -> TestExecutionRecord:
        if self.test_case_id is None and self.test_file_id is None:
            raise ValueError("test execution record requires test_case_id or test_file_id")
        return self


class RecommendationValidationLink(CanonicalContext):
    """Explicit relationship between a recommendation and validation evidence.

    Subject: ``recommendation_id``, or an exact Phase 5.6 ``test_case_id`` /
    ``test_file_id``. Target: ``check_id``, ``execution_id`` and/or
    ``test_execution_id``. No field is ever matched by name similarity.
    """

    link_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    revision: str | None = None
    recommendation_id: str | None = None
    test_case_id: str | None = None
    test_file_id: str | None = None
    check_id: str | None = None
    execution_id: str | None = None
    test_execution_id: str | None = None
    source_reference: str | None = None
    explanation: str | None = None

    @model_validator(mode="after")
    def _needs_subject_and_target(self) -> RecommendationValidationLink:
        if not (self.recommendation_id or self.test_case_id or self.test_file_id):
            raise ValueError(
                "link requires recommendation_id, test_case_id, or test_file_id"
            )
        if not (self.check_id or self.execution_id or self.test_execution_id):
            raise ValueError(
                "link requires check_id, execution_id, or test_execution_id"
            )
        return self


# ---------------------------------------------------------------------------
# Assessment output
# ---------------------------------------------------------------------------


class ValidationEvidenceIssue(CanonicalContext):
    issue_id: str = Field(min_length=1)
    code: ValidationEvidenceIssueCode
    subject_kind: ValidationEvidenceSubjectKind
    subject_reference: str = Field(min_length=1)
    message: str = Field(min_length=1)
    related_references: list[str] = Field(default_factory=list)


class CheckValidationAssessment(CanonicalContext):
    """One CI check record, with each dimension reported independently."""

    assessment_id: str = Field(min_length=1)
    # Identity — check_id is None only when synthesized from required-check
    # configuration with no observed record.
    check_id: str | None = None
    name: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    revision: str | None = None
    pull_request_number: int | None = None
    provider: str = Field(min_length=1)
    workflow_name: str | None = None
    run_id: str | None = None
    execution_id: str | None = None
    source_url: str | None = None
    source_reference: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    # Requirement (reused Phase 5.5.3 classification, never upgraded).
    requirement: ContinuousIntegrationCheckRequirement
    requirement_provenance: ContinuousIntegrationRequirementProvenance
    # Configuration / execution / observation — independent dimensions.
    configuration_status: ValidationConfigurationStatus
    configuration_basis: ValidationConfigurationBasis
    execution_status: ValidationExecutionStatus
    execution_basis: ValidationExecutionBasis
    observed_result: ValidationObservedResult
    source_status: str | None = None
    result_observed: bool
    synthesized_from_configuration: bool = False
    identity_status: ValidationIdentityStatus
    issue_codes: list[ValidationEvidenceIssueCode] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


class RecommendationTraceTarget(CanonicalContext):
    """One resolved candidate target for a recommendation."""

    target_kind: ValidationTargetKind
    target_reference: str = Field(min_length=1)
    via: str = Field(min_length=1)  # link id or "test_execution_identifier"
    repository_id: str = Field(min_length=1)
    revision: str | None = None
    identity_status: ValidationIdentityStatus
    configuration_status: ValidationConfigurationStatus
    execution_status: ValidationExecutionStatus
    observed_result: ValidationObservedResult
    source_reference: str | None = None


class RecommendationValidationTrace(CanonicalContext):
    """Traceability for one Phase 5.6 recommendation (identity only, no priority)."""

    recommendation_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    test_file_id: str = Field(min_length=1)
    test_file_path: str = Field(min_length=1)
    test_case_id: str | None = None
    status: RecommendationTraceabilityStatus
    recommended: bool = True
    explicit_relationship: bool
    configured: bool
    executed: bool
    observed: bool
    covered: bool
    targets: list[RecommendationTraceTarget] = Field(default_factory=list)
    relationship_ids: list[str] = Field(default_factory=list)
    unresolved_references: list[str] = Field(default_factory=list)
    issue_codes: list[ValidationEvidenceIssueCode] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)

    @model_validator(mode="after")
    def _covered_requires_chain(self) -> RecommendationValidationTrace:
        if self.covered and not (
            self.explicit_relationship and self.executed and self.observed
        ):
            raise ValueError(
                "covered requires an explicit relationship, execution, and observation"
            )
        return self


class ValidationEvidenceSummary(CanonicalContext):
    """Counts per dimension. Deliberately no combined score."""

    checks_total: int = Field(default=0, ge=0)
    by_observed_result: dict[str, int] = Field(default_factory=dict)
    by_requirement: dict[str, int] = Field(default_factory=dict)
    by_configuration_status: dict[str, int] = Field(default_factory=dict)
    by_execution_status: dict[str, int] = Field(default_factory=dict)
    recommendations_total: int = Field(default=0, ge=0)
    by_traceability_status: dict[str, int] = Field(default_factory=dict)
    issues_by_code: dict[str, int] = Field(default_factory=dict)
    explanation: str = Field(
        default=(
            "Counts describe validation evidence only — not risk, readiness, "
            "recommendation priority, or measured code coverage"
        ),
        min_length=1,
    )


class ValidationEvidenceRequest(CanonicalContext):
    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    base_revision: str | None = None
    pull_request_number: int | None = Field(default=None, ge=1)
    # Supplied CI evidence is reused verbatim; the provider is not called.
    ci_validation: ContinuousIntegrationValidationResult | None = None
    fetch_ci_validation: bool = True
    recommendations: TestPrioritizationResult | None = None
    pipeline_result: TestRecommendationPipelineResult | None = None
    check_configurations: list[CheckConfigurationRecord] = Field(default_factory=list)
    check_executions: list[CheckExecutionRecord] = Field(default_factory=list)
    test_executions: list[TestExecutionRecord] = Field(default_factory=list)
    recommendation_links: list[RecommendationValidationLink] = Field(
        default_factory=list
    )


class ValidationEvidenceResult(CanonicalContext):
    schema_version: Literal["10.0"] = "10.0"
    result_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    base_revision: str | None = None
    pull_request_number: int | None = None
    provider_status: ValidationProviderStatus
    evidence_completeness: ValidationEvidenceCompleteness
    required_checks_configured: bool = False
    required_check_names: list[str] = Field(default_factory=list)
    ci_validation_reference: str | None = None
    recommendation_result_id: str | None = None
    checks: list[CheckValidationAssessment] = Field(default_factory=list)
    recommendation_traces: list[RecommendationValidationTrace] = Field(
        default_factory=list
    )
    issues: list[ValidationEvidenceIssue] = Field(default_factory=list)
    summary: ValidationEvidenceSummary = Field(default_factory=ValidationEvidenceSummary)
    analyzed_at: datetime | None = None
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


@runtime_checkable
class ValidationEvidenceAssessor(Protocol):
    async def assess(
        self, request: ValidationEvidenceRequest
    ) -> ValidationEvidenceResult: ...


class ValidationSourceRecords(CanonicalContext):
    """Explicit execution records reported by a CI test-report source.

    Records are source facts (e.g. JUnit results). An empty list means no
    execution evidence was reported; it never means a test passed.
    """

    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    pull_request_number: int | None = Field(default=None, ge=1)
    available: bool = True
    check_configurations: list[CheckConfigurationRecord] = Field(default_factory=list)
    check_executions: list[CheckExecutionRecord] = Field(default_factory=list)
    test_executions: list[TestExecutionRecord] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


@runtime_checkable
class ValidationEvidenceSourceProvider(Protocol):
    async def get_validation_records(
        self,
        repository_id: str,
        revision: str,
        *,
        pull_request_number: int | None = None,
    ) -> ValidationSourceRecords: ...
