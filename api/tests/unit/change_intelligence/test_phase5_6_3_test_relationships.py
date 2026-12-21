"""Phase 5.6.3 — static test↔production relationship analysis tests."""

from __future__ import annotations

import sys
from unittest.mock import patch

import pytest

from app.change_intelligence.analysis.extraction_service import (
    DependencyExtractionService,
)
from app.change_intelligence.analysis.test_discovery import make_test_case_id
from app.change_intelligence.analysis.test_relationships import (
    LIMIT_INFERRED_RECEIVER,
    LIMIT_MODULE_IMPORT,
    build_test_code_relationships,
    is_test_support_path,
)
from app.change_intelligence.api.dependencies import (
    create_test_relationship_service,
    get_test_discovery_provider,
    get_test_discovery_service,
    get_test_relationship_service,
)
from app.change_intelligence.providers import create_mock_providers
from app.change_intelligence.providers.mock_test_relationship_fixtures import (
    PATH_TEST_AMBIGUOUS,
    PATH_TEST_AUTH_CALLS,
    PATH_TEST_BILLING_UNITTEST,
    PATH_TEST_DYNAMIC,
    PATH_TEST_INLINE_RELATIVE,
    PATH_TEST_LEGACY,
    PATH_TEST_NO_PRODUCTION,
    PATH_TEST_UNRESOLVED,
    TEST_RELATIONSHIP_INCOMPLETE_REVISION,
    TEST_RELATIONSHIP_REPOSITORY_ID,
    TEST_RELATIONSHIP_REVISION,
)
from app.change_intelligence.schemas.impact import ImportClassification
from app.change_intelligence.schemas.test_recommendation import (
    TestCodeRelationship,
    TestCodeRelationshipType,
    TestDiscoveryRequest,
    TestRecommendationConfidence,
    TestRelationshipAnalysisRequest,
    TestRelationshipAnalysisResult,
    TestRelationshipAnalysisStatus,
    TestRelationshipAnalyzer,
    TestRelationshipObservationKind,
    TestRelationshipResolutionStatus,
    TestRelationshipScope,
    TestRelationshipStrength,
    TestRelationshipTargetKind,
)
from app.change_intelligence.services.test_relationships import (
    TestRelationshipAnalysisService,
)

REPO = TEST_RELATIONSHIP_REPOSITORY_ID
REV = TEST_RELATIONSHIP_REVISION
T = TestCodeRelationshipType
O = TestRelationshipObservationKind


def _case_id(path: str, qualname: str, *, kind: str = "function", rev: str = REV) -> str:
    return make_test_case_id(REPO, rev, path, kind=kind, qualname=qualname)


async def _analyze(
    *, revision: str = REV, test_paths: list[str] | None = None
) -> TestRelationshipAnalysisResult:
    service = create_test_relationship_service()
    return await service.analyze_relationships(
        TestRelationshipAnalysisRequest(
            repository_id=REPO, revision=revision, test_paths=test_paths
        )
    )


def _rels(
    result: TestRelationshipAnalysisResult,
    *,
    path: str,
    case_id: str | None = None,
    scope: TestRelationshipScope | None = None,
    rel_type: TestCodeRelationshipType | None = None,
) -> list[TestCodeRelationship]:
    return [
        r
        for r in result.relationships
        if r.test_file_path == path
        and (case_id is None or r.test_case_id == case_id)
        and (scope is None or r.scope == scope)
        and (rel_type is None or r.relationship_type == rel_type)
    ]


def _targets(rels: list[TestCodeRelationship]) -> set[tuple[str, str | None]]:
    return {(r.relationship_type.value, r.target_symbol_name) for r in rels}


@pytest.fixture
async def result() -> TestRelationshipAnalysisResult:
    return await _analyze()


# 1. Internal production module import ---------------------------------------


@pytest.mark.asyncio
async def test_imports_internal_production_module(result) -> None:
    mods = _rels(result, path=PATH_TEST_AUTH_CALLS, rel_type=T.IMPORTS_MODULE)
    assert {r.target_module_id for r in mods} >= {
        "shopcore.services.billing",
        "shopcore.services.auth",
        "shopcore.utils",
    }
    for rel in mods:
        assert rel.target_kind == TestRelationshipTargetKind.MODULE
        assert rel.target_symbol_id is None
        assert rel.scope == TestRelationshipScope.FILE
        assert rel.confidence == TestRecommendationConfidence.MEDIUM


