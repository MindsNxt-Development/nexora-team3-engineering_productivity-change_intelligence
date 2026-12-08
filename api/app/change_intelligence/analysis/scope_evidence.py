"""Build the Phase 8.1 evidence spine for Module 6 from existing Module 4/5/7 results.

Does not classify scope, score risk, or judge fulfilment. Lexical requirement
associations are recorded as overlap evidence only.
"""

from __future__ import annotations

from app.change_intelligence.schemas.analysis import (
    CodeChangeAnalysisResult,
    FileChangeAnalysis,
    TaskUnderstandingResult,
)
from app.change_intelligence.schemas.impact import (
    ImpactCoverage,
    ImpactEffectKind,
    ImpactFinding,
)
from app.change_intelligence.schemas.repository_impact import (
    BaseHeadChangeSummary,
    TraversalReport,
    UnresolvedDependencyNote,
)
from app.change_intelligence.schemas.scope_evidence import (
    ScopeDependencyEvidence,
    ScopeEvidenceKind,
    ScopeEvidenceOrigin,
    ScopeEvidenceReference,
    ScopeEvidenceSpine,
    ScopeFileEvidence,
    ScopeRequirementEvidence,
    ScopeSymbolEvidence,
    ScopeTaskEvidence,
)

_DIFF_EXCERPT_LIMIT = 4000

_OVERLAP_LIMITATION = (
    "Lexical requirement↔file associations record token/path/diff overlap only; "
    "they are not proof that a requirement is implemented."
)
_SPINE_LIMITATION = (
    "Phase 8.1 evidence spine aggregates Module 4/5/7 artefacts for Module 6; "
    "it does not change Module 5 or Module 6 scope classifications."
)


def build_scope_evidence_spine(
    *,
    phase4_analysis: CodeChangeAnalysisResult | None = None,
    file_analyses: list[FileChangeAnalysis] | None = None,
    change_summary: BaseHeadChangeSummary | None = None,
    findings: list[ImpactFinding] | None = None,
    traversal: TraversalReport | None = None,
    coverage: ImpactCoverage | None = None,
    unresolved_dependencies: list[UnresolvedDependencyNote] | None = None,
) -> ScopeEvidenceSpine:
    """Assemble a deterministic evidence spine from already-computed results."""
    understanding = None if phase4_analysis is None else phase4_analysis.task_understanding
    files_source = (
        list(file_analyses)
        if file_analyses is not None
        else list(phase4_analysis.file_analyses)
        if phase4_analysis is not None
        else []
    )

    task = _task_evidence(understanding)
    files = [_file_evidence(item) for item in files_source]
    symbols = _symbol_evidence(change_summary)
    dependencies = _dependency_evidence(findings or [])
    gaps = list(coverage.gaps) if coverage is not None else []
    unresolved = list(unresolved_dependencies or [])

    missing = _missing_evidence(
        understanding=understanding,
        files=files,
        coverage=coverage,
        unresolved=unresolved,
        traversal=traversal,
    )
    limitations = [_SPINE_LIMITATION, _OVERLAP_LIMITATION]
    if understanding is not None and understanding.completeness != "complete":
        limitations.append(understanding.summary)
    if phase4_analysis is not None:
        limitations.extend(phase4_analysis.overall.limitations)
    if change_summary is not None:
        limitations.extend(change_summary.limitations)
    if traversal is not None:
        limitations.extend(traversal.limitations)
    if coverage is not None:
        limitations.extend(coverage.limitations)
    limitations = list(dict.fromkeys(limitations))

    cross_links = _cross_links(files, symbols, dependencies, gaps, unresolved, traversal)

    return ScopeEvidenceSpine(
        task=task,
        files=files,
        symbols=symbols,
        dependencies=dependencies,
        coverage_gaps=gaps,
        unresolved_dependencies=unresolved,
        traversal=traversal,
        cross_links=cross_links,
        missing_evidence=missing,
        limitations=limitations,
    )


