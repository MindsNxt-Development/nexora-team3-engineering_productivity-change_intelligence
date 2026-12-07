"""Phase 5.6.7 end-to-end validation of the existing test recommendation pipeline."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app.change_intelligence.api.dependencies import create_test_pipeline_service
from app.change_intelligence.providers.mock_test_pipeline_fixtures import (
    TEST_PIPELINE_BASE_REVISION,
    TEST_PIPELINE_EMPTY_REVISION,
    TEST_PIPELINE_HEAD_REVISION,
    TEST_PIPELINE_PARTIAL_REVISION,
    TEST_PIPELINE_REPOSITORY_ID,
    TEST_PIPELINE_TRUNCATED_REVISION,
)
from app.change_intelligence.schemas.test_impact import (
    TestImpactMappingStatus,
    TestImpactType,
)
from app.change_intelligence.schemas.test_pipeline import (
    TestPipelineStatus,
    TestRecommendationPipeline,
    TestRecommendationPipelineRequest,
)
from app.change_intelligence.schemas.test_prioritization import TestPrioritizationStatus
from app.change_intelligence.schemas.test_recommendation import (
    TestCodeRelationshipType,
    TestDiscoveryResult,
    TestDiscoveryStatus,
    TestRecommendationPriority,
    TestRelationshipAnalysisStatus,
    TestRelationshipObservationKind,
    TestRelationshipScope,
)
from app.change_intelligence.schemas.test_reliability import (
    RecommendationReliabilityStatus,
)

REPO = TEST_PIPELINE_REPOSITORY_ID
BASE = TEST_PIPELINE_BASE_REVISION
HEAD = TEST_PIPELINE_HEAD_REVISION


def _ids(result):
    recommendations = result.recommendations.recommendations if result.recommendations else []
    observations = result.relationships.observations if result.relationships else []
    return {
        "pipeline": result.result_id,
        "discovery": result.discovery.discovery_id if result.discovery else None,
        "relationships": result.relationships.analysis_id if result.relationships else None,
        "mapping": result.impact_mapping.result_id if result.impact_mapping else None,
        "recommendations": [item.recommendation_id for item in recommendations],
        "observations": [item.observation_id for item in observations],
        "reliability": result.reliability.result_id if result.reliability else None,
    }


async def _run(service=None, **overrides):
    pipeline = service or create_test_pipeline_service()
    payload = {
        "repository_id": REPO,
        "base_revision": BASE,
        "head_revision": HEAD,
    }
    payload.update(overrides)
    return await pipeline.run(TestRecommendationPipelineRequest(**payload))


def _matching(result, **expected):
    return [
        item
        for item in result.recommendations.recommendations
        if all(getattr(item, key) == value for key, value in expected.items())
    ]


@pytest.mark.asyncio
async def test_integrated_pipeline_preserves_direct_and_transitive_evidence() -> None:
    result = await _run()
    assert result.schema_version == "5.6.7"
    assert result.discovery.status == TestDiscoveryStatus.COMPLETE
    assert result.discovery.repository_id == REPO
    assert result.discovery.revision == HEAD
    assert result.relationships.repository_id == REPO
    assert result.relationships.revision == HEAD
    assert result.relationships.discovery_id == result.discovery.discovery_id
    assert result.impact_mapping.repository_id == REPO
    assert result.impact_mapping.base_revision == BASE
    assert result.impact_mapping.revision == HEAD
    assert result.recommendations.repository_id == REPO
    login = _matching(
        result,
        test_qualname="test_login",
        impact_type=TestImpactType.DIRECT,
    )
    authenticate = _matching(result, test_qualname="test_authenticate")
    module = _matching(
        result,
        test_file_path="tests/test_module.py",
        scope=TestRelationshipScope.FILE,
    )
    transitive = _matching(
        result,
        test_file_path="tests/test_reports.py",
        impact_type=TestImpactType.TRANSITIVE,
    )
    logout = _matching(result, test_qualname="test_logout")
    class_scope = _matching(result, scope=TestRelationshipScope.TEST_CLASS)
    assert len(login) == 1
    assert login[0].score == 100
    assert login[0].priority == TestRecommendationPriority.P0
    assert login[0].confidence.value == "high"
    assert TestCodeRelationshipType.CALLS_FUNCTION in login[0].relationship_types
    assert len(authenticate) == 1
    assert authenticate[0].score == 100
    assert TestCodeRelationshipType.CALLS_METHOD in authenticate[0].relationship_types
    assert TestCodeRelationshipType.INSTANTIATES_CLASS in authenticate[0].relationship_types
    assert len(module) == 1
    assert module[0].score == 60
    assert module[0].priority == TestRecommendationPriority.P1
    assert module[0].test_case_id is None
    assert len(transitive) == 1
    assert transitive[0].score == 45
    assert transitive[0].impact_type == TestImpactType.TRANSITIVE
    assert len(logout) == 1
    assert logout[0].recommendation_id != login[0].recommendation_id
    assert len(class_scope) == 1
    assert class_scope[0].scope == TestRelationshipScope.TEST_CLASS
    assert class_scope[0].recommendation_id != login[0].recommendation_id
    assert {item.scope for item in result.recommendations.recommendations} >= {
        TestRelationshipScope.TEST_CASE,
        TestRelationshipScope.TEST_CLASS,
        TestRelationshipScope.FILE,
    }
    assert login[0].evidence
    assert result.reliability.status != RecommendationReliabilityStatus.HIGH
    assert result.status == TestPipelineStatus.PARTIAL


@pytest.mark.asyncio
async def test_unmapped_targets_repeated_evidence_and_low_reliability() -> None:
    result = await _run()
    login = _matching(result, test_qualname="test_login")[0]
    assert login.score == 100
    assert len(login.evidence) >= 1
    unmapped = {
        (item.target_kind, item.path, item.symbol_name)
        for item in result.reliability.unmapped_changed_targets
    }
    assert ("file", "shopcore/orphan.py", None) in unmapped
    assert ("symbol", "shopcore/orphan.py", "unused") in unmapped
    assert all(
        "does not mean the target has no tests" in item.explanation
        for item in result.reliability.unmapped_changed_targets
    )
    assert login.confidence.value == "high"
    assert result.reliability.status == RecommendationReliabilityStatus.LOW


@pytest.mark.asyncio
async def test_missing_change_summary_does_not_invent_targets() -> None:
    result = await _run(include_change_summary=False)
    assert result.reliability.unmapped_changed_targets == []
    assert result.reliability.impact_mapping.change_summary_supplied is False
    assert result.reliability.status != RecommendationReliabilityStatus.HIGH
    assert any("change summary" in item.lower() for item in result.reliability.limitations)


@pytest.mark.asyncio
async def test_partial_discovery_keeps_dynamic_and_ambiguous_observations() -> None:
    result = await _run(head_revision=TEST_PIPELINE_PARTIAL_REVISION)
    assert result.discovery.status == TestDiscoveryStatus.PARTIAL
    assert "tests/test_broken.py" in result.discovery.parse_failed_paths
    assert any(item.strength.value == "weak" for item in result.relationships.relationships)
    kinds = {item.kind for item in result.relationships.observations}
    assert TestRelationshipObservationKind.DYNAMIC_IMPORT in kinds or (
        TestRelationshipObservationKind.DYNAMIC_REFERENCE in kinds
    )
    assert (
        TestRelationshipObservationKind.AMBIGUOUS_REFERENCE in kinds
        or TestRelationshipObservationKind.AMBIGUOUS_IMPORT in kinds
    )
    assert result.reliability.status != RecommendationReliabilityStatus.HIGH
    assert result.status != TestPipelineStatus.COMPLETE
    assert result.impact_mapping.unmapped_observations


@pytest.mark.asyncio
async def test_empty_discovery_is_not_successful_proof_that_no_tests_are_required() -> None:
    result = await _run(head_revision=TEST_PIPELINE_EMPTY_REVISION)
    assert result.discovery.status == TestDiscoveryStatus.EMPTY
    assert result.relationships.status == TestRelationshipAnalysisStatus.EMPTY
    assert result.recommendations.recommendations == []
    assert result.status != TestPipelineStatus.COMPLETE
    assert result.reliability.status != RecommendationReliabilityStatus.HIGH
    assert any("not proof" in item.lower() for item in result.limitations)


@pytest.mark.asyncio
async def test_truncated_test_file_and_incomplete_inventory_stay_visible() -> None:
    result = await _run(head_revision=TEST_PIPELINE_TRUNCATED_REVISION)
    assert result.discovery.status == TestDiscoveryStatus.PARTIAL
    assert "tests/test_truncated.py" in result.discovery.unsupported_paths or any(
        "truncated" in " ".join(item.limitations).lower()
        for item in result.discovery.test_files
    )
    assert result.impact_mapping.coverage.repository_inventory_incomplete is True
    assert result.impact_mapping.status == TestImpactMappingStatus.PARTIAL
    assert result.reliability.status != RecommendationReliabilityStatus.HIGH


@pytest.mark.asyncio
async def test_failed_discovery_and_failed_impact_are_not_replaced() -> None:
    unknown = await _run(
        repository_id="github:repository:missing-pipeline",
        base_revision=BASE,
        head_revision=HEAD,
    )
    assert unknown.discovery.status == TestDiscoveryStatus.FAILED
    assert unknown.relationships.status == TestRelationshipAnalysisStatus.FAILED
    assert unknown.impact_mapping.status == TestImpactMappingStatus.FAILED
    assert unknown.recommendations.status == TestPrioritizationStatus.FAILED
    assert unknown.status == TestPipelineStatus.FAILED
    assert unknown.reliability.status == RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE
    assert "was not replaced with an empty success" in " ".join(unknown.limitations)

    missing_base = await _run(base_revision="0" * 40)
    assert missing_base.discovery.status == TestDiscoveryStatus.COMPLETE
    assert missing_base.impact_mapping.status == TestImpactMappingStatus.FAILED
    assert missing_base.recommendations.status == TestPrioritizationStatus.FAILED
    assert missing_base.status == TestPipelineStatus.FAILED
    assert missing_base.reliability.status != RecommendationReliabilityStatus.HIGH


@pytest.mark.asyncio
async def test_supplied_failures_and_missing_paths_propagate() -> None:
    live = await _run()
    failed_relationships = live.relationships.model_copy(
        update={
            "status": TestRelationshipAnalysisStatus.FAILED,
            "relationships": [],
            "observations": [],
            "limitations": ["relationship analysis failed"],
        }
    )
    failed_relationship_run = await _run(
        discovery=live.discovery,
        relationships=failed_relationships,
    )
    assert failed_relationship_run.relationships.status == TestRelationshipAnalysisStatus.FAILED
    assert failed_relationship_run.impact_mapping.status == TestImpactMappingStatus.FAILED
    assert failed_relationship_run.status == TestPipelineStatus.FAILED
    assert (
        failed_relationship_run.reliability.status
        == RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE
    )

    failed_recommendations = live.recommendations.model_copy(
        update={
            "status": TestPrioritizationStatus.FAILED,
            "recommendations": [],
            "unranked_observations": [],
            "limitations": ["prioritization failed"],
        }
    )
    failed_priority_run = await _run(
        discovery=live.discovery,
        relationships=live.relationships,
        impact_mapping=live.impact_mapping,
        recommendations=failed_recommendations,
    )
    assert failed_priority_run.recommendations.status == TestPrioritizationStatus.FAILED
    assert failed_priority_run.recommendations.recommendations == []
    assert failed_priority_run.status == TestPipelineStatus.FAILED
    assert failed_priority_run.reliability.status != RecommendationReliabilityStatus.HIGH

    partial_mapping = live.impact_mapping.model_copy(
        update={
            "coverage": live.impact_mapping.coverage.model_copy(
                update={"missing_dependency_paths": 2}
            )
        }
    )
    missing_paths = await _run(
        discovery=live.discovery,
        relationships=live.relationships,
        impact_mapping=partial_mapping,
    )
    assert missing_paths.reliability.impact_mapping.missing_dependency_paths == 2
    assert missing_paths.reliability.status != RecommendationReliabilityStatus.HIGH
    assert missing_paths.recommendations.recommendations
    assert missing_paths.recommendations.recommendations[0].score == live.recommendations.recommendations[0].score


@pytest.mark.asyncio
async def test_repository_and_revision_mismatches_fail_closed() -> None:
    other_repo = TestDiscoveryResult(
        discovery_id="disc:other",
        repository_id="other:repo",
        revision=HEAD,
        status=TestDiscoveryStatus.EMPTY,
        explanation="other repository",
    )
    mismatched_repo = await _run(discovery=other_repo)
    assert mismatched_repo.status == TestPipelineStatus.FAILED
    assert mismatched_repo.relationships is None
    assert mismatched_repo.reliability.status == (
        RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE
    )
    assert any("does not match" in item for item in mismatched_repo.limitations)

    other_revision = TestDiscoveryResult(
        discovery_id="disc:revision",
        repository_id=REPO,
        revision=TEST_PIPELINE_EMPTY_REVISION,
        status=TestDiscoveryStatus.EMPTY,
        explanation="other revision",
    )
    mismatched_revision = await _run(discovery=other_revision)
    assert mismatched_revision.status == TestPipelineStatus.FAILED
    assert mismatched_revision.impact_mapping is None
    assert mismatched_revision.reliability.status != RecommendationReliabilityStatus.HIGH


@pytest.mark.asyncio
async def test_missing_stages_are_not_invented_as_empty_success() -> None:
    result = await _run(run_missing_stages=False)
    assert result.status == TestPipelineStatus.FAILED
    assert result.discovery is None
    assert result.relationships is None
    assert result.impact_mapping is None
    assert result.recommendations is None
    assert result.reliability is None
    assert any(stage.status == "not_run" for stage in result.stages)
    assert any("not supplied" in item.lower() for item in result.limitations)


@pytest.mark.asyncio
async def test_repeated_runs_are_identical_and_do_not_execute() -> None:
    service = create_test_pipeline_service()
    calls = {"discovery": 0}
    discover = service._discovery.discover_tests

    async def _counted(request):
        calls["discovery"] += 1
        return await discover(request)

    service._discovery.discover_tests = _counted
    with (
        patch("builtins.exec", side_effect=AssertionError("exec")),
        patch("builtins.eval", side_effect=AssertionError("eval")),
        patch("pytest.main", side_effect=AssertionError("pytest")),
    ):
        first = await _run(service)
        second = await _run(service)
    assert calls["discovery"] == 2
    assert _ids(first) == _ids(second)
    assert first.recommendations.recommendations[0].recommendation_id.startswith("testrec:")
    assert isinstance(service, TestRecommendationPipeline)