# 2. Direct production function import ---------------------------------------


@pytest.mark.asyncio
async def test_imports_production_function_directly(result) -> None:
    syms = _rels(result, path=PATH_TEST_AUTH_CALLS, rel_type=T.IMPORTS_SYMBOL)
    login = next(r for r in syms if r.target_symbol_name == "login")
    assert login.target_kind == TestRelationshipTargetKind.FUNCTION
    assert login.target_file_path == "shopcore/services/auth.py"
    assert login.confidence == TestRecommendationConfidence.MEDIUM


# 3. Aliased imports -----------------------------------------------------------


@pytest.mark.asyncio
async def test_aliased_production_imports(result) -> None:
    alias_case = _case_id(PATH_TEST_AUTH_CALLS, "test_logout_alias")
    rels = _rels(result, path=PATH_TEST_AUTH_CALLS, case_id=alias_case)
    assert ("calls_function", "logout") in _targets(rels)
    module_alias_case = _case_id(PATH_TEST_AUTH_CALLS, "test_billing_module_attribute_calls")
    assert ("calls_function", "compute_total") in _targets(
        _rels(result, path=PATH_TEST_AUTH_CALLS, case_id=module_alias_case)
    )


# 4. Relative imports ----------------------------------------------------------


@pytest.mark.asyncio
async def test_relative_imports(result) -> None:
    rels = _rels(result, path=PATH_TEST_INLINE_RELATIVE)
    assert ("imports_module", "shopcore.services.auth") in _targets(rels)
    assert ("imports_module", "shopcore.services.billing") in _targets(rels)
    assert ("imports_symbol", "login") in _targets(rels)
    case = _case_id(PATH_TEST_INLINE_RELATIVE, "test_inline_relative")
    assert _targets(_rels(result, path=PATH_TEST_INLINE_RELATIVE, case_id=case)) == {
        ("calls_function", "login"),
        ("calls_function", "compute_total"),
    }


# 5. Direct function calls -----------------------------------------------------


@pytest.mark.asyncio
async def test_direct_function_calls_are_high_confidence(result) -> None:
    case = _case_id(PATH_TEST_AUTH_CALLS, "test_login_direct")
    (call,) = _rels(result, path=PATH_TEST_AUTH_CALLS, case_id=case)
    assert call.relationship_type == T.CALLS_FUNCTION
    assert call.target_kind == TestRelationshipTargetKind.FUNCTION
    assert call.strength == TestRelationshipStrength.STRONG
    assert call.confidence == TestRecommendationConfidence.HIGH
    assert call.resolution_status == TestRelationshipResolutionStatus.RESOLVED


# 6. Class instantiation -------------------------------------------------------


@pytest.mark.asyncio
async def test_production_class_instantiation(result) -> None:
    case = _case_id(PATH_TEST_AUTH_CALLS, "test_service_instantiation_and_methods")
    (inst,) = _rels(
        result, path=PATH_TEST_AUTH_CALLS, case_id=case, rel_type=T.INSTANTIATES_CLASS
    )
    assert inst.target_symbol_name == "AuthService"
    assert inst.target_kind == TestRelationshipTargetKind.CLASS
    assert inst.confidence == TestRecommendationConfidence.HIGH


# 7. Method calls on resolved objects -----------------------------------------


@pytest.mark.asyncio
async def test_method_calls_on_resolved_objects(result) -> None:
    case = _case_id(PATH_TEST_AUTH_CALLS, "test_service_instantiation_and_methods")
    methods = {
        r.target_symbol_name: r
        for r in _rels(
            result, path=PATH_TEST_AUTH_CALLS, case_id=case, rel_type=T.CALLS_METHOD
        )
    }
    static = methods["AuthService.hash_token"]
    assert static.strength == TestRelationshipStrength.STRONG
    assert static.confidence == TestRecommendationConfidence.HIGH

    inferred = methods["AuthService.authenticate"]
    assert inferred.target_kind == TestRelationshipTargetKind.METHOD
    assert inferred.strength == TestRelationshipStrength.WEAK
    assert inferred.confidence == TestRecommendationConfidence.MEDIUM
    assert LIMIT_INFERRED_RECEIVER in inferred.limitations

    billing_case = _case_id(PATH_TEST_AUTH_CALLS, "test_billing_module_attribute_calls")
    assert ("calls_method", "Invoice.total") in _targets(
        _rels(result, path=PATH_TEST_AUTH_CALLS, case_id=billing_case)
    )
    # The class-name receiver of AuthService.hash_token() is not a separate reference.
    assert ("references_symbol", "AuthService") not in _targets(
        _rels(result, path=PATH_TEST_AUTH_CALLS, case_id=case)
    )