def truncate_diff_excerpt(diff: str | None, *, limit: int = _DIFF_EXCERPT_LIMIT) -> str | None:
    """Return a bounded excerpt of provider diff text, or None when absent."""
    if diff is None:
        return None
    text = diff.strip()
    if not text:
        return None
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n... [truncated]"


def _task_evidence(understanding: TaskUnderstandingResult | None) -> ScopeTaskEvidence | None:
    if understanding is None:
        return None
    refs: list[ScopeEvidenceReference] = []
    requirements: list[ScopeRequirementEvidence] = []
    for requirement in understanding.requirements:
        requirements.append(
            ScopeRequirementEvidence(
                requirement_id=requirement.requirement_id,
                statement=requirement.statement,
                kind=requirement.kind,
                source_kind=requirement.source_kind,
                provenance=requirement.provenance,
                related_task_ids=list(requirement.related_task_ids),
            )
        )
        refs.append(
            ScopeEvidenceReference(
                kind=ScopeEvidenceKind.REQUIREMENT,
                origin=ScopeEvidenceOrigin.DIRECT,
                source_module="4",
                reference=requirement.requirement_id,
                detail=requirement.provenance.method,
                requirement_id=requirement.requirement_id,
            )
        )
    for gap in understanding.missing_information:
        refs.append(
            ScopeEvidenceReference(
                kind=ScopeEvidenceKind.TASK_GAP,
                origin=ScopeEvidenceOrigin.ABSENT,
                source_module="4",
                reference=gap.code,
                detail=gap.message,
            )
        )
    if understanding.title:
        refs.append(
            ScopeEvidenceReference(
                kind=ScopeEvidenceKind.TASK_FIELD,
                origin=ScopeEvidenceOrigin.DIRECT,
                source_module="4",
                reference="title",
                detail=understanding.title,
            )
        )
    if understanding.description:
        refs.append(
            ScopeEvidenceReference(
                kind=ScopeEvidenceKind.TASK_FIELD,
                origin=ScopeEvidenceOrigin.DIRECT,
                source_module="4",
                reference="description",
                detail="Team 2 description field present.",
            )
        )
    else:
        refs.append(
            ScopeEvidenceReference(
                kind=ScopeEvidenceKind.TASK_FIELD,
                origin=ScopeEvidenceOrigin.ABSENT,
                source_module="4",
                reference="description",
                detail="Team 2 description field absent.",
            )
        )

    acceptance = [item.statement for item in understanding.acceptance_criteria]
    return ScopeTaskEvidence(
        task_id=understanding.task_id,
        title=understanding.title,
        description=understanding.description,
        acceptance_criteria=acceptance,
        requirements=requirements,
        missing_information=list(understanding.missing_information),
        ambiguous_information=list(understanding.ambiguous_information),
        completeness=understanding.completeness,
        summary=understanding.summary,
        provenance_refs=refs,
    )


