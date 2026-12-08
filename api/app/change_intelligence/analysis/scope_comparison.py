"""Phase 5.4.5 — Task/PR scope comparison (reuses Phase 3.2 + Phase 4).

Scope results are independent of repository impact findings. Never invents
PR→task associations or requirements from filenames alone.

Phase 8.1 attaches a structured evidence spine from Modules 4/5/7 without
changing classifications.
"""

from __future__ import annotations

from app.change_intelligence.analysis.scope_evidence import build_scope_evidence_spine
from app.change_intelligence.analysis.semantic_scope import classify_semantic_scope
from app.change_intelligence.schemas.analysis import (
    AnalysisStatus,
    ChangeClassification,
    CodeChangeAnalysisResponse,
    OverallScopeClassification,
)
from app.change_intelligence.schemas.impact import ImpactCoverage, ImpactFinding
from app.change_intelligence.schemas.mapping_projection import EffectiveAvailability
from app.change_intelligence.schemas.repository_impact import (
    BaseHeadChangeSummary,
    ScopeComparisonAvailability,
    TaskScopeComparisonResult,
    TraversalReport,
    UnresolvedDependencyNote,
)
from app.change_intelligence.schemas.scope_evidence import ScopeEvidenceSpine

_REJECTED_OR_STALE = {
    EffectiveAvailability.UNAVAILABLE_REJECTED,
    EffectiveAvailability.UNAVAILABLE_STALE_REVIEW,
    EffectiveAvailability.UNAVAILABLE_CONFLICT,
    EffectiveAvailability.UNAVAILABLE_PENDING_REVIEW,
    EffectiveAvailability.UNAVAILABLE_UNRESOLVED,
}


def _with_semantic(
    result: TaskScopeComparisonResult,
    spine: ScopeEvidenceSpine | None = None,
) -> TaskScopeComparisonResult:
    """Attach Phase 8.2 semantic analysis without changing lexical classifications."""
    evidence = spine if spine is not None else result.evidence_spine
    semantic = classify_semantic_scope(evidence, availability=result.availability)
    return result.model_copy(
        update={
            "evidence_spine": evidence,
            "semantic_scope": semantic,
        }
    )


def build_scope_result_from_phase4(
    response: CodeChangeAnalysisResponse | None,
    *,
    pull_request_number: int | None,
    requested: bool,
    change_summary: BaseHeadChangeSummary | None = None,
    findings: list[ImpactFinding] | None = None,
    traversal: TraversalReport | None = None,
    coverage: ImpactCoverage | None = None,
    unresolved_dependencies: list[UnresolvedDependencyNote] | None = None,
) -> TaskScopeComparisonResult:
    """Adapt a Phase 4 code-change analysis response into a scope section."""
    if not requested:
        spine = build_scope_evidence_spine(
            change_summary=change_summary,
            findings=findings,
            traversal=traversal,
            coverage=coverage,
            unresolved_dependencies=unresolved_dependencies,
        )
        return _with_semantic(
            TaskScopeComparisonResult(
                availability=ScopeComparisonAvailability.SKIPPED_NOT_REQUESTED,
                explanation="Task/PR scope comparison was not requested.",
                limitations=[],
                evidence_spine=spine,
            ),
            spine,
        )
    if pull_request_number is None:
        spine = build_scope_evidence_spine(
            change_summary=change_summary,
            findings=findings,
            traversal=traversal,
            coverage=coverage,
            unresolved_dependencies=unresolved_dependencies,
        )
        return _with_semantic(
            TaskScopeComparisonResult(
                availability=ScopeComparisonAvailability.SKIPPED_NO_PR,
                explanation=(
                    "Task/PR scope comparison requires a pull request number; "
                    "repository impact still proceeds without it."
                ),
                limitations=[
                    "Scope comparison skipped — no PR identity supplied.",
                    "Never guess task associations from repository paths alone.",
                ],
                evidence_spine=spine,
            ),
            spine,
        )
    if response is None:
        spine = build_scope_evidence_spine(
            change_summary=change_summary,
            findings=findings,
            traversal=traversal,
            coverage=coverage,
            unresolved_dependencies=unresolved_dependencies,
        )
        return _with_semantic(
            TaskScopeComparisonResult(
                availability=ScopeComparisonAvailability.SKIPPED_NO_USABLE_MAPPING,
                explanation="Phase 4 analysis was unavailable for scope comparison.",
                limitations=["Code change analysis response missing."],
                evidence_spine=spine,
            ),
            spine,
        )

    unresolved = list(response.unresolved_mappings)
    usable_analyses = [
        item
        for item in response.analyses
        if item.status
        not in {
            AnalysisStatus.UNRESOLVED_MAPPING,
            AnalysisStatus.INCOMPLETE_TASK_CONTEXT,
            AnalysisStatus.FAILED,
        }
        and item.file_analyses
    ]

    if not usable_analyses:
        # Surface mapping reasons without inventing scope classifications.
        mapping = None
        phase4 = response.analyses[0] if response.analyses else None
        if response.analyses:
            mapping = response.analyses[0].mapping
        elif unresolved:
            mapping = unresolved[0]
        availability = ScopeComparisonAvailability.SKIPPED_NO_USABLE_MAPPING
        limitations = [
            "Rejected, stale, reopened, conflicting, pending, and unresolved "
            "mappings are never treated as usable task associations.",
            "Scope classifications require a usable effective PR→task mapping.",
        ]
        if mapping and mapping.effective_availability in _REJECTED_OR_STALE:
            limitations.append(
                f"Mapping availability: {mapping.effective_availability.value}"
            )
        if response.status == AnalysisStatus.INCOMPLETE_TASK_CONTEXT:
            availability = ScopeComparisonAvailability.SKIPPED_INCOMPLETE_TASK
        spine = build_scope_evidence_spine(
            phase4_analysis=phase4,
            change_summary=change_summary,
            findings=findings,
            traversal=traversal,
            coverage=coverage,
            unresolved_dependencies=unresolved_dependencies,
        )
        return _with_semantic(
            TaskScopeComparisonResult(
                availability=availability,
                overall_classification=OverallScopeClassification.UNRESOLVED,
                file_classifications=[],
                mapping=mapping,
                unresolved_mappings=unresolved,
                phase4_analysis=phase4,
                evidence_spine=spine,
                explanation=response.explanation,
                limitations=limitations,
            ),
            spine,
        )

    primary = usable_analyses[0]
    spine = build_scope_evidence_spine(
        phase4_analysis=primary,
        file_analyses=list(primary.file_analyses),
        change_summary=change_summary,
        findings=findings,
        traversal=traversal,
        coverage=coverage,
        unresolved_dependencies=unresolved_dependencies,
    )
    return _with_semantic(
        TaskScopeComparisonResult(
            availability=ScopeComparisonAvailability.AVAILABLE,
            overall_classification=primary.overall.overall_scope_classification,
            file_classifications=list(primary.file_analyses),
            mapping=primary.mapping,
            unresolved_mappings=unresolved,
            phase4_analysis=primary,
            evidence_spine=spine,
            explanation=(
                f"Scope comparison from Phase 4 analysis '{primary.analysis_id}': "
                f"{primary.overall.overall_scope_classification.value}."
            ),
            limitations=list(primary.overall.limitations),
        ),
        spine,
    )


def scope_classification_values() -> frozenset[str]:
    """Supported per-file scope classifications (Phase 4 / 5.4.5)."""
    return frozenset(item.value for item in ChangeClassification)