# 8. Module import without symbol-level relationship --------------------------


@pytest.mark.asyncio
async def test_module_import_only_has_no_symbol_relationship(result) -> None:
    utils = [
        r for r in result.relationships if r.target_module_id == "shopcore.utils"
    ]
    assert [r.relationship_type for r in utils] == [T.IMPORTS_MODULE]
    assert utils[0].target_symbol_id is None
    assert LIMIT_MODULE_IMPORT in utils[0].limitations
    assert not any(
        r.target_symbol_name == "slugify" for r in result.relationships
    )


def test_import_alone_never_proves_symbol_coverage() -> None:
    with pytest.raises(ValueError):
        TestCodeRelationship(
            relationship_id="rel:x",
            test_file_id="tf:1",
            scope=TestRelationshipScope.FILE,
            target_kind=TestRelationshipTargetKind.MODULE,
            target_module_id="shopcore.services.auth",
            target_symbol_id="sym:login",
            relationship_type=T.IMPORTS_MODULE,
            strength=TestRelationshipStrength.STRONG,
            resolution_status=TestRelationshipResolutionStatus.RESOLVED,
            explanation="module import overclaiming a symbol",
        )


# 9. Imported symbol never called ---------------------------------------------


@pytest.mark.asyncio
async def test_imported_symbol_never_called(result) -> None:
    unused = [r for r in result.relationships if r.target_symbol_name == "unused_helper"]
    assert [r.relationship_type for r in unused] == [T.IMPORTS_SYMBOL]
    assert unused[0].scope == TestRelationshipScope.FILE
    assert unused[0].confidence == TestRecommendationConfidence.MEDIUM


# 10. Multiple tests → different symbols --------------------------------------


@pytest.mark.asyncio
async def test_multiple_tests_reference_different_symbols(result) -> None:
    login_case = _case_id(PATH_TEST_AUTH_CALLS, "test_login_direct")
    logout_case = _case_id(PATH_TEST_AUTH_CALLS, "test_logout_alias")
    assert _targets(_rels(result, path=PATH_TEST_AUTH_CALLS, case_id=login_case)) == {
        ("calls_function", "login")
    }
    assert _targets(_rels(result, path=PATH_TEST_AUTH_CALLS, case_id=logout_case)) == {
        ("calls_function", "logout")
    }


# 11. Helper functions and nested scopes --------------------------------------


@pytest.mark.asyncio
async def test_helper_functions_and_nested_scopes(result) -> None:
    nested = _case_id(PATH_TEST_AUTH_CALLS, "test_nested_scope")
    assert _targets(_rels(result, path=PATH_TEST_AUTH_CALLS, case_id=nested)) == {
        ("calls_function", "logout")
    }
    # build_service() is a module-level helper: its AuthService(...) is file-level.
    helper_case = _case_id(PATH_TEST_AUTH_CALLS, "test_uses_helper")
    assert _rels(result, path=PATH_TEST_AUTH_CALLS, case_id=helper_case) == []
    file_inst = _rels(
        result,
        path=PATH_TEST_AUTH_CALLS,
        scope=TestRelationshipScope.FILE,
        rel_type=T.INSTANTIATES_CLASS,
    )
    assert [r.target_symbol_name for r in file_inst] == ["AuthService"]
    # Helper-sourced tests/helpers.py targets are test support, not production.
    assert not any(
        "tests/helpers.py" == r.target_file_path for r in result.relationships
    )
    assert result.coverage.test_support_references_skipped > 0


# 12. Ambiguous imports / references ------------------------------------------


@pytest.mark.asyncio
async def test_ambiguous_reference_remains_ambiguous(result) -> None:
    obs = [o for o in result.observations if o.test_file_path == PATH_TEST_AMBIGUOUS]
    amb = [o for o in obs if o.kind == O.AMBIGUOUS_REFERENCE]
    assert len(amb) == 1
    assert amb[0].resolution_status == TestRelationshipResolutionStatus.AMBIGUOUS
    assert amb[0].confidence == TestRecommendationConfidence.NONE
    assert not any(
        r.test_file_path == PATH_TEST_AMBIGUOUS and r.target_symbol_id
        for r in result.relationships
    )


