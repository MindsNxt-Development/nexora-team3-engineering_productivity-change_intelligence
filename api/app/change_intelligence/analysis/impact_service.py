"""Phase 5.4 unified repository impact analysis orchestration.

No public HTTP route. No risk scores. Repository impact works without task mapping.
"""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha1
from typing import TYPE_CHECKING, Any

from app.change_intelligence.analysis.baseline_candidate_selection import (
    inspected_content_paths,
    select_baseline_candidate_paths,
)
from app.change_intelligence.analysis.change_detection import (
    change_summary_fingerprint,
    detect_base_head_changes,
)
from app.change_intelligence.analysis.extraction_service import (
    DependencyExtractionService,
)
from app.change_intelligence.analysis.impact_traversal import analyze_impact
from app.change_intelligence.analysis.import_neighbour_paths import (
    expand_paths_with_one_hop_imports,
)
from app.change_intelligence.analysis.scope_comparison import (
    build_scope_result_from_phase4,
)
from app.change_intelligence.analysis.scope_validation_llm import assess_scope_fulfilment
from app.change_intelligence.providers.contracts import RepositorySnapshotProvider
from app.change_intelligence.schemas.analysis import CodeChangeAnalysisResponse
from app.change_intelligence.schemas.dependency_extraction import ExtractionStatus
from app.change_intelligence.schemas.dependency_graph import (
    DependencyGraph,
    GraphEdgeResolutionStatus,
    GraphEdgeType,
)
from app.change_intelligence.schemas.impact import (
    ImpactAnalysisStatus,
    ImpactCoverage,
    ImpactCoverageGap,
    ImpactCoverageGapKind,
    RepositoryImpactAnalysisResult,
)
from app.change_intelligence.schemas.repository_impact import (
    TraversalLimits,
    UnifiedImpactAnalysisResult,
)
from app.change_intelligence.schemas.repository_snapshot import (
    RepositoryPathInventoryRequest,
    RepositorySnapshotRequest,
    SnapshotFileAvailability,
    SnapshotResultStatus,
)
from app.llm.service import LLMService

_MAX_ONE_HOP_IMPORT_NEIGHBOURS = 48
_MAX_IMPORT_ROUNDS = 4

if TYPE_CHECKING:
    from app.change_intelligence.services.change_analysis import ChangeAnalysisService


def _analysis_id(*parts: str) -> str:
    digest = sha1("|".join(parts).encode()).hexdigest()[:16]
    return f"impact-analysis:{digest}"


def _unresolved_internal_imports(graph: DependencyGraph | None) -> dict[str, list[str]]:
    """Import edges with no target that are not classified stdlib/external.

    Returns each unresolved module label with the files that import it.
    Unresolved call/reference edges (parameters, builtins, attribute calls) are
    reported as notes; they do not mean a repository module was not analyzed.
    """
    if graph is None:
        return {}
    importers: dict[str, set[str]] = {}
    for edge in graph.edges:
        if edge.edge_type != GraphEdgeType.MODULE_IMPORT or edge.target_node_id is not None:
            continue
        if edge.resolution_status not in {
            GraphEdgeResolutionStatus.UNRESOLVED,
            GraphEdgeResolutionStatus.AMBIGUOUS,
        }:
            continue
        label = edge.unresolved_label or edge.edge_id
        if label.startswith(("stdlib:", "external:")):
            continue
        importers.setdefault(label, set()).update(
            item.source_file_path for item in edge.evidence
        )
    return {label: sorted(paths) for label, paths in importers.items()}