def _file_evidence(item: FileChangeAnalysis) -> ScopeFileEvidence:
    link_basis = "lexical_overlap" if item.related_requirement_ids else "none"
    refs: list[ScopeEvidenceReference] = [
        ScopeEvidenceReference(
            kind=ScopeEvidenceKind.FILE_CHANGE,
            origin=ScopeEvidenceOrigin.DIRECT,
            source_module="5",
            reference=item.path,
            detail=f"classification={item.classification.value};certainty={item.certainty.value}",
            path=item.path,
            change_kind=item.change_type.value,
        )
    ]
    if item.diff_available:
        refs.append(
            ScopeEvidenceReference(
                kind=ScopeEvidenceKind.DIFF,
                origin=ScopeEvidenceOrigin.DIRECT,
                source_module="5",
                reference=item.path,
                detail=(
                    "diff_excerpt" if item.diff_excerpt else "Provider-supplied patch content."
                ),
                path=item.path,
            )
        )
    else:
        refs.append(
            ScopeEvidenceReference(
                kind=ScopeEvidenceKind.DIFF,
                origin=ScopeEvidenceOrigin.ABSENT,
                source_module="5",
                reference=item.path,
                detail="No patch/diff was supplied for this file.",
                path=item.path,
            )
        )
    for requirement_id in item.related_requirement_ids:
        refs.append(
            ScopeEvidenceReference(
                kind=ScopeEvidenceKind.REQUIREMENT_FILE_LINK,
                origin=ScopeEvidenceOrigin.DERIVED,
                source_module="5",
                reference=f"{item.path}::{requirement_id}",
                detail="Lexical token/path/diff overlap — not implementation proof.",
                path=item.path,
                requirement_id=requirement_id,
            )
        )
    for evidence in item.evidence:
        if evidence.kind in {"file_path", "diff", "missing_diff", "requirement_match"}:
            continue
        refs.append(
            ScopeEvidenceReference(
                kind=ScopeEvidenceKind.FILE_CHANGE,
                origin=ScopeEvidenceOrigin.DIRECT,
                source_module="5",
                reference=evidence.reference,
                detail=f"{evidence.kind}: {evidence.detail}" if evidence.detail else evidence.kind,
                path=item.path,
            )
        )

    return ScopeFileEvidence(
        path=item.path,
        change_type=item.change_type.value,
        additions=item.additions,
        deletions=item.deletions,
        diff_available=item.diff_available,
        diff_truncated=item.diff_truncated,
        diff_excerpt=item.diff_excerpt,
        classification=item.classification,
        certainty=item.certainty,
        related_requirement_ids=list(item.related_requirement_ids),
        evidence=list(item.evidence),
        uncertainty_reasons=list(item.uncertainty_reasons),
        requirement_link_basis=link_basis,
        provenance_refs=refs,
    )


def _symbol_evidence(change_summary: BaseHeadChangeSummary | None) -> list[ScopeSymbolEvidence]:
    if change_summary is None:
        return []
    items: list[ScopeSymbolEvidence] = []
    for symbol in change_summary.symbol_changes:
        items.append(
            ScopeSymbolEvidence(
                stable_key=symbol.stable_key,
                change_kind=symbol.change_kind,
                file_path=symbol.file_path,
                name=symbol.name,
                kind=symbol.kind,
                qualname=symbol.qualname,
                module_id=symbol.module_id,
                explanation=symbol.explanation,
                provenance_refs=[
                    ScopeEvidenceReference(
                        kind=ScopeEvidenceKind.SYMBOL_CHANGE,
                        origin=ScopeEvidenceOrigin.DIRECT,
                        source_module="7",
                        reference=symbol.stable_key,
                        detail=symbol.change_kind.value,
                        path=symbol.file_path,
                        symbol_stable_key=symbol.stable_key,
                        change_kind=symbol.change_kind.value,
                    )
                ],
            )
        )
    return items


def _dependency_evidence(findings: list[ImpactFinding]) -> list[ScopeDependencyEvidence]:
    items: list[ScopeDependencyEvidence] = []
    for finding in findings:
        effect = finding.impact_effect
        if effect is None and finding.depth is not None:
            effect = (
                ImpactEffectKind.DIRECT
                if finding.depth == 0
                else ImpactEffectKind.INDIRECT
            )
        if effect == ImpactEffectKind.DIRECT:
            origin = ScopeEvidenceOrigin.DIRECT
        elif effect == ImpactEffectKind.INDIRECT:
            origin = ScopeEvidenceOrigin.INDIRECT
        else:
            origin = ScopeEvidenceOrigin.DERIVED
        items.append(
            ScopeDependencyEvidence(
                finding_id=finding.finding_id,
                impacted_path=finding.impacted_path,
                changed_path=finding.changed_path,
                relationship_kind=finding.relationship_kind,
                impact_effect=effect,
                depth=finding.depth,
                confidence=finding.confidence.value if finding.confidence else None,
                explanation=finding.explanation,
                dependency_path=list(finding.dependency_path),
                limitations=list(finding.limitations),
                provenance_refs=[
                    ScopeEvidenceReference(
                        kind=ScopeEvidenceKind.DEPENDENCY_RELATION,
                        origin=origin,
                        source_module="7",
                        reference=finding.finding_id,
                        detail=finding.relationship_kind.value,
                        path=finding.impacted_path,
                        relationship_kind=finding.relationship_kind.value,
                        impact_effect=effect,
                        depth=finding.depth,
                    )
                ],
            )
        )
    return items


