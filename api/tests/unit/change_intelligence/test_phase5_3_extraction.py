"""Phase 5.3.1–5.3.3 inventory, module index, parser, import/symbol extraction."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.extraction_service import (
    DependencyExtractionService,
)
from app.change_intelligence.analysis.import_extractor import extract_imports
from app.change_intelligence.analysis.module_index import build_module_index
from app.change_intelligence.analysis.python_parser import (
    ParseSkip,
    ParsedPythonFile,
    parse_python_source,
    parse_snapshot_file,
)
from app.change_intelligence.analysis.symbol_extractor import extract_symbols
from app.change_intelligence.providers.mock_repository_snapshot import (
    PATH_ALPHA_MOD_A,
    PATH_ALPHA_MOD_B,
    PATH_CONFIG_YML,
    PATH_FEATURES_ALIASES,
    PATH_FEATURES_BROKEN,
    PATH_FEATURES_CONDITIONAL,
    PATH_FEATURES_DECORATED,
    PATH_FEATURES_TYPED,
    PATH_KNOWN_MISSING,
    PATH_LOGO_BIN,
    PATH_NAMESPACE_ALONE,
    PATH_PKG_A_UTIL,
    PATH_PKG_B_UTIL,
    PATH_SCRIPTS_RUN,
    PATH_SERVICES_AUTH,
    PATH_SERVICES_BILLING,
    PATH_STANDALONE,
    PATH_TRUNCATED,
    PATH_UTILS_HELPERS,
    SNAPSHOT_BASE_REVISION,
    SNAPSHOT_HEAD_REVISION,
    SNAPSHOT_REPOSITORY_ID,
    UNKNOWN_REPOSITORY_ID,
    UNKNOWN_REVISION,
    MockRepositorySnapshotProvider,
)
from app.change_intelligence.schemas.dependency_extraction import (
    ExtractionFileErrorCategory,
    ExtractionStatus,
    ModuleKind,
)
from app.change_intelligence.schemas.impact import (
    ImportDeclarationKind,
    SymbolKind,
)
from app.change_intelligence.schemas.repository_snapshot import (
    InventoryCompleteness,
    RepositoryFileSnapshot,
    RepositoryPathInventoryRequest,
    RepositorySnapshotRequest,
    SnapshotFileAvailability,
    SnapshotResultStatus,
    SnapshotScopeKind,
)


@pytest.fixture
def provider() -> MockRepositorySnapshotProvider:
    return MockRepositorySnapshotProvider()


@pytest.fixture
def service(provider: MockRepositorySnapshotProvider) -> DependencyExtractionService:
    return DependencyExtractionService(provider)


@pytest.mark.asyncio
async def test_inventory_base_head_deterministic_and_unknown(
    provider: MockRepositorySnapshotProvider,
) -> None:
    head = await provider.list_paths(
        RepositoryPathInventoryRequest(
            repository_id=SNAPSHOT_REPOSITORY_ID,
            revision=SNAPSHOT_HEAD_REVISION,
        )
    )
    base = await provider.list_paths(
        RepositoryPathInventoryRequest(
            repository_id=SNAPSHOT_REPOSITORY_ID,
            revision=SNAPSHOT_BASE_REVISION,
        )
    )
    assert head.status == SnapshotResultStatus.OK
    assert head.completeness == InventoryCompleteness.COMPLETE
    assert head.paths == sorted(head.paths)
    assert PATH_SERVICES_BILLING in head.paths
    assert PATH_SERVICES_BILLING not in base.paths
    assert PATH_KNOWN_MISSING not in head.paths
    assert PATH_FEATURES_ALIASES in head.paths

    again = await provider.list_paths(
        RepositoryPathInventoryRequest(
            repository_id=SNAPSHOT_REPOSITORY_ID,
            revision=SNAPSHOT_HEAD_REVISION,
        )
    )
    assert again.model_dump() == head.model_dump()

    unknown_repo = await provider.list_paths(
        RepositoryPathInventoryRequest(
            repository_id=UNKNOWN_REPOSITORY_ID,
            revision=SNAPSHOT_HEAD_REVISION,
        )
    )
    assert unknown_repo.status == SnapshotResultStatus.REPOSITORY_NOT_FOUND
    assert unknown_repo.completeness == InventoryCompleteness.UNAVAILABLE

    unknown_rev = await provider.list_paths(
        RepositoryPathInventoryRequest(
            repository_id=SNAPSHOT_REPOSITORY_ID,
            revision=UNKNOWN_REVISION,
        )
    )
    assert unknown_rev.status == SnapshotResultStatus.REVISION_NOT_FOUND

    # Selected-path snapshot still never claims full-repo coverage.
    snap = await provider.get_snapshot(
        RepositorySnapshotRequest(
            repository_id=SNAPSHOT_REPOSITORY_ID,
            revision=SNAPSHOT_HEAD_REVISION,
            paths=[PATH_STANDALONE],
            scope=SnapshotScopeKind.SELECTED_PATHS,
        )
    )
    assert snap.coverage.complete_repository_snapshot is False


def test_module_index_packages_scripts_and_same_basename() -> None:
    index = build_module_index(
        [
            PATH_STANDALONE,
            "utils/__init__.py",
            PATH_UTILS_HELPERS,
            "packages/__init__.py",
            "packages/pkg_a/__init__.py",
            PATH_PKG_A_UTIL,
            "packages/pkg_b/__init__.py",
            PATH_PKG_B_UTIL,
            PATH_SCRIPTS_RUN,
            PATH_NAMESPACE_ALONE,
        ],
        revision=SNAPSHOT_HEAD_REVISION,
    )
    assert index.by_path[PATH_STANDALONE].kind == ModuleKind.REGULAR_MODULE
    assert index.by_path[PATH_STANDALONE].module_id == "standalone"
    assert index.by_path["utils/__init__.py"].kind == ModuleKind.PACKAGE
    assert index.by_path["utils/__init__.py"].module_id == "utils"
    assert index.by_path[PATH_UTILS_HELPERS].module_id == "utils.helpers"
    assert index.by_path[PATH_PKG_A_UTIL].module_id == "packages.pkg_a.util"
    assert index.by_path[PATH_PKG_B_UTIL].module_id == "packages.pkg_b.util"
    assert index.by_path[PATH_PKG_A_UTIL].module_id != index.by_path[PATH_PKG_B_UTIL].module_id
    assert index.by_path[PATH_SCRIPTS_RUN].kind == ModuleKind.SCRIPT
    assert index.by_path[PATH_NAMESPACE_ALONE].kind == ModuleKind.SCRIPT
    assert any(
        "Namespace packages" in note
        for note in index.by_path[PATH_NAMESPACE_ALONE].identity_notes
    )
    assert len({m.module_id for m in index.modules}) == len(index.modules)


def test_parser_valid_empty_syntax_and_skips() -> None:
    ok = parse_python_source(
        path="ok.py", revision="r", source="def f():\n    return 1\n"
    )
    assert isinstance(ok, ParsedPythonFile)

    empty = parse_python_source(path="empty.py", revision="r", source="")
    assert isinstance(empty, ParsedPythonFile)

    bad = parse_python_source(path="bad.py", revision="r", source="def broken(\n")
    assert not isinstance(bad, ParsedPythonFile)
    assert bad.category == ExtractionFileErrorCategory.SYNTAX_ERROR
    assert bad.line is not None

    truncated = parse_snapshot_file(
        RepositoryFileSnapshot(
            path=PATH_TRUNCATED,
            revision=SNAPSHOT_HEAD_REVISION,
            availability=SnapshotFileAvailability.TRUNCATED,
            content="def x(\n",
            content_truncated=True,
            language_hint="python",
        )
    )
    assert isinstance(truncated, ParseSkip)
    assert truncated.error.category == ExtractionFileErrorCategory.SKIPPED_TRUNCATED

    binary = parse_snapshot_file(
        RepositoryFileSnapshot(
            path=PATH_LOGO_BIN,
            revision=SNAPSHOT_HEAD_REVISION,
            availability=SnapshotFileAvailability.BINARY,
            content=None,
        )
    )
    assert isinstance(binary, ParseSkip)
    assert binary.error.category == ExtractionFileErrorCategory.SKIPPED_BINARY

    unsupported = parse_snapshot_file(
        RepositoryFileSnapshot(
            path=PATH_CONFIG_YML,
            revision=SNAPSHOT_HEAD_REVISION,
            availability=SnapshotFileAvailability.UNSUPPORTED,
            content="a: 1\n",
            language_hint="yaml",
        )
    )
    assert isinstance(unsupported, ParseSkip)

    missing = parse_snapshot_file(
        RepositoryFileSnapshot(
            path=PATH_KNOWN_MISSING,
            revision=SNAPSHOT_HEAD_REVISION,
            availability=SnapshotFileAvailability.MISSING,
            content=None,
        )
    )
    assert isinstance(missing, ParseSkip)

    oversized = parse_snapshot_file(
        RepositoryFileSnapshot(
            path="big.py",
            revision=SNAPSHOT_HEAD_REVISION,
            availability=SnapshotFileAvailability.AVAILABLE,
            content="x = 1\n",
            byte_size=10,
        ),
        max_source_bytes=5,
    )
    assert isinstance(oversized, ParseSkip)
    assert oversized.error.category == ExtractionFileErrorCategory.SIZE_LIMIT


def test_parser_isolates_failures_across_files() -> None:
    results = [
        parse_python_source(path="a.py", revision="r", source="def a():\n    return 1\n"),
        parse_python_source(path="b.py", revision="r", source="def broken(\n"),
        parse_python_source(path="c.py", revision="r", source="def c():\n    return 3\n"),
    ]
    assert isinstance(results[0], ParsedPythonFile)
    assert not isinstance(results[1], ParsedPythonFile)
    assert isinstance(results[2], ParsedPythonFile)


@pytest.mark.asyncio
async def test_import_extraction_forms(
    provider: MockRepositorySnapshotProvider,
) -> None:
    snap = await provider.get_snapshot(
        RepositorySnapshotRequest(
            repository_id=SNAPSHOT_REPOSITORY_ID,
            revision=SNAPSHOT_HEAD_REVISION,
            paths=[
                PATH_FEATURES_ALIASES,
                PATH_ALPHA_MOD_A,
                PATH_FEATURES_TYPED,
                PATH_FEATURES_CONDITIONAL,
            ],
        )
    )
    by_path = {item.path: item for item in snap.files}

    aliases = parse_snapshot_file(by_path[PATH_FEATURES_ALIASES])
    assert isinstance(aliases, ParsedPythonFile)
    alias_imports, _ = extract_imports(aliases, module_id="features.aliases")
    assert any(
        item.declaration_kind == ImportDeclarationKind.ABSOLUTE_IMPORT
        and item.module_alias == "helpers_mod"
        for item in alias_imports
    )
    assert any(
        "clamp" in item.imported_names and "bound" in item.aliases
        for item in alias_imports
        if item.declaration_kind == ImportDeclarationKind.FROM_IMPORT
    )

    relative = parse_snapshot_file(by_path[PATH_ALPHA_MOD_A])
    assert isinstance(relative, ParsedPythonFile)
    rel_imports, _ = extract_imports(relative, module_id="packages.alpha.mod_a")
    assert any(
        item.declaration_kind == ImportDeclarationKind.RELATIVE_FROM_IMPORT
        and item.relative_level >= 1
        for item in rel_imports
    )

    typed = parse_snapshot_file(by_path[PATH_FEATURES_TYPED])
    assert isinstance(typed, ParsedPythonFile)
    typed_imports, _ = extract_imports(typed, module_id="features.typed")
    assert any(item.is_type_checking for item in typed_imports)

    conditional = parse_snapshot_file(by_path[PATH_FEATURES_CONDITIONAL])
    assert isinstance(conditional, ParsedPythonFile)
    cond_imports, dynamic = extract_imports(
        conditional, module_id="features.conditional"
    )
    assert any(item.is_conditional for item in cond_imports)
    assert any(item.in_function_scope for item in cond_imports)
    assert {item.pattern for item in dynamic} >= {
        "importlib.import_module",
        "__import__",
    }


@pytest.mark.asyncio
async def test_symbol_extraction_kinds_and_stable_ids(
    provider: MockRepositorySnapshotProvider,
) -> None:
    snap = await provider.get_snapshot(
        RepositorySnapshotRequest(
            repository_id=SNAPSHOT_REPOSITORY_ID,
            revision=SNAPSHOT_HEAD_REVISION,
            paths=[PATH_FEATURES_DECORATED, PATH_SERVICES_AUTH, PATH_UTILS_HELPERS],
        )
    )
    decorated = next(item for item in snap.files if item.path == PATH_FEATURES_DECORATED)
    parsed = parse_snapshot_file(decorated)
    assert isinstance(parsed, ParsedPythonFile)
    symbols = extract_symbols(parsed, module_id="features.decorated")
    by_qual = {item.qualname: item for item in symbols}
    assert by_qual["decorated_top"].kind == SymbolKind.FUNCTION
    assert "tracked" in by_qual["decorated_top"].decorators
    assert by_qual["Outer"].kind == SymbolKind.CLASS
    assert by_qual["Outer.Inner"].kind == SymbolKind.NESTED_CLASS
    assert by_qual["Outer.static_ping"].kind == SymbolKind.STATIC_METHOD
    assert by_qual["Outer.class_ping"].kind == SymbolKind.CLASS_METHOD
    assert by_qual["Outer.instance_ping"].kind == SymbolKind.METHOD
    assert by_qual["Outer.instance_ping.nested"].kind == SymbolKind.NESTED_FUNCTION
    assert by_qual["async_top"].kind == SymbolKind.ASYNC_FUNCTION
    assert by_qual["Outer"].base_expressions == []
    assert all(
        item.symbol_id.startswith(
            f"sym:{SNAPSHOT_HEAD_REVISION}:features.decorated:"
        )
        for item in symbols
    )

    auth = next(item for item in snap.files if item.path == PATH_SERVICES_AUTH)
    auth_parsed = parse_snapshot_file(auth)
    assert isinstance(auth_parsed, ParsedPythonFile)
    auth_symbols = extract_symbols(auth_parsed, module_id="services.auth")
    assert {item.qualname for item in auth_symbols} >= {
        "AuthService",
        "AuthService.authenticate",
        "login",
        "logout",
    }


@pytest.mark.asyncio
async def test_orchestration_end_to_end_and_isolation(
    service: DependencyExtractionService,
) -> None:
    head = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
    )
    base = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_BASE_REVISION,
    )
    assert head.status == ExtractionStatus.PARTIAL  # truncated/unsupported/binary/broken
    assert head.coverage.complete_repository_analysis is False
    assert PATH_SERVICES_BILLING in {
        item.path for item in head.modules
    } or any(item.from_file == PATH_SERVICES_BILLING for item in head.imports)
    assert PATH_FEATURES_BROKEN in head.coverage.syntax_error_files
    assert PATH_TRUNCATED in head.coverage.truncated_files
    assert PATH_CONFIG_YML in head.coverage.unsupported_files
    assert PATH_LOGO_BIN in head.coverage.binary_files
    assert any(item.from_file == PATH_ALPHA_MOD_A for item in head.imports)
    assert any(item.from_file == PATH_ALPHA_MOD_B for item in head.imports)
    assert any(
        item.resolved_path and item.classification.value == "internal_resolved"
        for item in head.imports
    )
    assert head.symbol_references  # Phase 5.3.5 populates conservative refs/calls

    assert PATH_SERVICES_BILLING not in {
        m.path for m in base.modules
    }

    again = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
    )
    # Deterministic structural payload (timestamps excluded).
    assert again.extraction_id == head.extraction_id
    assert again.modules == head.modules
    assert again.symbols == head.symbols
    assert again.imports == head.imports
    assert again.file_errors == head.file_errors

    partial = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
        paths=[PATH_STANDALONE, PATH_FEATURES_BROKEN],
    )
    assert PATH_STANDALONE in partial.analyzed_files
    assert PATH_FEATURES_BROKEN in partial.coverage.syntax_error_files
    assert PATH_STANDALONE in partial.analyzed_files

    missing_repo = await service.extract(
        repository_id=UNKNOWN_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
    )
    assert missing_repo.status == ExtractionStatus.REPOSITORY_NOT_FOUND


@pytest.mark.asyncio
async def test_path_absent_from_complete_tree_is_not_a_missing_file(
    service: DependencyExtractionService,
) -> None:
    """A file the change adds does not exist on base; that is not a coverage gap."""
    added = "shopcore/added_by_change.py"
    without = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_BASE_REVISION,
        paths=[PATH_SERVICES_AUTH],
    )
    result = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_BASE_REVISION,
        paths=[PATH_SERVICES_AUTH, added],
    )
    assert added not in result.coverage.missing_files
    assert added not in result.coverage.python_files_skipped
    assert result.status == without.status
    assert result.file_errors == without.file_errors
    assert any(added in note for note in result.coverage.limitations)
