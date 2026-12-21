"""Internal orchestration for the Phase 5.3 dependency-analysis pipeline.

Pipeline: inventory → module index → AST parse → import/symbol extraction →
import resolution → reference/call extraction → dependency graph.

No public HTTP route. No impact traversal.
"""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha1

from app.change_intelligence.analysis.graph_builder import build_dependency_graph
from app.change_intelligence.analysis.import_extractor import extract_imports
from app.change_intelligence.analysis.import_resolver import (
    ExternalPackageCatalog,
    is_dependency_manifest,
    merge_external_catalogs,
    parse_dependency_manifest,
    resolve_imports,
)
from app.change_intelligence.analysis.module_index import build_module_index
from app.change_intelligence.analysis.python_parser import (
    DEFAULT_MAX_FILES_PER_EXTRACTION,
    DEFAULT_MAX_SOURCE_BYTES,
    ParseSkip,
    ParsedPythonFile,
    is_python_path,
    parse_snapshot_file,
)
from app.change_intelligence.analysis.reference_extractor import extract_references
from app.change_intelligence.analysis.symbol_extractor import extract_symbols
from app.change_intelligence.providers.contracts import RepositorySnapshotProvider
from app.change_intelligence.schemas.dependency_extraction import (
    DependencyExtractionResult,
    DynamicImportObservation,
    ExtractionCoverage,
    ExtractionFileError,
    ExtractionFileErrorCategory,
    ExtractionStatus,
)
from app.change_intelligence.schemas.impact import (
    CodeSymbol,
    ImportClassification,
    ImportDependency,
    SymbolReference,
)
from app.change_intelligence.schemas.repository_snapshot import (
    InventoryCompleteness,
    RepositoryPathInventoryRequest,
    RepositorySnapshotRequest,
    SnapshotFileAvailability,
    SnapshotResultStatus,
)


def _manifest_paths(paths: list[str]) -> list[str]:
    """Dependency manifests at the repository root or one directory deep."""
    return sorted(
        path
        for path in paths
        if is_dependency_manifest(path) and path.replace("\\", "/").count("/") <= 1
    )


def _extraction_id(repository_id: str, revision: str, *, fingerprint: str = "") -> str:
    digest = sha1(f"{repository_id}:{revision}:{fingerprint}".encode()).hexdigest()[:16]
    return f"extract:{digest}"