@pytest.mark.asyncio
async def test_ambiguous_import_classification_is_preserved() -> None:
    providers = create_mock_providers()
    discovery = await providers.test_discovery.discover_tests(
        TestDiscoveryRequest(repository_id=REPO, revision=REV, paths=[PATH_TEST_AMBIGUOUS])
    )
    extraction = await DependencyExtractionService(providers.repository_snapshot).extract(
        repository_id=REPO, revision=REV
    )
    imports = [
        i.model_copy(
            update={
                "classification": ImportClassification.AMBIGUOUS,
                "resolved_module_id": None,
                "resolution_explanation": "Multiple module index candidates",
            }
        )
        if i.from_file == PATH_TEST_AMBIGUOUS
        else i
        for i in extraction.imports
    ]
    out = build_test_code_relationships(
        discovery=discovery, extraction=extraction.model_copy(update={"imports": imports})
    )
    kinds = {o.kind for o in out.observations}
    assert O.AMBIGUOUS_IMPORT in kinds
    assert not any(r.relationship_type == T.IMPORTS_MODULE for r in out.relationships)


# 13. Unresolved imports -------------------------------------------------------


@pytest.mark.asyncio
async def test_unresolved_imports(result) -> None:
    obs = [o for o in result.observations if o.test_file_path == PATH_TEST_UNRESOLVED]
    by_kind = {(o.kind, o.module_name or o.name) for o in obs}
    assert (O.UNRESOLVED_IMPORT, "shopcore.services.ghost") in by_kind
    # Absent from the complete repository tree, so it is external rather than an internal gap.
    assert (O.EXTERNAL_IMPORT, "thirdparty_unknown") in by_kind
    assert (O.UNRESOLVED_IMPORTED_NAME, "shopcore.services.auth") in by_kind
    case = _case_id(PATH_TEST_UNRESOLVED, "test_missing_symbol")
    assert any(
        o.kind == O.UNRESOLVED_REFERENCE and o.test_case_id == case for o in obs
    )
    # Module resolved, symbol not: only a module relationship is produced.
    rels = _rels(result, path=PATH_TEST_UNRESOLVED)
    assert _targets(rels) == {("imports_module", "shopcore.services.auth")}


# 14. External and stdlib imports ---------------------------------------------


@pytest.mark.asyncio
async def test_external_and_stdlib_imports_are_not_production(result) -> None:
    obs = {
        (o.kind, o.module_name)
        for o in result.observations
        if o.test_file_path == PATH_TEST_AUTH_CALLS
    }
    assert (O.STDLIB_IMPORT, "json") in obs
    assert (O.EXTERNAL_IMPORT, "pytest") in obs
    assert (O.EXTERNAL_IMPORT, "requests") in obs
    for rel in result.relationships:
        assert rel.target_module_id not in {"json", "pytest", "requests", "unittest"}
    ext_case = _case_id(PATH_TEST_AUTH_CALLS, "test_external_only")
    assert _rels(result, path=PATH_TEST_AUTH_CALLS, case_id=ext_case) == []
    assert not any(o.test_case_id == ext_case for o in result.observations)


# 15. Dynamic imports and unsupported receivers --------------------------------


@pytest.mark.asyncio
async def test_dynamic_imports_and_unsupported_receivers(result) -> None:
    obs = [o for o in result.observations if o.test_file_path == PATH_TEST_DYNAMIC]
    by_case = {(o.kind, o.test_case_id) for o in obs}
    assert (O.DYNAMIC_IMPORT, _case_id(PATH_TEST_DYNAMIC, "test_dynamic_import")) in by_case
    assert (O.DYNAMIC_REFERENCE, _case_id(PATH_TEST_DYNAMIC, "test_getattr_call")) in by_case
    assert (
        O.UNSUPPORTED_RECEIVER,
        _case_id(PATH_TEST_DYNAMIC, "test_unknown_receiver"),
    ) in by_case
    # Dynamic import site is reported once, not again as a dynamic reference.
    dyn_case = _case_id(PATH_TEST_DYNAMIC, "test_dynamic_import")
    assert sum(1 for o in obs if o.test_case_id == dyn_case) == 1
    assert _targets(_rels(result, path=PATH_TEST_DYNAMIC)) == {
        ("imports_module", "shopcore.services.auth")
    }
    unittest_obs = [
        o for o in result.observations
        if o.test_file_path == PATH_TEST_BILLING_UNITTEST
        and o.kind == O.UNSUPPORTED_RECEIVER
    ]
    assert [o.name for o in unittest_obs] == ["total"]


