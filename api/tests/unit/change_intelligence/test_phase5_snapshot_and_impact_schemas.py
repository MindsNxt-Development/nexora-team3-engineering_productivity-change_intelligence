"""Phase 5.1 repository snapshot provider and Phase 5.2 impact schema tests."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.change_intelligence.providers import (
    RepositorySnapshotProvider,
    create_mock_providers,
)
from app.change_intelligence.providers.mock_repository_snapshot import (
    PATH_CONFIG_YML,
    PATH_KNOWN_MISSING,
    PATH_LOGO_BIN,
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
from app.change_intelligence.schemas.impact import (
    ChangedSymbol,
    ChangedSymbolBasis,
    CodeSymbol,
    DependencyEdge,
    DependencyEdgeKind,
    ImpactAnalysisStatus,
    ImpactConfidence,
    ImpactCoverage,
    ImpactEvidenceReference,
    ImpactFinding,
    ImpactRelationshipKind,
    ImportDependency,
    ImportResolutionStatus,
    RepositoryImpactAnalysisResult,
    SymbolKind,
    SymbolReference,
    SymbolReferenceKind,
)
from app.change_intelligence.schemas.repository_snapshot import (
    RepositoryFileSnapshot,
    RepositorySnapshotRequest,
    SnapshotFileAvailability,
    SnapshotResultStatus,
    SnapshotScopeKind,
)


@pytest.fixture
def snapshot_provider() -> MockRepositorySnapshotProvider:
    return MockRepositorySnapshotProvider()


def _request(
    *paths: str,
    repository_id: str = SNAPSHOT_REPOSITORY_ID,
    revision: str = SNAPSHOT_HEAD_REVISION,
) -> RepositorySnapshotRequest:
    return RepositorySnapshotRequest(
        repository_id=repository_id,
        revision=revision,
        paths=list(paths),
        scope=SnapshotScopeKind.SELECTED_PATHS,
    )


@pytest.mark.asyncio
async def test_create_mock_providers_exposes_snapshot_contract() -> None:
    providers = create_mock_providers()
    assert isinstance(providers.repository_snapshot, RepositorySnapshotProvider)
    result = await providers.repository_snapshot.get_snapshot(
        _request(PATH_UTILS_HELPERS)
    )
    assert result.repository_id == SNAPSHOT_REPOSITORY_ID
    assert result.revision == SNAPSHOT_HEAD_REVISION
    assert result.status == SnapshotResultStatus.OK


@pytest.mark.asyncio
async def test_snapshot_is_deterministic_for_identical_requests(
    snapshot_provider: MockRepositorySnapshotProvider,
) -> None:
    request = _request(PATH_UTILS_HELPERS, PATH_SERVICES_AUTH)
    first = await snapshot_provider.get_snapshot(request)
    second = await snapshot_provider.get_snapshot(request)
    assert first.model_dump() == second.model_dump()
    assert first.files[0].sha == second.files[0].sha


@pytest.mark.asyncio
async def test_single_and_multiple_file_retrieval(
    snapshot_provider: MockRepositorySnapshotProvider,
) -> None:
    single = await snapshot_provider.get_snapshot(_request(PATH_STANDALONE))
    assert len(single.files) == 1
    assert single.files[0].path == PATH_STANDALONE
    assert single.files[0].availability == SnapshotFileAvailability.AVAILABLE
    assert single.files[0].content is not None
    assert "ANSWER" in single.files[0].content
    assert single.coverage.complete_repository_snapshot is False

    multi = await snapshot_provider.get_snapshot(
        _request(PATH_UTILS_HELPERS, PATH_SERVICES_AUTH, PATH_SERVICES_BILLING)
    )
    assert [item.path for item in multi.files] == [
        PATH_UTILS_HELPERS,
        PATH_SERVICES_AUTH,
        PATH_SERVICES_BILLING,
    ]
    assert multi.coverage.available_paths == [
        PATH_UTILS_HELPERS,
        PATH_SERVICES_AUTH,
        PATH_SERVICES_BILLING,
    ]
    assert "from utils.helpers" in multi.files[1].content
    assert "from services.auth" in multi.files[2].content


@pytest.mark.asyncio
async def test_missing_unsupported_truncated_and_binary_behavior(
    snapshot_provider: MockRepositorySnapshotProvider,
) -> None:
    result = await snapshot_provider.get_snapshot(
        _request(
            PATH_KNOWN_MISSING,
            "does/not/exist.py",
            PATH_CONFIG_YML,
            PATH_TRUNCATED,
            PATH_LOGO_BIN,
        )
    )
    assert result.status == SnapshotResultStatus.PARTIAL
    by_path = {item.path: item for item in result.files}

    assert by_path[PATH_KNOWN_MISSING].availability == SnapshotFileAvailability.MISSING
    assert by_path[PATH_KNOWN_MISSING].content is None
    assert by_path["does/not/exist.py"].availability == SnapshotFileAvailability.MISSING
    assert by_path["does/not/exist.py"].content is None

    assert by_path[PATH_CONFIG_YML].availability == SnapshotFileAvailability.UNSUPPORTED
    assert by_path[PATH_CONFIG_YML].content is not None
    assert PATH_CONFIG_YML in result.coverage.unsupported_paths

    assert by_path[PATH_TRUNCATED].availability == SnapshotFileAvailability.TRUNCATED
    assert by_path[PATH_TRUNCATED].content_truncated is True
    assert by_path[PATH_TRUNCATED].content is not None
    assert PATH_TRUNCATED in result.coverage.truncated_paths

    assert by_path[PATH_LOGO_BIN].availability == SnapshotFileAvailability.BINARY
    assert by_path[PATH_LOGO_BIN].content is None
    assert PATH_LOGO_BIN in result.coverage.binary_paths
    assert result.coverage.complete_repository_snapshot is False


@pytest.mark.asyncio
async def test_unknown_repository_and_revision(
    snapshot_provider: MockRepositorySnapshotProvider,
) -> None:
    unknown_repo = await snapshot_provider.get_snapshot(
        _request(PATH_STANDALONE, repository_id=UNKNOWN_REPOSITORY_ID)
    )
    assert unknown_repo.status == SnapshotResultStatus.REPOSITORY_NOT_FOUND
    assert unknown_repo.files == []
    assert unknown_repo.coverage.complete_repository_snapshot is False

    unknown_rev = await snapshot_provider.get_snapshot(
        _request(PATH_STANDALONE, revision=UNKNOWN_REVISION)
    )
    assert unknown_rev.status == SnapshotResultStatus.REVISION_NOT_FOUND
    assert unknown_rev.files == []
    assert unknown_rev.coverage.complete_repository_snapshot is False


@pytest.mark.asyncio
async def test_empty_path_request_does_not_claim_full_tree(
    snapshot_provider: MockRepositorySnapshotProvider,
) -> None:
    result = await snapshot_provider.get_snapshot(_request())
    assert result.status == SnapshotResultStatus.OK
    assert result.files == []
    assert result.coverage.paths_requested == []
    assert result.coverage.complete_repository_snapshot is False
    assert any("No paths requested" in item for item in result.coverage.limitations)
    assert result.message is not None


@pytest.mark.asyncio
async def test_base_revision_inventory_differs_from_head(
    snapshot_provider: MockRepositorySnapshotProvider,
) -> None:
    head = await snapshot_provider.get_snapshot(
        _request(PATH_SERVICES_BILLING, revision=SNAPSHOT_HEAD_REVISION)
    )
    base = await snapshot_provider.get_snapshot(
        _request(PATH_SERVICES_BILLING, revision=SNAPSHOT_BASE_REVISION)
    )
    assert head.files[0].availability == SnapshotFileAvailability.AVAILABLE
    assert base.files[0].availability == SnapshotFileAvailability.MISSING
    assert PATH_SERVICES_BILLING not in snapshot_provider.known_paths(
        SNAPSHOT_REPOSITORY_ID, SNAPSHOT_BASE_REVISION
    )
    assert PATH_SERVICES_AUTH in snapshot_provider.known_paths(
        SNAPSHOT_REPOSITORY_ID, SNAPSHOT_BASE_REVISION
    )


def test_repository_file_snapshot_rejects_invalid_content_rules() -> None:
    with pytest.raises(ValidationError):
        RepositoryFileSnapshot(
            path="x.py",
            revision=SNAPSHOT_HEAD_REVISION,
            availability=SnapshotFileAvailability.MISSING,
            content="",
        )
    with pytest.raises(ValidationError):
        RepositoryFileSnapshot(
            path="x.py",
            revision=SNAPSHOT_HEAD_REVISION,
            availability=SnapshotFileAvailability.AVAILABLE,
            content=None,
        )
    with pytest.raises(ValidationError):
        RepositoryFileSnapshot(
            path="x.py",
            revision=SNAPSHOT_HEAD_REVISION,
            availability=SnapshotFileAvailability.TRUNCATED,
            content="partial",
            content_truncated=False,
        )
    with pytest.raises(ValidationError):
        RepositoryFileSnapshot(
            path="x.bin",
            revision=SNAPSHOT_HEAD_REVISION,
            availability=SnapshotFileAvailability.BINARY,
            content="nope",
        )


def test_impact_schemas_validate_and_round_trip() -> None:
    evidence = ImpactEvidenceReference(
        source_file_path=PATH_SERVICES_BILLING,
        target_file_path=PATH_UTILS_HELPERS,
        symbol_name="clamp",
        relationship_kind=ImpactRelationshipKind.CONFIRMED_IMPORT,
        start_line=3,
        end_line=3,
        method="schema_fixture",
        revision=SNAPSHOT_HEAD_REVISION,
        explanation="Import statement evidence placeholder",
    )
    symbol = CodeSymbol(
        symbol_id="sym:utils.helpers.clamp",
        file_path=PATH_UTILS_HELPERS,
        name="clamp",
        qualname="utils.helpers.clamp",
        kind=SymbolKind.FUNCTION,
        start_line=6,
        end_line=7,
        revision=SNAPSHOT_HEAD_REVISION,
    )
    import_dep = ImportDependency(
        from_file=PATH_SERVICES_BILLING,
        imported_module="utils.helpers",
        imported_names=["clamp"],
        line=3,
        resolution=ImportResolutionStatus.RESOLVED,
        resolved_path=PATH_UTILS_HELPERS,
        revision=SNAPSHOT_HEAD_REVISION,
    )
    reference = SymbolReference(
        file_path=PATH_SERVICES_BILLING,
        name="clamp",
        kind=SymbolReferenceKind.CALL,
        target_symbol_id=symbol.symbol_id,
        line=10,
        revision=SNAPSHOT_HEAD_REVISION,
    )
    edge = DependencyEdge(
        from_file=PATH_SERVICES_BILLING,
        to_file=PATH_UTILS_HELPERS,
        edge_kind=DependencyEdgeKind.IMPORT,
        evidence=[evidence],
    )
    changed = ChangedSymbol(
        file_path=PATH_UTILS_HELPERS,
        symbol_id=symbol.symbol_id,
        symbol_name="clamp",
        change_basis=ChangedSymbolBasis.DIFF_HUNK,
        evidence=[evidence],
    )
    finding = ImpactFinding(
        finding_id="finding:1",
        impacted_path=PATH_SERVICES_BILLING,
        impacted_symbol=symbol,
        relationship_kind=ImpactRelationshipKind.CONFIRMED_IMPORT,
        confidence=ImpactConfidence.HIGH,
        explanation="Billing imports helpers (schema construction only)",
        evidence=[evidence],
        changed_path=PATH_UTILS_HELPERS,
        depth=1,
    )
    coverage = ImpactCoverage(
        languages_supported=["python"],
        languages_analyzed=[],
        files_requested=[PATH_UTILS_HELPERS, PATH_CONFIG_YML],
        files_loaded=[PATH_UTILS_HELPERS],
        missing_files=[],
        truncated_files=[],
        unsupported_paths=[PATH_CONFIG_YML],
        binary_paths=[],
        incomplete_coverage=True,
        limitations=["Unsupported language path present"],
    )
    result = RepositoryImpactAnalysisResult(
        analysis_id="impact:fixture:1",
        status=ImpactAnalysisStatus.NOT_IMPLEMENTED,
        analyzed_at=datetime(2026, 3, 4, 12, 0, tzinfo=UTC),
        repository_id=SNAPSHOT_REPOSITORY_ID,
        pull_request_number=42,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        task_id=None,
        phase4_analysis_id=None,
        findings=[finding],
        coverage=coverage,
        explanation="Schema round-trip fixture; analysis not implemented in 5.1/5.2",
    )

    restored = RepositoryImpactAnalysisResult.model_validate(result.model_dump())
    assert restored.findings[0].confidence == ImpactConfidence.HIGH
    assert restored.findings[0].relationship_kind == (
        ImpactRelationshipKind.CONFIRMED_IMPORT
    )
    assert restored.task_id is None
    assert import_dep.resolution == ImportResolutionStatus.RESOLVED
    assert reference.kind == SymbolReferenceKind.CALL
    assert edge.edge_kind == DependencyEdgeKind.IMPORT
    assert changed.change_basis == ChangedSymbolBasis.DIFF_HUNK
    assert coverage.unsupported_paths == [PATH_CONFIG_YML]


def test_impact_schema_required_fields_and_enum_validation() -> None:
    with pytest.raises(ValidationError):
        ImpactFinding(
            finding_id="x",
            impacted_path="a.py",
            relationship_kind="not_a_real_kind",  # type: ignore[arg-type]
            confidence=ImpactConfidence.HIGH,
            explanation="bad",
        )
    with pytest.raises(ValidationError):
        ImpactFinding(
            finding_id="x",
            impacted_path="a.py",
            relationship_kind=ImpactRelationshipKind.SYMBOL_REFERENCE,
            confidence="99%",  # type: ignore[arg-type]
            explanation="numeric scores are rejected",
        )
    with pytest.raises(ValidationError):
        RepositoryImpactAnalysisResult(
            analysis_id="x",
            status=ImpactAnalysisStatus.PARTIAL,
            analyzed_at=datetime(2026, 3, 4, tzinfo=UTC),
            repository_id="",
            coverage=ImpactCoverage(),
            explanation="missing repository id",
        )
    # Optional task/PR fields may be omitted.
    minimal = RepositoryImpactAnalysisResult(
        analysis_id="impact:minimal",
        status=ImpactAnalysisStatus.NOT_IMPLEMENTED,
        analyzed_at=datetime(2026, 3, 4, tzinfo=UTC),
        repository_id=SNAPSHOT_REPOSITORY_ID,
        coverage=ImpactCoverage(incomplete_coverage=True),
        explanation="No task mapping required for repository impact schemas",
    )
    assert minimal.pull_request_id is None
    assert minimal.task_id is None


def test_relationship_kinds_remain_distinct() -> None:
    kinds = {item.value for item in ImpactRelationshipKind}
    assert kinds == {
        "confirmed_import",
        "confirmed_call",
        "symbol_reference",
        "possible_dependency",
        "unresolved_dependency",
        "unsupported_analysis",
        "incomplete_coverage",
        # Phase 5.4 additive
        "changed_component",
    }
    assert ImpactConfidence.HIGH.value == "high"
    assert ImpactConfidence.NONE.value == "none"
