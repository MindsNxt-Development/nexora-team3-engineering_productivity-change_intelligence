"""Phase 5.6.5 deterministic test recommendation and prioritization."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from app.change_intelligence.analysis.test_prioritization import (
    classify_priority,
    evidence_points,
    prioritize_tests,
)
from app.change_intelligence.api.dependencies import create_test_prioritization_service
from app.change_intelligence.providers.mock_test_prioritization_fixtures import (
    BASE,
    FIXED_AT,
    HEAD,
    REPO,
    mapping,
    mapping_result,
    observation,
)
from app.change_intelligence.schemas.test_impact import (
    TestImpactMappingStatus,
    TestImpactType,
)
from app.change_intelligence.schemas.test_prioritization import (
    TestPrioritizationRequest,
    TestPrioritizationStatus,
    TestRecommendationPrioritizer,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestCodeRelationshipType,
    TestDiscoveryStatus,
    TestRecommendationConfidence,
    TestRecommendationPriority,
    TestRelationshipAnalysisStatus,
    TestRelationshipObservationKind,
    TestRelationshipScope,
    TestRelationshipTargetKind,
)
from app.change_intelligence.services.test_prioritization import (
    TestPrioritizationService,
)

NOW = datetime(2026, 12, 5, 6, 0, tzinfo=UTC)


def _run(mappings, **result_kwargs):
    return prioritize_tests(
        mapping_result(mappings, **result_kwargs),
        analyzed_at=FIXED_AT,
    )


def _only(mappings, **result_kwargs):
    result = _run(mappings, **result_kwargs)
    assert len(result.recommendations) == 1
    return result.recommendations[0]


@pytest.mark.parametrize(
    ("relationship_type", "impact_type", "confidence", "target_kind", "points"),
    [
        (TestCodeRelationshipType.CALLS_FUNCTION, TestImpactType.DIRECT, TestRecommendationConfidence.HIGH, TestRelationshipTargetKind.FUNCTION, 100),
        (TestCodeRelationshipType.CALLS_METHOD, TestImpactType.DIRECT, TestRecommendationConfidence.HIGH, TestRelationshipTargetKind.METHOD, 100),
        (TestCodeRelationshipType.INSTANTIATES_CLASS, TestImpactType.DIRECT, TestRecommendationConfidence.HIGH, TestRelationshipTargetKind.CLASS, 100),
        (TestCodeRelationshipType.REFERENCES_SYMBOL, TestImpactType.DIRECT, TestRecommendationConfidence.MEDIUM, TestRelationshipTargetKind.FUNCTION, 75),
        (TestCodeRelationshipType.IMPORTS_SYMBOL, TestImpactType.DIRECT, TestRecommendationConfidence.MEDIUM, TestRelationshipTargetKind.FUNCTION, 65),
        (TestCodeRelationshipType.IMPORTS_MODULE, TestImpactType.DIRECT, TestRecommendationConfidence.MEDIUM, TestRelationshipTargetKind.MODULE, 60),
        (TestCodeRelationshipType.CALLS_FUNCTION, TestImpactType.TRANSITIVE, TestRecommendationConfidence.MEDIUM, TestRelationshipTargetKind.FUNCTION, 45),
        (TestCodeRelationshipType.CALLS_FUNCTION, TestImpactType.DIRECT, TestRecommendationConfidence.LOW, TestRelationshipTargetKind.FUNCTION, 25),
    ],
)
def test_evidence_points_match_the_approved_table(
    relationship_type, impact_type, confidence, target_kind, points
) -> None:
    item = mapping(
        relationship_type=relationship_type,
        impact_type=impact_type,
        confidence=confidence,
        target_kind=target_kind,
        symbol_id=None if target_kind == TestRelationshipTargetKind.MODULE else "sym:login",
    )
    assert evidence_points(item) == points
    recommended = _only([item])
    assert recommended.score == points
    assert "behavioural coverage" in recommended.explanation
    assert recommended.impact_type == impact_type


def test_priority_boundaries() -> None:
    direct_high = mapping()
    direct_medium_call = mapping(confidence=TestRecommendationConfidence.MEDIUM)
    reference = mapping(
        relationship_type=TestCodeRelationshipType.REFERENCES_SYMBOL,
        confidence=TestRecommendationConfidence.HIGH,
    )
    module_import = mapping(
        relationship_type=TestCodeRelationshipType.IMPORTS_MODULE,
        confidence=TestRecommendationConfidence.MEDIUM,
        target_kind=TestRelationshipTargetKind.MODULE,
        symbol_id=None,
    )
    strong_transitive = mapping(
        impact_type=TestImpactType.TRANSITIVE,
        confidence=TestRecommendationConfidence.MEDIUM,
    )
    indirect_transitive = mapping(
        relationship_type=TestCodeRelationshipType.IMPORTS_MODULE,
        impact_type=TestImpactType.TRANSITIVE,
        confidence=TestRecommendationConfidence.MEDIUM,
        target_kind=TestRelationshipTargetKind.MODULE,
        symbol_id=None,
    )
    weak = mapping(confidence=TestRecommendationConfidence.LOW)
    inferred = mapping(
        confidence=TestRecommendationConfidence.MEDIUM,
        limitations=["inferred receiver; static method target is uncertain"],
    )

    assert classify_priority(direct_high, 100)[0] == TestRecommendationPriority.P0
    assert classify_priority(reference, 75)[0] == TestRecommendationPriority.P1
    assert classify_priority(module_import, 60)[0] == TestRecommendationPriority.P1
    assert classify_priority(strong_transitive, 45)[0] == TestRecommendationPriority.P1
    assert classify_priority(direct_medium_call, 100)[0] == TestRecommendationPriority.P2
    assert classify_priority(indirect_transitive, 45)[0] == TestRecommendationPriority.P2
    assert classify_priority(weak, 25)[0] == TestRecommendationPriority.P3
    assert evidence_points(inferred) == 25
    assert classify_priority(inferred, 25)[0] == TestRecommendationPriority.P3

    labels = {
        TestRecommendationPriority.P0: "Critical",
        TestRecommendationPriority.P1: "High",
        TestRecommendationPriority.P2: "Medium",
        TestRecommendationPriority.P3: "Low",
    }
    for item, expected in (
        (direct_high, TestRecommendationPriority.P0),
        (module_import, TestRecommendationPriority.P1),
        (strong_transitive, TestRecommendationPriority.P1),
        (direct_medium_call, TestRecommendationPriority.P2),
        (indirect_transitive, TestRecommendationPriority.P2),
        (weak, TestRecommendationPriority.P3),
    ):
        recommended = _only([item])
        assert recommended.priority == expected
        assert recommended.priority_label.value == labels[expected]


def test_unresolved_and_ambiguous_observations_are_not_recommended() -> None:
    unresolved = observation(TestRelationshipObservationKind.UNRESOLVED_REFERENCE)
    ambiguous = observation(
        TestRelationshipObservationKind.AMBIGUOUS_REFERENCE,
        observation_id="obs:ambiguous",
    )
    result = _run(
        [],
        status=TestImpactMappingStatus.PARTIAL,
        observations=[unresolved, ambiguous],
        relationship_status=TestRelationshipAnalysisStatus.PARTIAL,
    )
    assert result.status == TestPrioritizationStatus.PARTIAL
    assert result.recommendations == []
    assert {item.observation_id for item in result.unranked_observations} == {
        "obs:1",
        "obs:ambiguous",
    }
    assert "not a conclusion that no tests are needed" in result.explanation


def test_none_confidence_and_unsupported_types_are_not_scored() -> None:
    unsupported = mapping(relationship_type=TestCodeRelationshipType.PATH_CONVENTION)
    unknown = mapping(
        mapping_id="map:none",
        relationship_id="rel:none",
        confidence=TestRecommendationConfidence.NONE,
        evidence_ids=("ev:none",),
    )
    assert evidence_points(unsupported) is None
    assert evidence_points(unknown) is None
    result = _run([unsupported, unknown])
    assert result.recommendations == []
    assert result.status == TestPrioritizationStatus.PARTIAL


def test_duplicate_evidence_does_not_inflate_score() -> None:
    first = mapping(evidence_ids=("ev:login",))
    second = mapping(
        mapping_id="map:login-dup",
        relationship_id="rel:login-dup",
        evidence_ids=("ev:login",),
    )
    recommended = _only([first, second])
    assert recommended.score == 100
    assert len(recommended.evidence) == 1
    assert set(recommended.mapping_ids) == {"map:login", "map:login-dup"}


def test_independent_evidence_preserves_sites_without_raising_priority() -> None:
    item = mapping(
        confidence=TestRecommendationConfidence.MEDIUM,
        evidence_ids=("ev:a", "ev:b"),
    )
    single = _only(
        [
            mapping(
                confidence=TestRecommendationConfidence.MEDIUM,
                evidence_ids=("ev:a",),
            )
        ]
    )
    doubled = _only([item])
    assert single.score == doubled.score == 100
    assert single.priority == doubled.priority == TestRecommendationPriority.P2
    assert doubled.confidence == TestRecommendationConfidence.HIGH
    assert len(doubled.evidence) == 2
    assert "priority stays P2" in doubled.explanation


def test_multiple_symbols_and_multiple_tests_stay_grouped_correctly() -> None:
    login = mapping(symbol_name="login", symbol_id="sym:login")
    logout = mapping(
        mapping_id="map:logout",
        relationship_id="rel:logout",
        symbol_name="logout",
        symbol_id="sym:logout",
        evidence_ids=("ev:logout",),
    )
    other_test = mapping(
        mapping_id="map:other",
        relationship_id="rel:other",
        test_case_id="tc:other",
        test_name="test_logout",
        test_qualname="test_logout",
        evidence_ids=("ev:other",),
    )
    result = _run([logout, login, other_test])
    grouped = [
        item
        for item in result.recommendations
        if item.test_case_id == "tc:login"
    ]
    assert len(grouped) == 1
    assert grouped[0].changed_symbols == ["login", "logout"]
    assert grouped[0].score == 100
    assert {item.test_case_id for item in result.recommendations} == {
        "tc:login",
        "tc:other",
    }


def test_scopes_and_impact_types_remain_separate() -> None:
    case = mapping()
    other_case = mapping(
        mapping_id="map:case-2",
        relationship_id="rel:case-2",
        test_case_id="tc:other",
        test_qualname="test_other",
        evidence_ids=("ev:case-2",),
    )
    class_scope = mapping(
        mapping_id="map:class",
        relationship_id="rel:class",
        scope=TestRelationshipScope.TEST_CLASS,
        test_case_id="tc:class",
        test_name="AuthTests",
        test_qualname="AuthTests",
        evidence_ids=("ev:class",),
    )
    file_scope = mapping(
        mapping_id="map:file",
        relationship_id="rel:file",
        scope=TestRelationshipScope.FILE,
        test_case_id=None,
        test_name=None,
        test_qualname=None,
        relationship_type=TestCodeRelationshipType.IMPORTS_MODULE,
        confidence=TestRecommendationConfidence.MEDIUM,
        target_kind=TestRelationshipTargetKind.MODULE,
        symbol_id=None,
        evidence_ids=("ev:file",),
    )
    transitive = mapping(
        mapping_id="map:transitive",
        relationship_id="rel:transitive",
        impact_type=TestImpactType.TRANSITIVE,
        confidence=TestRecommendationConfidence.MEDIUM,
        evidence_ids=("ev:transitive",),
    )
    result = _run([file_scope, transitive, class_scope, other_case, case])
    identities = {
        (item.scope, item.test_case_id, item.impact_type) for item in result.recommendations
    }
    assert identities == {
        (TestRelationshipScope.TEST_CASE, "tc:login", TestImpactType.DIRECT),
        (TestRelationshipScope.TEST_CASE, "tc:other", TestImpactType.DIRECT),
        (TestRelationshipScope.TEST_CLASS, "tc:class", TestImpactType.DIRECT),
        (TestRelationshipScope.FILE, None, TestImpactType.DIRECT),
        (TestRelationshipScope.TEST_CASE, "tc:login", TestImpactType.TRANSITIVE),
    }
    direct = next(
        item
        for item in result.recommendations
        if item.test_case_id == "tc:login" and item.impact_type == TestImpactType.DIRECT
    )
    transitive_item = next(
        item
        for item in result.recommendations
        if item.impact_type == TestImpactType.TRANSITIVE
    )
    assert direct.score == 100
    assert transitive_item.score == 45
    assert file_scope.scope == TestRelationshipScope.FILE


def test_categories_are_not_summed() -> None:
    call = mapping()
    imported = mapping(
        mapping_id="map:import",
        relationship_id="rel:import",
        relationship_type=TestCodeRelationshipType.IMPORTS_SYMBOL,
        confidence=TestRecommendationConfidence.MEDIUM,
        evidence_ids=("ev:import",),
    )
    recommended = _only([call, imported])
    assert recommended.score == 100
    assert set(recommended.relationship_types) == {
        TestCodeRelationshipType.CALLS_FUNCTION,
        TestCodeRelationshipType.IMPORTS_SYMBOL,
    }
    assert sum(component.points for component in recommended.score_components) == 165
    assert recommended.score != 165


def test_mixed_confidence_uses_the_conservative_priority() -> None:
    high = mapping(evidence_ids=("ev:high",))
    medium = mapping(
        mapping_id="map:medium",
        relationship_id="rel:medium",
        confidence=TestRecommendationConfidence.MEDIUM,
        evidence_ids=("ev:medium",),
    )
    recommended = _only([high, medium])
    assert recommended.score == 100
    assert recommended.priority == TestRecommendationPriority.P2
    assert recommended.priority_explanation.startswith("P2")


def test_missing_partial_and_incomplete_inputs_are_not_empty_success() -> None:
    missing_discovery = _run(
        [],
        status=TestImpactMappingStatus.PARTIAL,
        discovery_status=None,
        relationship_status=TestRelationshipAnalysisStatus.COMPLETE,
    )
    partial_discovery = _run(
        [mapping()],
        status=TestImpactMappingStatus.PARTIAL,
        discovery_status=TestDiscoveryStatus.PARTIAL,
    )
    missing_relationships = _run(
        [],
        status=TestImpactMappingStatus.PARTIAL,
        relationship_status=None,
    )
    incomplete_mapping = _run(
        [mapping()],
        status=TestImpactMappingStatus.PARTIAL,
    )
    failed = prioritize_tests(
        mapping_result([], status=TestImpactMappingStatus.FAILED),
        analyzed_at=FIXED_AT,
    )
    false_empty = _run(
        [],
        status=TestImpactMappingStatus.EMPTY,
        discovery_status=TestDiscoveryStatus.EMPTY,
        relationship_status=TestRelationshipAnalysisStatus.EMPTY,
    )
    assert missing_discovery.status == TestPrioritizationStatus.PARTIAL
    assert partial_discovery.status == TestPrioritizationStatus.PARTIAL
    assert partial_discovery.recommendations
    assert partial_discovery.coverage.discovery_status == TestDiscoveryStatus.PARTIAL
    assert missing_relationships.status == TestPrioritizationStatus.PARTIAL
    assert incomplete_mapping.status == TestPrioritizationStatus.PARTIAL
    assert incomplete_mapping.recommendations[0].score == 100
    assert failed.status == TestPrioritizationStatus.FAILED
    assert false_empty.status == TestPrioritizationStatus.PARTIAL
    for result in (
        missing_discovery,
        missing_relationships,
        false_empty,
    ):
        assert result.status != TestPrioritizationStatus.EMPTY
        assert "no tests are needed" in result.explanation


def test_empty_complete_result_is_explicit() -> None:
    result = _run(
        [],
        status=TestImpactMappingStatus.EMPTY,
        discovery_status=TestDiscoveryStatus.COMPLETE,
        relationship_status=TestRelationshipAnalysisStatus.COMPLETE,
    )
    assert result.status == TestPrioritizationStatus.EMPTY
    assert result.recommendations == []
    assert "does not mean no tests are needed" in result.explanation
    assert result.schema_version == "5.6.5"


def test_stable_identifiers_ordering_and_repeatability() -> None:
    low_score = mapping(
        mapping_id="map:ref",
        relationship_id="rel:ref",
        relationship_type=TestCodeRelationshipType.REFERENCES_SYMBOL,
        confidence=TestRecommendationConfidence.HIGH,
        test_file_path="tests/test_zeta.py",
        test_qualname="test_zeta",
        test_case_id="tc:zeta",
        evidence_ids=("ev:zeta",),
    )
    high_score = mapping(
        test_file_path="tests/test_alpha.py",
        test_qualname="test_alpha",
        test_case_id="tc:alpha",
        evidence_ids=("ev:alpha",),
    )
    same_score_later = mapping(
        mapping_id="map:beta",
        relationship_id="rel:beta",
        test_file_path="tests/test_beta.py",
        test_qualname="test_beta",
        test_case_id="tc:beta",
        evidence_ids=("ev:beta",),
    )
    first = _run([low_score, same_score_later, high_score])
    second = prioritize_tests(
        mapping_result([high_score, low_score, same_score_later], result_id="impact:prioritization"),
        analyzed_at=FIXED_AT,
    )
    assert [item.priority for item in first.recommendations] == [
        TestRecommendationPriority.P0,
        TestRecommendationPriority.P0,
        TestRecommendationPriority.P1,
    ]
    assert [item.test_file_path for item in first.recommendations[:2]] == [
        "tests/test_alpha.py",
        "tests/test_beta.py",
    ]
    assert first.model_dump() == second.model_dump()
    assert first.recommendations[0].recommendation_id.startswith("testrec:")
    assert first.result_id.startswith("testpri:")


def test_evidence_and_provenance_are_preserved() -> None:
    recommended = _only([mapping()])
    assert recommended.repository_id == REPO
    assert recommended.base_revision == BASE
    assert recommended.revision == HEAD
    assert recommended.relationship_ids == ["rel:login"]
    assert recommended.mapping_ids == ["map:login"]
    assert recommended.changed_paths == ["shopcore/auth.py"]
    assert recommended.changed_symbols == ["login"]
    assert recommended.evidence[0].evidence_id == "ev:login"
    assert recommended.evidence[0].file_path == "tests/test_auth.py"
    assert "login" in recommended.explanation
    assert "direct" in recommended.explanation
    assert "100" in recommended.score_explanation
    assert recommended.priority_explanation.startswith("P0")


def test_missing_mapping_and_identity_mismatch_fail() -> None:
    missing = prioritize_tests(None, analyzed_at=FIXED_AT)
    mismatched = prioritize_tests(
        mapping_result([mapping()]),
        expected_repository_id="other:repo",
        analyzed_at=FIXED_AT,
    )
    assert missing.status == TestPrioritizationStatus.FAILED
    assert mismatched.status == TestPrioritizationStatus.FAILED


@pytest.mark.asyncio
async def test_service_reuses_supplied_mapping_and_does_not_execute() -> None:
    calls = {"map": 0}

    class _Mapping:
        async def map_test_impact(self, request):
            calls["map"] += 1
            raise AssertionError("mapping should not run")

    service = TestPrioritizationService(_Mapping())  # type: ignore[arg-type]
    supplied = mapping_result([mapping()])
    request = TestPrioritizationRequest(
        repository_id=REPO,
        base_revision=BASE,
        head_revision=HEAD,
        mapping_result=supplied,
    )
    with (
        patch("builtins.exec", side_effect=AssertionError("exec")),
        patch("builtins.eval", side_effect=AssertionError("eval")),
        patch("pytest.main", side_effect=AssertionError("pytest")),
    ):
        result = await service.recommend(request)
    assert calls["map"] == 0
    assert result.recommendations[0].score == 100
    assert isinstance(service, TestRecommendationPrioritizer)


@pytest.mark.asyncio
async def test_service_maps_only_when_no_result_is_supplied() -> None:
    class _Mapping:
        def __init__(self) -> None:
            self.calls = 0

        async def map_test_impact(self, request):
            self.calls += 1
            return mapping_result([mapping()])

    mapping_service = _Mapping()
    service = TestPrioritizationService(mapping_service)  # type: ignore[arg-type]
    result = await service.recommend(
        TestPrioritizationRequest(
            repository_id=REPO,
            base_revision=BASE,
            head_revision=HEAD,
        )
    )
    assert mapping_service.calls == 1
    assert result.status == TestPrioritizationStatus.COMPLETE


def test_di_factory_builds_a_prioritizer() -> None:
    service = create_test_prioritization_service()
    assert isinstance(service, TestRecommendationPrioritizer)


def test_inventory_and_missing_paths_remain_visible() -> None:
    result = _run(
        [mapping()],
        status=TestImpactMappingStatus.PARTIAL,
        inventory_incomplete=True,
        traversal_incomplete=True,
        missing_paths=2,
    )
    assert result.status == TestPrioritizationStatus.PARTIAL
    assert result.coverage.repository_inventory_incomplete is True
    assert result.coverage.traversal_incomplete is True
    assert result.coverage.missing_dependency_paths == 2
    assert any("inventory" in item.lower() for item in result.limitations)