# 16. No production references -------------------------------------------------


@pytest.mark.asyncio
async def test_test_file_with_no_production_references(result) -> None:
    assert _rels(result, path=PATH_TEST_NO_PRODUCTION) == []
    assert not any(o.test_file_path == PATH_TEST_NO_PRODUCTION for o in result.observations)


# 17. File-level observations not attributable to one test --------------------


@pytest.mark.asyncio
async def test_file_level_relationships_are_not_attributed_to_tests(result) -> None:
    file_rels = _rels(result, path=PATH_TEST_AUTH_CALLS, scope=TestRelationshipScope.FILE)
    assert file_rels
    assert all(r.test_case_id is None and r.test_file_id for r in file_rels)
    # unittest setUp is class-level context, not attributed to each test method.
    class_id = _case_id(PATH_TEST_BILLING_UNITTEST, "InvoiceTests", kind="class")
    (cls_rel,) = _rels(
        result, path=PATH_TEST_BILLING_UNITTEST, scope=TestRelationshipScope.TEST_CLASS
    )
    assert cls_rel.test_case_id == class_id
    assert cls_rel.relationship_type == T.INSTANTIATES_CLASS
    total_case = _case_id(PATH_TEST_BILLING_UNITTEST, "InvoiceTests.test_total", kind="method")
    assert _rels(result, path=PATH_TEST_BILLING_UNITTEST, case_id=total_case) == []


# 18. Duplicate relationships with multiple evidence ---------------------------


@pytest.mark.asyncio
async def test_duplicate_relationships_merge_evidence(result) -> None:
    case = _case_id(PATH_TEST_AUTH_CALLS, "test_duplicate_calls")
    (call,) = _rels(result, path=PATH_TEST_AUTH_CALLS, case_id=case)
    assert call.target_symbol_name == "login"
    assert len(call.evidence) == 2
    assert [e.start_line for e in call.evidence] == sorted(e.start_line for e in call.evidence)
    assert len({e.evidence_id for e in call.evidence}) == 2


# 19. Deterministic identifiers and ordering ----------------------------------


@pytest.mark.asyncio
async def test_deterministic_identifiers_and_ordering() -> None:
    a = await _analyze()
    b = await _analyze()
    assert a.analysis_id == b.analysis_id
    assert [r.relationship_id for r in a.relationships] == [
        r.relationship_id for r in b.relationships
    ]
    assert [o.observation_id for o in a.observations] == [
        o.observation_id for o in b.observations
    ]
    assert len({r.relationship_id for r in a.relationships}) == len(a.relationships)
    paths = [r.test_file_path for r in a.relationships]
    assert paths == sorted(paths)


# 20. Missing / incomplete production module index -----------------------------


@pytest.mark.asyncio
async def test_incomplete_production_module_index() -> None:
    result = await _analyze(revision=TEST_RELATIONSHIP_INCOMPLETE_REVISION)
    assert result.status == TestRelationshipAnalysisStatus.PARTIAL
    assert any("shopcore/services/legacy.py" in lim for lim in result.limitations)
    obs = {
        (o.kind, o.module_name)
        for o in result.observations
        if o.test_file_path == PATH_TEST_LEGACY
    }
    assert (O.UNRESOLVED_IMPORT, "shopcore.services.payments") in obs
    assert (O.UNRESOLVED_IMPORTED_NAME, "shopcore.services.legacy") in obs
    assert not any(
        r.test_file_path == PATH_TEST_LEGACY and r.target_symbol_id
        for r in result.relationships
    )


@pytest.mark.asyncio
async def test_missing_extraction_for_test_file_is_partial() -> None:
    providers = create_mock_providers()
    discovery = await providers.test_discovery.discover_tests(
        TestDiscoveryRequest(repository_id=REPO, revision=REV)
    )
    extraction = await DependencyExtractionService(providers.repository_snapshot).extract(
        repository_id=REPO, revision=REV
    )
    trimmed = extraction.model_copy(
        update={
            "analyzed_files": [
                p for p in extraction.analyzed_files if p != PATH_TEST_AUTH_CALLS
            ]
        }
    )
    out = build_test_code_relationships(discovery=discovery, extraction=trimmed)
    assert out.status == TestRelationshipAnalysisStatus.PARTIAL
    assert out.coverage.test_files_without_extraction == 1
    assert not any(r.test_file_path == PATH_TEST_AUTH_CALLS for r in out.relationships)