def _missing_evidence(
    *,
    understanding: TaskUnderstandingResult | None,
    files: list[ScopeFileEvidence],
    coverage: ImpactCoverage | None,
    unresolved: list[UnresolvedDependencyNote],
    traversal: TraversalReport | None,
) -> list[str]:
    missing: list[str] = []
    if understanding is None:
        missing.append("Task understanding was not available for the evidence spine.")
    elif understanding.completeness == "insufficient":
        missing.append(
            "Task context is insufficient; scope evidence cannot be treated as complete."
        )
    elif understanding.completeness == "partial":
        missing.append("Task context is partial; some requirement fields are missing.")
    for gap in understanding.missing_information if understanding else []:
        missing.append(gap.message)

    for item in files:
        if not item.diff_available:
            missing.append(f"Missing diff for changed file '{item.path}'.")
        elif item.diff_truncated:
            missing.append(f"Diff for changed file '{item.path}' is truncated.")

    if coverage is not None and coverage.incomplete_coverage:
        missing.append("Impact coverage is incomplete.")
        for gap in coverage.gaps:
            label = gap.kind.value
            if gap.items:
                missing.append(f"Coverage gap ({label}): {', '.join(gap.items)}")
            else:
                missing.append(f"Coverage gap ({label}).")

    for note in unresolved:
        missing.append(f"Unresolved dependency: {note.label} — {note.explanation}")

    if traversal is not None and traversal.truncated:
        missing.append(
            f"Dependency traversal truncated "
            f"(completeness={traversal.completeness.value})."
        )
    return list(dict.fromkeys(missing))


def _cross_links(
    files: list[ScopeFileEvidence],
    symbols: list[ScopeSymbolEvidence],
    dependencies: list[ScopeDependencyEvidence],
    gaps: list,
    unresolved: list[UnresolvedDependencyNote],
    traversal: TraversalReport | None,
) -> list[ScopeEvidenceReference]:
    links: list[ScopeEvidenceReference] = []
    for item in files:
        links.extend(item.provenance_refs)
    for item in symbols:
        links.extend(item.provenance_refs)
    for item in dependencies:
        links.extend(item.provenance_refs)
    for gap in gaps:
        links.append(
            ScopeEvidenceReference(
                kind=ScopeEvidenceKind.COVERAGE_GAP,
                origin=ScopeEvidenceOrigin.ABSENT,
                source_module="7",
                reference=gap.kind.value,
                detail=", ".join(gap.items) if gap.items else gap.kind.value,
                path=gap.source_paths[0] if gap.source_paths else None,
            )
        )
    for note in unresolved:
        links.append(
            ScopeEvidenceReference(
                kind=ScopeEvidenceKind.UNRESOLVED_DEPENDENCY,
                origin=ScopeEvidenceOrigin.ABSENT,
                source_module="7",
                reference=note.label,
                detail=note.explanation,
                path=note.source_file_path,
            )
        )
    if traversal is not None:
        links.append(
            ScopeEvidenceReference(
                kind=ScopeEvidenceKind.TRAVERSAL,
                origin=(
                    ScopeEvidenceOrigin.DERIVED
                    if traversal.truncated
                    else ScopeEvidenceOrigin.DIRECT
                ),
                source_module="7",
                reference=traversal.completeness.value,
                detail=(
                    f"nodes={traversal.nodes_visited};"
                    f"depth={traversal.max_depth_reached};"
                    f"truncated={traversal.truncated}"
                ),
            )
        )
    return links