class RepositoryImpactService:
    """Run base/head change detection, graph impact, and optional scope comparison."""

    def __init__(
        self,
        snapshot_provider: RepositorySnapshotProvider,
        extraction_service: DependencyExtractionService | None = None,
        *,
        change_analysis_service: ChangeAnalysisService | Any | None = None,
        traversal_limits: TraversalLimits | None = None,
        scope_llm: LLMService | None = None,
    ) -> None:
        self._snapshots = snapshot_provider
        self._extraction = extraction_service or DependencyExtractionService(
            snapshot_provider
        )
        self._change_analysis = change_analysis_service
        self._limits = traversal_limits or TraversalLimits()
        self._scope_llm = scope_llm

    async def analyze(
        self,
        *,
        repository_id: str,
        base_revision: str,
        head_revision: str,
        paths: list[str] | None = None,
        pull_request_number: int | None = None,
        task_id: str | None = None,
        include_scope: bool = True,
        include_extractions: bool = False,
        code_change: CodeChangeAnalysisResponse | None = None,
        scope_llm_enabled: bool = True,
    ) -> UnifiedImpactAnalysisResult:
        """``code_change`` reuses an existing Module 4–6 result for the scope comparison."""
        analyzed_at = datetime.now(tz=UTC)
        limitations: list[str] = [
            "Impact describes structural dependency reachability — not risk, "
            "severity readiness, or merge readiness",
            "Out-of-scope does not mean unsafe; impact does not mean risk",
            "Unresolved and ambiguous graph edges are never invented into findings",
        ]

        analysis_paths = paths
        if analysis_paths is not None:
            analysis_paths, expand_notes = await self._expand_scoped_paths_with_imports(
                repository_id=repository_id,
                base_revision=base_revision,
                head_revision=head_revision,
                seed_paths=analysis_paths,
            )
            limitations.extend(expand_notes)

        base_extraction = await self._extraction.extract(
            repository_id=repository_id,
            revision=base_revision,
            paths=analysis_paths,
        )
        head_extraction = await self._extraction.extract(
            repository_id=repository_id,
            revision=head_revision,
            paths=analysis_paths,
        )

        if base_extraction.status in {
            ExtractionStatus.REPOSITORY_NOT_FOUND,
            ExtractionStatus.REVISION_NOT_FOUND,
        } or head_extraction.status in {
            ExtractionStatus.REPOSITORY_NOT_FOUND,
            ExtractionStatus.REVISION_NOT_FOUND,
        }:
            return self._failed(
                repository_id=repository_id,
                base_revision=base_revision,
                head_revision=head_revision,
                analyzed_at=analyzed_at,
                explanation=(
                    f"Cannot analyze impact: base status="
                    f"{base_extraction.status.value}, head status="
                    f"{head_extraction.status.value}."
                ),
                limitations=limitations,
                pull_request_number=pull_request_number,
                task_id=task_id,
            )

        # When the caller did not supply an explicit path set, reuse the capped
        # extraction path set. Never re-fetch the full recursive inventory
        # file-by-file — that hangs hybrid live analysis on large repositories.
        content_paths = analysis_paths
        if content_paths is None:
            content_paths = sorted(
                set(base_extraction.analyzed_files)
                | set(head_extraction.analyzed_files)
                | set(base_extraction.skipped_files)
                | set(head_extraction.skipped_files)
                | set(base_extraction.coverage.missing_files)
                | set(head_extraction.coverage.missing_files)
                | set(base_extraction.coverage.truncated_files)
                | set(head_extraction.coverage.truncated_files)
                | set(base_extraction.coverage.binary_files)
                | set(head_extraction.coverage.binary_files)
                | set(base_extraction.coverage.unsupported_files)
                | set(head_extraction.coverage.unsupported_files)
                | set(getattr(base_extraction.coverage, "metadata_files", []) or [])
                | set(getattr(head_extraction.coverage, "metadata_files", []) or [])
            )
            if (
                base_extraction.coverage.inventory_path_count
                > len(content_paths)
                or head_extraction.coverage.inventory_path_count > len(content_paths)
            ):
                limitations.append(
                    "Base/head content snapshots are limited to the extraction path "
                    "set; files outside that set were not re-fetched for change "
                    "detection (incomplete inventory must not be treated as empty)."
                )
        content_maps = await self._load_content_maps(
            repository_id=repository_id,
            base_revision=base_revision,
            head_revision=head_revision,
            paths=content_paths,
        )
        change_summary = detect_base_head_changes(
            repository_id=repository_id,
            base=base_extraction,
            head=head_extraction,
            base_content=content_maps["base_content"],
            head_content=content_maps["head_content"],
            base_availability=content_maps["base_availability"],
            head_availability=content_maps["head_availability"],
        )
        limitations.extend(change_summary.limitations)

        head_graph = head_extraction.dependency_graph
        base_graph = base_extraction.dependency_graph
        if head_graph is None:
            findings = []
            from app.change_intelligence.schemas.repository_impact import (
                TraversalCompleteness,
                TraversalReport,
            )

            traversal = TraversalReport(
                completeness=TraversalCompleteness.INCOMPLETE_GRAPH,
                max_depth_configured=self._limits.max_depth,
                max_nodes_configured=self._limits.max_nodes,
                limitations=["Head dependency graph missing — impact not computed."],
            )
            unresolved = []
            limitations.append("Head dependency graph missing")
        else:
            findings, traversal, unresolved = analyze_impact(
                repository_id=repository_id,
                graph=head_graph,
                change_summary=change_summary,
                head_symbols=head_extraction.symbols,
                limits=self._limits,
                base_graph=base_graph,
                base_symbols=base_extraction.symbols,
            )
            limitations.extend(traversal.limitations)
            findings, caller_notes = await self._attach_symbol_callers(
                repository_id=repository_id,
                head_revision=head_revision,
                findings=findings,
                change_summary=change_summary,
                head_graph=head_graph,
                head_content=content_maps["head_content"],
                inventory_paths=list(
                    getattr(head_extraction.coverage, "inventory_paths", None) or []
                ),
            )
            limitations.extend(caller_notes)

        coverage = self._merge_coverage(
            base_extraction.coverage,
            head_extraction.coverage,
            change_summary.unavailable_files,
            unresolved_notes=unresolved,
            traversal_incomplete=traversal.truncated
            or traversal.completeness.value != "complete",
            unresolved_internal_imports=_unresolved_internal_imports(head_graph),
            extraction_partial=(
                base_extraction.status == ExtractionStatus.PARTIAL
                or head_extraction.status == ExtractionStatus.PARTIAL
            ),
        )
        limitations.extend(coverage.limitations)

        status = ImpactAnalysisStatus.COMPLETE
        if (
            base_extraction.status == ExtractionStatus.PARTIAL
            or head_extraction.status == ExtractionStatus.PARTIAL
            or coverage.incomplete_coverage
            or traversal.truncated
            or change_summary.unavailable_files
        ):
            status = ImpactAnalysisStatus.PARTIAL

        fingerprint = change_summary_fingerprint(change_summary)
        analysis_id = _analysis_id(
            repository_id,
            base_revision,
            head_revision,
            fingerprint,
            *(f.finding_id for f in findings),
        )

        impact_envelope = RepositoryImpactAnalysisResult(
            analysis_id=analysis_id,
            status=status,
            analyzed_at=analyzed_at,
            repository_id=repository_id,
            pull_request_number=pull_request_number,
            base_revision=base_revision,
            head_revision=head_revision,
            task_id=task_id,
            findings=findings,
            coverage=coverage,
            explanation=(
                f"Repository impact: {len(findings)} finding(s); "
                f"traversal {traversal.completeness.value}; "
                f"{len(unresolved)} unresolved dependency note(s)."
            ),
        )

        scope = None
        phase4_id = None
        if include_scope:
            reusable = (
                code_change is not None
                and code_change.repository_id == repository_id
                and code_change.pull_request_number == pull_request_number
            )
            phase4 = (
                code_change
                if reusable
                else await self._maybe_phase4(
                    repository_id=repository_id,
                    pull_request_number=pull_request_number,
                    task_id=task_id,
                )
            )
            intel_paths, intel_completeness = self._intelligence_paths(
                head_extraction.coverage, content_paths
            )
            scope_maps, baseline_notes = await self._scope_content_maps_with_baseline(
                repository_id=repository_id,
                base_revision=base_revision,
                head_revision=head_revision,
                content_maps=content_maps,
                inventory_paths=intel_paths,
                changed_paths=[item.path for item in change_summary.file_changes],
                requirement_statements=self._requirement_statements(phase4),
            )
            limitations.extend(baseline_notes)
            scope = await self._scope_from_phase4(
                phase4,
                pull_request_number=pull_request_number,
                requested=True,
                change_summary=change_summary,
                findings=findings,
                traversal=traversal,
                coverage=coverage,
                unresolved_dependencies=unresolved,
                repository_content=scope_maps["head_content"],
                base_repository_content=scope_maps["base_content"],
                repository_revision=head_revision,
                inventory_paths=intel_paths,
                inventory_completeness=intel_completeness,
                repository_id=repository_id,
                scope_llm_enabled=scope_llm_enabled,
            )
            if scope.phase4_analysis is not None:
                phase4_id = scope.phase4_analysis.analysis_id
                impact_envelope = impact_envelope.model_copy(
                    update={"phase4_analysis_id": phase4_id}
                )
            limitations.extend(scope.limitations)
        else:
            intel_paths, intel_completeness = self._intelligence_paths(
                head_extraction.coverage, content_paths
            )
            scope = await self._scope_from_phase4(
                None,
                pull_request_number=pull_request_number,
                requested=False,
                change_summary=change_summary,
                findings=findings,
                traversal=traversal,
                coverage=coverage,
                unresolved_dependencies=unresolved,
                repository_content=content_maps["head_content"],
                base_repository_content=content_maps["base_content"],
                repository_revision=head_revision,
                inventory_paths=intel_paths,
                inventory_completeness=intel_completeness,
                repository_id=repository_id,
                scope_llm_enabled=scope_llm_enabled,
            )

        limitations = list(dict.fromkeys(limitations))
        explanation = (
            f"{change_summary.explanation} {impact_envelope.explanation} "
            f"Scope: {scope.availability.value}."
        )

        return UnifiedImpactAnalysisResult(
            analysis_id=analysis_id,
            status=status,
            analyzed_at=analyzed_at,
            repository_id=repository_id,
            base_revision=base_revision,
            head_revision=head_revision,
            pull_request_number=pull_request_number,
            task_id=task_id,
            change_summary=change_summary,
            impact=impact_envelope,
            findings=findings,
            traversal=traversal,
            scope=scope,
            base_extraction_id=base_extraction.extraction_id,
            head_extraction_id=head_extraction.extraction_id,
            head_dependency_graph=head_graph,
            base_sources={
                path: body
                for path, body in content_maps["base_content"].items()
                if isinstance(body, str)
            },
            head_sources={
                path: body
                for path, body in content_maps["head_content"].items()
                if isinstance(body, str)
            },
            base_dependency_graph=base_graph,
            base_extraction=base_extraction if include_extractions else None,
            head_extraction=head_extraction if include_extractions else None,
            unresolved_dependencies=unresolved,
            coverage=coverage,
            limitations=limitations,
            explanation=explanation,
        )

    @staticmethod
    def _intelligence_paths(coverage, fallback_paths: list[str] | None) -> tuple[list[str], str]:
        """Prefer extraction inventory paths; otherwise use analysis path set as partial."""
        inventory_paths = list(getattr(coverage, "inventory_paths", None) or [])
        completeness = getattr(coverage, "inventory_completeness", None)
        if inventory_paths:
            return inventory_paths, completeness or "complete"
        return list(fallback_paths or []), completeness or "partial"

    @staticmethod
    def _requirement_statements(
        response: CodeChangeAnalysisResponse | None,
    ) -> list[str]:
        if response is None:
            return []
        statements: list[str] = []
        for analysis in response.analyses:
            understanding = analysis.task_understanding
            if understanding is None:
                continue
            statements.extend(
                item.statement for item in understanding.requirements if item.statement
            )
            statements.extend(
                item.statement
                for item in understanding.acceptance_criteria
                if item.statement
            )
        return list(dict.fromkeys(statements))

    async def _scope_content_maps_with_baseline(
        self,
        *,
        repository_id: str,
        base_revision: str,
        head_revision: str,
        content_maps: dict[str, dict],
        inventory_paths: list[str],
        changed_paths: list[str],
        requirement_statements: list[str],
    ) -> tuple[dict[str, dict], list[str]]:
        """Fetch a bounded set of extra baseline files for scope only.

        Impact extraction and PR-contribution snapshots stay on the existing
        changed-file / one-hop import path set.
        """
        already = inspected_content_paths(
            content_maps.get("base_content"),
            content_maps.get("head_content"),
        )
        selection = select_baseline_candidate_paths(
            inventory_paths=inventory_paths,
            already_selected=sorted(already),
            requirement_statements=requirement_statements,
            changed_paths=changed_paths,
        )
        notes = list(selection.notes)
        if not selection.selected_paths:
            return content_maps, notes
        extra = await self._load_content_maps(
            repository_id=repository_id,
            base_revision=base_revision,
            head_revision=head_revision,
            paths=selection.selected_paths,
        )
        merged = {
            "base_content": {
                **dict(content_maps.get("base_content") or {}),
                **dict(extra.get("base_content") or {}),
            },
            "head_content": {
                **dict(content_maps.get("head_content") or {}),
                **dict(extra.get("head_content") or {}),
            },
            "base_availability": {
                **dict(content_maps.get("base_availability") or {}),
                **dict(extra.get("base_availability") or {}),
            },
            "head_availability": {
                **dict(content_maps.get("head_availability") or {}),
                **dict(extra.get("head_availability") or {}),
            },
        }
        notes.append(
            "Scope Validation inspected additional baseline candidate files "
            "without expanding repository impact extraction."
        )
        return merged, notes

    async def _attach_symbol_callers(
        self,
        *,
        repository_id: str,
        head_revision: str,
        findings: list,
        change_summary,
        head_graph,
        head_content: dict,
        inventory_paths: list[str],
    ) -> tuple[list, list[str]]:
        from app.change_intelligence.analysis.symbol_callers import (
            callers_from_graph,
            changed_symbol_pairs,
            merge_caller_findings,
            python_callers_in_source,
            text_search_callers,
        )
        from app.change_intelligence.analysis.repository_intelligence import (
            classify_file_role,
        )
        from app.change_intelligence.schemas.repository_intelligence import (
            RepositoryFileRole,
        )

        notes: list[str] = []
        pairs = changed_symbol_pairs(change_summary)
        extra = callers_from_graph(head_graph, pairs)
        names = {name for _, name in pairs}
        changed_paths = {path for path, _ in pairs}
        inspected = {
            path: body
            for path, body in dict(head_content or {}).items()
            if isinstance(body, str)
        }
        inventory = list(inventory_paths)
        if not inventory and head_graph is not None:
            inventory = sorted(
                {
                    node.file_path
                    for node in head_graph.nodes
                    if getattr(node, "file_path", None)
                }
            )
        missing = [
            path
            for path in inventory
            if path not in inspected
            and classify_file_role(path) == RepositoryFileRole.SOURCE
        ][:40]
        if not pairs:
            missing = []
        if missing:
            extra_maps = await self._load_content_maps(
                repository_id=repository_id,
                base_revision=head_revision,
                head_revision=head_revision,
                paths=missing,
            )
            for path, body in dict(extra_maps.get("head_content") or {}).items():
                if isinstance(body, str):
                    inspected[path] = body
            notes.append(
                "Impact fetched additional source files to locate reverse callers."
            )
        python_hits = []
        for path, body in inspected.items():
            if path in changed_paths or not path.endswith(".py"):
                continue
            for caller, callee in python_callers_in_source(path, body, names):
                from app.change_intelligence.schemas.impact import (
                    ImpactConfidence,
                    ImpactEffectKind,
                    ImpactEvidenceReference,
                    ImpactFinding,
                    ImpactRelationshipKind,
                )

                python_hits.append(
                    ImpactFinding(
                        finding_id=f"caller:{path}:{caller}:{callee}",
                        impacted_path=path,
                        relationship_kind=ImpactRelationshipKind.CONFIRMED_CALL,
                        confidence=ImpactConfidence.HIGH,
                        explanation=(
                            f"{path}::{caller} calls changed symbol {callee}."
                        ),
                        evidence=[
                            ImpactEvidenceReference(
                                source_file_path=path,
                                symbol_name=callee,
                                relationship_kind=ImpactRelationshipKind.CONFIRMED_CALL,
                                method="python_ast_caller_scan",
                            )
                        ],
                        changed_path=next(
                            (item[0] for item in pairs if item[1] == callee), None
                        ),
                        depth=1,
                        impact_effect=ImpactEffectKind.DIRECT,
                    )
                )
        text_hits = []
        if not extra and not python_hits and names:
            text_hits = text_search_callers(
                inspected, symbol_names=names, exclude_paths=changed_paths
            )
            if text_hits:
                notes.append(
                    "Reverse callers used language-agnostic text search at lower confidence."
                )
        merged = merge_caller_findings(findings, [*extra, *python_hits, *text_hits])
        if extra or python_hits or text_hits:
            notes.append(
                f"Impact recorded {len(extra) + len(python_hits) + len(text_hits)} "
                "reverse importer/caller finding(s) for changed symbols."
            )
        return merged, notes

    async def _scope_from_phase4(
        self,
        response: CodeChangeAnalysisResponse | None,
        *,
        pull_request_number: int | None,
        requested: bool,
        change_summary=None,
        findings=None,
        traversal=None,
        coverage=None,
        unresolved_dependencies=None,
        repository_content=None,
        base_repository_content=None,
        repository_revision=None,
        inventory_paths=None,
        inventory_completeness=None,
        repository_id=None,
        scope_llm_enabled=True,
    ):
        """Build deterministic scope/evidence, then validate optional LLM fulfilment."""
        result = build_scope_result_from_phase4(
            response,
            pull_request_number=pull_request_number,
            requested=requested,
            change_summary=change_summary,
            findings=findings,
            traversal=traversal,
            coverage=coverage,
            unresolved_dependencies=unresolved_dependencies,
            repository_content=repository_content,
            base_repository_content=base_repository_content,
            repository_revision=repository_revision,
            inventory_paths=inventory_paths,
            inventory_completeness=inventory_completeness,
            repository_id=repository_id,
        )
        return await assess_scope_fulfilment(
            result, self._scope_llm if scope_llm_enabled else None
        )

    async def _maybe_phase4(
        self,
        *,
        repository_id: str,
        pull_request_number: int | None,
        task_id: str | None,
    ) -> CodeChangeAnalysisResponse | None:
        if pull_request_number is None or self._change_analysis is None:
            return None
        try:
            return await self._change_analysis.analyze_pull_request(
                repository_id,
                pull_request_number,
                task_id=task_id,
            )
        except Exception as exc:  # noqa: BLE001 — scope must not fail impact
            # Keep impact usable; encode failure in a synthetic empty response path.
            _ = exc
            return None

    async def _expand_scoped_paths_with_imports(
        self,
        *,
        repository_id: str,
        base_revision: str,
        head_revision: str,
        seed_paths: list[str],
    ) -> tuple[list[str], list[str]]:
        """Fetch seed files and the internal modules they import, transitively.

        Each round fetches the files added by the previous round and resolves
        their imports against the inventory (``pkg/mod.py``, ``pkg/mod/__init__.py``),
        so an unchanged internal module imported by an analysed file is
        snapshotted rather than reported unresolved. Bounded by
        ``_MAX_IMPORT_ROUNDS`` and ``_MAX_ONE_HOP_IMPORT_NEIGHBOURS``.
        """
        seeds = list(dict.fromkeys(path for path in seed_paths if path))
        if not seeds:
            return seeds, []

        head_inv = await self._snapshots.list_paths(
            RepositoryPathInventoryRequest(
                repository_id=repository_id, revision=head_revision
            )
        )
        base_inv = await self._snapshots.list_paths(
            RepositoryPathInventoryRequest(
                repository_id=repository_id, revision=base_revision
            )
        )
        inventory = list(
            dict.fromkeys([*list(head_inv.paths or []), *list(base_inv.paths or [])])
        )
        if not inventory:
            return seeds, [
                "One-hop import expansion skipped: repository path inventory "
                "was empty or unavailable."
            ]

        paths = list(seeds)
        frontier = list(seeds)
        added: list[str] = []
        unresolved: list[str] = []
        budget_reached = False
        for _round in range(_MAX_IMPORT_ROUNDS):
            frontier_maps = await self._load_content_maps(
                repository_id=repository_id,
                base_revision=base_revision,
                head_revision=head_revision,
                paths=frontier,
            )
            # Prefer head bodies for import declarations; fall back to base.
            contents: dict[str, str | None] = {}
            for path in frontier:
                head_body = frontier_maps["head_content"].get(path)
                base_body = frontier_maps["base_content"].get(path)
                contents[path] = head_body if isinstance(head_body, str) else base_body
            remaining = _MAX_ONE_HOP_IMPORT_NEIGHBOURS - len(added)
            expansion = expand_paths_with_one_hop_imports(
                seed_paths=frontier,
                seed_contents=contents,
                inventory_paths=inventory,
                max_neighbours=max(remaining, 0),
                revision_label=head_revision,
                include_test_importers=True,
                known_paths=paths,
            )
            unresolved.extend(expansion.unresolved_modules)
            new = [path for path in expansion.neighbour_paths if path not in paths]
            paths.extend(new)
            added.extend(new)
            if len(added) >= _MAX_ONE_HOP_IMPORT_NEIGHBOURS:
                budget_reached = True
                break
            if not new:
                break
            frontier = new
        notes: list[str] = []
        if added:
            notes.append(
                f"Expanded scoped snapshot with {len(added)} internal import "
                "neighbour(s) for baseline/helper evidence."
            )
        if budget_reached:
            notes.append(
                f"Internal import neighbour budget ({_MAX_ONE_HOP_IMPORT_NEIGHBOURS}) "
                "reached; additional internal imports were not snapshotted."
            )
        unresolved = [name for name in dict.fromkeys(unresolved)]
        if unresolved:
            notes.append(
                "Unresolved internal import module(s) after inventory lookup: "
                + ", ".join(unresolved[:12])
                + ("…" if len(unresolved) > 12 else "")
            )
        return paths, notes

    async def _load_content_maps(
        self,
        *,
        repository_id: str,
        base_revision: str,
        head_revision: str,
        paths: list[str] | None,
    ) -> dict[str, dict]:
        selected = paths
        if selected is None:
            # Last-resort fallback only. Callers should pass extraction-scoped paths
            # (see analyze()). Full-inventory Contents fetches are not safe for
            # large live GitHub repositories.
            base_inv = await self._snapshots.list_paths(
                RepositoryPathInventoryRequest(
                    repository_id=repository_id, revision=base_revision
                )
            )
            head_inv = await self._snapshots.list_paths(
                RepositoryPathInventoryRequest(
                    repository_id=repository_id, revision=head_revision
                )
            )
            selected = sorted(set(base_inv.paths) | set(head_inv.paths))

        base_snap = await self._snapshots.get_snapshot(
            RepositorySnapshotRequest(
                repository_id=repository_id,
                revision=base_revision,
                paths=selected,
            )
        )
        head_snap = await self._snapshots.get_snapshot(
            RepositorySnapshotRequest(
                repository_id=repository_id,
                revision=head_revision,
                paths=selected,
            )
        )

        def _maps(snap) -> tuple[dict[str, str | None], dict[str, str]]:
            content: dict[str, str | None] = {}
            availability: dict[str, str] = {}
            if snap.status in {
                SnapshotResultStatus.REPOSITORY_NOT_FOUND,
                SnapshotResultStatus.REVISION_NOT_FOUND,
            }:
                return content, availability
            for item in snap.files:
                availability[item.path] = item.availability.value
                if item.availability == SnapshotFileAvailability.AVAILABLE:
                    content[item.path] = item.content
                elif item.availability == SnapshotFileAvailability.TRUNCATED:
                    content[item.path] = item.content
                else:
                    content[item.path] = None
            return content, availability

        base_content, base_av = _maps(base_snap)
        head_content, head_av = _maps(head_snap)
        return {
            "base_content": base_content,
            "head_content": head_content,
            "base_availability": base_av,
            "head_availability": head_av,
        }

    @staticmethod
    def _merge_coverage(
        base_cov,
        head_cov,
        unavailable_files,
        *,
        unresolved_notes: list | None = None,
        traversal_incomplete: bool,
        unresolved_internal_imports: dict[str, list[str]] | None = None,
        extraction_partial: bool = False,
    ) -> ImpactCoverage:
        metadata = sorted(
            set(getattr(base_cov, "metadata_files", []) or [])
            | set(getattr(head_cov, "metadata_files", []) or [])
        )
        missing = sorted(set(base_cov.missing_files) | set(head_cov.missing_files))
        truncated = sorted(set(base_cov.truncated_files) | set(head_cov.truncated_files))
        # Dependency manifests / config must not appear as unsupported coverage gaps.
        unsupported = sorted(
            (
                set(base_cov.unsupported_files)
                | set(head_cov.unsupported_files)
            )
            - set(metadata)
        )
        binary = sorted(set(base_cov.binary_files) | set(head_cov.binary_files))
        not_analyzed = sorted(
            (
                set(base_cov.syntax_error_files)
                | set(head_cov.syntax_error_files)
                | set(base_cov.size_limited_files)
                | set(head_cov.size_limited_files)
                | set(base_cov.python_files_skipped)
                | set(head_cov.python_files_skipped)
            )
            - set(metadata)
        )
        importers = unresolved_internal_imports or {}
        internal_imports = sorted(importers)
        gaps: list[str] = []
        structured: list[ImpactCoverageGap] = []

        def gap(kind: ImpactCoverageGapKind, label: str, items: list[str], sources=()) -> None:
            gaps.append(f"{label}: {', '.join(items)}" if items else label)
            structured.append(
                ImpactCoverageGap(kind=kind, items=list(items), source_paths=sorted(set(sources)))
            )

        if missing:
            gap(ImpactCoverageGapKind.MISSING_FILES, "missing files", missing)
        if truncated:
            gap(ImpactCoverageGapKind.TRUNCATED_FILES, "truncated files", truncated)
        if unsupported:
            gap(ImpactCoverageGapKind.UNSUPPORTED_FILES, "unsupported files", unsupported)
        if binary:
            gap(ImpactCoverageGapKind.BINARY_FILES, "binary files", binary)
        if not_analyzed:
            gap(ImpactCoverageGapKind.FILES_NOT_PARSED, "files not parsed", not_analyzed)
        if metadata:
            limitations_preface = (
                "Dependency manifests / configuration metadata were observed but "
                "are not Python AST sources and do not create implementation "
                f"coverage gaps: {', '.join(metadata[:12])}."
            )
        else:
            limitations_preface = None
        if unavailable_files:
            gap(
                ImpactCoverageGapKind.UNAVAILABLE_COMPARISONS,
                "unavailable comparisons",
                list(unavailable_files),
            )
        if internal_imports:
            gap(
                ImpactCoverageGapKind.UNRESOLVED_INTERNAL_IMPORTS,
                "unresolved internal imports",
                internal_imports,
                [path for label in internal_imports for path in importers[label]],
            )
        if traversal_incomplete:
            gap(ImpactCoverageGapKind.TRAVERSAL_INCOMPLETE, "impact traversal incomplete or truncated", [])
        if extraction_partial:
            gap(ImpactCoverageGapKind.EXTRACTION_PARTIAL, "dependency extraction partial", [])
        limitations = list(
            dict.fromkeys(
                [
                    *([limitations_preface] if limitations_preface else []),
                    *base_cov.limitations[:5],
                    *head_cov.limitations[:5],
                    "complete_repository_analysis is never claimed for Phase 5.4",
                ]
            )
        )
        if traversal_incomplete:
            limitations.append("Impact traversal was incomplete or truncated")
        notes = unresolved_notes or []
        if notes:
            stdlib_n = sum(1 for n in notes if (n.label or "").startswith("stdlib:"))
            external_n = sum(1 for n in notes if (n.label or "").startswith("external:"))
            ambiguous_n = sum(
                1 for n in notes if (n.resolution_status or "") == "ambiguous"
            )
            other_n = len(notes) - stdlib_n - external_n - ambiguous_n
            limitations.append(
                "Non-resolved dependency notes retained in coverage: "
                f"total={len(notes)}, stdlib={stdlib_n}, external={external_n}, "
                f"ambiguous={ambiguous_n}, unresolved_or_other={other_n} "
                "(not treated as unaffected)"
            )
        if gaps:
            limitations.append("Coverage incomplete: " + "; ".join(gaps))
        return ImpactCoverage(
            languages_supported=["python"],
            languages_analyzed=["python"],
            files_requested=sorted(
                set(base_cov.python_files_discovered)
                | set(head_cov.python_files_discovered)
            ),
            files_loaded=sorted(
                set(base_cov.python_files_parsed) | set(head_cov.python_files_parsed)
            ),
            missing_files=missing,
            truncated_files=truncated,
            unsupported_paths=unsupported,
            binary_paths=binary,
            incomplete_coverage=bool(gaps),
            limitations=limitations
            + (
                [f"Unavailable comparisons: {', '.join(unavailable_files)}"]
                if unavailable_files
                else []
            ),
            gaps=structured,
        )

    def _failed(
        self,
        *,
        repository_id: str,
        base_revision: str,
        head_revision: str,
        analyzed_at: datetime,
        explanation: str,
        limitations: list[str],
        pull_request_number: int | None,
        task_id: str | None,
    ) -> UnifiedImpactAnalysisResult:
        from app.change_intelligence.schemas.repository_impact import (
            BaseHeadChangeSummary,
            TraversalCompleteness,
            TraversalReport,
        )

        coverage = ImpactCoverage(
            languages_supported=["python"],
            incomplete_coverage=True,
            limitations=limitations,
        )
        analysis_id = _analysis_id(repository_id, base_revision, head_revision, "failed")
        change_summary = BaseHeadChangeSummary(
            repository_id=repository_id,
            base_revision=base_revision,
            head_revision=head_revision,
            explanation="Change detection not run — revision or repository missing.",
            limitations=limitations,
        )
        impact = RepositoryImpactAnalysisResult(
            analysis_id=analysis_id,
            status=ImpactAnalysisStatus.FAILED,
            analyzed_at=analyzed_at,
            repository_id=repository_id,
            pull_request_number=pull_request_number,
            base_revision=base_revision,
            head_revision=head_revision,
            task_id=task_id,
            findings=[],
            coverage=coverage,
            explanation=explanation,
        )
        return UnifiedImpactAnalysisResult(
            analysis_id=analysis_id,
            status=ImpactAnalysisStatus.FAILED,
            analyzed_at=analyzed_at,
            repository_id=repository_id,
            base_revision=base_revision,
            head_revision=head_revision,
            pull_request_number=pull_request_number,
            task_id=task_id,
            change_summary=change_summary,
            impact=impact,
            findings=[],
            traversal=TraversalReport(
                completeness=TraversalCompleteness.NOT_RUN,
                max_depth_configured=self._limits.max_depth,
                max_nodes_configured=self._limits.max_nodes,
                limitations=["Impact traversal not run"],
            ),
            scope=build_scope_result_from_phase4(
                None,
                pull_request_number=pull_request_number,
                requested=False,
            ),
            unresolved_dependencies=[],
            coverage=coverage,
            limitations=limitations,
            explanation=explanation,
        )