@pytest.mark.asyncio
async def test_failed_and_empty_inputs() -> None:
    failed = await create_test_relationship_service().analyze_relationships(
        TestRelationshipAnalysisRequest(repository_id="github:repository:nope", revision=REV)
    )
    assert failed.status == TestRelationshipAnalysisStatus.FAILED
    assert failed.limitations
    empty = await _analyze(test_paths=["shopcore/utils.py"])
    assert empty.status == TestRelationshipAnalysisStatus.EMPTY
    assert empty.relationships == [] and empty.observations == []


# 21. pytest and unittest discovered cases -------------------------------------


@pytest.mark.asyncio
async def test_pytest_and_unittest_cases(result) -> None:
    unit_case = _case_id(
        PATH_TEST_BILLING_UNITTEST, "InvoiceTests.test_compute_total", kind="method"
    )
    assert _targets(_rels(result, path=PATH_TEST_BILLING_UNITTEST, case_id=unit_case)) == {
        ("calls_function", "compute_total")
    }
    pytest_case = _case_id(PATH_TEST_AUTH_CALLS, "test_login_direct")
    assert _rels(result, path=PATH_TEST_AUTH_CALLS, case_id=pytest_case)
    assert result.status == TestRelationshipAnalysisStatus.COMPLETE
    assert result.schema_version == "5.6.3"
    assert result.coverage.test_cases_with_relationships >= 2


# 22. No repository code execution --------------------------------------------


@pytest.mark.asyncio
async def test_no_repository_code_execution() -> None:
    with (
        patch("builtins.exec", side_effect=AssertionError("exec forbidden")),
        patch("builtins.eval", side_effect=AssertionError("eval forbidden")),
        patch(
            "importlib.import_module",
            side_effect=AssertionError("import_module forbidden"),
        ),
    ):
        result = await _analyze()
    assert result.relationships
    for name in (
        "shopcore",
        "shopcore.services.auth",
        "tests.unit.test_auth_calls",
        "tests.helpers",
    ):
        assert name not in sys.modules


# Supporting contracts ---------------------------------------------------------


def test_test_support_path_classification() -> None:
    assert is_test_support_path("tests/helpers.py")
    assert is_test_support_path("conftest.py")
    assert is_test_support_path("shopcore/services/test_auth_inline.py")
    assert not is_test_support_path("shopcore/services/auth.py")
    assert not is_test_support_path("shopcore/contest.py")


def test_relationship_scope_validation() -> None:
    with pytest.raises(ValueError):
        TestCodeRelationship(
            relationship_id="rel:file-with-case",
            test_case_id="tc:1",
            test_file_id="tf:1",
            scope=TestRelationshipScope.FILE,
            relationship_type=T.IMPORTS_MODULE,
            strength=TestRelationshipStrength.STRONG,
            resolution_status=TestRelationshipResolutionStatus.RESOLVED,
            explanation="file scope cannot name a test case",
        )
    with pytest.raises(ValueError):
        TestCodeRelationship(
            relationship_id="rel:case-without-id",
            scope=TestRelationshipScope.TEST_CASE,
            relationship_type=T.CALLS_FUNCTION,
            strength=TestRelationshipStrength.STRONG,
            resolution_status=TestRelationshipResolutionStatus.RESOLVED,
            explanation="test scope requires a test case",
        )


@pytest.mark.asyncio
async def test_service_protocol_and_di_integration() -> None:
    providers = create_mock_providers()
    discovery_provider = get_test_discovery_provider(providers, providers.repository_snapshot)
    discovery_service = get_test_discovery_service(
        providers.repository_snapshot, discovery_provider
    )
    service = get_test_relationship_service(
        providers.repository_snapshot,
        discovery_service,
        DependencyExtractionService(providers.repository_snapshot),
    )
    assert isinstance(service, TestRelationshipAnalysisService)
    assert isinstance(service, TestRelationshipAnalyzer)
    out = await service.analyze_relationships(
        TestRelationshipAnalysisRequest(
            repository_id=REPO, revision=REV, test_paths=[PATH_TEST_INLINE_RELATIVE]
        )
    )
    assert out.status == TestRelationshipAnalysisStatus.COMPLETE
    assert {r.test_file_path for r in out.relationships} == {PATH_TEST_INLINE_RELATIVE}
