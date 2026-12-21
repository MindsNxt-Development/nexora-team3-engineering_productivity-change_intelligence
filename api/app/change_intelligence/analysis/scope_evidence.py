"""Build the Phase 8.1 evidence spine for Module 6 from existing Module 4/5/7 results.

Does not classify scope, score risk, or judge fulfilment. Lexical requirement
associations are recorded as overlap evidence only.
"""

from __future__ import annotations

import sys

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
from app.change_intelligence.analysis.repository_intelligence import (
    build_repository_intelligence,
)
from app.change_intelligence.analysis.requirement_evidence_retrieval import (
    RetrievalLimits,
    build_requirement_evidence_packages,
)
from app.change_intelligence.schemas.repository_intelligence import RepositoryIntelligence
from app.change_intelligence.schemas.repository_snapshot import InventoryCompleteness
from app.change_intelligence.schemas.requirement_evidence import RequirementEvidencePackage
from app.change_intelligence.schemas.scope_evidence import (
    ScopeDependencyEvidence,
    ScopeEvidenceKind,
    ScopeEvidenceOrigin,
    ScopeEvidenceReference,
    ScopeEvidenceSpine,
    ScopeFileEvidence,
    ScopeRepositoryContext,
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
    repository_content: dict[str, str | None] | None = None,
    base_repository_content: dict[str, str | None] | None = None,
    repository_revision: str | None = None,
    inventory_paths: list[str] | None = None,
    inventory_completeness: InventoryCompleteness | str | None = None,
    repository_id: str | None = None,
    repository_intelligence: RepositoryIntelligence | None = None,
    requirement_evidence_packages: list[RequirementEvidencePackage] | None = None,
    retrieval_limits: RetrievalLimits | None = None,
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
    head_content = repository_content or {}
    base_content = base_repository_content or {}
    repository_context = _repository_context(
        head_content,
        revision=repository_revision,
        changed_paths={item.path for item in files},
        related_paths={
            path
            for item in dependencies
            for path in (item.impacted_path, item.changed_path)
            if path
        },
    )
    intelligence = repository_intelligence
    if intelligence is None:
        intelligence = _build_spine_intelligence(
            inventory_paths=inventory_paths,
            inventory_completeness=inventory_completeness,
            repository_id=repository_id,
            repository_revision=repository_revision,
            files=files,
            repository_content=head_content,
        )
    packages = requirement_evidence_packages
    if packages is None:
        packages = build_requirement_evidence_packages(
            task=task,
            files=files,
            symbols=symbols,
            dependencies=dependencies,
            base_content=base_content,
            head_content=head_content,
            repository_intelligence=intelligence,
            limits=retrieval_limits,
            inventory_paths=inventory_paths,
            inventory_completeness=(
                None
                if inventory_completeness is None
                else str(getattr(inventory_completeness, "value", inventory_completeness))
            ),
        )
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
    if intelligence is not None:
        limitations.extend(intelligence.limitations)
    for package in packages:
        limitations.extend(package.limitations)
        if package.omitted_evidence:
            missing.extend(package.omitted_evidence[:5])
    if head_content and not any(item.kind == "test" for item in repository_context):
        limitations.append(
            "No test source was present in the selected repository snapshot paths; "
            "test conclusions are limited to available changed-file diffs."
        )
    if not base_content:
        limitations.append(
            "Phase-2 evidence retrieval did not receive base-revision snapshots; "
            "pre-existing versus PR-introduced behaviour may be unknown."
        )
    limitations = list(dict.fromkeys(limitations))
    missing = list(dict.fromkeys(missing))

    cross_links = _cross_links(files, symbols, dependencies, gaps, unresolved, traversal)

    return ScopeEvidenceSpine(
        task=task,
        files=files,
        repository_context=repository_context,
        head_sources=_head_sources(head_content) if repository_revision else {},
        repository_intelligence=intelligence,
        requirement_evidence_packages=list(packages),
        symbols=symbols,
        dependencies=dependencies,
        coverage_gaps=gaps,
        unresolved_dependencies=unresolved,
        traversal=traversal,
        cross_links=cross_links,
        missing_evidence=missing,
        limitations=limitations,
    )


def _build_spine_intelligence(
    *,
    inventory_paths: list[str] | None,
    inventory_completeness: InventoryCompleteness | str | None,
    repository_id: str | None,
    repository_revision: str | None,
    files: list[ScopeFileEvidence],
    repository_content: dict[str, str | None] | None,
) -> RepositoryIntelligence:
    """Prefer full inventory paths; otherwise derive a partial view from known paths."""
    if inventory_paths:
        return build_repository_intelligence(
            inventory_paths,
            repository_id=repository_id,
            revision=repository_revision,
            # Prefer an explicit completeness signal; default to partial so we
            # never over-claim full-tree coverage when the caller is unsure.
            inventory_completeness=inventory_completeness
            or InventoryCompleteness.PARTIAL,
        )
    derived = list(
        dict.fromkeys(
            [
                *[item.path for item in files],
                *list((repository_content or {}).keys()),
            ]
        )
    )
    return build_repository_intelligence(
        derived,
        repository_id=repository_id,
        revision=repository_revision,
        inventory_completeness=inventory_completeness
        or InventoryCompleteness.PARTIAL,
        inventory_limitations=[
            "Repository intelligence was derived from changed and snapshot paths "
            "because a full path inventory was not supplied."
        ]
        if derived
        else None,
    )


def _repository_context(
    content: dict[str, str | None],
    *,
    revision: str | None,
    changed_paths: set[str],
    related_paths: set[str],
) -> list[ScopeRepositoryContext]:
    """Attach bounded snapshot source/test context already loaded by Module 7."""
    if not revision:
        return []
    available = {
        path: body
        for path, body in content.items()
        if body
        and path.lower().endswith(
            (".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".java", ".rb", ".rs")
        )
    }
    tests = {path for path in available if _is_test_path(path)}
    changed = changed_paths & available.keys()
    related = related_paths & available.keys()
    ordered = list(dict.fromkeys([
        *sorted(changed),
        *sorted(related),
        *sorted(tests & related),
        *sorted(tests),
        *sorted(available),
    ]))[:32]

    remaining = 32_000
    result: list[ScopeRepositoryContext] = []
    for path in ordered:
        if remaining <= 0:
            break
        body = (available[path] or "").strip()
        if not body:
            continue
        # Changed files stay complete so excerpt symbols can use head line numbers.
        if path in changed:
            excerpt = body
            truncated = False
        else:
            if remaining <= 0:
                break
            excerpt = body[: min(3000, remaining)]
            truncated = len(body) > len(excerpt)
            remaining -= len(excerpt)
        result.append(
            ScopeRepositoryContext(
                path=path,
                revision=revision,
                kind="test" if path in tests else "source",
                content=excerpt,
                truncated=truncated,
            )
        )
    return result


_HEAD_SOURCES_MAX_CHARS = 600_000


def _head_sources(content: dict[str, str | None]) -> dict[str, str]:
    """Complete head bodies of snapshotted Python source files, bounded in total."""
    result: dict[str, str] = {}
    remaining = _HEAD_SOURCES_MAX_CHARS
    for path in sorted(content):
        body = content[path]
        if not body or not path.endswith(".py") or _is_test_path(path):
            continue
        if len(body) > remaining:
            continue
        result[path] = body
        remaining -= len(body)
    return result


def _is_test_path(path: str) -> bool:
    lowered = path.lower().replace("\\", "/")
    name = lowered.rsplit("/", 1)[-1]
    return (
        "/tests/" in f"/{lowered}"
        or lowered.startswith("tests/")
        or name.startswith("test_")
        or name.endswith(("_test.py", ".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx"))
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
        allowed_paths=list(getattr(understanding, "allowed_paths", []) or []),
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


# Names from ``from datetime import date, timedelta`` and similar — not modules,
# but never internal project symbols.
_STDLIB_TYPE_ALIASES = frozenset(
    {
        "date",
        "time",
        "datetime",
        "timedelta",
        "timezone",
        "tzinfo",
        "Path",
        "purepath",
        "pureposixpath",
        "purewindowspath",
    }
)
_STDLIB_OBJECT_METHODS = frozenset(
    {
        "isoformat",
        "fromisoformat",
        "fromtimestamp",
        "today",
        "utcnow",
        "now",
        "timestamp",
        "weekday",
        "date",
        "time",
        "replace",
        "astimezone",
        "strftime",
        "strptime",
        "total_seconds",
        "hexdigest",
        "digest",
        "read",
        "write",
        "close",
        "seek",
        "tell",
        "flush",
        "encode",
        "decode",
        "strip",
        "split",
        "join",
        "append",
        "extend",
        "get",
        "items",
        "keys",
        "values",
        "pop",
        "update",
        "match",
        "search",
        "compile",
        "group",
        "groups",
        "startswith",
        "endswith",
        "lower",
        "upper",
        "format",
    }
)


def _stdlib_top_levels() -> frozenset[str]:
    names = getattr(sys, "stdlib_module_names", None)
    if names:
        return frozenset(names)
    return frozenset({"sqlite3", "datetime", "re", "json", "os", "sys", "pathlib", "typing"})


def _is_dependency_resolution_noise(label: str) -> bool:
    """True for stdlib / external / ordinary object-method unresolved notes."""
    text = (label or "").strip()
    if not text:
        return True
    if text.startswith(("stdlib:", "external:", "local:")):
        return True
    stdlib = _stdlib_top_levels()
    if text in stdlib or text in _STDLIB_TYPE_ALIASES:
        return True
    if "." in text:
        head, _, tail = text.partition(".")
        if head in stdlib or head in _STDLIB_TYPE_ALIASES:
            return True
        if tail in _STDLIB_OBJECT_METHODS:
            return True
        # Nested attribute chains like due.isoformat already covered by tail.
        method = text.rsplit(".", 1)[-1]
        if method in _STDLIB_OBJECT_METHODS:
            return True
    return False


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
        label = note.label or ""
        # Stdlib / third-party / DB-API / ordinary object-method notes are
        # retained for coverage honesty but are not missing *internal*
        # implementation evidence for requirement packages.
        if _is_dependency_resolution_noise(label):
            continue
        missing.append(f"Unresolved dependency: {label} — {note.explanation}")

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
