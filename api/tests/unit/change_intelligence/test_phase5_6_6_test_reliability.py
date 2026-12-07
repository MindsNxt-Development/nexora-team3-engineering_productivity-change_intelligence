"""Phase 5.6.6 static coverage, confidence, and reliability assessment."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from app.change_intelligence.analysis.test_reliability import assess_test_reliability
from app.change_intelligence.api.dependencies import create_test_reliability_service
from app.change_intelligence.providers.mock_test_reliability_fixtures import (
    BASE,
    HEAD,
    REPO,
    change_summary,
    code_relationship,
    complete_discovery,
    complete_relationships,
    discovery_result,
    empty_stack,
    mapping,
    mapping_result,
    observation,
    recommendation,
    recommendation_result,
    relationship_result,
    test_case as make_test_case,
    test_file as make_test_file,
)
from app.change_intelligence.schemas.test_impact import TestImpactMappingStatus, TestImpactType
from app.change_intelligence.schemas.test_prioritization import (
    TestPrioritizationStatus,
    TestPriorityLabel,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestCodeRelationshipType,
    TestDiscoveryStatus,
    TestFileDiscoveryStatus,
    TestFramework,
    TestRecommendationConfidence,
    TestRecommendationPriority,
    TestRelationshipAnalysisStatus,
    TestRelationshipCoverage,
    TestRelationshipObservationKind,
    TestRelationshipScope,
)
from app.change_intelligence.schemas.test_reliability import (
    RecommendationEvidenceQuality,
    RecommendationReliabilityStatus,
    StaticCompletenessStatus,
    TestReliabilityAssessmentRequest,
    TestReliabilityAssessor,
)
from app.change_intelligence.services.test_reliability import (
    TestReliabilityAssessmentService,
)

NOW = datetime(2026, 12, 5, tzinfo=UTC)


def _assess(**kwargs):
    defaults = {
        "repository_id": REPO,
        "base_revision": BASE,
        "head_revision": HEAD,
        "analyzed_at": NOW,
    }
    defaults.update(kwargs)
    return assess_test_reliability(**defaults)


def _high(**overrides):
    payload = {
        "discovery": complete_discovery(),
        "relationships": complete_relationships(),
        "impact_mapping": mapping_result([mapping()]),
        "recommendations": recommendation_result([recommendation()]),
        "change_summary": change_summary(),
    }
    payload.update(overrides)
    return _assess(**payload)


def test_complete_partial_failed_and_empty_discovery() -> None:
    complete = _high()
    partial = _assess(
        discovery=discovery_result(
            status=TestDiscoveryStatus.PARTIAL,
            files=[make_test_file(), make_test_file("tests/test_bad.py", status=TestFileDiscoveryStatus.PARSE_FAILED)],
            cases=[make_test_case()],
            parse_failed_paths=["tests/test_bad.py"],
        )
    )
    failed = _assess(
        discovery=discovery_result(
            status=TestDiscoveryStatus.FAILED,
            limitations=["discovery failed"],
        )
    )
    empty = _assess(discovery=discovery_result(status=TestDiscoveryStatus.EMPTY))
    assert complete.discovery.status == StaticCompletenessStatus.COMPLETE
    assert complete.discovery.test_cases_discovered == 1
    assert partial.discovery.status == StaticCompletenessStatus.PARTIAL
    assert failed.discovery.status == StaticCompletenessStatus.FAILED
    assert empty.discovery.status == StaticCompletenessStatus.EMPTY
    assert "Empty but complete discovery" in empty.discovery.explanation
    assert failed.status == RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE


def test_unsupported_truncated_parse_and_framework_gaps() -> None:
    unsupported = _assess(
        discovery=discovery_result(
            status=TestDiscoveryStatus.PARTIAL,
            files=[
                make_test_file(
                    "tests/test_other.py",
                    status=TestFileDiscoveryStatus.UNSUPPORTED,
                    framework=TestFramework.UNSUPPORTED,
                )
            ],
            unsupported_paths=["tests/test_other.py"],
        )
    )
    truncated = _assess(
        discovery=discovery_result(
            status=TestDiscoveryStatus.PARTIAL,
            files=[
                make_test_file(
                    "tests/test_truncated.py",
                    status=TestFileDiscoveryStatus.UNSUPPORTED,
                    limitations=["truncated source"],
                )
            ],
        )
    )
    parsed = _assess(
        discovery=discovery_result(
            status=TestDiscoveryStatus.PARTIAL,
            files=[make_test_file("tests/test_bad.py", status=TestFileDiscoveryStatus.PARSE_FAILED)],
            parse_failed_paths=["tests/test_bad.py"],
        )
    )
    assert unsupported.discovery.unsupported_paths == ["tests/test_other.py"]
    assert unsupported.discovery.unsupported_framework_paths == ["tests/test_other.py"]
    assert truncated.discovery.truncated_paths == ["tests/test_truncated.py"]
    assert "tests/test_truncated.py" not in truncated.discovery.unsupported_paths
    assert parsed.discovery.parse_failed_paths == ["tests/test_bad.py"]
    assert parsed.discovery.parse_failures == 1


def test_relationship_gaps_stay_distinct() -> None:
    complete = _high()
    unresolved = _assess(
        relationships=relationship_result(
            status=TestRelationshipAnalysisStatus.PARTIAL,
            observations=[
                observation(TestRelationshipObservationKind.UNRESOLVED_REFERENCE)
            ],
        )
    )
    ambiguous = _assess(
        relationships=relationship_result(
            status=TestRelationshipAnalysisStatus.PARTIAL,
            observations=[
                observation(
                    TestRelationshipObservationKind.AMBIGUOUS_REFERENCE,
                    observation_id="obs:ambiguous",
                )
            ],
        )
    )
    dynamic = _assess(
        relationships=relationship_result(
            status=TestRelationshipAnalysisStatus.PARTIAL,
            observations=[
                observation(
                    TestRelationshipObservationKind.DYNAMIC_REFERENCE,
                    observation_id="obs:dynamic",
                )
            ],
        )
    )
    none_found = _assess(
        relationships=relationship_result(
            status=TestRelationshipAnalysisStatus.COMPLETE,
            coverage=TestRelationshipCoverage(
                test_cases_considered=1,
                test_cases_with_relationships=0,
                test_cases_without_relationships=1,
            ),
        )
    )
    scoped = _assess(
        relationships=relationship_result(
            status=TestRelationshipAnalysisStatus.PARTIAL,
            observations=[
                observation(
                    TestRelationshipObservationKind.UNRESOLVED_IMPORT,
                    observation_id="obs:file",
                    scope=TestRelationshipScope.FILE,
                ),
                observation(
                    TestRelationshipObservationKind.AMBIGUOUS_IMPORT,
                    observation_id="obs:class",
                    scope=TestRelationshipScope.TEST_CLASS,
                    case_id="tc:class",
                ),
            ],
        )
    )
    assert complete.relationships.status == StaticCompletenessStatus.COMPLETE
    assert complete.relationships.analysis_performed is True
    assert unresolved.relationships.unresolved_observations == 1
    assert "Relationship unresolved" in unresolved.relationships.explanation
    assert ambiguous.ambiguous_observations[0].observation_id == "obs:ambiguous"
    assert "Relationship ambiguous" in ambiguous.relationships.explanation
    assert dynamic.relationships.dynamic_observations == 1
    assert "Unsupported dynamic" in dynamic.relationships.explanation
    assert none_found.relationships.test_cases_without_relationships == 1
    assert "does not prove" in none_found.relationships.explanation
    assert scoped.relationships.file_level_observations == 1
    assert scoped.relationships.class_level_observations == 1


def test_impact_mapping_complete_partial_and_missing_paths() -> None:
    complete = _high()
    partial = _high(
        impact_mapping=mapping_result([mapping()], status=TestImpactMappingStatus.PARTIAL)
    )
    missing = _high(
        impact_mapping=mapping_result(
            [mapping()],
            status=TestImpactMappingStatus.PARTIAL,
            missing_paths=2,
        )
    )
    assert complete.impact_mapping.status == StaticCompletenessStatus.COMPLETE
    assert complete.impact_mapping.direct_mappings == 1
    assert partial.impact_mapping.status == StaticCompletenessStatus.PARTIAL
    assert partial.status == RecommendationReliabilityStatus.LOW
    assert missing.impact_mapping.missing_dependency_paths == 2
    assert missing.status != RecommendationReliabilityStatus.HIGH


def test_unmapped_files_and_symbols_are_not_called_untested() -> None:
    result = _high(
        change_summary=change_summary(
            files=["shopcore/auth.py", "shopcore/billing.py"],
            symbols=[
                ("sym:login", "login", "shopcore/auth.py"),
                ("sym:logout", "logout", "shopcore/billing.py"),
            ],
        )
    )
    kinds = {(item.target_kind, item.path, item.symbol_name) for item in result.unmapped_changed_targets}
    assert ("file", "shopcore/billing.py", None) in kinds
    assert ("symbol", "shopcore/billing.py", "logout") in kinds
    assert all("does not mean the target has no tests" in item.explanation for item in result.unmapped_changed_targets)
    assert result.status == RecommendationReliabilityStatus.MEDIUM


def test_recommendation_confidence_preserves_score_and_priority() -> None:
    original = recommendation()
    before = original.model_dump()
    direct = _high(recommendations=recommendation_result([original]))
    transitive = _high(
        recommendations=recommendation_result(
            [
                recommendation(
                    recommendation_id="testrec:transitive",
                    score=45,
                    priority=TestRecommendationPriority.P1,
                    label=TestPriorityLabel.HIGH,
                    confidence=TestRecommendationConfidence.MEDIUM,
                    impact_type=TestImpactType.TRANSITIVE,
                )
            ]
        ),
        impact_mapping=mapping_result(
            [mapping(impact_type=TestImpactType.TRANSITIVE, confidence=TestRecommendationConfidence.MEDIUM)]
        ),
    )
    weak = _high(
        recommendations=recommendation_result(
            [
                recommendation(
                    recommendation_id="testrec:weak",
                    score=25,
                    priority=TestRecommendationPriority.P3,
                    label=TestPriorityLabel.LOW,
                    confidence=TestRecommendationConfidence.LOW,
                )
            ]
        )
    )
    assessed = direct.recommendation_assessments[0]
    assert original.model_dump() == before
    assert assessed.score == 100
    assert assessed.priority == TestRecommendationPriority.P0
    assert assessed.confidence == TestRecommendationConfidence.HIGH
    assert assessed.evidence_quality == RecommendationEvidenceQuality.DIRECT_SYMBOL
    transitive_item = transitive.recommendation_assessments[0]
    assert transitive_item.score == 45
    assert transitive_item.priority == TestRecommendationPriority.P1
    assert transitive_item.confidence == TestRecommendationConfidence.MEDIUM
    assert transitive_item.evidence_quality == RecommendationEvidenceQuality.TRANSITIVE
    assert transitive.status == RecommendationReliabilityStatus.MEDIUM
    weak_item = weak.recommendation_assessments[0]
    assert weak_item.score == 25
    assert weak_item.priority == TestRecommendationPriority.P3
    assert weak_item.evidence_quality == RecommendationEvidenceQuality.WEAK
    assert weak.status == RecommendationReliabilityStatus.LOW


def test_upstream_gaps_are_attached_to_recommendations() -> None:
    partial = _high(
        discovery=discovery_result(
            status=TestDiscoveryStatus.PARTIAL,
            files=[make_test_file()],
            cases=[make_test_case()],
        ),
        recommendations=recommendation_result(
            [recommendation()],
            status=TestPrioritizationStatus.PARTIAL,
        ),
    )
    unresolved = _high(
        relationships=relationship_result(
            status=TestRelationshipAnalysisStatus.PARTIAL,
            relationships=[code_relationship()],
            observations=[
                observation(TestRelationshipObservationKind.UNRESOLVED_REFERENCE)
            ],
            coverage=TestRelationshipCoverage(
                test_cases_considered=1,
                test_cases_with_relationships=1,
                test_cases_without_relationships=0,
                unresolved_observations=1,
            ),
        )
    )
    assert "partial test discovery" in partial.recommendation_assessments[0].explanation or any(
        "partial test discovery" in item for item in partial.recommendation_assessments[0].limitations
    )
    assert partial.recommendation_assessments[0].confidence == TestRecommendationConfidence.HIGH
    assert partial.status == RecommendationReliabilityStatus.LOW
    assert unresolved.recommendation_assessments[0].relevant_observation_ids == ["obs:1"]


def test_empty_results_and_overall_reliability_levels() -> None:
    high = _high()
    medium = _high(
        recommendations=recommendation_result(
            [
                recommendation(
                    score=45,
                    priority=TestRecommendationPriority.P1,
                    label=TestPriorityLabel.HIGH,
                    confidence=TestRecommendationConfidence.MEDIUM,
                    impact_type=TestImpactType.TRANSITIVE,
                )
            ]
        )
    )
    low = _high(
        discovery=discovery_result(
            status=TestDiscoveryStatus.PARTIAL,
            files=[make_test_file()],
            cases=[make_test_case()],
        )
    )
    missing = _assess()
    empty = _assess(**empty_stack())
    incomplete_empty = _assess(
        discovery=discovery_result(status=TestDiscoveryStatus.PARTIAL, files=[make_test_file()], cases=[make_test_case()]),
        relationships=relationship_result(status=TestRelationshipAnalysisStatus.PARTIAL),
        impact_mapping=mapping_result(status=TestImpactMappingStatus.PARTIAL),
        recommendations=recommendation_result(status=TestPrioritizationStatus.PARTIAL),
    )
    assert high.status == RecommendationReliabilityStatus.HIGH
    assert medium.status == RecommendationReliabilityStatus.MEDIUM
    assert low.status == RecommendationReliabilityStatus.LOW
    assert low.recommendation_assessments[0].confidence == TestRecommendationConfidence.HIGH
    assert missing.status == RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE
    assert missing.discovery.status == StaticCompletenessStatus.NOT_PERFORMED
    assert empty.status == RecommendationReliabilityStatus.MEDIUM
    assert empty.status != RecommendationReliabilityStatus.HIGH
    assert "does not receive high reliability" in empty.explanation
    assert incomplete_empty.status == RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE
    assert "incomplete or missing upstream" in incomplete_empty.explanation
    assert empty.discovery.status == StaticCompletenessStatus.EMPTY


def test_stable_identity_order_and_repeatability() -> None:
    first_rec = recommendation(recommendation_id="testrec:b")
    second_rec = recommendation(recommendation_id="testrec:a", evidence_ids=("ev:a", "ev:a"))
    payload = {
        "discovery": complete_discovery(),
        "relationships": complete_relationships(),
        "impact_mapping": mapping_result([mapping()]),
        "recommendations": recommendation_result([first_rec, second_rec]),
        "change_summary": change_summary(),
    }
    first = _assess(**payload)
    second = _assess(**payload)
    assert first.model_dump() == second.model_dump()
    assert first.result_id.startswith("testrel:")
    assert [item.recommendation_id for item in first.recommendation_assessments] == [
        "testrec:a",
        "testrec:b",
    ]
    assert first.recommendation_assessments[0].distinct_evidence_sites == 1
    assert first.recommendation_assessments[0].score == 100
    assert first.evidence[0].evidence_id
    assert first.repository_id == REPO
    assert first.base_revision == BASE
    assert first.revision == HEAD
    assert first.schema_version == "5.6.6"


def test_identity_mismatch_is_insufficient_evidence() -> None:
    result = _high(
        discovery=discovery_result(
            files=[make_test_file(repository_id="other:repo")],
            cases=[make_test_case(repository_id="other:repo")],
            repository_id="other:repo",
        )
    )
    assert result.status == RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE
    assert any("does not match" in item for item in result.limitations)


@pytest.mark.asyncio
async def test_service_reuses_results_and_does_not_execute() -> None:
    calls = {"recommend": 0}

    class _Prioritizer:
        async def recommend(self, request):
            calls["recommend"] += 1
            raise AssertionError("prioritizer should not run")

    service = TestReliabilityAssessmentService(_Prioritizer())  # type: ignore[arg-type]
    request = TestReliabilityAssessmentRequest(
        repository_id=REPO,
        base_revision=BASE,
        head_revision=HEAD,
        discovery=complete_discovery(),
        relationships=complete_relationships(),
        impact_mapping=mapping_result([mapping()]),
        recommendations=recommendation_result([recommendation()]),
        change_summary=change_summary(),
    )
    with (
        patch("builtins.exec", side_effect=AssertionError("exec")),
        patch("builtins.eval", side_effect=AssertionError("eval")),
        patch("pytest.main", side_effect=AssertionError("pytest")),
    ):
        result = await service.assess(request)
    assert calls["recommend"] == 0
    assert result.status == RecommendationReliabilityStatus.HIGH
    assert isinstance(service, TestReliabilityAssessor)


@pytest.mark.asyncio
async def test_service_prioritizes_only_when_recommendations_are_missing() -> None:
    class _Prioritizer:
        def __init__(self) -> None:
            self.calls = 0

        async def recommend(self, request):
            self.calls += 1
            assert request.mapping_result is not None
            return recommendation_result([recommendation()])

    prioritizer = _Prioritizer()
    service = TestReliabilityAssessmentService(prioritizer)  # type: ignore[arg-type]
    result = await service.assess(
        TestReliabilityAssessmentRequest(
            repository_id=REPO,
            base_revision=BASE,
            head_revision=HEAD,
            discovery=complete_discovery(),
            relationships=complete_relationships(),
            impact_mapping=mapping_result([mapping()]),
            change_summary=change_summary(),
        )
    )
    assert prioritizer.calls == 1
    assert result.recommendation_assessments[0].score == 100


def test_di_factory_builds_an_assessor() -> None:
    service = create_test_reliability_service()
    assert isinstance(service, TestReliabilityAssessor)


def test_module_import_evidence_quality_and_duplicate_observations() -> None:
    module_rec = recommendation(
        recommendation_id="testrec:module",
        score=60,
        priority=TestRecommendationPriority.P1,
        label=TestPriorityLabel.HIGH,
        confidence=TestRecommendationConfidence.MEDIUM,
        relationship_type=TestCodeRelationshipType.IMPORTS_MODULE,
    )
    result = _high(
        recommendations=recommendation_result([module_rec]),
        relationships=relationship_result(
            status=TestRelationshipAnalysisStatus.PARTIAL,
            observations=[
                observation(TestRelationshipObservationKind.UNRESOLVED_REFERENCE),
                observation(TestRelationshipObservationKind.UNRESOLVED_REFERENCE),
            ],
        ),
    )
    assert result.recommendation_assessments[0].evidence_quality == (
        RecommendationEvidenceQuality.DIRECT_MODULE
    )
    assert len(result.unresolved_observations) == 1
