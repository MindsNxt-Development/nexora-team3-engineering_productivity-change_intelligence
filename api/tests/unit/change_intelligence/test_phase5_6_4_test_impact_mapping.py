"""Phase 5.6.4 — deterministic test impact mapping tests."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from app.change_intelligence.analysis.test_impact_mapping import map_test_impact
from app.change_intelligence.api.dependencies import (
    create_test_impact_mapping_service,
    create_test_relationship_service,
    get_test_impact_mapping_service,
)
from app.change_intelligence.providers import create_mock_providers
from app.change_intelligence.providers.mock_test_relationship_fixtures import (
    PATH_AUTH,
    PATH_BILLING,
    PATH_TEST_AUTH_CALLS,
    PATH_TEST_BILLING_UNITTEST,
    PATH_TEST_NO_PRODUCTION,
    TEST_RELATIONSHIP_REPOSITORY_ID,
    TEST_RELATIONSHIP_REVISION,
)
from app.change_intelligence.schemas.impact import (
    DependencyPathHop,
    ImpactAnalysisStatus,
    ImpactConfidence,
    ImpactCoverage,
    ImpactEffectKind,
    ImpactEvidenceReference,
    ImpactFinding,
    ImpactRelationshipKind,
    RepositoryImpactAnalysisResult,
)
from app.change_intelligence.schemas.repository_impact import (
    BaseHeadChangeSummary,
    SymbolRevisionChange,
    SymbolRevisionChangeKind,
    TraversalCompleteness,
    TraversalReport,
    UnifiedImpactAnalysisResult,
)
from app.change_intelligence.schemas.test_impact import (
    TestImpactMapper,
    TestImpactMappingRequest,
    TestImpactMappingStatus,
    TestImpactType,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestCodeRelationship,
    TestCodeRelationshipType,
    TestDiscoveryRequest,
    TestDiscoveryStatus,
    TestRelationshipAnalysisResult,
    TestRelationshipAnalysisStatus,
    TestRelationshipObservationKind,
    TestRelationshipScope,
    TestRelationshipTargetKind,
)
from app.change_intelligence.services.test_impact_mapping import (
    TestImpactMappingService,
)

REPO = TEST_RELATIONSHIP_REPOSITORY_ID
HEAD = TEST_RELATIONSHIP_REVISION
BASE = "tr00000000000000000000000000000000000000"
NOW = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
async def inputs():
    providers = create_mock_providers()
    discovery = await providers.test_discovery.discover_tests(
        TestDiscoveryRequest(repository_id=REPO, revision=HEAD)
    )
    relationships = await create_test_relationship_service(
        providers=providers
    ).analyze_discovery(discovery)
    # Most mapping tests focus on resolved evidence. Observations are exercised
    # explicitly below so they do not make every otherwise-complete case partial.
    clean_relationships = relationships.model_copy(
        update={"observations": [], "status": TestRelationshipAnalysisStatus.COMPLETE}
    )
    return discovery, relationships, clean_relationships


def _relationship(
    relationships: TestRelationshipAnalysisResult,
    *,
    target: str,
    rel_type: TestCodeRelationshipType | None = None,
    scope: TestRelationshipScope | None = None,
    test_qual_hint: str | None = None,
) -> TestCodeRelationship:
    matches = [
        rel
        for rel in relationships.relationships
        if (rel.target_symbol_name == target or rel.target_module_id == target)
        and (rel_type is None or rel.relationship_type == rel_type)
        and (scope is None or rel.scope == scope)
        and (
            test_qual_hint is None
            or test_qual_hint in (rel.explanation + (rel.test_case_id or ""))
        )
    ]
    assert matches, (target, rel_type, scope)
    return matches[0]


def _summary(
    *,
    changed_files: list[str] | None = None,
    changed_relationships: list[TestCodeRelationship] | None = None,
) -> BaseHeadChangeSummary:
    symbol_changes = [
        SymbolRevisionChange(
            stable_key=f"{rel.target_file_path}:{rel.target_symbol_name}",
            change_kind=SymbolRevisionChangeKind.MODIFIED,
            file_path=rel.target_file_path or "",
            module_id=rel.target_module_id,
            qualname=rel.target_symbol_name,
            name=rel.target_symbol_name or "symbol",
            kind=rel.target_kind.value,
            head_symbol_id=rel.target_symbol_id,
            explanation="Synthetic exact changed-symbol identity",
        )
        for rel in (changed_relationships or [])
    ]
    changed_files = changed_files or []
    return BaseHeadChangeSummary(
        repository_id=REPO,
        base_revision=BASE,
        head_revision=HEAD,
        modified_files=changed_files,
        symbol_changes=symbol_changes,
        modified_symbol_count=len(symbol_changes),
        explanation="Controlled Phase 5.4 change summary",
    )


def _finding(
    rel: TestCodeRelationship,
    *,
    finding_id: str,
    effect: ImpactEffectKind,
    changed_path: str,
    with_path: bool = True,
) -> ImpactFinding:
    # Reuse the exact head symbol identity carried by 5.6.3.
    from app.change_intelligence.schemas.impact import CodeSymbol, SymbolKind

    kind = {
        TestRelationshipTargetKind.CLASS: SymbolKind.CLASS,
        TestRelationshipTargetKind.METHOD: SymbolKind.METHOD,
        TestRelationshipTargetKind.FUNCTION: SymbolKind.FUNCTION,
    }.get(rel.target_kind, SymbolKind.UNKNOWN)
    symbol = None
    if rel.target_symbol_id:
        symbol = CodeSymbol(
            symbol_id=rel.target_symbol_id,
            file_path=rel.target_file_path or "",
            name=(rel.target_symbol_name or "target").split(".")[-1],
            qualname=rel.target_symbol_name,
            kind=kind,
            revision=HEAD,
            module_id=rel.target_module_id,
        )
    path = []
    if effect == ImpactEffectKind.INDIRECT and with_path:
        path = [
            DependencyPathHop(
                from_node_id=f"node:{rel.target_symbol_name}",
                to_node_id="node:changed",
                edge_id="edge:impact",
                edge_type="call",
                from_file_path=rel.target_file_path,
                to_file_path=changed_path,
                explanation="Resolved reverse dependency path",
            )
        ]
    return ImpactFinding(
        finding_id=finding_id,
        impacted_path=rel.target_file_path or "",
        impacted_symbol=symbol,
        relationship_kind=ImpactRelationshipKind.CONFIRMED_CALL,
        confidence=ImpactConfidence.HIGH,
        explanation="Exact Phase 5.4 impact target",
        evidence=[
            ImpactEvidenceReference(
                source_file_path=rel.target_file_path,
                target_file_path=changed_path,
                symbol_name=rel.target_symbol_name,
                relationship_kind=ImpactRelationshipKind.CONFIRMED_CALL,
                method="phase5_4_fixture",
                revision=HEAD,
                explanation="Resolved impact evidence",
            )
        ],
        changed_path=changed_path,
        depth=2 if effect == ImpactEffectKind.INDIRECT else 1,
        impact_effect=effect,
        dependency_path=path,
        resolution_status="resolved",
    )


def _impact(
    *,
    summary: BaseHeadChangeSummary | None = None,
    findings: list[ImpactFinding] | None = None,
    status: ImpactAnalysisStatus = ImpactAnalysisStatus.COMPLETE,
    incomplete: bool = False,
    traversal: TraversalCompleteness = TraversalCompleteness.COMPLETE,
) -> UnifiedImpactAnalysisResult:
    summary = summary or _summary()
    findings = findings or []
    coverage = ImpactCoverage(
        languages_supported=["python"],
        languages_analyzed=["python"],
        incomplete_coverage=incomplete,
        limitations=["Controlled incomplete inventory"] if incomplete else [],
    )
    nested = RepositoryImpactAnalysisResult(
        analysis_id="impact:fixture",
        status=status,
        analyzed_at=NOW,
        repository_id=REPO,
        base_revision=BASE,
        head_revision=HEAD,
        findings=findings,
        coverage=coverage,
        explanation="Controlled repository impact",
    )
    return UnifiedImpactAnalysisResult(
        analysis_id="impact:fixture",
        status=status,
        analyzed_at=NOW,
        repository_id=REPO,
        base_revision=BASE,
        head_revision=HEAD,
        change_summary=summary,
        impact=nested,
        findings=findings,
        traversal=TraversalReport(
            completeness=traversal,
            max_depth_configured=8,
            max_nodes_configured=500,
            nodes_visited=10,
            max_depth_reached=2,
            limitations=[],
        ),
        coverage=coverage,
        limitations=[],
        explanation="Controlled unified impact",
    )


def _map(impact, discovery, relationships):
    return map_test_impact(
        impact=impact,
        discovery=discovery,
        relationships=relationships,
        analyzed_at=NOW,
    )


# 1–5 Direct function/method/class/import/module -----------------------------


def test_direct_changed_function_called_by_test(inputs) -> None:
    discovery, _, relationships = inputs
    rel = _relationship(
        relationships, target="login", rel_type=TestCodeRelationshipType.CALLS_FUNCTION
    )
    result = _map(_impact(summary=_summary(changed_relationships=[rel])), discovery, relationships)
    mapping = next(m for m in result.mappings if m.relationship_id == rel.relationship_id)
    assert mapping.impact_type == TestImpactType.DIRECT
    assert mapping.target_kind == TestRelationshipTargetKind.FUNCTION
    assert mapping.confidence.value == "high"
    assert mapping.test_name


def test_direct_changed_method_and_class(inputs) -> None:
    discovery, _, relationships = inputs
    method = _relationship(
        relationships,
        target="AuthService.hash_token",
        rel_type=TestCodeRelationshipType.CALLS_METHOD,
    )
    cls = _relationship(
        relationships,
        target="AuthService",
        rel_type=TestCodeRelationshipType.INSTANTIATES_CLASS,
        scope=TestRelationshipScope.TEST_CASE,
    )
    result = _map(
        _impact(summary=_summary(changed_relationships=[method, cls])),
        discovery,
        relationships,
    )
    by_target = {m.target_symbol_name: m for m in result.mappings}
    assert by_target["AuthService.hash_token"].target_kind.value == "method"
    assert by_target["AuthService"].target_kind.value == "class"
    assert all(m.confidence.value == "high" for m in by_target.values())


def test_imported_but_uncalled_changed_symbol_is_medium(inputs) -> None:
    discovery, _, relationships = inputs
    rel = _relationship(
        relationships,
        target="unused_helper",
        rel_type=TestCodeRelationshipType.IMPORTS_SYMBOL,
    )
    result = _map(_impact(summary=_summary(changed_relationships=[rel])), discovery, relationships)
    (mapping,) = result.mappings
    assert mapping.relationship_type == TestCodeRelationshipType.IMPORTS_SYMBOL
    assert mapping.scope == TestRelationshipScope.FILE
    assert mapping.confidence.value == "medium"


def test_changed_module_import_stays_module_level(inputs) -> None:
    discovery, _, relationships = inputs
    rel = _relationship(
        relationships,
        target="shopcore.utils",
        rel_type=TestCodeRelationshipType.IMPORTS_MODULE,
    )
    result = _map(
        _impact(summary=_summary(changed_files=[rel.target_file_path])),
        discovery,
        relationships,
    )
    (mapping,) = result.mappings
    assert mapping.target_kind == TestRelationshipTargetKind.MODULE
    assert mapping.target_symbol_id is None
    assert mapping.relationship_type == TestCodeRelationshipType.IMPORTS_MODULE
    assert mapping.confidence.value == "medium"


# 6–7 Transitive impact and dependency paths ---------------------------------


def test_transitive_impact_preserves_path_and_evidence(inputs) -> None:
    discovery, _, relationships = inputs
    rel = _relationship(
        relationships,
        target="compute_total",
        rel_type=TestCodeRelationshipType.CALLS_FUNCTION,
    )
    finding = _finding(
        rel,
        finding_id="finding:transitive",
        effect=ImpactEffectKind.INDIRECT,
        changed_path="shopcore/core/tax.py",
    )
    result = _map(_impact(findings=[finding]), discovery, relationships)
    mappings = [m for m in result.mappings if m.relationship_id == rel.relationship_id]
    assert mappings
    mapping = mappings[0]
    assert mapping.impact_type == TestImpactType.TRANSITIVE
    assert mapping.confidence.value == "medium"
    assert mapping.impact_finding_id == finding.finding_id
    assert mapping.dependency_path == finding.dependency_path
    assert mapping.impact_evidence[0].method == "phase5_4_fixture"


def test_direct_and_transitive_remain_distinct(inputs) -> None:
    discovery, _, relationships = inputs
    rel = _relationship(
        relationships,
        target="compute_total",
        rel_type=TestCodeRelationshipType.CALLS_FUNCTION,
    )
    direct = _finding(
        rel,
        finding_id="finding:direct",
        effect=ImpactEffectKind.DIRECT,
        changed_path="shopcore/core/direct.py",
    )
    transitive = _finding(
        rel,
        finding_id="finding:transitive",
        effect=ImpactEffectKind.INDIRECT,
        changed_path="shopcore/core/transitive.py",
    )
    result = _map(_impact(findings=[direct, transitive]), discovery, relationships)
    mapped = [m for m in result.mappings if m.relationship_id == rel.relationship_id]
    assert {m.impact_type for m in mapped} == {
        TestImpactType.DIRECT,
        TestImpactType.TRANSITIVE,
    }
    assert len({m.mapping_id for m in mapped}) == 2


# 8–10 cardinality and evidence dedup ----------------------------------------


def test_multiple_tests_map_to_one_changed_symbol(inputs) -> None:
    discovery, _, relationships = inputs
    login_rels = [
        rel
        for rel in relationships.relationships
        if rel.target_symbol_name == "login"
        and rel.relationship_type == TestCodeRelationshipType.CALLS_FUNCTION
        and rel.scope == TestRelationshipScope.TEST_CASE
    ]
    assert len(login_rels) >= 2
    result = _map(
        _impact(summary=_summary(changed_relationships=[login_rels[0]])),
        discovery,
        relationships,
    )
    mapped = [
        m for m in result.mappings if m.target_symbol_id == login_rels[0].target_symbol_id
    ]
    assert len({m.test_case_id for m in mapped}) >= 2


def test_one_test_maps_to_multiple_changed_symbols(inputs) -> None:
    discovery, _, relationships = inputs
    test_relationships = [
        rel
        for rel in relationships.relationships
        if rel.scope == TestRelationshipScope.TEST_CASE
        and rel.test_file_path == PATH_TEST_AUTH_CALLS
    ]
    grouped: dict[str, list[TestCodeRelationship]] = {}
    for rel in test_relationships:
        grouped.setdefault(rel.test_case_id or "", []).append(rel)
    case_rels = next(items for items in grouped.values() if len(items) >= 2)
    result = _map(
        _impact(summary=_summary(changed_relationships=case_rels)),
        discovery,
        relationships,
    )
    mapped = [m for m in result.mappings if m.test_case_id == case_rels[0].test_case_id]
    assert len({m.target_symbol_id for m in mapped}) >= 2


def test_multiple_relationship_evidence_sites_preserved_without_duplicate_mapping(
    inputs,
) -> None:
    discovery, _, relationships = inputs
    rel = next(
        rel
        for rel in relationships.relationships
        if rel.target_symbol_name == "login"
        and rel.relationship_type == TestCodeRelationshipType.CALLS_FUNCTION
        and len(rel.evidence) == 2
    )
    result = _map(_impact(summary=_summary(changed_relationships=[rel])), discovery, relationships)
    mapped = [m for m in result.mappings if m.relationship_id == rel.relationship_id]
    assert len(mapped) == 1
    assert len(mapped[0].relationship_evidence) == 2


# 11–15 exact scope handling -------------------------------------------------


def test_test_case_scope_is_preserved(inputs) -> None:
    discovery, _, relationships = inputs
    rel = _relationship(
        relationships,
        target="login",
        rel_type=TestCodeRelationshipType.CALLS_FUNCTION,
        scope=TestRelationshipScope.TEST_CASE,
    )
    result = _map(_impact(summary=_summary(changed_relationships=[rel])), discovery, relationships)
    (mapping,) = [m for m in result.mappings if m.relationship_id == rel.relationship_id]
    assert mapping.scope == TestRelationshipScope.TEST_CASE
    assert mapping.test_case_id == rel.test_case_id
    assert mapping.test_qualname


def test_test_class_scope_not_copied_to_methods(inputs) -> None:
    discovery, _, relationships = inputs
    rel = _relationship(
        relationships,
        target="Invoice",
        rel_type=TestCodeRelationshipType.INSTANTIATES_CLASS,
        scope=TestRelationshipScope.TEST_CLASS,
    )
    result = _map(_impact(summary=_summary(changed_relationships=[rel])), discovery, relationships)
    (mapping,) = [m for m in result.mappings if m.relationship_id == rel.relationship_id]
    assert mapping.scope == TestRelationshipScope.TEST_CLASS
    assert mapping.test_case_id == rel.test_case_id
    assert mapping.test_qualname == "InvoiceTests"
    assert not any(
        m.test_qualname and m.test_qualname.startswith("InvoiceTests.test_")
        for m in result.mappings
    )


def test_file_scope_not_copied_to_tests(inputs) -> None:
    discovery, _, relationships = inputs
    rel = _relationship(
        relationships,
        target="unused_helper",
        rel_type=TestCodeRelationshipType.IMPORTS_SYMBOL,
        scope=TestRelationshipScope.FILE,
    )
    result = _map(_impact(summary=_summary(changed_relationships=[rel])), discovery, relationships)
    (mapping,) = result.mappings
    assert mapping.scope == TestRelationshipScope.FILE
    assert mapping.test_case_id is None
    assert mapping.test_name is None
    assert mapping.test_file_path == PATH_TEST_AUTH_CALLS


# 16–18 observations and non-production evidence ----------------------------


def test_ambiguous_and_unresolved_observations_do_not_map(inputs) -> None:
    discovery, relationships, _ = inputs
    result = _map(_impact(), discovery, relationships)
    assert result.status == TestImpactMappingStatus.PARTIAL
    assert result.mappings == []
    kinds = {item.kind for item in result.unmapped_observations}
    assert TestRelationshipObservationKind.AMBIGUOUS_REFERENCE in kinds
    assert TestRelationshipObservationKind.UNRESOLVED_IMPORT in kinds
    assert all(item.confidence.value == "none" for item in result.unmapped_observations)


def test_external_and_stdlib_observations_never_map(inputs) -> None:
    discovery, relationships, _ = inputs
    result = _map(
        _impact(summary=_summary(changed_files=["json", "pytest", "requests"])),
        discovery,
        relationships,
    )
    assert not any(
        m.target_module_id in {"json", "pytest", "requests", "unittest"}
        for m in result.mappings
    )
    kinds = {item.kind for item in result.unmapped_observations}
    assert TestRelationshipObservationKind.STDLIB_IMPORT in kinds
    assert TestRelationshipObservationKind.EXTERNAL_IMPORT in kinds


# 19–25 completeness and empty semantics ------------------------------------


def test_missing_relationship_analysis(inputs) -> None:
    discovery, _, _ = inputs
    result = _map(_impact(), discovery, None)
    assert result.status == TestImpactMappingStatus.FAILED
    assert any("relationship" in item.lower() for item in result.limitations)


def test_missing_test_discovery(inputs) -> None:
    _, _, relationships = inputs
    result = _map(_impact(), None, relationships)
    assert result.status == TestImpactMappingStatus.FAILED
    assert any("discovery" in item.lower() for item in result.limitations)


def test_partial_test_discovery_is_partial_not_empty(inputs) -> None:
    discovery, _, relationships = inputs
    partial_discovery = discovery.model_copy(
        update={
            "status": TestDiscoveryStatus.PARTIAL,
            "limitations": ["One test file failed to parse"],
        }
    )
    partial_relationships = relationships.model_copy(
        update={
            "discovery_status": TestDiscoveryStatus.PARTIAL,
            "status": TestRelationshipAnalysisStatus.PARTIAL,
        }
    )
    result = _map(_impact(), partial_discovery, partial_relationships)
    assert result.status == TestImpactMappingStatus.PARTIAL
    assert result.status != TestImpactMappingStatus.EMPTY


def test_incomplete_repository_impact_is_partial(inputs) -> None:
    discovery, _, relationships = inputs
    result = _map(
        _impact(
            status=ImpactAnalysisStatus.PARTIAL,
            incomplete=True,
            traversal=TraversalCompleteness.INCOMPLETE_GRAPH,
        ),
        discovery,
        relationships,
    )
    assert result.status == TestImpactMappingStatus.PARTIAL
    assert result.coverage.repository_inventory_incomplete
    assert result.coverage.traversal_incomplete


def test_missing_transitive_dependency_path_is_explicit_partial(inputs) -> None:
    discovery, _, relationships = inputs
    rel = _relationship(
        relationships,
        target="compute_total",
        rel_type=TestCodeRelationshipType.CALLS_FUNCTION,
    )
    finding = _finding(
        rel,
        finding_id="finding:no-path",
        effect=ImpactEffectKind.INDIRECT,
        changed_path="shopcore/core/tax.py",
        with_path=False,
    )
    result = _map(_impact(findings=[finding]), discovery, relationships)
    assert result.status == TestImpactMappingStatus.PARTIAL
    assert result.coverage.missing_dependency_paths >= 1
    assert any("no dependency path" in lim.lower() for lim in result.mappings[0].limitations)


def test_empty_but_complete_mapping_result(inputs) -> None:
    discovery, _, relationships = inputs
    no_refs = relationships.model_copy(update={"relationships": [], "observations": []})
    result = _map(_impact(), discovery, no_refs)
    assert result.status == TestImpactMappingStatus.EMPTY
    assert result.mappings == []
    assert result.unmapped_observations == []


def test_complete_inputs_with_unrelated_tests_are_empty(inputs) -> None:
    discovery, _, relationships = inputs
    unrelated = relationships.model_copy(
        update={
            "relationships": [
                rel
                for rel in relationships.relationships
                if rel.test_file_path == PATH_TEST_NO_PRODUCTION
            ],
            "observations": [],
        }
    )
    result = _map(_impact(summary=_summary(changed_files=[PATH_AUTH])), discovery, unrelated)
    assert result.status == TestImpactMappingStatus.EMPTY


# 26–28 deterministic identity/order/repeatability ---------------------------


def test_deterministic_mapping_ids_order_and_repeated_runs(inputs) -> None:
    discovery, _, relationships = inputs
    selected = [
        rel
        for rel in relationships.relationships
        if rel.target_symbol_id
        and rel.relationship_type
        in {
            TestCodeRelationshipType.CALLS_FUNCTION,
            TestCodeRelationshipType.CALLS_METHOD,
            TestCodeRelationshipType.INSTANTIATES_CLASS,
        }
    ][:4]
    impact = _impact(summary=_summary(changed_relationships=selected))
    a = _map(impact, discovery, relationships)
    b = _map(impact, discovery, relationships)
    assert a.result_id == b.result_id
    assert [m.mapping_id for m in a.mappings] == [m.mapping_id for m in b.mappings]
    assert len({m.mapping_id for m in a.mappings}) == len(a.mappings)
    sort_keys = [
        (
            m.test_file_path,
            {
                TestRelationshipScope.TEST_CASE: 0,
                TestRelationshipScope.TEST_CLASS: 1,
                TestRelationshipScope.FILE: 2,
            }[m.scope],
            m.test_qualname or "",
            {TestImpactType.DIRECT: 0, TestImpactType.TRANSITIVE: 1}[m.impact_type],
            m.target_file_path,
            m.target_symbol_name or "",
        )
        for m in a.mappings
    ]
    assert sort_keys == sorted(sort_keys)


def test_distinct_changed_targets_and_test_cases_not_merged(inputs) -> None:
    discovery, _, relationships = inputs
    login_rels = [
        rel
        for rel in relationships.relationships
        if rel.target_symbol_name == "login"
        and rel.relationship_type == TestCodeRelationshipType.CALLS_FUNCTION
    ]
    result = _map(
        _impact(summary=_summary(changed_relationships=[login_rels[0]])),
        discovery,
        relationships,
    )
    mapped = [m for m in result.mappings if m.target_symbol_id == login_rels[0].target_symbol_id]
    assert len(mapped) == len({(m.test_case_id, m.relationship_id) for m in mapped})


# 29–30 no repository/test execution ----------------------------------------


def test_pure_mapper_executes_no_repository_or_tests(inputs) -> None:
    discovery, _, relationships = inputs
    rel = _relationship(
        relationships,
        target="login",
        rel_type=TestCodeRelationshipType.CALLS_FUNCTION,
    )
    impact = _impact(summary=_summary(changed_relationships=[rel]))
    with (
        patch.object(
            pytest,
            "main",
            side_effect=AssertionError("test execution forbidden"),
        ),
        patch("builtins.exec", side_effect=AssertionError("exec forbidden")),
        patch("builtins.eval", side_effect=AssertionError("eval forbidden")),
        patch(
            "importlib.import_module",
            side_effect=AssertionError("import_module forbidden"),
        ),
    ):
        result = _map(impact, discovery, relationships)
    assert result.mappings


@pytest.mark.asyncio
async def test_service_and_di_integration_without_public_api() -> None:
    providers = create_mock_providers()
    service = create_test_impact_mapping_service(providers=providers)
    assert isinstance(service, TestImpactMappingService)
    assert isinstance(service, TestImpactMapper)
    wired = get_test_impact_mapping_service(
        service._impact, service._discovery, service._relationships
    )
    assert isinstance(wired, TestImpactMappingService)
    # Same base/head is a complete no-change proposal; the existing services run
    # without any test execution and return an honest empty/partial result.
    result = await wired.map_test_impact(
        TestImpactMappingRequest(
            repository_id=REPO,
            base_revision=HEAD,
            head_revision=HEAD,
            test_paths=[PATH_TEST_NO_PRODUCTION],
        )
    )
    assert result.status in {
        TestImpactMappingStatus.EMPTY,
        TestImpactMappingStatus.PARTIAL,
    }
    assert result.mappings == []
    assert result.schema_version == "5.6.4"