class DependencyExtractionService:
    """Run the Phase 5.3 structural pipeline for one repository revision.

    No public HTTP route. No impact traversal or risk scoring.
    """

    def __init__(
        self,
        snapshot_provider: RepositorySnapshotProvider,
        *,
        max_source_bytes: int = DEFAULT_MAX_SOURCE_BYTES,
        max_files: int = DEFAULT_MAX_FILES_PER_EXTRACTION,
        external_packages: frozenset[str] | set[str] | None = None,
        memoize: bool = False,
    ) -> None:
        # memoize: reuse results per (repository, revision, paths) for the life of
        # this instance. Only safe for request-scoped instances.
        self._memo: dict[tuple, DependencyExtractionResult] | None = {} if memoize else None
        self._snapshots = snapshot_provider
        self._max_source_bytes = max_source_bytes
        self._max_files = max_files
        self._configured_external = ExternalPackageCatalog(
            packages=frozenset(
                name.lower() for name in (external_packages or frozenset())
            ),
            sources=("configured_external_packages",)
            if external_packages
            else (),
        )

    async def extract(
        self,
        *,
        repository_id: str,
        revision: str,
        paths: list[str] | None = None,
    ) -> DependencyExtractionResult:
        if self._memo is None:
            return await self._extract(repository_id=repository_id, revision=revision, paths=paths)
        key = (repository_id, revision, None if paths is None else tuple(paths))
        if key not in self._memo:
            self._memo[key] = await self._extract(
                repository_id=repository_id, revision=revision, paths=paths
            )
        return self._memo[key]

    async def _extract(
        self,
        *,
        repository_id: str,
        revision: str,
        paths: list[str] | None = None,
    ) -> DependencyExtractionResult:
        analyzed_at = datetime.now(tz=UTC)
        inventory = await self._snapshots.list_paths(
            RepositoryPathInventoryRequest(
                repository_id=repository_id,
                revision=revision,
            )
        )

        if inventory.status == SnapshotResultStatus.REPOSITORY_NOT_FOUND:
            return self._empty_result(
                repository_id=repository_id,
                revision=revision,
                analyzed_at=analyzed_at,
                status=ExtractionStatus.REPOSITORY_NOT_FOUND,
                explanation=inventory.message or "Repository not found",
                limitations=list(inventory.limitations),
                inventory_path_count=0,
            )
        if inventory.status == SnapshotResultStatus.REVISION_NOT_FOUND:
            return self._empty_result(
                repository_id=repository_id,
                revision=revision,
                analyzed_at=analyzed_at,
                status=ExtractionStatus.REVISION_NOT_FOUND,
                explanation=inventory.message or "Revision not found",
                limitations=list(inventory.limitations),
                inventory_path_count=0,
            )

        selected = list(paths) if paths is not None else list(inventory.paths)
        selected = list(dict.fromkeys(selected))
        # Ensure dependency manifests are available for external classification.
        for manifest_path in _manifest_paths(list(inventory.paths)):
            if manifest_path not in selected:
                selected.append(manifest_path)
        repository_tree_known = inventory.completeness == InventoryCompleteness.COMPLETE
        # A requested path absent from the complete tree does not exist at this
        # revision (added or deleted by the change); it is not a missing file.
        absent_at_revision: list[str] = []
        if repository_tree_known:
            present = set(inventory.paths)
            absent_at_revision = [path for path in selected if path not in present]
            selected = [path for path in selected if path in present]
        limitations = [
            "Import declarations are resolved against the module index (Phase 5.3.4)",
            "An import is internal only when it resolves to a file or package in the "
            "repository; standard-library modules, declared dependencies "
            "(requirements*.txt, pyproject.toml, setup.cfg) and names that match no "
            "repository path are external",
            *(
                []
                if repository_tree_known
                else [
                    "Repository tree inventory is incomplete, so imports missing from "
                    "the analysed files are not assumed to be external"
                ]
            ),
            "Symbol references and calls are extracted conservatively (Phase 5.3.5)",
            "Dependency graph is constructed without traversal (Phase 5.3.6)",
            "Impact analysis is not implemented",
            "Namespace packages without __init__.py are unsupported",
            *inventory.limitations,
            *(
                [
                    f"{len(absent_at_revision)} requested path(s) do not exist at this "
                    "revision (added or deleted by the change) and are not coverage "
                    f"gaps: {', '.join(absent_at_revision[:12])}"
                ]
                if absent_at_revision
                else []
            ),
        ]

        if len(selected) > self._max_files:
            limitations.append(
                f"Path list truncated from {len(selected)} to {self._max_files} files"
            )
            selected = selected[: self._max_files]

        snapshot = await self._snapshots.get_snapshot(
            RepositorySnapshotRequest(
                repository_id=repository_id,
                revision=revision,
                paths=selected,
            )
        )
        external_catalog = self._build_external_catalog(snapshot.files)

        module_index = build_module_index(
            [
                item.path
                for item in snapshot.files
                if item.availability != SnapshotFileAvailability.MISSING
                and is_python_path(item.path)
            ]
            or [path for path in selected if is_python_path(path)],
            revision=revision,
        )
        limitations.extend(module_index.limitations)

        parsed_files: list[ParsedPythonFile] = []
        file_errors: list[ExtractionFileError] = []
        skipped: list[str] = []
        analyzed: list[str] = []
        syntax_errors: list[str] = []
        missing_files: list[str] = []
        truncated_files: list[str] = []
        binary_files: list[str] = []
        unsupported_files: list[str] = []
        metadata_files: list[str] = []
        size_limited: list[str] = []

        # Parse each snapshot file at most once.
        for file_snap in snapshot.files:
            result = parse_snapshot_file(
                file_snap, max_source_bytes=self._max_source_bytes
            )
            if isinstance(result, ParseSkip):
                file_errors.append(result.error)
                # Metadata/manifests are intentionally not AST-parsed; do not treat
                # them as python_files_skipped / unsupported coverage gaps.
                if (
                    result.error.category
                    != ExtractionFileErrorCategory.SKIPPED_METADATA
                ):
                    skipped.append(file_snap.path)
                self._bucket_skip(
                    result.error,
                    syntax_errors=syntax_errors,
                    missing_files=missing_files,
                    truncated_files=truncated_files,
                    binary_files=binary_files,
                    unsupported_files=unsupported_files,
                    metadata_files=metadata_files,
                    size_limited=size_limited,
                )
                continue
            parsed_files.append(result)
            analyzed.append(result.path)

        imports: list[ImportDependency] = []
        symbols: list[CodeSymbol] = []
        dynamic: list[DynamicImportObservation] = []

        for parsed in parsed_files:
            module = module_index.by_path.get(parsed.path)
            module_id = module.module_id if module is not None else parsed.path
            file_imports, file_dynamic = extract_imports(parsed, module_id=module_id)
            imports.extend(file_imports)
            dynamic.extend(file_dynamic)
            symbols.extend(extract_symbols(parsed, module_id=module_id))

        resolved_imports = resolve_imports(
            imports,
            index=module_index,
            symbols=symbols,
            external=external_catalog,
            repository_paths=list(inventory.paths) if repository_tree_known else None,
        )
        classification_counts = {
            classification.value: sum(
                1 for item in resolved_imports if item.classification == classification
            )
            for classification in ImportClassification
        }
        limitations.append(
            "Import classification counts: "
            + ", ".join(
                f"{name}={count}"
                for name, count in sorted(classification_counts.items())
                if count
            )
        )
        if external_catalog.packages:
            limitations.append(
                "External package evidence from: "
                + (", ".join(external_catalog.sources) or "configured catalog")
            )

        references: list[SymbolReference] = []
        for parsed in parsed_files:
            module = module_index.by_path.get(parsed.path)
            module_id = module.module_id if module is not None else parsed.path
            file_imports = [
                item for item in resolved_imports if item.from_file == parsed.path
            ]
            references.extend(
                extract_references(
                    parsed,
                    module_id=module_id,
                    imports=file_imports,
                    symbols=symbols,
                )
            )
        references = sorted(
            references,
            key=lambda item: (
                item.file_path,
                item.line or 0,
                item.start_col or 0,
                item.kind.value,
                item.name,
            ),
        )
        limitations.append(
            f"Extracted {len(references)} symbol references/calls with conservative "
            "static resolution; unknown receivers remain unresolved"
        )

        sorted_symbols = sorted(
            symbols,
            key=lambda item: (
                item.file_path,
                item.start_line or 0,
                item.qualname or item.name,
            ),
        )
        dependency_graph = build_dependency_graph(
            repository_id=repository_id,
            revision=revision,
            modules=list(module_index.modules),
            symbols=sorted_symbols,
            imports=resolved_imports,
            references=references,
        )
        limitations.extend(dependency_graph.limitations)
        limitations.append(
            f"Dependency graph: {dependency_graph.node_count} nodes, "
            f"{dependency_graph.edge_count} edges "
            f"({dependency_graph.unresolved_edge_count} unresolved/ambiguous)"
        )

        python_discovered = sorted(
            {path for path in selected if is_python_path(path)}
            | {m.path for m in module_index.modules}
        )

        status = ExtractionStatus.COMPLETE
        # Metadata/manifest skips (requirements.txt, lockfiles, etc.) are expected
        # non-AST inputs — they must not mark dependency extraction partial.
        actionable_file_errors = [
            error
            for error in file_errors
            if error.category != ExtractionFileErrorCategory.SKIPPED_METADATA
        ]
        if actionable_file_errors or snapshot.status == SnapshotResultStatus.PARTIAL:
            status = ExtractionStatus.PARTIAL
        if not analyzed and actionable_file_errors and not module_index.modules:
            status = ExtractionStatus.PARTIAL

        coverage = ExtractionCoverage(
            repository_id=repository_id,
            revision=revision,
            inventory_path_count=len(inventory.paths),
            inventory_paths=list(inventory.paths),
            inventory_completeness=inventory.completeness.value,
            python_files_discovered=python_discovered,
            python_files_parsed=sorted(analyzed),
            python_files_skipped=sorted(set(skipped)),
            syntax_error_files=sorted(set(syntax_errors)),
            missing_files=sorted(set(missing_files)),
            truncated_files=sorted(set(truncated_files)),
            binary_files=sorted(set(binary_files)),
            unsupported_files=sorted(set(unsupported_files)),
            metadata_files=sorted(set(metadata_files)),
            size_limited_files=sorted(set(size_limited)),
            complete_repository_analysis=False,
            limitations=list(dict.fromkeys(limitations)),
        )

        explanation = (
            f"Extracted {len(symbols)} symbols, {len(resolved_imports)} import "
            f"declarations, {len(references)} references/calls, and a dependency "
            f"graph with {dependency_graph.node_count} nodes / "
            f"{dependency_graph.edge_count} edges from {len(analyzed)} parsed "
            f"Python file(s) at revision {revision}. No impact findings."
        )
        fingerprint = sha1(
            "|".join(
                [
                    *analyzed,
                    *(f"{s.symbol_id}" for s in sorted_symbols),
                    *(
                        f"{i.from_file}:{i.line}:{i.imported_module}:"
                        f"{i.classification}:{i.resolved_path}"
                        for i in resolved_imports
                    ),
                    *(
                        f"{r.file_path}:{r.line}:{r.kind}:{r.name}:"
                        f"{r.resolution_status}:{r.target_symbol_id}"
                        for r in references
                    ),
                    *(f"{n.node_id}" for n in dependency_graph.nodes),
                    *(f"{e.edge_id}:{len(e.evidence)}" for e in dependency_graph.edges),
                ]
            ).encode()
        ).hexdigest()

        return DependencyExtractionResult(
            extraction_id=_extraction_id(
                repository_id, revision, fingerprint=fingerprint
            ),
            status=status,
            analyzed_at=analyzed_at,
            repository_id=repository_id,
            revision=revision,
            modules=list(module_index.modules),
            symbols=sorted_symbols,
            imports=resolved_imports,
            symbol_references=references,
            dynamic_import_observations=sorted(
                dynamic,
                key=lambda item: (item.path, item.line or 0, item.pattern),
            ),
            file_errors=sorted(
                file_errors,
                key=lambda item: (item.path, item.category.value, item.line or 0),
            ),
            analyzed_files=sorted(analyzed),
            skipped_files=sorted(set(skipped)),
            coverage=coverage,
            explanation=explanation,
            dependency_graph=dependency_graph,
        )

    def _build_external_catalog(self, files) -> ExternalPackageCatalog:
        catalogs = [self._configured_external]
        for item in files:
            if not is_dependency_manifest(item.path) or item.content is None:
                continue
            packages = parse_dependency_manifest(item.path, item.content)
            if packages:
                catalogs.append(
                    ExternalPackageCatalog(
                        packages=packages,
                        sources=(f"manifest:{item.path}",),
                    )
                )
        return merge_external_catalogs(*catalogs)

    @staticmethod
    def _bucket_skip(
        error: ExtractionFileError,
        *,
        syntax_errors: list[str],
        missing_files: list[str],
        truncated_files: list[str],
        binary_files: list[str],
        unsupported_files: list[str],
        metadata_files: list[str],
        size_limited: list[str],
    ) -> None:
        if error.category == ExtractionFileErrorCategory.SYNTAX_ERROR:
            syntax_errors.append(error.path)
        elif error.category == ExtractionFileErrorCategory.SKIPPED_MISSING:
            missing_files.append(error.path)
        elif error.category == ExtractionFileErrorCategory.SKIPPED_TRUNCATED:
            truncated_files.append(error.path)
        elif error.category == ExtractionFileErrorCategory.SKIPPED_BINARY:
            binary_files.append(error.path)
        elif error.category == ExtractionFileErrorCategory.SKIPPED_METADATA:
            metadata_files.append(error.path)
        elif error.category in {
            ExtractionFileErrorCategory.SKIPPED_UNSUPPORTED,
            ExtractionFileErrorCategory.SKIPPED_NON_PYTHON,
        }:
            unsupported_files.append(error.path)
        elif error.category == ExtractionFileErrorCategory.SIZE_LIMIT:
            size_limited.append(error.path)

    def _empty_result(
        self,
        *,
        repository_id: str,
        revision: str,
        analyzed_at: datetime,
        status: ExtractionStatus,
        explanation: str,
        limitations: list[str],
        inventory_path_count: int,
    ) -> DependencyExtractionResult:
        return DependencyExtractionResult(
            extraction_id=_extraction_id(repository_id, revision),
            status=status,
            analyzed_at=analyzed_at,
            repository_id=repository_id,
            revision=revision,
            modules=[],
            symbols=[],
            imports=[],
            symbol_references=[],
            dynamic_import_observations=[],
            file_errors=[],
            analyzed_files=[],
            skipped_files=[],
            coverage=ExtractionCoverage(
                repository_id=repository_id,
                revision=revision,
                inventory_path_count=inventory_path_count,
                complete_repository_analysis=False,
                limitations=limitations,
            ),
            explanation=explanation,
        )
