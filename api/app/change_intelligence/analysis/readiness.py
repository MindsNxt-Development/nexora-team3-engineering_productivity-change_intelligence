"""Module 11 — deterministic readiness decision.

Pure function over already-computed upstream results. It does not run
discovery, mapping resolution, scope analysis, dependency traversal, risk
scoring, test prioritization, or validation interpretation — it reads their
outputs and applies ``ReadinessPolicy``.

Precedence (conservative):

1. Any blocker backed by identity-verified evidence      → NOT_READY
2. Otherwise any missing / failed / mismatched /
   conflicting / ambiguous / unknown-execution evidence   → INSUFFICIENT_EVIDENCE
3. Otherwise any condition                                → CONDITIONALLY_READY
4. Otherwise                                              → READY

Warnings never change the status. Content from a source whose repository /
PR / revision identity does not match the request is never evaluated, so it
can neither block nor support readiness.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from hashlib import sha1

from app.change_intelligence.schemas.analysis import (
    AnalysisStatus,
    CodeChangeAnalysisResult,
    DiffCompleteness,
    EvidenceCertainty,
    OverallScopeClassification,
)
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationCheckRequirement,
)
from app.change_intelligence.schemas.context import (
    AnalysisContext,
    CompletenessStatus,
    ResolutionStatus,
)
from app.change_intelligence.schemas.impact import (
    ImpactAnalysisStatus,
    ImpactCoverageGapKind,
    ImpactEffectKind,
)
from app.change_intelligence.schemas.mapping_projection import EffectiveAvailability
from app.change_intelligence.schemas.mapping_review import MappingRelationshipType
from app.change_intelligence.schemas.readiness import (
    BlockerSeverity,
    DimensionReadiness,
    DimensionReadinessStatus,
    MissingEvidenceKind,
    ReadinessBlocker,
    ReadinessCondition,
    ReadinessDecisionRequest,
    ReadinessDecisionResult,
    ReadinessDimension,
    ReadinessMissingEvidence,
    ReadinessPolicy,
    ReadinessSourceModule,
    ReadinessStatus,
    ReadinessWarning,
    SourceIdentityStatus,
    SourceProvenance,
)
from app.change_intelligence.schemas.repository_impact import (
    TraversalCompleteness,
    UnifiedImpactAnalysisResult,
)
from app.change_intelligence.schemas.risk import (
    ChangeRiskAssessment,
    RiskAssessmentStatus,
    RiskConfidence,
    RiskLevel,
)
from app.change_intelligence.schemas.test_impact import TestImpactMappingStatus
from app.change_intelligence.schemas.test_pipeline import (
    TestPipelineStatus,
    TestRecommendationPipelineResult,
)
from app.change_intelligence.schemas.test_prioritization import (
    PrioritizedTestRecommendation,
    TestPrioritizationStatus,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestDiscoveryStatus,
    TestRelationshipAnalysisStatus,
)
from app.change_intelligence.schemas.test_reliability import (
    RecommendationReliabilityStatus,
)
from app.change_intelligence.schemas.validation_evidence import (
    CheckValidationAssessment,
    RecommendationTraceabilityStatus,
    ValidationEvidenceIssueCode,
    ValidationEvidenceResult,
    ValidationExecutionStatus,
    ValidationIdentityStatus,
    ValidationObservedResult,
    ValidationProviderStatus,
)

Dim = ReadinessDimension
Src = ReadinessSourceModule
Kind = MissingEvidenceKind

_DIMENSION_ORDER = {dim: index for index, dim in enumerate(ReadinessDimension)}
_DIMENSION_SOURCE = {
    Dim.MAPPING_CONTEXT: Src.CONTEXT_MAPPING,
    Dim.SCOPE: Src.CODE_CHANGE_ANALYSIS,
    Dim.IMPACT: Src.IMPACT_ANALYSIS,
    Dim.RISK: Src.RISK_ASSESSMENT,
    Dim.TESTS: Src.TEST_RECOMMENDATION,
    Dim.VALIDATION: Src.VALIDATION_EVIDENCE,
}

STANDARD_LIMITATIONS = (
    "Readiness is a decision based on available evidence — not a guarantee of "
    "production safety",
    "No approval, merge, deployment, rollback, or test execution is performed",
    "Risk scores are consumed as-is and are not failure probabilities",
    "A passed CI check is evidence of a reported execution — it does not prove "
    "that every recommended test ran",
    "Missing evidence is never interpreted as successful validation",
)


def _digest(prefix: str, *parts: object) -> str:
    raw = "|".join("" if part is None else str(part) for part in parts)
    return f"{prefix}:{sha1(raw.encode()).hexdigest()[:16]}"


_RELATIONSHIP_LABELS = {
    MappingRelationshipType.PULL_REQUEST_TASK: "pull request's task",
    MappingRelationshipType.PULL_REQUEST_PROJECT: "pull request's project",
    MappingRelationshipType.PULL_REQUEST_REPOSITORY: "pull request's repository",
    MappingRelationshipType.COMMIT_TASK: "commit's task",
    MappingRelationshipType.EMPLOYEE_TASK_ASSIGNMENT: "task assignee",
}

_AVAILABILITY_LABELS = {
    EffectiveAvailability.AVAILABLE: "confirmed",
    EffectiveAvailability.UNAVAILABLE_PENDING_REVIEW: "awaiting review",
    EffectiveAvailability.UNAVAILABLE_CONFLICT: "in conflict",
    EffectiveAvailability.UNAVAILABLE_UNRESOLVED: "unresolved",
    EffectiveAvailability.UNAVAILABLE_REJECTED: "rejected by a reviewer",
    EffectiveAvailability.UNAVAILABLE_STALE_REVIEW: "based on an outdated review",
}

_TEST_STAGE_TITLES = {
    "discovery": "Test discovery",
    "relationships": "Test relationship analysis",
    "impact_mapping": "Test impact mapping",
    "recommendations": "Test recommendation ranking",
}


def _words(value: str) -> str:
    return value.replace("_", " ")


def _mapping_description(item) -> str:
    label = _RELATIONSHIP_LABELS.get(item.relationship_type, _words(item.relationship_type.value))
    availability = _AVAILABILITY_LABELS.get(
        item.effective_availability, _words(item.effective_availability.value)
    )
    return f"The {label} mapping is {availability}"


def _recommended_test(rec) -> str:
    name = rec.test_qualname or rec.test_name or rec.test_file_path
    return f"Recommended {rec.priority.value} test {name}"


def _impact_gap_condition(coverage) -> tuple[str, str, str, list[str]]:
    """Describe incomplete impact coverage from the gaps Module 7 recorded."""
    kinds = {gap.kind: gap for gap in coverage.gaps}
    imports = kinds.get(ImpactCoverageGapKind.UNRESOLVED_INTERNAL_IMPORTS)
    file_kinds = [
        kind
        for kind in (
            ImpactCoverageGapKind.MISSING_FILES,
            ImpactCoverageGapKind.TRUNCATED_FILES,
            ImpactCoverageGapKind.UNSUPPORTED_FILES,
            ImpactCoverageGapKind.BINARY_FILES,
            ImpactCoverageGapKind.FILES_NOT_PARSED,
        )
        if kind in kinds
    ]
    missing_or_truncated = [*coverage.missing_files, *coverage.truncated_files]
    parts: list[str] = []
    evidence: list[str] = []
    if imports is not None:
        modules = ", ".join(imports.items)
        noun = "module" if len(imports.items) == 1 else "modules"
        parts.append(f"internal {noun} {modules} could not be resolved")
        evidence.extend(imports.items)
    if file_kinds or missing_or_truncated:
        files = sorted(
            {*missing_or_truncated, *(item for kind in file_kinds for item in kinds[kind].items)}
        )
        noun = "file was" if len(files) == 1 else "files were"
        parts.append(f"{len(files)} {noun} not fully analysed")
        evidence.extend(files)
    for kind, text in (
        (ImpactCoverageGapKind.UNAVAILABLE_COMPARISONS, "some files could not be compared"),
        (ImpactCoverageGapKind.TRAVERSAL_INCOMPLETE, "dependency traversal stopped early"),
        (ImpactCoverageGapKind.EXTRACTION_PARTIAL, "dependency extraction was partial"),
    ):
        if kind in kinds:
            parts.append(text)
            evidence.extend(kinds[kind].items)
    if not parts:
        return (
            "Impact coverage is incomplete",
            "The impact analysis reported incomplete coverage without naming a cause",
            "Review the impact limitations manually",
            evidence,
        )
    description = "Impact coverage is incomplete: " + "; ".join(parts)
    if imports is not None and not (file_kinds or missing_or_truncated):
        importers = ", ".join(imports.source_paths) or "a changed file"
        reason = (
            f"{importers} imports {', '.join(imports.items)}, which could not be found in "
            "the analysed repository revision, so code that depends on it cannot be traced"
        )
        action = "Add the missing module to the change or confirm where it comes from"
    elif imports is None and (file_kinds or missing_or_truncated):
        reason = "Some files were not available to the dependency analysis"
        action = "Review missing or truncated files manually"
    else:
        reason = "Dependencies in the listed modules and files were not analysed"
        action = "Review the impact coverage gaps manually"
    return description, reason, action, evidence


# ---------------------------------------------------------------------------
# Collector
# ---------------------------------------------------------------------------


@dataclass
class _DimState:
    findings: list[str] = field(default_factory=list)
    partial: bool = False
    supplied: bool = False
    result_ids: list[str] = field(default_factory=list)
    evidence_ids: set[str] = field(default_factory=set)


class _Collector:
    def __init__(self) -> None:
        self.blockers: dict[str, ReadinessBlocker] = {}
        self.conditions: dict[str, ReadinessCondition] = {}
        self.warnings: dict[str, ReadinessWarning] = {}
        self.missing: dict[str, ReadinessMissingEvidence] = {}
        self.dims: dict[Dim, _DimState] = {dim: _DimState() for dim in Dim}

    def _note(self, dim: Dim, evidence: list[str] | None) -> list[str]:
        refs = sorted({ref for ref in (evidence or []) if ref})
        self.dims[dim].evidence_ids.update(refs)
        return refs

    def block(
        self,
        dim: Dim,
        category: str,
        subject: str,
        *,
        severity: BlockerSeverity,
        description: str,
        reason: str,
        action: str,
        result_id: str | None = None,
        evidence: list[str] | None = None,
    ) -> None:
        item_id = _digest("rd-block", dim.value, category, subject)
        self.blockers[item_id] = ReadinessBlocker(
            blocker_id=item_id,
            dimension=dim,
            category=category,
            severity=severity,
            description=description,
            blocking_reason=reason,
            source_module=_DIMENSION_SOURCE[dim],
            source_result_id=result_id,
            source_evidence_ids=self._note(dim, evidence),
            suggested_action=action,
        )

    def condition(
        self,
        dim: Dim,
        category: str,
        subject: str,
        *,
        description: str,
        reason: str,
        action: str,
        human_review: bool = False,
        result_id: str | None = None,
        evidence: list[str] | None = None,
    ) -> None:
        item_id = _digest("rd-cond", dim.value, category, subject)
        self.conditions[item_id] = ReadinessCondition(
            condition_id=item_id,
            dimension=dim,
            category=category,
            description=description,
            reason=reason,
            requires_human_review=human_review,
            source_module=_DIMENSION_SOURCE[dim],
            source_result_id=result_id,
            source_evidence_ids=self._note(dim, evidence),
            recommended_action=action,
        )

    def warn(
        self,
        dim: Dim,
        category: str,
        subject: str,
        description: str,
        *,
        result_id: str | None = None,
        evidence: list[str] | None = None,
    ) -> None:
        item_id = _digest("rd-warn", dim.value, category, subject)
        self.warnings[item_id] = ReadinessWarning(
            warning_id=item_id,
            dimension=dim,
            category=category,
            description=description,
            source_module=_DIMENSION_SOURCE[dim],
            source_result_id=result_id,
            source_evidence_ids=self._note(dim, evidence),
        )

    def lack(
        self,
        dim: Dim,
        kind: MissingEvidenceKind,
        category: str,
        subject: str,
        *,
        description: str,
        reason: str,
        action: str,
        result_id: str | None = None,
        evidence: list[str] | None = None,
    ) -> None:
        item_id = _digest("rd-miss", dim.value, kind.value, category, subject)
        self.missing[item_id] = ReadinessMissingEvidence(
            missing_id=item_id,
            dimension=dim,
            kind=kind,
            category=category,
            description=description,
            reason=reason,
            source_module=_DIMENSION_SOURCE[dim],
            source_result_id=result_id,
            source_evidence_ids=self._note(dim, evidence),
            suggested_action=action,
        )

    def find(self, dim: Dim, text: str) -> None:
        self.dims[dim].findings.append(text)


def _sorted(items, id_attr: str):
    return sorted(
        items,
        key=lambda item: (_DIMENSION_ORDER[item.dimension], item.category, getattr(item, id_attr)),
    )


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------


def _identity(
    request: ReadinessDecisionRequest,
    *,
    repository_id: str | None,
    pull_request_number: int | None = None,
    revision: str | None = None,
    base_revision: str | None = None,
    revision_required: bool = True,
) -> SourceIdentityStatus:
    if repository_id != request.repository_id:
        return SourceIdentityStatus.REPOSITORY_MISMATCH
    if (
        pull_request_number is not None
        and request.pull_request_number is not None
        and pull_request_number != request.pull_request_number
    ):
        return SourceIdentityStatus.PULL_REQUEST_MISMATCH
    if revision is None:
        return (
            SourceIdentityStatus.REVISION_UNVERIFIABLE
            if revision_required
            else SourceIdentityStatus.MATCHED
        )
    if revision != request.head_revision:
        return SourceIdentityStatus.REVISION_MISMATCH
    if base_revision is not None and base_revision != request.base_revision:
        return SourceIdentityStatus.REVISION_MISMATCH
    return SourceIdentityStatus.MATCHED


def _identity_gate(
    out: _Collector,
    dim: Dim,
    status: SourceIdentityStatus,
    *,
    label: str,
    result_id: str | None,
) -> bool:
    """Record a decisive identity problem; return True when content is usable."""
    if status == SourceIdentityStatus.MATCHED:
        return True
    kind = (
        Kind.IDENTITY_UNVERIFIABLE
        if status == SourceIdentityStatus.REVISION_UNVERIFIABLE
        else Kind.IDENTITY_MISMATCH
    )
    out.lack(
        dim,
        kind,
        "source_identity",
        label,
        description=f"{label} identity: {status.value}",
        reason=(
            "Results from a different repository, pull request, or revision — or "
            "whose revision cannot be verified — are never combined into a decision"
        ),
        action=f"Re-run {label} for the requested repository and revisions",
        result_id=result_id,
        evidence=[result_id] if result_id else None,
    )
    return False


def _not_supplied(out: _Collector, dim: Dim, label: str) -> None:
    out.lack(
        dim,
        Kind.MISSING,
        "upstream_result_missing",
        label,
        description=f"{label} result was not supplied or could not be produced",
        reason="Required upstream analysis is missing; no default is substituted",
        action=f"Provide or run {label} for this change",
    )


# ---------------------------------------------------------------------------
# Dimension evaluators
# ---------------------------------------------------------------------------


def _context_result_id(context: AnalysisContext) -> str:
    return f"context:{context.pull_request.pull_request_id}"


def _evaluate_mapping(
    request: ReadinessDecisionRequest,
    policy: ReadinessPolicy,
    out: _Collector,
    provenance: list[SourceProvenance],
) -> tuple[str | None, bool]:
    """Return (effective task id, context usable)."""
    dim = Dim.MAPPING_CONTEXT
    context = request.context
    if context is None:
        provenance.append(_prov(Src.CONTEXT_MAPPING))
        _not_supplied(out, dim, "Context & mapping (Modules 1–3)")
        return None, False
    if request.pull_request_number is None:
        out.lack(
            dim,
            Kind.MISSING,
            "pull_request_identity",
            "request",
            description="Request has no pull request number",
            reason="PR-level context, mapping, and scope cannot be attributed without a PR",
            action="Supply the pull request number",
        )
    result_id = _context_result_id(context)
    out.dims[dim].supplied = True
    out.dims[dim].result_ids.append(result_id)
    status = _identity(
        request,
        repository_id=context.pull_request.repository_id,
        pull_request_number=context.pull_request.number,
        revision=context.head_branch.commit_sha,
    )
    if context.repository.repository_id != context.pull_request.repository_id:
        status = SourceIdentityStatus.REPOSITORY_MISMATCH
    provenance.append(
        SourceProvenance(
            source_module=Src.CONTEXT_MAPPING,
            supplied=True,
            result_id=result_id,
            schema_version=context.schema_version,
            repository_id=context.pull_request.repository_id,
            pull_request_number=context.pull_request.number,
            revision=context.head_branch.commit_sha,
            identity_status=status,
            upstream_status=context.completeness.status.value,
            explanation=(
                "Head revision from head_branch.commit_sha; base_branch.commit_sha is a "
                "branch tip and is not compared with base_revision"
            ),
        )
    )
    if not _identity_gate(out, dim, status, label="Context & mapping", result_id=result_id):
        return None, False

    completeness = context.completeness
    if completeness.status == CompletenessStatus.UNAVAILABLE:
        out.lack(
            dim,
            Kind.UNAVAILABLE,
            "context_unavailable",
            result_id,
            description="Context completeness is unavailable",
            reason="Business context could not be assembled",
            action="Restore Team 1 / Team 2 / GitHub context providers",
            result_id=result_id,
        )
    elif completeness.status == CompletenessStatus.PARTIAL:
        out.dims[dim].partial = True
        out.warn(
            dim,
            "context_partial",
            result_id,
            "Context completeness is partial (see data-quality issues)",
            result_id=result_id,
        )
    for component in sorted(set(completeness.missing_components)):
        out.warn(dim, "context_missing_component", component, f"Missing context component: {component}")
    for ref in completeness.unresolved_references:
        out.warn(
            dim,
            "context_unresolved_reference",
            f"{ref.entity_type}:{ref.source_id}:{ref.status.value}",
            f"Unresolved {ref.entity_type} reference ({ref.status.value}): {ref.message}",
        )
    for code in sorted({issue.code.value for issue in context.data_quality_issues}):
        out.warn(dim, "data_quality", code, f"Context data-quality issue: {code}")

    task_projections = [
        item
        for item in context.mapping_projections
        if item.relationship_type == MappingRelationshipType.PULL_REQUEST_TASK
    ]
    effective_task: str | None = None
    if task_projections:
        usable = sorted(
            (
                item
                for item in task_projections
                if item.effective_availability == EffectiveAvailability.AVAILABLE
                and item.effective is not None
            ),
            key=lambda item: item.mapping_id,
        )
        targets = {item.effective.target_entity_id for item in usable if item.effective}
        if len(targets) == 1:
            effective_task = next(iter(targets))
            prov = usable[0].effective.provenance.value if usable[0].effective else "unknown"
            out.find(dim, f"PR→task mapping effective: {effective_task} ({prov})")
            out.dims[dim].evidence_ids.update(item.mapping_id for item in usable)
        elif len(targets) > 1:
            out.lack(
                dim,
                Kind.CONFLICTING,
                "task_mapping_conflict",
                ",".join(sorted(targets)),
                description=f"Multiple effective PR→task mappings: {sorted(targets)}",
                reason="Contradictory task associations cannot support a decision",
                action="Resolve the mapping review to a single task",
                evidence=[item.mapping_id for item in usable],
            )
        else:
            for item in sorted(task_projections, key=lambda m: m.mapping_id):
                _unavailable_task_mapping(out, policy, item.mapping_id, item.effective_availability)
        for item in task_projections:
            decision = item.review_decision
            if decision is not None and decision.source_changed_since_review:
                out.warn(
                    dim,
                    "mapping_source_changed",
                    item.mapping_id,
                    "Source evidence changed since the mapping was reviewed",
                    evidence=[item.mapping_id],
                )
    else:
        association = context.task_association
        if association.task_id and association.status == ResolutionStatus.RESOLVED:
            effective_task = association.task_id
            out.warn(
                dim,
                "mapping_projection_absent",
                result_id,
                "No PR→task mapping projection; using the context's resolved task association",
            )
        else:
            _unavailable_task_mapping(
                out, policy, f"task_association:{result_id}", None,
                detail=f"task association status {association.status.value}",
            )

    for item in sorted(context.mapping_projections, key=lambda m: m.mapping_id):
        if item.relationship_type == MappingRelationshipType.PULL_REQUEST_TASK:
            continue
        if item.effective_availability == EffectiveAvailability.AVAILABLE:
            continue
        if item.relationship_type in {
            MappingRelationshipType.PULL_REQUEST_REPOSITORY,
            MappingRelationshipType.PULL_REQUEST_PROJECT,
        }:
            out.condition(
                dim,
                "association_not_effective",
                item.mapping_id,
                description=_mapping_description(item),
                reason="Repository/project association is not confirmed",
                action="Complete the mapping review for this association",
                human_review=True,
                evidence=[item.mapping_id],
            )
        else:
            out.warn(
                dim,
                "association_not_effective",
                item.mapping_id,
                _mapping_description(item),
                evidence=[item.mapping_id],
            )

    if request.task_id is not None and effective_task is not None and request.task_id != effective_task:
        out.lack(
            dim,
            Kind.CONFLICTING,
            "task_identity_conflict",
            f"{request.task_id}|{effective_task}",
            description=(
                f"Requested task {request.task_id} differs from effective mapping "
                f"{effective_task}"
            ),
            reason="The decision cannot be attributed to two different tasks",
            action="Confirm which task this pull request implements",
        )
    if request.task_id is not None and effective_task is None:
        out.warn(
            dim,
            "requested_task_unconfirmed",
            request.task_id,
            f"Requested task {request.task_id} is not confirmed by an effective mapping",
        )
    return effective_task, True


def _unavailable_task_mapping(
    out: _Collector,
    policy: ReadinessPolicy,
    subject: str,
    availability: EffectiveAvailability | None,
    *,
    detail: str | None = None,
) -> None:
    dim = Dim.MAPPING_CONTEXT
    kind = {
        EffectiveAvailability.UNAVAILABLE_CONFLICT: Kind.CONFLICTING,
        EffectiveAvailability.UNAVAILABLE_PENDING_REVIEW: Kind.AMBIGUOUS,
        EffectiveAvailability.UNAVAILABLE_STALE_REVIEW: Kind.CONFLICTING,
    }.get(availability, Kind.MISSING)
    state = _words(
        detail
        or (_AVAILABILITY_LABELS.get(availability, availability.value) if availability else "absent")
    )
    if policy.require_task_mapping:
        out.lack(
            dim,
            kind,
            "task_mapping_unavailable",
            subject,
            description=f"No usable pull request to task mapping ({state})",
            reason=(
                "Ambiguous, rejected, stale, or unresolved mappings are not confirmed "
                "associations; task scope cannot be evaluated"
            ),
            action="Complete the mapping review (confirm, correct, or reject)",
            evidence=[subject],
        )
    else:
        out.condition(
            dim,
            "task_mapping_unavailable",
            subject,
            description=f"No usable pull request to task mapping ({state})",
            reason="Policy does not require a task mapping",
            action="Complete the mapping review",
            human_review=True,
            evidence=[subject],
        )


def _evaluate_scope(
    request: ReadinessDecisionRequest,
    policy: ReadinessPolicy,
    out: _Collector,
    provenance: list[SourceProvenance],
    effective_task: str | None,
    context_usable: bool,
) -> None:
    dim = Dim.SCOPE
    response = request.code_change
    if response is None:
        provenance.append(_prov(Src.CODE_CHANGE_ANALYSIS))
        _not_supplied(out, dim, "Code change & scope analysis (Modules 4–6)")
        return
    result_id = f"code-change:{response.pull_request_id}"
    out.dims[dim].supplied = True
    out.dims[dim].result_ids.append(result_id)
    # The Phase 4 contract carries no revision; it is pinned through the
    # identity-verified context for the same repository and PR.
    status = _identity(
        request,
        repository_id=response.repository_id,
        pull_request_number=response.pull_request_number,
        revision=request.head_revision if context_usable else None,
    )
    if (
        context_usable
        and request.context is not None
        and response.pull_request_id != request.context.pull_request.pull_request_id
    ):
        status = SourceIdentityStatus.PULL_REQUEST_MISMATCH
    provenance.append(
        SourceProvenance(
            source_module=Src.CODE_CHANGE_ANALYSIS,
            supplied=True,
            result_id=result_id,
            schema_version="4.0",
            repository_id=response.repository_id,
            pull_request_number=response.pull_request_number,
            identity_status=status,
            upstream_status=response.status.value,
            explanation=(
                "Phase 4 results carry no revision; revision is verified only through "
                "the identity-matched context for the same PR"
            ),
        )
    )
    if not _identity_gate(out, dim, status, label="Code change analysis", result_id=result_id):
        return
    if response.status == AnalysisStatus.FAILED:
        out.lack(
            dim,
            Kind.UPSTREAM_FAILED,
            "scope_analysis_failed",
            result_id,
            description="Code change analysis failed",
            reason=response.explanation,
            action="Re-run code change analysis",
            result_id=result_id,
        )
        return
    if effective_task is None:
        out.lack(
            dim,
            Kind.AMBIGUOUS,
            "scope_without_confirmed_task",
            result_id,
            description="Scope cannot be evaluated without a confirmed PR→task mapping",
            reason="Scope findings are only meaningful against a confirmed task",
            action="Resolve the PR→task mapping review",
            result_id=result_id,
        )
        return
    selected = [a for a in response.analyses if a.task_id == effective_task]
    for other in sorted(
        (a for a in response.analyses if a.task_id != effective_task),
        key=lambda a: a.task_id or "",
    ):
        out.warn(
            dim,
            "other_task_analysis",
            other.task_id or "none",
            f"Analysis for another task ({other.task_id}) not used for readiness",
        )
    if not selected:
        out.lack(
            dim,
            Kind.MISSING,
            "scope_analysis_for_task_missing",
            effective_task,
            description=f"No scope analysis for effective task {effective_task}",
            reason="Scope readiness cannot be inferred from analyses of other tasks",
            action="Run code change analysis for the mapped task",
            result_id=result_id,
        )
        return
    if len(selected) > 1:
        out.lack(
            dim,
            Kind.CONFLICTING,
            "duplicate_scope_analysis",
            effective_task,
            description=f"{len(selected)} scope analyses for task {effective_task}",
            reason="Multiple analyses for one task cannot be reconciled automatically",
            action="Re-run code change analysis once",
            result_id=result_id,
            evidence=sorted(a.analysis_id for a in selected),
        )
        return
    _evaluate_scope_analysis(
        policy, out, selected[0], effective_task, impact=request.impact
    )


def _evaluate_scope_analysis(
    policy: ReadinessPolicy,
    out: _Collector,
    analysis: CodeChangeAnalysisResult,
    task_id: str,
    impact=None,
) -> None:
    dim = Dim.SCOPE
    aid = analysis.analysis_id
    out.dims[dim].evidence_ids.add(aid)
    status_kinds = {
        AnalysisStatus.FAILED: (Kind.UPSTREAM_FAILED, "Scope analysis failed"),
        AnalysisStatus.UNRESOLVED_MAPPING: (Kind.AMBIGUOUS, "Scope analysis reports an unresolved mapping"),
        AnalysisStatus.INCOMPLETE_TASK_CONTEXT: (Kind.INCOMPLETE, "Task context is incomplete for scope analysis"),
    }
    if analysis.status in status_kinds:
        kind, text = status_kinds[analysis.status]
        out.lack(
            dim, kind, "scope_status", task_id,
            description=text,
            reason=analysis.overall.summary,
            action="Complete the task description / mapping and re-run scope analysis",
            result_id=aid,
        )
    if analysis.mapping is not None and not analysis.mapping.usable:
        out.lack(
            dim, Kind.AMBIGUOUS, "scope_mapping_unusable", analysis.mapping.mapping_id,
            description="Scope analysis mapping is not usable",
            reason=analysis.mapping.explanation,
            action="Resolve the mapping review",
            result_id=aid,
            evidence=[analysis.mapping.mapping_id],
        )
    understanding = analysis.task_understanding
    if understanding is None:
        out.lack(
            dim, Kind.MISSING, "task_understanding_missing", task_id,
            description="Task understanding is not available",
            reason="Scope cannot be judged without the task's requirements",
            action="Provide task details in Team 2",
            result_id=aid,
        )
    else:
        if understanding.completeness == "insufficient":
            out.lack(
                dim, Kind.INCOMPLETE, "task_understanding_insufficient", task_id,
                description="Task understanding is insufficient",
                reason=understanding.summary,
                action="Complete the task description and acceptance criteria",
                result_id=aid,
            )
        elif understanding.completeness == "partial":
            out.warn(dim, "task_understanding_partial", task_id, "Task understanding is partial", result_id=aid)
        if not understanding.acceptance_criteria:
            out.condition(
                dim, "acceptance_criteria_missing", task_id,
                description="Task has no acceptance criteria",
                reason="Scope cannot be checked against explicit acceptance criteria",
                action="Add acceptance criteria or confirm scope manually",
                human_review=True,
                result_id=aid,
            )
        for gap in sorted({g.code for g in understanding.missing_information}):
            out.warn(dim, "task_missing_information", gap, f"Task information gap: {gap}", result_id=aid)
        for gap in sorted({g.code for g in understanding.ambiguous_information}):
            out.warn(dim, "task_ambiguous_information", gap, f"Ambiguous task information: {gap}", result_id=aid)

    diff = analysis.change_summary.diff_completeness
    if diff == DiffCompleteness.UNAVAILABLE:
        out.lack(
            dim, Kind.INCOMPLETE, "diff_unavailable", task_id,
            description="Diff is unavailable; changed files were not analysed",
            reason="Scope classifications without diffs are not reliable",
            action="Make the pull request diff available and re-run analysis",
            result_id=aid,
        )
    elif diff == DiffCompleteness.PARTIAL:
        out.dims[dim].partial = True
        out.condition(
            dim, "diff_partial", task_id,
            description="Diff is partial; some changed files were not fully analysed",
            reason="Scope findings may be incomplete",
            action="Review files without diffs manually",
            human_review=True,
            result_id=aid,
        )
    elif diff == DiffCompleteness.EMPTY:
        out.warn(dim, "diff_empty", task_id, "Pull request diff is empty", result_id=aid)

    overall = analysis.overall
    decision = None
    if (
        impact is not None
        and impact.scope is not None
        and impact.scope.semantic_scope is not None
    ):
        decision = impact.scope.semantic_scope.scope_decision
    verdict = None if decision is None else decision.scope_verdict
    classification = overall.overall_scope_classification
    out.find(dim, f"Scope verdict: {verdict or 'insufficient_evidence'}")
    if verdict == "in_scope":
        pass
    elif verdict == "out_of_scope":
        uncertain = any(
            fa.certainty in {EvidenceCertainty.LOW, EvidenceCertainty.NONE}
            for fa in analysis.file_analyses
            if fa.path in overall.out_of_scope_paths
        )
        if policy.out_of_scope_blocks and diff == DiffCompleteness.COMPLETE and not uncertain:
            out.block(
                dim, "scope_out_of_scope", task_id,
                severity=BlockerSeverity.HIGH,
                description=(
                    "Changes are classified out of scope for task "
                    f"{(analysis.task_understanding and analysis.task_understanding.title) or task_id}"
                ),
                reason=(
                    "Existing scope analysis (complete diff, non-low certainty) classifies "
                    "the change as unrelated to the mapped task"
                ),
                action="Confirm the task mapping or split the unrelated changes",
                result_id=aid,
                evidence=[aid, *overall.out_of_scope_paths],
            )
        else:
            out.condition(
                dim, "scope_out_of_scope_unconfirmed", task_id,
                description="Changes are classified out of scope, with incomplete diff or low certainty",
                reason="Ambiguous scope observations are not treated as confirmed blockers",
                action="Review the scope deviation manually",
                human_review=True,
                result_id=aid,
                evidence=[aid, *overall.out_of_scope_paths],
            )
    elif verdict in {"partially_in_scope", "insufficient_evidence", None}:
        out.condition(
            dim, f"scope_{classification.value}", task_id,
            description=(
                "Scope is partially in scope"
                if verdict == "partially_in_scope"
                else "Scope could not be judged from the available evidence"
            ),
            reason="Some changes are not demonstrably related to the mapped task",
            action="Review out-of-scope / uncertain paths with the task owner",
            human_review=True,
            result_id=aid,
            evidence=[
                aid,
                *overall.out_of_scope_paths,
                *overall.partially_related_paths,
                *overall.uncertain_paths,
            ],
        )
    else:
        out.lack(
            dim, Kind.INCOMPLETE, "scope_unresolved", task_id,
            description=f"Scope classification is {classification.value}",
            reason="Scope analysis did not reach a classification",
            action="Resolve mapping / task gaps and re-run scope analysis",
            result_id=aid,
        )
    if verdict == "in_scope" and (
        overall.out_of_scope_paths or overall.uncertain_paths
    ):
        out.condition(
            dim, "scope_paths_need_review", task_id,
            description="Some individual paths are out of scope or uncertain",
            reason="Path-level deviations remain inside an in-scope change",
            action="Review the listed paths",
            human_review=True,
            result_id=aid,
            evidence=[*overall.out_of_scope_paths, *overall.uncertain_paths],
        )
    if overall.requirements_not_demonstrably_covered:
        out.warn(
            dim, "requirements_not_demonstrably_covered", task_id,
            f"{len(overall.requirements_not_demonstrably_covered)} requirement(s) not "
            "demonstrably covered by changed files (static analysis, not proof)",
            result_id=aid,
            evidence=[r.requirement_id for r in overall.requirements_not_demonstrably_covered],
        )
    for item in sorted(set(overall.missing_evidence)):
        out.warn(dim, "scope_missing_evidence", item, f"Scope analysis missing evidence: {item}", result_id=aid)


def _evaluate_semantic_scope(
    request: ReadinessDecisionRequest,
    policy: ReadinessPolicy,
    out: _Collector,
    effective_task: str | None,
    impact: UnifiedImpactAnalysisResult | None,
) -> None:
    """Phase 8.3 — additive semantic signals as explainable conditions only.

    - Contradicted requirements → human-review condition (never an automatic blocker).
    - Partial fulfilment with unsupported behaviours → condition when not already
      covered by lexical partial/uncertain scope conditions.
    - Insufficient / missing semantic evidence → warning at most; never a failure.
    - Unrelated semantic results do not duplicate out-of-scope blockers.
    """
    if not policy.semantic_scope_conditions:
        return
    if impact is None or impact.scope is None or impact.scope.semantic_scope is None:
        return
    semantic = impact.scope.semantic_scope
    if semantic.evaluated_requirement_count == 0:
        return

    dim = Dim.SCOPE
    task_id = effective_task or request.task_id or "task"
    result_id = impact.analysis_id
    existing_categories = {item.category for item in out.conditions.values()}
    existing_categories.update(item.category for item in out.blockers.values())

    contradicted = [
        item
        for item in semantic.requirements
        if item.classification.value == "contradicts"
    ]
    if contradicted and "semantic_requirement_contradicted" not in existing_categories:
        statements = [
            f"Change contradicts acceptance criterion {item.requirement_id}"
            for item in contradicted
        ]
        out.block(
            dim,
            "semantic_requirement_contradicted",
            task_id,
            severity=BlockerSeverity.HIGH,
            description=statements[0],
            reason="; ".join(statements),
            action="Reconcile the contradicting change with the acceptance criterion before merge",
            result_id=result_id,
            evidence=[item.requirement_id for item in contradicted],
        )

    partial = [
        item
        for item in semantic.requirements
        if item.classification.value == "partially_implements" and item.unsupported_intents
    ]
    # Module 5 lexical buckets are retrieval hints and do not suppress this condition.
    decision = semantic.scope_decision
    scope_already_partial = (
        decision is not None and decision.scope_verdict == "partially_in_scope"
    )
    if (
        partial
        and not scope_already_partial
        and "semantic_requirement_partial" not in existing_categories
    ):
        unsupported = sorted(
            {
                intent
                for item in partial
                for intent in item.unsupported_intents
            }
        )[:5]
        out.condition(
            dim,
            "semantic_requirement_partial",
            task_id,
            description=(
                f"{len(partial)} requirement(s) are only partially implemented by the change"
            ),
            reason=(
                "Unsupported behaviours remain: " + "; ".join(unsupported)
                if unsupported
                else "Some acceptance behaviours remain unproven in the diffs"
            ),
            action="Confirm remaining acceptance criteria or complete the missing behaviour",
            human_review=True,
            result_id=result_id,
            evidence=[item.requirement_id for item in partial],
        )

    # Missing/insufficient semantic evidence is informational only — never a failure.
    insufficient = [
        item
        for item in semantic.requirements
        if item.classification.value == "insufficient_evidence"
    ]
    if insufficient:
        out.warn(
            dim,
            "semantic_insufficient_evidence",
            task_id,
            (
                f"Semantic scope could not judge {len(insufficient)} requirement(s) "
                "because evidence was incomplete; this is not treated as a readiness failure"
            ),
            result_id=result_id,
            evidence=[item.requirement_id for item in insufficient],
        )


def _evaluate_impact(
    request: ReadinessDecisionRequest,
    out: _Collector,
    provenance: list[SourceProvenance],
) -> UnifiedImpactAnalysisResult | None:
    dim = Dim.IMPACT
    impact = request.impact
    if impact is None:
        provenance.append(_prov(Src.IMPACT_ANALYSIS))
        _not_supplied(out, dim, "Dependency & impact analysis (Module 7)")
        return None
    rid = impact.analysis_id
    out.dims[dim].supplied = True
    out.dims[dim].result_ids.append(rid)
    status = _identity(
        request,
        repository_id=impact.repository_id,
        pull_request_number=impact.pull_request_number,
        revision=impact.head_revision,
        base_revision=impact.base_revision,
    )
    provenance.append(
        SourceProvenance(
            source_module=Src.IMPACT_ANALYSIS,
            supplied=True,
            result_id=rid,
            schema_version=impact.schema_version,
            repository_id=impact.repository_id,
            pull_request_number=impact.pull_request_number,
            base_revision=impact.base_revision,
            revision=impact.head_revision,
            identity_status=status,
            upstream_status=impact.status.value,
            explanation="Unified Phase 5.4 impact analysis",
        )
    )
    if not _identity_gate(out, dim, status, label="Impact analysis", result_id=rid):
        return None
    if impact.status in {ImpactAnalysisStatus.FAILED, ImpactAnalysisStatus.NOT_IMPLEMENTED}:
        out.lack(
            dim, Kind.UPSTREAM_FAILED, "impact_failed", rid,
            description=f"Impact analysis status {impact.status.value}",
            reason=impact.explanation,
            action="Re-run dependency & impact analysis",
            result_id=rid,
        )
        return impact
    effects = Counter(
        (f.impact_effect.value if f.impact_effect else "unspecified") for f in impact.findings
    )
    out.find(
        dim,
        f"Impact findings: {len(impact.findings)} "
        f"(direct={effects.get(ImpactEffectKind.DIRECT.value, 0)}, "
        f"indirect={effects.get(ImpactEffectKind.INDIRECT.value, 0)})",
    )
    out.dims[dim].evidence_ids.update(f.finding_id for f in impact.findings)
    if impact.status == ImpactAnalysisStatus.PARTIAL:
        out.dims[dim].partial = True
        out.condition(
            dim, "impact_partial", rid,
            description="Impact analysis is partial",
            reason=(
                "Some dependencies were not analysed, so the impact shown may be incomplete"
            ),
            action="Review the impact limitations before proceeding",
            human_review=True,
            result_id=rid,
        )
    traversal = impact.traversal.completeness
    if traversal == TraversalCompleteness.NOT_RUN:
        out.lack(
            dim, Kind.INCOMPLETE, "impact_traversal_not_run", rid,
            description="Impact traversal was not run",
            reason="Impact cannot be assessed without traversal",
            action="Re-run impact analysis",
            result_id=rid,
        )
    elif traversal != TraversalCompleteness.COMPLETE:
        out.dims[dim].partial = True
        out.condition(
            dim, "impact_traversal_limited", rid,
            description=f"Impact traversal is {traversal.value}",
            reason="Transitive impact may be under-reported",
            action="Review traversal limits / unresolved edges",
            human_review=True,
            result_id=rid,
        )
    coverage = impact.coverage
    if coverage.incomplete_coverage or coverage.missing_files or coverage.truncated_files:
        out.dims[dim].partial = True
        description, reason, action, gap_evidence = _impact_gap_condition(coverage)
        out.condition(
            dim, "impact_inventory_incomplete", rid,
            description=description,
            reason=reason,
            action=action,
            human_review=True,
            result_id=rid,
            evidence=gap_evidence,
        )
    if impact.change_summary.unavailable_files:
        out.dims[dim].partial = True
        out.condition(
            dim, "impact_changed_files_unavailable", rid,
            description="Some changed files were unavailable for impact comparison",
            reason="Their dependents could not be analysed",
            action="Review unavailable changed files manually",
            human_review=True,
            result_id=rid,
            evidence=list(impact.change_summary.unavailable_files),
        )
    # Standard-library and external targets are classified, not unresolved.
    unresolved = [
        item
        for item in impact.unresolved_dependencies
        if not (item.label or "").startswith(("stdlib:", "external:"))
    ]
    if unresolved:
        out.warn(
            dim, "unresolved_dependencies", rid,
            f"{len(unresolved)} unresolved dependency reference(s)",
            result_id=rid,
            evidence=sorted({u.edge_id or u.label for u in unresolved}),
        )
    return impact


def _evaluate_risk(
    request: ReadinessDecisionRequest,
    policy: ReadinessPolicy,
    out: _Collector,
    provenance: list[SourceProvenance],
    impact: UnifiedImpactAnalysisResult | None,
    confidence: dict[str, str],
    coverage_out: dict[str, str],
) -> None:
    dim = Dim.RISK
    risk: ChangeRiskAssessment | None = request.risk
    if risk is None:
        provenance.append(_prov(Src.RISK_ASSESSMENT))
        _not_supplied(out, dim, "Risk assessment (Module 8)")
        return
    rid = risk.assessment_id
    out.dims[dim].supplied = True
    out.dims[dim].result_ids.append(rid)
    status = _identity(
        request,
        repository_id=risk.repository_id,
        pull_request_number=risk.pull_request_number,
        revision=risk.head_revision,
        base_revision=risk.base_revision,
    )
    provenance.append(
        SourceProvenance(
            source_module=Src.RISK_ASSESSMENT,
            supplied=True,
            result_id=rid,
            schema_version=risk.schema_version,
            repository_id=risk.repository_id,
            pull_request_number=risk.pull_request_number,
            base_revision=risk.base_revision,
            revision=risk.head_revision,
            identity_status=status,
            upstream_status=risk.status.value,
            explanation="Change risk assessment consumed as-is (no rescoring)",
        )
    )
    if not _identity_gate(out, dim, status, label="Risk assessment", result_id=rid):
        return
    confidence["risk_assessment"] = risk.overall_confidence.value
    coverage_out["risk_assessment"] = (
        f"coverage_ratio={risk.coverage.coverage_ratio:.2f}; "
        f"meets_minimum={risk.coverage.meets_minimum}"
    )
    if (
        impact is not None
        and risk.impact_analysis_id is not None
        and risk.impact_analysis_id != impact.analysis_id
    ):
        out.lack(
            dim, Kind.CONFLICTING, "risk_impact_mismatch", rid,
            description=(
                f"Risk assessment used impact {risk.impact_analysis_id}, but impact "
                f"{impact.analysis_id} was supplied"
            ),
            reason="Risk and impact evidence describe different analyses",
            action="Re-run risk assessment on the supplied impact analysis",
            result_id=rid,
            evidence=[risk.impact_analysis_id, impact.analysis_id],
        )
    if risk.status in {RiskAssessmentStatus.FAILED, RiskAssessmentStatus.NOT_IMPLEMENTED}:
        out.lack(
            dim, Kind.UPSTREAM_FAILED, "risk_failed", rid,
            description=f"Risk assessment status {risk.status.value}",
            reason=risk.explanation,
            action="Re-run risk assessment",
            result_id=rid,
        )
        return
    if (
        risk.status == RiskAssessmentStatus.INSUFFICIENT_EVIDENCE
        or risk.overall_level == RiskLevel.INSUFFICIENT_EVIDENCE
        or (not risk.coverage.meets_minimum and risk.overall_score is None)
    ):
        out.lack(
            dim, Kind.INCOMPLETE, "risk_insufficient_evidence", rid,
            description="Risk assessment reports insufficient evidence",
            reason=risk.coverage.explanation,
            action="Supply the missing risk evidence (see unscored dimensions)",
            result_id=rid,
            evidence=[d.value for d in risk.coverage.unscored_dimensions],
        )
        return
    level = risk.overall_level
    score = f"{risk.overall_score:.0f}" if risk.overall_score is not None else "n/a"
    out.find(
        dim,
        f"Risk level {level.value} (score {score}/100, confidence "
        f"{risk.overall_confidence.value}) — not a failure probability",
    )
    contributors = sorted(
        (d for d in risk.dimensions if d.scored and d.score),
        key=lambda d: (-(d.score or 0.0), d.dimension.value),
    )
    if contributors:
        out.find(
            dim,
            "Top risk contributors: "
            + ", ".join(f"{d.dimension.value}={d.score:.0f}" for d in contributors[:3]),
        )
    evidence = [rid, *(f.factor_id for d in contributors for f in d.factors)]
    if level in policy.risk_blocking_levels:
        if (
            risk.overall_confidence in policy.risk_blocking_confidences
            and risk.status == RiskAssessmentStatus.COMPLETE
        ):
            out.block(
                dim, "risk_blocking_level", rid,
                severity=BlockerSeverity.CRITICAL,
                description=f"Risk assessment classifies the change as {level.value}",
                reason=(
                    "Readiness policy treats this existing risk level, at "
                    f"{risk.overall_confidence.value} confidence on a complete assessment, "
                    "as blocking"
                ),
                action="Reduce the change's risk or obtain explicit risk acceptance outside this engine",
                result_id=rid,
                evidence=evidence,
            )
        else:
            out.condition(
                dim, "risk_blocking_level_unconfirmed", rid,
                description=(
                    f"Risk level {level.value} with {risk.overall_confidence.value} "
                    f"confidence / {risk.status.value} assessment"
                ),
                reason="A blocking risk level without sufficient confidence is not a confirmed blocker",
                action="Review the risk contributors manually",
                human_review=True,
                result_id=rid,
                evidence=evidence,
            )
    elif level in policy.risk_review_levels:
        out.condition(
            dim, "risk_review_level", rid,
            description=f"Risk level {level.value} requires human review",
            reason="Readiness policy requires review for this existing risk level",
            action="Review the top risk contributors",
            human_review=True,
            result_id=rid,
            evidence=evidence,
        )
    elif level in policy.risk_warning_levels:
        out.warn(dim, "risk_warning_level", rid, f"Risk level {level.value}", result_id=rid)
    if risk.status == RiskAssessmentStatus.PARTIAL:
        out.dims[dim].partial = True
        out.warn(dim, "risk_partial", rid, "Risk assessment is partial", result_id=rid)
    if risk.coverage.unscored_dimensions:
        out.dims[dim].partial = True
        out.warn(
            dim, "risk_unscored_dimensions", rid,
            "Unscored risk dimensions: "
            + ", ".join(sorted(d.value for d in risk.coverage.unscored_dimensions)),
            result_id=rid,
        )
    if risk.overall_confidence in {RiskConfidence.LOW, RiskConfidence.NONE}:
        out.warn(
            dim, "risk_low_confidence", rid,
            f"Risk confidence is {risk.overall_confidence.value}",
            result_id=rid,
        )


def _evaluate_tests(
    request: ReadinessDecisionRequest,
    out: _Collector,
    provenance: list[SourceProvenance],
    confidence: dict[str, str],
) -> TestRecommendationPipelineResult | None:
    dim = Dim.TESTS
    tests = request.tests
    if tests is None:
        provenance.append(_prov(Src.TEST_RECOMMENDATION))
        _not_supplied(out, dim, "Test recommendation (Module 9)")
        return None
    rid = tests.result_id
    out.dims[dim].supplied = True
    out.dims[dim].result_ids.append(rid)
    status = _identity(
        request,
        repository_id=tests.repository_id,
        revision=tests.revision,
        base_revision=tests.base_revision,
    )
    provenance.append(
        SourceProvenance(
            source_module=Src.TEST_RECOMMENDATION,
            supplied=True,
            result_id=rid,
            schema_version=tests.schema_version,
            repository_id=tests.repository_id,
            base_revision=tests.base_revision,
            revision=tests.revision,
            identity_status=status,
            upstream_status=tests.status.value,
            explanation="Phase 5.6.7 pipeline output consumed as-is (no re-prioritization)",
        )
    )
    if not _identity_gate(out, dim, status, label="Test recommendation", result_id=rid):
        return None
    if tests.status == TestPipelineStatus.FAILED:
        out.lack(
            dim, Kind.UPSTREAM_FAILED, "test_pipeline_failed", rid,
            description="Test recommendation pipeline failed",
            reason="; ".join(tests.limitations) or tests.explanation,
            action="Re-run the test recommendation pipeline",
            result_id=rid,
        )

    def stage(label: str, value, failed: set, partial: set, empty: set, empty_kind: str) -> None:
        title = _TEST_STAGE_TITLES.get(label, f"Test {_words(label)}")
        if value is None:
            out.lack(
                dim, Kind.MISSING, f"{label}_missing", rid,
                description=f"{title} result is missing",
                reason="Required Module 9 stage output was not produced",
                action=f"Run {title.lower()}",
                result_id=rid,
            )
            return
        if value.status in failed:
            out.lack(
                dim, Kind.UPSTREAM_FAILED, f"{label}_failed", rid,
                description=f"{title} status is {_words(value.status.value)}",
                reason=value.explanation,
                action=f"Re-run {title.lower()}",
                result_id=rid,
            )
        elif value.status in partial:
            out.dims[dim].partial = True
            out.condition(
                dim, f"{label}_partial", rid,
                description=f"{title} is partial",
                reason=value.explanation,
                action=f"Review {title.lower()} limitations",
                human_review=True,
                result_id=rid,
            )
        elif value.status in empty:
            if empty_kind == "condition":
                out.condition(
                    dim, f"{label}_empty", rid,
                    description=f"{title} produced no results",
                    reason=(
                        "An empty result does not mean no tests are required"
                    ),
                    action="Confirm manually which tests should validate this change",
                    human_review=True,
                    result_id=rid,
                )
            else:
                out.warn(dim, f"{label}_empty", rid, f"{title} produced no results", result_id=rid)

    stage(
        "discovery",
        tests.discovery,
        {TestDiscoveryStatus.FAILED, TestDiscoveryStatus.NOT_IMPLEMENTED},
        {TestDiscoveryStatus.PARTIAL},
        {TestDiscoveryStatus.EMPTY},
        "condition",
    )
    stage(
        "relationships",
        tests.relationships,
        {TestRelationshipAnalysisStatus.FAILED},
        {TestRelationshipAnalysisStatus.PARTIAL},
        {TestRelationshipAnalysisStatus.EMPTY},
        "warning",
    )
    stage(
        "impact_mapping",
        tests.impact_mapping,
        {TestImpactMappingStatus.FAILED},
        {TestImpactMappingStatus.PARTIAL},
        {TestImpactMappingStatus.EMPTY},
        "warning",
    )
    stage(
        "recommendations",
        tests.recommendations,
        {TestPrioritizationStatus.FAILED},
        {TestPrioritizationStatus.PARTIAL},
        {TestPrioritizationStatus.EMPTY},
        "condition",
    )
    if tests.recommendations is not None:
        recs = tests.recommendations.recommendations
        by_priority = Counter(r.priority.value for r in recs)
        by_impact = Counter(r.impact_type.value for r in recs)
        out.find(
            dim,
            f"Recommendations: {len(recs)} "
            f"(priorities {dict(sorted(by_priority.items()))}, "
            f"impact {dict(sorted(by_impact.items()))})",
        )
    reliability = tests.reliability
    if reliability is None:
        out.warn(dim, "reliability_not_assessed", rid, "Test recommendation reliability not assessed", result_id=rid)
    else:
        confidence["test_recommendation_reliability"] = reliability.status.value
        if reliability.status == RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE:
            out.lack(
                dim, Kind.INCOMPLETE, "reliability_insufficient", reliability.result_id,
                description="Test recommendation reliability has insufficient evidence",
                reason=reliability.explanation,
                action="Resolve discovery / relationship gaps",
                result_id=reliability.result_id,
            )
        elif reliability.status == RecommendationReliabilityStatus.LOW:
            out.condition(
                dim, "reliability_low", reliability.result_id,
                description="Test recommendation reliability is low",
                reason=reliability.explanation,
                action="Review the recommended test set manually",
                human_review=True,
                result_id=reliability.result_id,
            )
        else:
            out.find(dim, f"Recommendation reliability: {reliability.status.value}")
    return tests


def _check_evidence(check: CheckValidationAssessment) -> list[str]:
    return [
        ref
        for ref in (check.check_id, check.execution_id, check.source_url, check.assessment_id)
        if ref
    ]


def _evaluate_validation(
    request: ReadinessDecisionRequest,
    policy: ReadinessPolicy,
    out: _Collector,
    provenance: list[SourceProvenance],
    tests: TestRecommendationPipelineResult | None,
    coverage_out: dict[str, str],
) -> None:
    dim = Dim.VALIDATION
    validation: ValidationEvidenceResult | None = request.validation
    if validation is None:
        provenance.append(_prov(Src.VALIDATION_EVIDENCE))
        _not_supplied(out, dim, "Validation & CI evidence (Module 10)")
        return
    rid = validation.result_id
    out.dims[dim].supplied = True
    out.dims[dim].result_ids.append(rid)
    status = _identity(
        request,
        repository_id=validation.repository_id,
        pull_request_number=validation.pull_request_number,
        revision=validation.revision,
        base_revision=validation.base_revision,
    )
    provenance.append(
        SourceProvenance(
            source_module=Src.VALIDATION_EVIDENCE,
            supplied=True,
            result_id=rid,
            schema_version=validation.schema_version,
            repository_id=validation.repository_id,
            pull_request_number=validation.pull_request_number,
            base_revision=validation.base_revision,
            revision=validation.revision,
            identity_status=status,
            upstream_status=validation.evidence_completeness.value,
            explanation="Module 10 validation evidence consumed as-is",
        )
    )
    if not _identity_gate(out, dim, status, label="Validation evidence", result_id=rid):
        return
    coverage_out["validation_evidence"] = validation.evidence_completeness.value
    if validation.provider_status in {
        ValidationProviderStatus.UNAVAILABLE,
        ValidationProviderStatus.FAILED,
        ValidationProviderStatus.NOT_CONFIGURED,
    }:
        out.lack(
            dim, Kind.UNAVAILABLE, "ci_provider_unavailable", rid,
            description=f"CI evidence provider {validation.provider_status.value}",
            reason="Missing CI evidence is not treated as passing CI",
            action="Restore CI evidence for this revision",
            result_id=rid,
        )
    elif validation.provider_status == ValidationProviderStatus.PARTIAL:
        out.dims[dim].partial = True
        out.condition(
            dim, "ci_collection_partial", rid,
            description="CI provider returned a partial check collection",
            reason="Some checks may not be represented",
            action="Confirm the full set of checks for this revision",
            human_review=True,
            result_id=rid,
        )
    if not validation.required_checks_configured and policy.require_required_check_configuration:
        out.lack(
            dim, Kind.INCOMPLETE, "required_checks_unknown", rid,
            description="Required-check configuration is not available",
            reason="Required validation cannot be established without knowing which checks are required",
            action="Provide branch-protection / required-check configuration",
            result_id=rid,
        )

    groups: dict[str, list[CheckValidationAssessment]] = defaultdict(list)
    for check in validation.checks:
        groups[check.name].append(check)
    for name in sorted(groups):
        records = groups[name]
        matched = [c for c in records if c.identity_status == ValidationIdentityStatus.MATCHED]
        for stale in sorted(
            (c for c in records if c.identity_status != ValidationIdentityStatus.MATCHED),
            key=lambda c: c.assessment_id,
        ):
            out.warn(
                dim, "check_identity_ignored", stale.assessment_id,
                f"Check {name!r} record ignored ({stale.identity_status.value})",
                result_id=rid,
                evidence=_check_evidence(stale),
            )
        required = any(c.requirement == ContinuousIntegrationCheckRequirement.REQUIRED for c in records)
        optional = all(c.requirement == ContinuousIntegrationCheckRequirement.OPTIONAL for c in records)
        _evaluate_check_group(out, rid, name, matched, required=required, optional=optional)

    _evaluate_traceability(policy, out, validation, tests)


def _evaluate_check_group(
    out: _Collector,
    rid: str,
    name: str,
    matched: list[CheckValidationAssessment],
    *,
    required: bool,
    optional: bool,
) -> None:
    dim = Dim.VALIDATION
    label = "required" if required else ("optional" if optional else "unknown-requirement")
    evidence = [ref for c in matched for ref in _check_evidence(c)]
    if not matched:
        if required:
            out.lack(
                dim, Kind.MISSING, "required_check_not_for_revision", name,
                description=f"Required check {name!r} has no record for this revision",
                reason="Evidence for another repository or revision is not combined",
                action=f"Run {name!r} on the requested head revision",
                result_id=rid,
            )
        return
    conflict_codes = {
        ValidationEvidenceIssueCode.CONFLICTING_RESULTS,
        ValidationEvidenceIssueCode.DUPLICATE_CHECK_IDENTITY,
    }
    results = {c.observed_result for c in matched}
    conflicting = len(results) > 1 or any(conflict_codes & set(c.issue_codes) for c in matched)
    if conflicting:
        if required or not optional:
            out.lack(
                dim, Kind.CONFLICTING, "check_conflicting_results", name,
                description=f"{label.capitalize()} check {name!r} has conflicting/duplicate records "
                f"({sorted(r.value for r in results)})",
                reason="Contradictory validation evidence is preserved, not resolved automatically",
                action=f"Re-run {name!r} once on the head revision or confirm the authoritative result",
                result_id=rid,
                evidence=evidence,
            )
        else:
            out.condition(
                dim, "optional_check_conflicting", name,
                description=f"Optional check {name!r} has conflicting records",
                reason="Contradictory optional evidence",
                action=f"Confirm the result of {name!r}",
                human_review=True,
                result_id=rid,
                evidence=evidence,
            )
        return
    result = next(iter(results))
    check = matched[0]
    executed = check.execution_status == ValidationExecutionStatus.EXECUTED
    if result == ValidationObservedResult.PASSED and executed:
        out.find(dim, f"{label} check {name!r}: passed")
        return
    if required:
        if result == ValidationObservedResult.FAILED:
            out.block(
                dim, "required_check_failed", name,
                severity=BlockerSeverity.CRITICAL,
                description=f"Required CI check {name!r} failed",
                reason="A failed required check is confirmed blocking validation evidence",
                action=f"Fix the failure and re-run {name!r}",
                result_id=rid,
                evidence=evidence,
            )
        elif result == ValidationObservedResult.PASSED:
            out.lack(
                dim, Kind.CONFLICTING, "required_check_pass_not_executed", name,
                description=f"Required check {name!r} reports passed but execution is {check.execution_status.value}",
                reason="A passed result without established execution is contradictory",
                action=f"Confirm the execution record for {name!r}",
                result_id=rid,
                evidence=evidence,
            )
        else:
            kind = (
                Kind.EXECUTION_UNKNOWN
                if result in {ValidationObservedResult.PENDING, ValidationObservedResult.UNKNOWN}
                else Kind.MISSING
                if result in {ValidationObservedResult.MISSING, ValidationObservedResult.UNAVAILABLE}
                else Kind.INCOMPLETE
            )
            out.lack(
                dim, kind, f"required_check_{result.value}", name,
                description=f"Required check {name!r} is {result.value}",
                reason="Required validation has not produced a passing executed result",
                action=f"Complete {name!r} on the head revision",
                result_id=rid,
                evidence=evidence,
            )
        return
    if optional:
        if result == ValidationObservedResult.SKIPPED:
            out.warn(dim, "optional_check_skipped", name, f"Optional check {name!r} skipped", result_id=rid, evidence=evidence)
            return
        out.condition(
            dim, f"optional_check_{result.value}", name,
            description=f"Optional check {name!r} is {result.value}",
            reason="Optional validation did not pass; not a confirmed blocker",
            action=f"Review or re-run optional check {name!r}",
            human_review=result == ValidationObservedResult.FAILED,
            result_id=rid,
            evidence=evidence,
        )
        return
    if result == ValidationObservedResult.FAILED:
        out.condition(
            dim, "unknown_requirement_check_failed", name,
            description=f"Check {name!r} failed and its requirement is unknown",
            reason="Cannot confirm a blocker without knowing whether the check is required",
            action=f"Confirm whether {name!r} is required and review the failure",
            human_review=True,
            result_id=rid,
            evidence=evidence,
        )
    else:
        out.warn(
            dim, f"unknown_requirement_check_{result.value}", name,
            f"Check {name!r} ({label}) is {result.value}",
            result_id=rid,
            evidence=evidence,
        )


def _evaluate_traceability(
    policy: ReadinessPolicy,
    out: _Collector,
    validation: ValidationEvidenceResult,
    tests: TestRecommendationPipelineResult | None,
) -> None:
    dim = Dim.VALIDATION
    rid = validation.result_id
    recommendations = tests.recommendations if tests is not None else None
    if recommendations is None:
        if validation.recommendation_traces:
            out.warn(
                dim, "traces_without_tests", rid,
                "Validation traces exist but no usable Module 9 recommendations were supplied",
                result_id=rid,
            )
        return
    recs: dict[str, PrioritizedTestRecommendation] = {
        r.recommendation_id: r for r in recommendations.recommendations
    }
    if not recs:
        return
    if validation.recommendation_result_id is None:
        out.lack(
            dim, Kind.MISSING, "traceability_not_assessed", rid,
            description="Module 10 did not assess recommendation traceability",
            reason="Recommendation execution evidence cannot be established",
            action="Run validation evidence with the Module 9 recommendations",
            result_id=rid,
        )
        return
    if validation.recommendation_result_id != recommendations.result_id:
        out.lack(
            dim, Kind.CONFLICTING, "traceability_result_mismatch", rid,
            description=(
                f"Validation traced recommendations {validation.recommendation_result_id}, "
                f"but {recommendations.result_id} was supplied"
            ),
            reason="Traceability describes a different recommendation set",
            action="Re-run validation evidence with the supplied recommendations",
            result_id=rid,
            evidence=[validation.recommendation_result_id, recommendations.result_id],
        )
        return
    traces = {t.recommendation_id: t for t in validation.recommendation_traces}
    relevant_priorities = set(policy.recommendation_priorities_requiring_evidence)
    counts: Counter[str] = Counter()
    for rec_id in sorted(recs):
        rec = recs[rec_id]
        relevant = rec.priority in relevant_priorities
        subject = _recommended_test(rec)
        lower_subject = subject[0].lower() + subject[1:]
        trace = traces.get(rec_id)
        if trace is None:
            out.lack(
                dim, Kind.MISSING, "recommendation_trace_missing", rec_id,
                description=f"No traceability record for recommendation {rec_id}",
                reason="Module 10 output does not cover this recommendation",
                action="Re-run validation evidence",
                result_id=rid,
                evidence=[rec_id],
            )
            continue
        counts[trace.status.value] += 1
        evidence = [rec_id, *trace.relationship_ids, *(t.target_reference for t in trace.targets)]
        status = trace.status
        if status == RecommendationTraceabilityStatus.COVERED:
            results = {
                t.observed_result
                for t in trace.targets
                if t.identity_status == ValidationIdentityStatus.MATCHED
                and t.execution_status == ValidationExecutionStatus.EXECUTED
            }
            if ValidationObservedResult.FAILED in results:
                if relevant:
                    out.block(
                        dim, "recommended_test_failed", rec_id,
                        severity=BlockerSeverity.HIGH,
                        description=f"{subject} ran and failed",
                        reason="Explicitly linked execution evidence reports a failure",
                        action="Fix the failing recommended test",
                        result_id=rid,
                        evidence=evidence,
                    )
                else:
                    out.condition(
                        dim, "recommended_test_failed", rec_id,
                        description=f"Lower-priority {lower_subject} failed",
                        reason="Linked execution evidence reports a failure",
                        action="Review the failing test",
                        human_review=True,
                        result_id=rid,
                        evidence=evidence,
                    )
            elif results == {ValidationObservedResult.PASSED}:
                continue
            else:
                out.condition(
                    dim, "recommended_test_not_passed", rec_id,
                    description=(
                        f"{subject} result is "
                        f"{', '.join(_words(r.value) for r in sorted(results, key=lambda r: r.value))}"
                    ),
                    reason="Executed is not the same as passed",
                    action="Re-run the recommended test to completion",
                    result_id=rid,
                    evidence=evidence,
                )
            continue
        if status in {
            RecommendationTraceabilityStatus.LINKED_NOT_EXECUTED,
            RecommendationTraceabilityStatus.NO_EXECUTION_EVIDENCE,
        }:
            text = (
                "linked but not executed"
                if status == RecommendationTraceabilityStatus.LINKED_NOT_EXECUTED
                else "has no execution evidence"
            )
            if relevant:
                out.condition(
                    dim, f"recommendation_{status.value}", rec_id,
                    description=f"{subject} {text}",
                    reason="A recommendation is not considered executed without explicit evidence",
                    action="Run the recommended test and supply execution evidence",
                    result_id=rid,
                    evidence=evidence,
                )
            else:
                out.warn(dim, f"recommendation_{status.value}", rec_id, f"{subject} {text}", result_id=rid, evidence=evidence)
            continue
        kind = {
            RecommendationTraceabilityStatus.LINKED_EXECUTION_UNKNOWN: Kind.EXECUTION_UNKNOWN,
            RecommendationTraceabilityStatus.AMBIGUOUS: Kind.AMBIGUOUS,
            RecommendationTraceabilityStatus.UNRESOLVED: Kind.IDENTITY_UNVERIFIABLE,
        }[status]
        if relevant:
            out.lack(
                dim, kind, f"recommendation_{status.value}", rec_id,
                description=f"{subject} traceability is {_words(status.value)}",
                reason=trace.explanation,
                action="Resolve the recommendation's execution evidence",
                result_id=rid,
                evidence=evidence,
            )
        else:
            out.warn(dim, f"recommendation_{status.value}", rec_id, f"{subject} traceability is {_words(status.value)}", result_id=rid, evidence=evidence)
    out.find(dim, f"Recommendation traceability: {dict(sorted(counts.items()))}")


def _prov(source: ReadinessSourceModule) -> SourceProvenance:
    return SourceProvenance(
        source_module=source,
        supplied=False,
        identity_status=SourceIdentityStatus.NOT_SUPPLIED,
        explanation="Upstream result not supplied",
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def decide_readiness(
    request: ReadinessDecisionRequest,
    *,
    generated_sources: set[ReadinessSourceModule] | None = None,
    orchestration_notes: list[str] | None = None,
) -> ReadinessDecisionResult:
    policy = request.policy or ReadinessPolicy()
    out = _Collector()
    provenance: list[SourceProvenance] = []
    confidence: dict[str, str] = {}
    coverage: dict[str, str] = {}

    effective_task, context_usable = _evaluate_mapping(request, policy, out, provenance)
    _evaluate_scope(request, policy, out, provenance, effective_task, context_usable)
    impact = _evaluate_impact(request, out, provenance)
    _evaluate_semantic_scope(request, policy, out, effective_task, impact)
    _evaluate_risk(request, policy, out, provenance, impact, confidence, coverage)
    tests = _evaluate_tests(request, out, provenance, confidence)
    _evaluate_validation(request, policy, out, provenance, tests, coverage)

    blockers = _sorted(out.blockers.values(), "blocker_id")
    conditions = _sorted(out.conditions.values(), "condition_id")
    warnings = _sorted(out.warnings.values(), "warning_id")
    missing = _sorted(out.missing.values(), "missing_id")

    dimensions: list[DimensionReadiness] = []
    for dim in ReadinessDimension:
        state = out.dims[dim]
        b = [i.blocker_id for i in blockers if i.dimension == dim]
        c = [i.condition_id for i in conditions if i.dimension == dim]
        w = [i.warning_id for i in warnings if i.dimension == dim]
        m = [i.missing_id for i in missing if i.dimension == dim]
        if b:
            dstatus = DimensionReadinessStatus.BLOCKED
        elif m:
            dstatus = DimensionReadinessStatus.INSUFFICIENT_EVIDENCE
        elif c:
            dstatus = DimensionReadinessStatus.CONDITIONAL
        else:
            dstatus = DimensionReadinessStatus.READY
        if not state.supplied or any(
            i.category == "source_identity" for i in missing if i.dimension == dim
        ):
            completeness = CompletenessStatus.UNAVAILABLE
        elif m or state.partial:
            completeness = CompletenessStatus.PARTIAL
        else:
            completeness = CompletenessStatus.COMPLETE
        dimensions.append(
            DimensionReadiness(
                dimension=dim,
                status=dstatus,
                summary=(
                    f"{dim.value}: {dstatus.value} — blockers={len(b)}, "
                    f"missing_evidence={len(m)}, conditions={len(c)}, warnings={len(w)}"
                ),
                evidence_completeness=completeness,
                findings=list(state.findings),
                blocker_ids=b,
                condition_ids=c,
                warning_ids=w,
                missing_evidence_ids=m,
                source_module=_DIMENSION_SOURCE[dim],
                source_result_ids=sorted(set(state.result_ids)),
                source_evidence_ids=sorted(state.evidence_ids),
            )
        )

    rationale: list[str] = []
    if blockers:
        status = ReadinessStatus.NOT_READY
        rationale.append(
            f"{len(blockers)} confirmed blocker(s) from identity-verified evidence: "
            + "; ".join(b.description for b in blockers)
        )
        if missing:
            rationale.append(
                f"{len(missing)} missing/insufficient evidence item(s) are also listed; "
                "they do not soften confirmed blockers"
            )
    elif missing:
        status = ReadinessStatus.INSUFFICIENT_EVIDENCE
        rationale.append(
            f"No confirmed blocker, but {len(missing)} item(s) of required evidence are "
            "missing, failed, mismatched, conflicting, ambiguous, or of unknown execution"
        )
    elif conditions:
        status = ReadinessStatus.CONDITIONALLY_READY
        rationale.append(
            f"No blockers and required evidence is present; {len(conditions)} condition(s) "
            "remain (see conditions)"
        )
    else:
        status = ReadinessStatus.READY
        rationale.append(
            "All six dimensions have identity-verified evidence with no blockers, no "
            "missing evidence, and no outstanding conditions"
        )
    if warnings:
        rationale.append(f"{len(warnings)} warning(s) recorded; warnings do not change status")
    rationale.append(
        "Precedence: blockers > insufficient evidence > conditions > ready; risk level "
        "never overrides validation or scope evidence"
    )

    if generated_sources:
        provenance = [
            p.model_copy(update={"generated_by_service": True})
            if p.source_module in generated_sources
            else p
            for p in provenance
        ]
    provenance = sorted(provenance, key=lambda p: p.source_module.value)
    task_id = request.task_id or effective_task
    item_ids = sorted(
        [i.blocker_id for i in blockers]
        + [i.condition_id for i in conditions]
        + [i.warning_id for i in warnings]
        + [i.missing_id for i in missing]
    )
    decision_id = _digest(
        "readiness",
        request.repository_id,
        request.pull_request_number,
        request.base_revision,
        request.head_revision,
        task_id,
        status.value,
        policy.policy_version,
        *item_ids,
    )
    summary = (
        f"{status.value}: blockers={len(blockers)}, missing_evidence={len(missing)}, "
        f"conditions={len(conditions)}, warnings={len(warnings)}"
    )
    limitations = list(dict.fromkeys([*(orchestration_notes or []), *STANDARD_LIMITATIONS]))
    return ReadinessDecisionResult(
        decision_id=decision_id,
        repository_id=request.repository_id,
        pull_request_number=request.pull_request_number,
        base_revision=request.base_revision,
        head_revision=request.head_revision,
        task_id=task_id,
        status=status,
        summary=summary,
        rationale=rationale,
        dimensions=dimensions,
        blockers=blockers,
        conditions=conditions,
        warnings=warnings,
        missing_evidence=missing,
        provenance=provenance,
        upstream_confidence=dict(sorted(confidence.items())),
        upstream_evidence_coverage=dict(sorted(coverage.items())),
        policy=policy,
        limitations=limitations,
        explanation=(
            f"Readiness for {request.repository_id}"
            f"{'#' + str(request.pull_request_number) if request.pull_request_number else ''} "
            f"@{request.head_revision[:12]}: {summary}. Evidence-based decision only; "
            "no action is taken and production safety is not guaranteed."
        ),
    )
