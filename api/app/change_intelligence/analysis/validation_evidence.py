"""Module 10 — deterministic Validation & CI Evidence assessment.

Pure function over already-collected evidence. No provider calls, no test or
CI execution, no risk scoring (Phase 5.5 owns that), no change to Phase 5.6
recommendation scores or priorities, and no readiness decision.

Associations are made only through exact identifiers: a check ``check_id`` /
``execution_id``, an explicit ``RecommendationValidationLink``, or an exact
Phase 5.6 ``test_case_id`` / ``test_file_id`` carried by an authoritative
``TestExecutionRecord``. Names, file paths and similarity are never used to
associate a recommendation with a check.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha1

from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationCheckEvidence,
    ContinuousIntegrationCheckRequirement,
    ContinuousIntegrationCheckStatus,
    ContinuousIntegrationRequirementProvenance,
    ContinuousIntegrationValidationAvailability,
    ContinuousIntegrationValidationResult,
)
from app.change_intelligence.schemas.test_prioritization import (
    PrioritizedTestRecommendation,
    TestPrioritizationResult,
    TestPrioritizationStatus,
)
from app.change_intelligence.schemas.validation_evidence import (
    CheckConfigurationRecord,
    CheckExecutionRecord,
    CheckValidationAssessment,
    RecommendationTraceabilityStatus,
    RecommendationTraceTarget,
    RecommendationValidationLink,
    RecommendationValidationTrace,
    TestExecutionRecord,
    ValidationConfigurationBasis,
    ValidationConfigurationStatus,
    ValidationEvidenceCompleteness,
    ValidationEvidenceIssue,
    ValidationEvidenceIssueCode,
    ValidationEvidenceRequest,
    ValidationEvidenceResult,
    ValidationEvidenceSubjectKind,
    ValidationEvidenceSummary,
    ValidationExecutionBasis,
    ValidationExecutionStatus,
    ValidationIdentityStatus,
    ValidationObservedResult,
    ValidationProviderStatus,
    ValidationTargetKind,
)

Code = ValidationEvidenceIssueCode
Subject = ValidationEvidenceSubjectKind

# Observed results that represent a received result (not an absence of one).
_RECEIVED_RESULTS = frozenset(
    {
        ValidationObservedResult.PASSED,
        ValidationObservedResult.FAILED,
        ValidationObservedResult.PENDING,
        ValidationObservedResult.CANCELLED,
        ValidationObservedResult.SKIPPED,
    }
)
# Received results that are a conclusion of a run (used for coverage/conflicts).
_CONCLUSIVE_RESULTS = frozenset(
    {
        ValidationObservedResult.PASSED,
        ValidationObservedResult.FAILED,
        ValidationObservedResult.CANCELLED,
        ValidationObservedResult.SKIPPED,
    }
)

STANDARD_LIMITATIONS = (
    "Validation evidence only — not a risk score, readiness verdict, merge "
    "decision, or deployment decision",
    "'Covered' means an explicit relationship to executed evidence — it is not "
    "line, branch, or behavioural code coverage",
    "A passing CI check does not prove that any recommended test ran",
    "Recommendations are associated with checks only through explicit "
    "identifiers — never by check name or file name similarity",
)


def _digest(prefix: str, *parts: object) -> str:
    raw = "|".join("" if part is None else str(part) for part in parts)
    return f"{prefix}:{sha1(raw.encode()).hexdigest()[:16]}"


class _Issues:
    """Deterministic, de-duplicated issue collector."""

    def __init__(self) -> None:
        self._items: dict[str, ValidationEvidenceIssue] = {}

    def add(
        self,
        code: ValidationEvidenceIssueCode,
        subject_kind: ValidationEvidenceSubjectKind,
        subject_reference: str,
        message: str,
        related: list[str] | None = None,
    ) -> None:
        issue_id = _digest("ve-issue", code.value, subject_kind.value, subject_reference)
        existing = self._items.get(issue_id)
        related_refs = sorted(set(related or []))
        if existing is not None:
            merged = sorted(set(existing.related_references) | set(related_refs))
            self._items[issue_id] = existing.model_copy(
                update={"related_references": merged}
            )
            return
        self._items[issue_id] = ValidationEvidenceIssue(
            issue_id=issue_id,
            code=code,
            subject_kind=subject_kind,
            subject_reference=subject_reference,
            message=message,
            related_references=related_refs,
        )

    def ordered(self) -> list[ValidationEvidenceIssue]:
        return sorted(
            self._items.values(),
            key=lambda item: (
                item.code.value,
                item.subject_kind.value,
                item.subject_reference,
            ),
        )


def _identity(
    *,
    repository_id: str,
    revision: str | None,
    expected_repository_id: str,
    expected_revision: str,
) -> ValidationIdentityStatus:
    if repository_id != expected_repository_id:
        return ValidationIdentityStatus.REPOSITORY_MISMATCH
    if revision is None:
        return ValidationIdentityStatus.REVISION_MISSING
    if revision != expected_revision:
        return ValidationIdentityStatus.REVISION_MISMATCH
    return ValidationIdentityStatus.MATCHED


def _identity_issue_code(status: ValidationIdentityStatus) -> ValidationEvidenceIssueCode | None:
    return {
        ValidationIdentityStatus.REPOSITORY_MISMATCH: Code.REPOSITORY_MISMATCH,
        ValidationIdentityStatus.REVISION_MISMATCH: Code.REVISION_MISMATCH,
        ValidationIdentityStatus.REVISION_MISSING: Code.MISSING_REVISION,
    }.get(status)


def _record_matches_scope(
    *,
    repository_id: str,
    revision: str | None,
    request: ValidationEvidenceRequest,
) -> ValidationIdentityStatus:
    """Supplementary records may omit revision (repository-wide statements)."""
    if repository_id != request.repository_id:
        return ValidationIdentityStatus.REPOSITORY_MISMATCH
    if revision is not None and revision != request.revision:
        return ValidationIdentityStatus.REVISION_MISMATCH
    return ValidationIdentityStatus.MATCHED


def _observed_from_status(status: ContinuousIntegrationCheckStatus) -> ValidationObservedResult:
    # Phase 5.5.3 statuses map one-to-one; nothing is upgraded to passed.
    return ValidationObservedResult(status.value)


def _execution_from_conclusion(
    check: ContinuousIntegrationCheckEvidence,
) -> tuple[ValidationExecutionStatus, ValidationExecutionBasis, str]:
    status = check.status
    if status in {
        ContinuousIntegrationCheckStatus.PASSED,
        ContinuousIntegrationCheckStatus.FAILED,
    }:
        return (
            ValidationExecutionStatus.EXECUTED,
            ValidationExecutionBasis.PROVIDER_CONCLUSION,
            f"Provider conclusion '{status.value}' is only produced by a completed run",
        )
    if status == ContinuousIntegrationCheckStatus.SKIPPED:
        return (
            ValidationExecutionStatus.NOT_EXECUTED,
            ValidationExecutionBasis.PROVIDER_CONCLUSION,
            "Provider reported the check as skipped",
        )
    if status == ContinuousIntegrationCheckStatus.CANCELLED and check.started_at is not None:
        return (
            ValidationExecutionStatus.EXECUTED,
            ValidationExecutionBasis.PROVIDER_CONCLUSION,
            "Cancelled after a recorded start; the run did not complete",
        )
    return (
        ValidationExecutionStatus.UNKNOWN,
        ValidationExecutionBasis.NONE,
        f"Status '{status.value}' does not establish whether the check ran",
    )


def _resolve_unique(
    records: list[tuple[str, object]],
) -> tuple[object | None, bool]:
    """Return (single value, conflicting?) from (key, value) pairs."""
    values = {value for _, value in records}
    if len(values) == 1:
        return next(iter(values)), False
    return None, len(values) > 1


def _resolve_recommendations(
    request: ValidationEvidenceRequest, issues: _Issues, limitations: list[str]
) -> TestPrioritizationResult | None:
    recs = request.recommendations
    if recs is None and request.pipeline_result is not None:
        recs = request.pipeline_result.recommendations
        if recs is None:
            issues.add(
                Code.RECOMMENDATIONS_UNAVAILABLE,
                Subject.RECOMMENDATION,
                request.pipeline_result.result_id,
                "Phase 5.6.7 pipeline result carries no recommendation stage output",
            )
            return None
    if recs is None:
        limitations.append(
            "No Phase 5.6 recommendations supplied — recommendation traceability not assessed"
        )
        return None
    if recs.status == TestPrioritizationStatus.FAILED:
        issues.add(
            Code.RECOMMENDATIONS_UNAVAILABLE,
            Subject.RECOMMENDATION,
            recs.result_id,
            "Phase 5.6 recommendation stage reported FAILED",
        )
    elif recs.status == TestPrioritizationStatus.PARTIAL:
        limitations.append("Phase 5.6 recommendations are PARTIAL")
    return recs


def assess_validation_evidence(
    request: ValidationEvidenceRequest,
    *,
    ci_validation: ContinuousIntegrationValidationResult | None,
    provider_status: ValidationProviderStatus | None = None,
    provider_name: str = "continuous_integration_provider",
    provider_notes: list[str] | None = None,
) -> ValidationEvidenceResult:
    """Assess validation evidence for one repository revision.

    ``provider_status`` overrides the status derived from ``ci_validation``
    (used by the service for FAILED / NOT_CONFIGURED providers).
    """
    issues = _Issues()
    limitations: list[str] = list(provider_notes or [])
    repo = request.repository_id
    revision = request.revision

    # ------------------------------------------------------------------ envelope
    if provider_status is None:
        if ci_validation is None:
            provider_status = ValidationProviderStatus.NOT_CONFIGURED
        else:
            provider_status = ValidationProviderStatus(ci_validation.availability.value)

    envelope_ref = f"{repo}@{revision}"
    if provider_status == ValidationProviderStatus.NOT_CONFIGURED:
        issues.add(
            Code.PROVIDER_NOT_CONFIGURED,
            Subject.ENVELOPE,
            envelope_ref,
            "No CI evidence supplied and no CI provider available — absence is not a pass",
        )
    elif provider_status == ValidationProviderStatus.FAILED:
        issues.add(
            Code.PROVIDER_FAILED,
            Subject.ENVELOPE,
            envelope_ref,
            "CI provider failed — failure is not interpreted as passing checks",
        )
    elif provider_status == ValidationProviderStatus.UNAVAILABLE:
        issues.add(
            Code.PROVIDER_UNAVAILABLE,
            Subject.ENVELOPE,
            envelope_ref,
            "CI provider reported validation evidence unavailable",
        )
    elif provider_status == ValidationProviderStatus.PARTIAL:
        issues.add(
            Code.INCOMPLETE_PROVIDER_RESPONSE,
            Subject.ENVELOPE,
            envelope_ref,
            "CI provider reported a partial check collection",
        )

    checks_in: list[ContinuousIntegrationCheckEvidence] = []
    required_names: list[str] = []
    required_configured = False
    ci_reference: str | None = None
    if ci_validation is not None:
        checks_in = list(ci_validation.checks)
        required_names = list(ci_validation.required_check_names)
        required_configured = ci_validation.required_checks_configured
        ci_reference = (
            f"{ci_validation.repository_id}:"
            f"{ci_validation.pull_request_number or ci_validation.head_commit_sha or 'unknown'}"
        )
        limitations.extend(ci_validation.limitations)
        env_identity = _identity(
            repository_id=ci_validation.repository_id,
            revision=ci_validation.head_commit_sha,
            expected_repository_id=repo,
            expected_revision=revision,
        )
        code = _identity_issue_code(env_identity)
        if code is not None:
            issues.add(
                code,
                Subject.ENVELOPE,
                ci_reference,
                f"CI validation envelope identity: {env_identity.value} "
                f"(expected {repo}@{revision})",
            )
        if (
            ci_validation.availability == ContinuousIntegrationValidationAvailability.AVAILABLE
            and not checks_in
        ):
            issues.add(
                Code.INCOMPLETE_PROVIDER_RESPONSE,
                Subject.ENVELOPE,
                ci_reference,
                "CI provider reported available evidence but returned no check records",
            )
        if not required_configured:
            issues.add(
                Code.REQUIREMENT_CONFIGURATION_MISSING,
                Subject.ENVELOPE,
                ci_reference,
                "Required-check configuration not supplied — required vs optional "
                "cannot be established",
            )
        if ci_validation.duplicate_checks_collapsed:
            issues.add(
                Code.DUPLICATE_CHECK_IDENTITY,
                Subject.ENVELOPE,
                ci_reference,
                f"Upstream provider collapsed {ci_validation.duplicate_checks_collapsed} "
                "duplicate check record(s); the discarded records are not available here",
            )

    # ---------------------------------------------------- configuration records
    config_by_id: dict[str, list[tuple[str, bool]]] = defaultdict(list)
    config_by_name: dict[str, list[tuple[str, bool]]] = defaultdict(list)
    config_ref_by_key: dict[str, list[CheckConfigurationRecord]] = defaultdict(list)
    for record in sorted(request.check_configurations, key=lambda r: r.configuration_id):
        scope = _record_matches_scope(
            repository_id=record.repository_id, revision=record.revision, request=request
        )
        code = _identity_issue_code(scope)
        if code is not None:
            issues.add(
                code,
                Subject.CONFIGURATION,
                record.configuration_id,
                f"Configuration record {scope.value}; not applied to this change",
            )
            continue
        if record.source_reference is None:
            issues.add(
                Code.MISSING_SOURCE_IDENTITY,
                Subject.CONFIGURATION,
                record.configuration_id,
                "Configuration record has no source reference",
            )
        if record.check_id is not None:
            config_by_id[record.check_id].append((record.configuration_id, record.configured))
            config_ref_by_key[f"id:{record.check_id}"].append(record)
        else:
            config_by_name[record.check_name].append(
                (record.configuration_id, record.configured)
            )
            config_ref_by_key[f"name:{record.check_name}"].append(record)

    # -------------------------------------------------- check execution records
    exec_by_check: dict[str, list[CheckExecutionRecord]] = defaultdict(list)
    for record in sorted(request.check_executions, key=lambda r: r.execution_id):
        scope = _record_matches_scope(
            repository_id=record.repository_id, revision=record.revision, request=request
        )
        code = _identity_issue_code(scope)
        if code is not None:
            issues.add(
                code,
                Subject.CHECK_EXECUTION,
                record.execution_id,
                f"Check execution record {scope.value}; not applied to this change",
            )
            continue
        if record.revision is None:
            issues.add(
                Code.MISSING_REVISION,
                Subject.CHECK_EXECUTION,
                record.execution_id,
                "Check execution record has no revision",
            )
        if record.source_reference is None:
            issues.add(
                Code.MISSING_SOURCE_IDENTITY,
                Subject.CHECK_EXECUTION,
                record.execution_id,
                "Check execution record has no source reference",
            )
        exec_by_check[record.check_id].append(record)

    # ------------------------------------------------------------------- checks
    ordered_checks = sorted(
        enumerate(checks_in),
        key=lambda pair: (
            pair[1].name,
            pair[1].check_id,
            pair[1].completed_at.isoformat() if pair[1].completed_at else "",
            pair[1].status.value,
            pair[1].repository_id,
            pair[1].commit_sha or "",
            pair[1].external_id or "",
            pair[0],
        ),
    )
    id_counts = Counter(check.check_id for check in checks_in)
    statuses_by_id: dict[str, set[str]] = defaultdict(set)
    statuses_by_run_key: dict[tuple[str, str | None, str | None], set[str]] = defaultdict(set)
    ids_by_run_key: dict[tuple[str, str | None, str | None], set[str]] = defaultdict(set)
    for check in checks_in:
        statuses_by_id[check.check_id].add(check.status.value)
        run_key = (check.name, check.workflow_name, check.commit_sha)
        statuses_by_run_key[run_key].add(check.status.value)
        ids_by_run_key[run_key].add(check.check_id)

    assessments: list[CheckValidationAssessment] = []
    for ordinal, (_index, check) in enumerate(ordered_checks):
        codes: list[ValidationEvidenceIssueCode] = []
        check_limits: list[str] = list(check.limitations)
        subject = check.check_id

        def flag(code: ValidationEvidenceIssueCode, message: str, related: list[str] | None = None) -> None:
            codes.append(code)
            issues.add(code, Subject.CHECK, subject, message, related)

        identity = _identity(
            repository_id=check.repository_id,
            revision=check.commit_sha,
            expected_repository_id=repo,
            expected_revision=revision,
        )
        id_code = _identity_issue_code(identity)
        if id_code is not None:
            flag(id_code, f"Check {check.name!r} identity: {identity.value}")
        if check.stale_relative_to_head:
            check_limits.append("Provider flagged this check as stale relative to head")

        # Requirement — reused verbatim from Phase 5.5.3, never upgraded.
        if check.requirement == ContinuousIntegrationCheckRequirement.UNKNOWN:
            flag(Code.UNKNOWN_REQUIREMENT, f"Check {check.name!r} has unknown requirement")

        # Configuration — explicit sources only.
        configuration_status = ValidationConfigurationStatus.UNKNOWN
        configuration_basis = ValidationConfigurationBasis.NONE
        config_records = config_by_id.get(check.check_id) or config_by_name.get(check.name)
        if config_records:
            value, conflicting = _resolve_unique(config_records)
            if conflicting:
                flag(
                    Code.CONFLICTING_RESULTS,
                    f"Conflicting configuration records for {check.name!r}",
                    [ref for ref, _ in config_records],
                )
            else:
                configuration_status = (
                    ValidationConfigurationStatus.CONFIGURED
                    if value
                    else ValidationConfigurationStatus.NOT_CONFIGURED
                )
                configuration_basis = ValidationConfigurationBasis.CONFIGURATION_RECORD
        elif required_configured and check.name in required_names:
            configuration_status = ValidationConfigurationStatus.CONFIGURED
            configuration_basis = ValidationConfigurationBasis.REQUIRED_CHECK_CONFIGURATION
        elif check.requirement_provenance in {
            ContinuousIntegrationRequirementProvenance.BRANCH_PROTECTION,
            ContinuousIntegrationRequirementProvenance.CONFIGURED_LIST,
        }:
            configuration_status = ValidationConfigurationStatus.CONFIGURED
            configuration_basis = ValidationConfigurationBasis.PROVIDER_REQUIREMENT_PROVENANCE

        # Execution — explicit record first, then provider conclusion; never
        # inferred from configuration.
        exec_records = exec_by_check.get(check.check_id, [])
        execution_id: str | None = None
        run_id: str | None = None
        exec_source: str | None = None
        if exec_records:
            states = {record.execution_status for record in exec_records}
            if len(states) > 1:
                flag(
                    Code.CONFLICTING_RESULTS,
                    f"Conflicting execution records for check {check.check_id!r}",
                    [record.execution_id for record in exec_records],
                )
                execution_status = ValidationExecutionStatus.UNKNOWN
                execution_basis = ValidationExecutionBasis.NONE
                exec_note = "Execution records disagree"
            else:
                execution_status = next(iter(states))
                execution_basis = ValidationExecutionBasis.EXPLICIT_EXECUTION_RECORD
                exec_note = "Explicit execution record supplied"
            if len(exec_records) == 1:
                record = exec_records[0]
                execution_id = record.execution_id
                run_id = record.run_id or record.workflow_run_id
                exec_source = record.source_reference
        else:
            execution_status, execution_basis, exec_note = _execution_from_conclusion(check)
            execution_id = check.external_id

        observed = _observed_from_status(check.status)
        result_observed = observed in _RECEIVED_RESULTS
        if observed == ValidationObservedResult.MISSING:
            flag(Code.MISSING_RESULT, f"Check {check.name!r} has no result")
        elif observed == ValidationObservedResult.PENDING:
            flag(Code.PENDING_RESULT, f"Check {check.name!r} is pending")

        if result_observed and execution_id is None:
            flag(
                Code.MISSING_EXECUTION_IDENTIFIER,
                f"Check {check.name!r} has a result but no execution/run identifier",
            )
        if check.url is None and check.external_id is None and exec_source is None:
            flag(
                Code.MISSING_SOURCE_IDENTITY,
                f"Check {check.name!r} has no source URL or external identifier",
            )

        if id_counts[check.check_id] > 1:
            flag(
                Code.DUPLICATE_CHECK_IDENTITY,
                f"check_id {check.check_id!r} appears {id_counts[check.check_id]} times",
            )
            if len(statuses_by_id[check.check_id]) > 1:
                flag(
                    Code.CONFLICTING_RESULTS,
                    f"check_id {check.check_id!r} reports conflicting results "
                    f"{sorted(statuses_by_id[check.check_id])}",
                )
        run_key = (check.name, check.workflow_name, check.commit_sha)
        if len(ids_by_run_key[run_key]) > 1 and len(statuses_by_run_key[run_key]) > 1:
            # Same check name/workflow/revision, different records and results:
            # preserved, not collapsed; no winner is chosen.
            flag(
                Code.CONFLICTING_RESULTS,
                f"Check {check.name!r} has records with conflicting results "
                f"{sorted(statuses_by_run_key[run_key])} for the same revision",
                sorted(ids_by_run_key[run_key] - {check.check_id}),
            )

        assessments.append(
            CheckValidationAssessment(
                assessment_id=_digest(
                    "ve-check",
                    check.check_id,
                    check.name,
                    check.commit_sha,
                    check.status.value,
                    ordinal,
                ),
                check_id=check.check_id,
                name=check.name,
                repository_id=check.repository_id,
                revision=check.commit_sha,
                pull_request_number=check.pull_request_number,
                provider=provider_name,
                workflow_name=check.workflow_name,
                run_id=run_id,
                execution_id=execution_id,
                source_url=check.url,
                source_reference=exec_source or check.external_id,
                started_at=check.started_at,
                completed_at=check.completed_at,
                requirement=check.requirement,
                requirement_provenance=check.requirement_provenance,
                configuration_status=configuration_status,
                configuration_basis=configuration_basis,
                execution_status=execution_status,
                execution_basis=execution_basis,
                observed_result=observed,
                source_status=check.status.value,
                result_observed=result_observed,
                identity_status=identity,
                issue_codes=sorted(set(codes), key=lambda c: c.value),
                limitations=list(dict.fromkeys(check_limits)),
                explanation=(
                    f"{check.name}: requirement={check.requirement.value}, "
                    f"configured={configuration_status.value} ({configuration_basis.value}), "
                    f"executed={execution_status.value} ({exec_note}), "
                    f"observed={observed.value}, identity={identity.value}"
                ),
            )
        )

    # -------------------- expected checks with no observed record (synthesized)
    observed_names = {check.name for check in checks_in}
    observed_ids = {check.check_id for check in checks_in}
    expected: dict[str, tuple[bool, str]] = {}
    if required_configured:
        for name in required_names:
            expected[name] = (True, "required_check_configuration")
    for key, records in config_ref_by_key.items():
        for record in records:
            if not record.configured:
                continue
            if record.check_id is not None and record.check_id in observed_ids:
                continue
            if record.check_id is None and record.check_name in observed_names:
                continue
            expected.setdefault(record.check_name, (False, record.configuration_id))
    unavailable_provider = provider_status in {
        ValidationProviderStatus.UNAVAILABLE,
        ValidationProviderStatus.FAILED,
        ValidationProviderStatus.NOT_CONFIGURED,
    }
    for name in sorted(expected):
        if name in observed_names:
            continue
        is_required, basis_ref = expected[name]
        observed = (
            ValidationObservedResult.UNAVAILABLE
            if unavailable_provider
            else ValidationObservedResult.MISSING
        )
        subject = f"expected:{name}"
        codes = [Code.REQUIRED_CHECK_NOT_OBSERVED] if is_required else [Code.MISSING_RESULT]
        issues.add(
            codes[0],
            Subject.CHECK,
            subject,
            f"{'Required' if is_required else 'Configured'} check {name!r} has no "
            f"observed record ({observed.value})",
        )
        assessments.append(
            CheckValidationAssessment(
                assessment_id=_digest("ve-check", "expected", name),
                check_id=None,
                name=name,
                repository_id=repo,
                revision=revision,
                pull_request_number=request.pull_request_number,
                provider=provider_name,
                requirement=(
                    ContinuousIntegrationCheckRequirement.REQUIRED
                    if is_required
                    else ContinuousIntegrationCheckRequirement.UNKNOWN
                ),
                requirement_provenance=(
                    ContinuousIntegrationRequirementProvenance.CONFIGURED_LIST
                    if is_required
                    else ContinuousIntegrationRequirementProvenance.UNKNOWN
                ),
                configuration_status=ValidationConfigurationStatus.CONFIGURED,
                configuration_basis=(
                    ValidationConfigurationBasis.REQUIRED_CHECK_CONFIGURATION
                    if is_required
                    else ValidationConfigurationBasis.CONFIGURATION_RECORD
                ),
                execution_status=ValidationExecutionStatus.UNKNOWN,
                execution_basis=ValidationExecutionBasis.NONE,
                observed_result=observed,
                source_status=None,
                result_observed=False,
                synthesized_from_configuration=True,
                source_reference=basis_ref,
                identity_status=ValidationIdentityStatus.MATCHED,
                issue_codes=codes,
                limitations=[
                    "Synthesized from configuration — no check record was observed; "
                    "configuration does not imply execution"
                ],
                explanation=(
                    f"{name}: configured ({basis_ref}) for {repo}@{revision} but no "
                    f"check record observed; result {observed.value}"
                ),
            )
        )

    # ------------------------------------------------- recommendation traces
    recs_result = _resolve_recommendations(request, issues, limitations)
    traces: list[RecommendationValidationTrace] = []
    if recs_result is not None:
        rec_identity = _identity(
            repository_id=recs_result.repository_id,
            revision=recs_result.revision,
            expected_repository_id=repo,
            expected_revision=revision,
        )
        code = _identity_issue_code(rec_identity)
        if code is not None:
            issues.add(
                code,
                Subject.RECOMMENDATION,
                recs_result.result_id,
                f"Recommendation result identity: {rec_identity.value}",
            )
        traces = _trace_recommendations(
            request,
            recs_result.recommendations,
            [a for a in assessments if not a.synthesized_from_configuration],
            issues,
        )

    # ------------------------------------------------------------- summary
    issue_list = issues.ordered()
    summary = ValidationEvidenceSummary(
        checks_total=len(assessments),
        by_observed_result=dict(sorted(Counter(a.observed_result.value for a in assessments).items())),
        by_requirement=dict(sorted(Counter(a.requirement.value for a in assessments).items())),
        by_configuration_status=dict(
            sorted(Counter(a.configuration_status.value for a in assessments).items())
        ),
        by_execution_status=dict(
            sorted(Counter(a.execution_status.value for a in assessments).items())
        ),
        recommendations_total=len(traces),
        by_traceability_status=dict(sorted(Counter(t.status.value for t in traces).items())),
        issues_by_code=dict(sorted(Counter(i.code.value for i in issue_list).items())),
    )

    if unavailable_provider and not checks_in:
        completeness = ValidationEvidenceCompleteness.UNAVAILABLE
    elif provider_status == ValidationProviderStatus.AVAILABLE and not issue_list:
        completeness = ValidationEvidenceCompleteness.COMPLETE
    else:
        completeness = ValidationEvidenceCompleteness.PARTIAL

    limitations.extend(STANDARD_LIMITATIONS)
    return ValidationEvidenceResult(
        result_id=_digest(
            "ve-result",
            repo,
            revision,
            request.base_revision,
            request.pull_request_number,
            ci_reference,
            recs_result.result_id if recs_result else None,
        ),
        repository_id=repo,
        revision=revision,
        base_revision=request.base_revision,
        pull_request_number=request.pull_request_number,
        provider_status=provider_status,
        evidence_completeness=completeness,
        required_checks_configured=required_configured,
        required_check_names=sorted(required_names),
        ci_validation_reference=ci_reference,
        recommendation_result_id=recs_result.result_id if recs_result else None,
        checks=assessments,
        recommendation_traces=traces,
        issues=issue_list,
        summary=summary,
        analyzed_at=ci_validation.analyzed_at if ci_validation else None,
        limitations=list(dict.fromkeys(limitations)),
        explanation=(
            f"Validation evidence for {repo}@{revision}: provider={provider_status.value}, "
            f"checks={len(assessments)}, recommendations={len(traces)}, "
            f"issues={len(issue_list)}, completeness={completeness.value}. "
            "Evidence report only — no risk score, readiness, merge, or deployment decision."
        ),
    )


# ---------------------------------------------------------------------------
# Recommendation traceability
# ---------------------------------------------------------------------------


def _link_subject_matches(
    link: RecommendationValidationLink, rec: PrioritizedTestRecommendation
) -> tuple[bool, bool]:
    """Return (matches, inconsistent) using exact identifiers only."""
    if link.recommendation_id is not None:
        if link.recommendation_id != rec.recommendation_id:
            return False, False
        inconsistent = (
            (link.test_case_id is not None and link.test_case_id != rec.test_case_id)
            or (link.test_file_id is not None and link.test_file_id != rec.test_file_id)
        )
        return True, inconsistent
    if link.test_case_id is not None:
        return rec.test_case_id is not None and link.test_case_id == rec.test_case_id, False
    # File-level link only matches a file-scope recommendation: a file run
    # does not prove a specific test case inside it ran.
    return rec.test_case_id is None and link.test_file_id == rec.test_file_id, False


def _test_execution_matches(
    record: TestExecutionRecord, rec: PrioritizedTestRecommendation
) -> bool:
    if rec.test_case_id is not None:
        return record.test_case_id == rec.test_case_id
    return record.test_case_id is None and record.test_file_id == rec.test_file_id


def _check_target(
    assessment: CheckValidationAssessment, via: str, kind: ValidationTargetKind
) -> RecommendationTraceTarget:
    return RecommendationTraceTarget(
        target_kind=kind,
        target_reference=(
            assessment.check_id
            if kind == ValidationTargetKind.CHECK
            else assessment.execution_id or assessment.assessment_id
        ),
        via=via,
        repository_id=assessment.repository_id,
        revision=assessment.revision,
        identity_status=assessment.identity_status,
        configuration_status=assessment.configuration_status,
        execution_status=assessment.execution_status,
        observed_result=assessment.observed_result,
        source_reference=assessment.source_url or assessment.source_reference,
    )


def _test_target(
    record: TestExecutionRecord, via: str, request: ValidationEvidenceRequest
) -> RecommendationTraceTarget:
    return RecommendationTraceTarget(
        target_kind=ValidationTargetKind.TEST_EXECUTION,
        target_reference=record.test_execution_id,
        via=via,
        repository_id=record.repository_id,
        revision=record.revision,
        identity_status=_identity(
            repository_id=record.repository_id,
            revision=record.revision,
            expected_repository_id=request.repository_id,
            expected_revision=request.revision,
        ),
        configuration_status=ValidationConfigurationStatus.UNKNOWN,
        execution_status=record.execution_status,
        observed_result=record.result,
        source_reference=record.source_reference,
    )


def _trace_recommendations(
    request: ValidationEvidenceRequest,
    recommendations: list[PrioritizedTestRecommendation],
    assessments: list[CheckValidationAssessment],
    issues: _Issues,
) -> list[RecommendationValidationTrace]:
    by_check_id: dict[str, list[CheckValidationAssessment]] = defaultdict(list)
    by_execution_id: dict[str, list[CheckValidationAssessment]] = defaultdict(list)
    for assessment in assessments:
        if assessment.check_id is not None:
            by_check_id[assessment.check_id].append(assessment)
        if assessment.execution_id is not None:
            by_execution_id[assessment.execution_id].append(assessment)
    tests_by_id: dict[str, list[TestExecutionRecord]] = defaultdict(list)
    for record in request.test_executions:
        tests_by_id[record.test_execution_id].append(record)
        if record.source_reference is None:
            issues.add(
                Code.MISSING_SOURCE_IDENTITY,
                Subject.TEST_EXECUTION,
                record.test_execution_id,
                "Test execution record has no source reference",
            )
        if record.revision is None:
            issues.add(
                Code.MISSING_REVISION,
                Subject.TEST_EXECUTION,
                record.test_execution_id,
                "Test execution record has no revision",
            )

    links = sorted(request.recommendation_links, key=lambda link: link.link_id)
    matched_link_ids: set[str] = set()
    traces: list[RecommendationValidationTrace] = []

    for rec in recommendations:
        targets: list[RecommendationTraceTarget] = []
        unresolved: list[str] = []
        relationship_ids: list[str] = []
        ambiguous = False
        codes: list[ValidationEvidenceIssueCode] = []
        notes: list[str] = []

        rec_identity = _identity(
            repository_id=rec.repository_id,
            revision=rec.revision,
            expected_repository_id=request.repository_id,
            expected_revision=request.revision,
        )
        rec_identity_code = _identity_issue_code(rec_identity)
        if rec_identity_code is not None:
            codes.append(rec_identity_code)

        for link in links:
            matches, inconsistent = _link_subject_matches(link, rec)
            if not matches:
                continue
            matched_link_ids.add(link.link_id)
            relationship_ids.append(link.link_id)
            if inconsistent:
                unresolved.append(link.link_id)
                notes.append(
                    f"Link {link.link_id} names this recommendation but a different test identity"
                )
                continue
            link_scope = _record_matches_scope(
                repository_id=link.repository_id, revision=link.revision, request=request
            )
            if link_scope != ValidationIdentityStatus.MATCHED:
                unresolved.append(link.link_id)
                notes.append(f"Link {link.link_id} {link_scope.value}")
                code = _identity_issue_code(link_scope)
                if code is not None:
                    issues.add(
                        code,
                        Subject.RELATIONSHIP,
                        link.link_id,
                        f"Relationship {link_scope.value}; not used as evidence",
                    )
                continue
            if link.source_reference is None:
                issues.add(
                    Code.MISSING_SOURCE_IDENTITY,
                    Subject.RELATIONSHIP,
                    link.link_id,
                    "Relationship has no source reference",
                )
            for ref, pool, kind in (
                (link.check_id, by_check_id, ValidationTargetKind.CHECK),
                (link.execution_id, by_execution_id, ValidationTargetKind.CHECK_EXECUTION),
            ):
                if ref is None:
                    continue
                found = pool.get(ref, [])
                if not found:
                    unresolved.append(f"{kind.value}:{ref}")
                elif len(found) > 1:
                    ambiguous = True
                    notes.append(f"{kind.value} {ref!r} resolves to {len(found)} records")
                    targets.extend(_check_target(item, link.link_id, kind) for item in found)
                else:
                    targets.append(_check_target(found[0], link.link_id, kind))
            if link.test_execution_id is not None:
                found_tests = tests_by_id.get(link.test_execution_id, [])
                if not found_tests:
                    unresolved.append(f"test_execution:{link.test_execution_id}")
                elif len(found_tests) > 1:
                    ambiguous = True
                    notes.append(
                        f"test_execution {link.test_execution_id!r} resolves to "
                        f"{len(found_tests)} records"
                    )
                    targets.extend(_test_target(t, link.link_id, request) for t in found_tests)
                else:
                    targets.append(_test_target(found_tests[0], link.link_id, request))

        seen_tests = {t.target_reference for t in targets if t.target_kind == ValidationTargetKind.TEST_EXECUTION}
        for record in sorted(request.test_executions, key=lambda r: r.test_execution_id):
            if record.test_execution_id in seen_tests:
                continue
            if _test_execution_matches(record, rec):
                relationship_ids.append(f"test_execution:{record.test_execution_id}")
                targets.append(_test_target(record, "test_execution_identifier", request))

        explicit = bool(relationship_ids)
        valid = [t for t in targets if t.identity_status == ValidationIdentityStatus.MATCHED]
        for target in targets:
            if target.identity_status != ValidationIdentityStatus.MATCHED:
                unresolved.append(f"{target.target_kind.value}:{target.target_reference}")
                notes.append(
                    f"{target.target_kind.value} {target.target_reference} "
                    f"{target.identity_status.value}"
                )
                target_code = _identity_issue_code(target.identity_status)
                if target_code is not None:
                    codes.append(target_code)
        executed_valid = [
            t for t in valid if t.execution_status == ValidationExecutionStatus.EXECUTED
        ]
        conclusive = {
            t.observed_result for t in executed_valid if t.observed_result in _CONCLUSIVE_RESULTS
        }
        if len(conclusive) > 1:
            ambiguous = True
            notes.append(f"Linked evidence reports conflicting results {sorted(r.value for r in conclusive)}")

        configured = any(
            t.configuration_status == ValidationConfigurationStatus.CONFIGURED for t in valid
        )
        executed = bool(executed_valid)
        observed = any(t.observed_result in _CONCLUSIVE_RESULTS for t in executed_valid)

        if not explicit:
            status = RecommendationTraceabilityStatus.NO_EXECUTION_EVIDENCE
            codes.append(Code.RECOMMENDATION_WITHOUT_EXECUTION_EVIDENCE)
            explanation = (
                "No explicit relationship or authoritative test identifier links this "
                "recommendation to validation evidence"
            )
        elif ambiguous:
            status = RecommendationTraceabilityStatus.AMBIGUOUS
            codes.append(Code.AMBIGUOUS_RECOMMENDATION_RELATIONSHIP)
            explanation = "Relationship is ambiguous: " + "; ".join(notes)
        elif rec_identity != ValidationIdentityStatus.MATCHED or not valid:
            # A mismatched recommendation can never be covered for this change.
            status = RecommendationTraceabilityStatus.UNRESOLVED
            codes.append(Code.UNRESOLVED_RELATIONSHIP)
            if rec_identity != ValidationIdentityStatus.MATCHED:
                notes.append(f"recommendation {rec_identity.value}")
            explanation = "Relationship cannot be verified: " + (
                "; ".join(notes) or "no target record found"
            )
        elif executed and observed:
            status = RecommendationTraceabilityStatus.COVERED
            explanation = (
                "Explicit relationship to executed evidence with observed result(s) "
                f"{sorted(r.value for r in conclusive)} — traceability only, not code coverage"
            )
        elif any(t.execution_status == ValidationExecutionStatus.NOT_EXECUTED for t in valid):
            status = RecommendationTraceabilityStatus.LINKED_NOT_EXECUTED
            explanation = (
                "Explicit relationship exists but the linked evidence did not run"
                + (" (configured)" if configured else "")
            )
        else:
            status = RecommendationTraceabilityStatus.LINKED_EXECUTION_UNKNOWN
            explanation = "Explicit relationship exists but execution or result is not established"

        for code in codes:
            issues.add(
                code,
                Subject.RECOMMENDATION,
                rec.recommendation_id,
                f"Recommendation {rec.recommendation_id}: {status.value}",
                sorted(set(unresolved)),
            )

        covered = status == RecommendationTraceabilityStatus.COVERED
        traces.append(
            RecommendationValidationTrace(
                recommendation_id=rec.recommendation_id,
                repository_id=rec.repository_id,
                revision=rec.revision,
                test_file_id=rec.test_file_id,
                test_file_path=rec.test_file_path,
                test_case_id=rec.test_case_id,
                status=status,
                explicit_relationship=explicit,
                configured=configured,
                executed=executed,
                observed=observed,
                covered=covered,
                targets=sorted(
                    targets,
                    key=lambda t: (
                        t.target_kind.value,
                        t.target_reference,
                        t.via,
                        t.observed_result.value,
                        t.execution_status.value,
                        t.repository_id,
                        t.revision or "",
                    ),
                ),
                relationship_ids=sorted(set(relationship_ids)),
                unresolved_references=sorted(set(unresolved)),
                issue_codes=sorted(set(codes), key=lambda c: c.value),
                limitations=[
                    "Traceability coverage only — not line, branch, or behavioural coverage"
                ],
                explanation=explanation,
            )
        )

    rec_ids = {rec.recommendation_id for rec in recommendations}
    for link in links:
        if link.link_id in matched_link_ids:
            continue
        issues.add(
            Code.ORPHAN_RELATIONSHIP,
            Subject.RELATIONSHIP,
            link.link_id,
            "Relationship does not match any supplied recommendation by exact identifier"
            + (
                f" (recommendation_id {link.recommendation_id!r} not present)"
                if link.recommendation_id and link.recommendation_id not in rec_ids
                else ""
            ),
        )
    return traces
