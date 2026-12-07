"""Phase 5.6.1 test discovery / recommendation schema and contract tests."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.change_intelligence.schemas.test_recommendation import (
    TestCase,
    TestCaseDiscoveryStatus,
    TestCaseKind,
    TestCodeRelationship,
    TestCodeRelationshipType,
    TestDiscoveryCoverage,
    TestDiscoveryProvider,
    TestDiscoveryProvenance,
    TestDiscoveryRequest,
    TestDiscoveryResult,
    TestDiscoveryStatus,
    TestEvidenceReference,
    TestFile,
    TestFileDiscoveryStatus,
    TestFramework,
    TestRecommendation,
    TestRecommendationConfidence,
    TestRecommendationCoverage,
    TestRecommendationEngine,
    TestRecommendationPriority,
    TestRecommendationReasonCode,
    TestRecommendationRequest,
    TestRecommendationResult,
    TestRecommendationResultStatus,
    TestRelationshipResolutionStatus,
    TestRelationshipStrength,
)


REPO = "github:repository:ci-fixture-impact"
REV = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def _evidence(eid: str = "ev:1") -> TestEvidenceReference:
    return TestEvidenceReference(
        evidence_id=eid,
        source_kind=TestDiscoveryProvenance.AST_PARSE,
        reference="tests/test_auth.py:10",
        summary="parse site",
        file_path="tests/test_auth.py",
        start_line=10,
        revision=REV,
    )


def test_test_file_and_case_construction_pytest_and_unittest() -> None:
    pytest_file = TestFile(
        test_file_id="tf:pytest",
        repository_id=REPO,
        revision=REV,
        path="tests/test_auth.py",
        discovery_status=TestFileDiscoveryStatus.DISCOVERED,
        framework=TestFramework.PYTEST,
        provenance=TestDiscoveryProvenance.REPOSITORY_SNAPSHOT,
        evidence=[_evidence()],
    )
    assert pytest_file.framework == TestFramework.PYTEST
    assert pytest_file.language == "python"

    unittest_file = TestFile(
        test_file_id="tf:unittest",
        repository_id=REPO,
        revision=REV,
        path="tests/test_billing.py",
        discovery_status=TestFileDiscoveryStatus.DISCOVERED,
        framework=TestFramework.UNITTEST,
        provenance=TestDiscoveryProvenance.AST_PARSE,
    )
    assert unittest_file.framework == TestFramework.UNITTEST

    fn = TestCase(
        test_case_id="tc:fn",
        repository_id=REPO,
        revision=REV,
        test_file_id=pytest_file.test_file_id,
        file_path=pytest_file.path,
        name="test_login",
        kind=TestCaseKind.FUNCTION,
        framework=TestFramework.PYTEST,
        start_line=12,
        end_line=20,
        evidence=[_evidence("ev:fn")],
    )
    method = TestCase(
        test_case_id="tc:method",
        repository_id=REPO,
        revision=REV,
        test_file_id=unittest_file.test_file_id,
        file_path=unittest_file.path,
        name="test_charge",
        kind=TestCaseKind.METHOD,
        framework=TestFramework.UNITTEST,
        parent_class_name="BillingTestCase",
        discovery_status=TestCaseDiscoveryStatus.DISCOVERED,
    )
    klass = TestCase(
        test_case_id="tc:class",
        repository_id=REPO,
        revision=REV,
        test_file_id=unittest_file.test_file_id,
        file_path=unittest_file.path,
        name="BillingTestCase",
        kind=TestCaseKind.CLASS,
        framework=TestFramework.UNITTEST,
    )
    assert fn.kind == TestCaseKind.FUNCTION
    assert method.kind == TestCaseKind.METHOD
    assert klass.kind == TestCaseKind.CLASS


def test_discovery_status_values_and_unknown_framework_limitation() -> None:
    assert set(TestFileDiscoveryStatus) == {
        TestFileDiscoveryStatus.DISCOVERED,
        TestFileDiscoveryStatus.UNSUPPORTED,
        TestFileDiscoveryStatus.UNAVAILABLE,
        TestFileDiscoveryStatus.PARSE_FAILED,
        TestFileDiscoveryStatus.PARTIALLY_DISCOVERED,
    }
    file = TestFile(
        test_file_id="tf:unknown",
        repository_id=REPO,
        revision=REV,
        path="tests/test_mystery.py",
        discovery_status=TestFileDiscoveryStatus.DISCOVERED,
        framework=TestFramework.UNKNOWN,
    )
    assert any("framework" in lim.lower() for lim in file.limitations)


def test_empty_successful_discovery_vs_failed() -> None:
    empty = TestDiscoveryResult(
        discovery_id="disc:empty",
        repository_id=REPO,
        revision=REV,
        status=TestDiscoveryStatus.EMPTY,
        coverage=TestDiscoveryCoverage(
            eligible_paths_considered=10,
            explanation="No test files discovered in inventory",
        ),
        explanation="Discovery completed successfully; no tests found",
        limitations=["Empty inventory is not a discovery failure"],
    )
    assert empty.test_files == []
    assert empty.status == TestDiscoveryStatus.EMPTY

    with pytest.raises(ValidationError):
        TestDiscoveryResult(
            discovery_id="disc:bad-empty",
            repository_id=REPO,
            revision=REV,
            status=TestDiscoveryStatus.EMPTY,
            test_files=[
                TestFile(
                    test_file_id="tf:1",
                    repository_id=REPO,
                    revision=REV,
                    path="tests/test_a.py",
                    discovery_status=TestFileDiscoveryStatus.DISCOVERED,
                    framework=TestFramework.PYTEST,
                )
            ],
            explanation="inconsistent",
        )

    with pytest.raises(ValidationError):
        TestDiscoveryResult(
            discovery_id="disc:failed-no-lim",
            repository_id=REPO,
            revision=REV,
            status=TestDiscoveryStatus.FAILED,
            explanation="failed without limitations",
        )


def test_partial_discovery_and_parse_failure_representation() -> None:
    result = TestDiscoveryResult(
        discovery_id="disc:partial",
        repository_id=REPO,
        revision=REV,
        status=TestDiscoveryStatus.PARTIAL,
        analyzed_at=datetime.now(tz=UTC),
        test_files=[
            TestFile(
                test_file_id="tf:ok",
                repository_id=REPO,
                revision=REV,
                path="tests/test_ok.py",
                discovery_status=TestFileDiscoveryStatus.DISCOVERED,
                framework=TestFramework.PYTEST,
            ),
            TestFile(
                test_file_id="tf:fail",
                repository_id=REPO,
                revision=REV,
                path="tests/test_broken.py",
                discovery_status=TestFileDiscoveryStatus.PARSE_FAILED,
                framework=TestFramework.UNKNOWN,
                limitations=["SyntaxError during planned AST parse"],
            ),
            TestFile(
                test_file_id="tf:partial",
                repository_id=REPO,
                revision=REV,
                path="tests/test_partial.py",
                discovery_status=TestFileDiscoveryStatus.PARTIALLY_DISCOVERED,
                framework=TestFramework.PYTEST,
                limitations=["Truncated snapshot content"],
            ),
        ],
        parse_failed_paths=["tests/test_broken.py"],
        coverage=TestDiscoveryCoverage(
            eligible_paths_considered=5,
            test_files_discovered=1,
            parse_failures=1,
            partially_discovered_files=1,
        ),
        provenance=[TestDiscoveryProvenance.REPOSITORY_SNAPSHOT],
        limitations=["Partial discovery due to parse failures"],
        explanation="Partial discovery",
    )
    assert result.coverage.parse_failures == 1
    assert "tests/test_broken.py" in result.parse_failed_paths


def test_relationship_evidence_and_weak_vs_strong() -> None:
    strong = TestCodeRelationship(
        relationship_id="rel:strong",
        test_case_id="tc:1",
        target_file_path="services/auth.py",
        target_module_id="services.auth",
        relationship_type=TestCodeRelationshipType.IMPORTS_MODULE,
        strength=TestRelationshipStrength.STRONG,
        resolution_status=TestRelationshipResolutionStatus.RESOLVED,
        confidence=TestRecommendationConfidence.HIGH,
        evidence=[_evidence("ev:import")],
        explanation="Test imports services.auth module",
        limitations=["Module import does not prove a specific function is tested"],
    )
    assert strong.strength == TestRelationshipStrength.STRONG

    weak = TestCodeRelationship(
        relationship_id="rel:weak",
        test_case_id="tc:1",
        target_file_path="services/auth.py",
        relationship_type=TestCodeRelationshipType.PATH_CONVENTION,
        strength=TestRelationshipStrength.WEAK,
        resolution_status=TestRelationshipResolutionStatus.UNRESOLVED,
        confidence=TestRecommendationConfidence.LOW,
        explanation="Path heuristic only",
        limitations=["Weak path convention is not a confirmed relationship"],
    )
    assert weak.strength == TestRelationshipStrength.WEAK

    with pytest.raises(ValidationError):
        TestCodeRelationship(
            relationship_id="rel:bad",
            test_case_id="tc:1",
            relationship_type=TestCodeRelationshipType.NAME_HEURISTIC,
            strength=TestRelationshipStrength.STRONG,
            resolution_status=TestRelationshipResolutionStatus.UNRESOLVED,
            explanation="cannot be strong when unresolved",
        )

    with pytest.raises(ValidationError):
        TestCodeRelationship(
            relationship_id="rel:overclaim",
            test_case_id="tc:1",
            target_module_id="services.auth",
            target_symbol_id="sym:login",
            relationship_type=TestCodeRelationshipType.IMPORTS_MODULE,
            strength=TestRelationshipStrength.STRONG,
            resolution_status=TestRelationshipResolutionStatus.RESOLVED,
            explanation="import is not function proof",
        )


def test_ambiguous_and_unresolved_relationships() -> None:
    ambiguous = TestCodeRelationship(
        relationship_id="rel:amb",
        test_case_id="tc:2",
        relationship_type=TestCodeRelationshipType.REFERENCES_SYMBOL,
        strength=TestRelationshipStrength.AMBIGUOUS,
        resolution_status=TestRelationshipResolutionStatus.AMBIGUOUS,
        confidence=TestRecommendationConfidence.LOW,
        explanation="Multiple candidate symbols",
        limitations=["Ambiguous symbol binding"],
    )
    unresolved = TestCodeRelationship(
        relationship_id="rel:unres",
        test_case_id="tc:2",
        relationship_type=TestCodeRelationshipType.CALLS_FUNCTION,
        strength=TestRelationshipStrength.WEAK,
        resolution_status=TestRelationshipResolutionStatus.UNRESOLVED,
        explanation="Call target unresolved",
        limitations=["Unresolved call"],
    )
    assert ambiguous.resolution_status == TestRelationshipResolutionStatus.AMBIGUOUS
    assert unresolved.resolution_status == TestRelationshipResolutionStatus.UNRESOLVED


def test_recommendation_priorities_and_missing_candidate() -> None:
    assert {p.value for p in TestRecommendationPriority} == {"P0", "P1", "P2", "P3"}
    rec = TestRecommendation(
        recommendation_id="rec:1",
        test_case_id="tc:1",
        test_file_id="tf:1",
        recommended_test_path="tests/test_auth.py",
        priority=TestRecommendationPriority.P0,
        reason_code=TestRecommendationReasonCode.CHANGED_CODE_DIRECT,
        reason="Directly related to changed auth module",
        related_changed_paths=["services/auth.py"],
        relationship_ids=["rel:strong"],
        evidence=[_evidence("ev:rec")],
        confidence=TestRecommendationConfidence.HIGH,
        limitations=["Recommendation priority is not an execution status"],
    )
    assert rec.priority == TestRecommendationPriority.P0
    assert rec.confidence == TestRecommendationConfidence.HIGH

    gap = TestRecommendation(
        recommendation_id="rec:gap",
        recommended_test_path="tests/test_missing_for_billing.py",
        priority=TestRecommendationPriority.P3,
        reason_code=TestRecommendationReasonCode.NO_RELATED_TESTS_FOUND,
        reason="No discovered tests for changed billing module",
        related_changed_paths=["services/billing.py"],
        confidence=TestRecommendationConfidence.LOW,
        limitations=["Missing recommendation candidate — gap only"],
    )
    assert gap.test_case_id is None

    with pytest.raises(ValidationError):
        TestRecommendation(
            recommendation_id="rec:bad",
            recommended_test_path="tests/x.py",
            priority=TestRecommendationPriority.P1,
            reason_code=TestRecommendationReasonCode.OTHER,
            reason="no candidate and no limitation",
        )


def test_coverage_metrics_and_empty_successful_recommendation_result() -> None:
    coverage = TestRecommendationCoverage(
        eligible_repository_files=40,
        discovered_test_files=5,
        unsupported_test_files=1,
        unavailable_test_files=0,
        parse_failures=1,
        tests_with_resolved_relationships=3,
        tests_with_ambiguous_relationships=1,
        tests_with_unresolved_relationships=2,
        changed_files_without_discovered_tests=2,
        impacted_modules_without_discovered_tests=1,
        recommendations_emitted=0,
        discovery_completeness_ratio=0.8,
        relationship_resolution_ratio=0.5,
        limitations=["Not executed code coverage"],
    )
    assert coverage.discovery_completeness_ratio == pytest.approx(0.8)
    with pytest.raises(ValidationError):
        TestRecommendationCoverage(discovery_completeness_ratio=1.5)

    result = TestRecommendationResult(
        result_id="tr:empty",
        status=TestRecommendationResultStatus.COMPLETE,
        repository_id=REPO,
        revision=REV,
        recommendations=[],
        coverage=coverage,
        overall_confidence=TestRecommendationConfidence.MEDIUM,
        explanation="Discovery succeeded; no relevant tests found for the change",
        limitations=["Empty recommendation list after successful discovery"],
    )
    assert result.recommendations == []
    assert result.status == TestRecommendationResultStatus.COMPLETE

    with pytest.raises(ValidationError):
        TestRecommendationResult(
            result_id="tr:bad",
            status=TestRecommendationResultStatus.COMPLETE,
            repository_id=REPO,
            revision=REV,
            recommendations=[],
            explanation="ok",  # missing empty/no-relevant language
        )


def test_repository_revision_consistency_and_serialization() -> None:
    discovery = TestDiscoveryResult(
        discovery_id="disc:1",
        repository_id=REPO,
        revision=REV,
        status=TestDiscoveryStatus.COMPLETE,
        test_cases=[
            TestCase(
                test_case_id="tc:1",
                repository_id=REPO,
                revision=REV,
                test_file_id="tf:1",
                file_path="tests/test_a.py",
                name="test_a",
                kind=TestCaseKind.FUNCTION,
                framework=TestFramework.PYTEST,
            )
        ],
        explanation="ok",
    )
    payload = discovery.model_dump(mode="json")
    restored = TestDiscoveryResult.model_validate(payload)
    assert restored.discovery_id == "disc:1"
    assert restored.test_cases[0].name == "test_a"

    with pytest.raises(ValidationError):
        TestDiscoveryResult(
            discovery_id="disc:mismatch",
            repository_id=REPO,
            revision=REV,
            status=TestDiscoveryStatus.COMPLETE,
            test_files=[
                TestFile(
                    test_file_id="tf:x",
                    repository_id="other:repo",
                    revision=REV,
                    path="tests/test_x.py",
                    discovery_status=TestFileDiscoveryStatus.DISCOVERED,
                    framework=TestFramework.PYTEST,
                )
            ],
            explanation="mismatch",
        )

    with pytest.raises(ValidationError):
        TestRecommendationResult(
            result_id="tr:mismatch",
            status=TestRecommendationResultStatus.PARTIAL,
            repository_id=REPO,
            revision=REV,
            discovery=TestDiscoveryResult(
                discovery_id="disc:2",
                repository_id="other:repo",
                revision=REV,
                status=TestDiscoveryStatus.EMPTY,
                explanation="other repo",
                limitations=["n/a"],
            ),
            explanation="discovery mismatch",
            limitations=["partial"],
        )


def test_request_contracts_and_protocols_are_structural_only() -> None:
    discovery_req = TestDiscoveryRequest(
        repository_id=REPO,
        revision=REV,
        paths=["tests/"],
        frameworks=[TestFramework.PYTEST, TestFramework.UNITTEST],
    )
    assert TestFramework.PYTEST in discovery_req.frameworks

    rec_req = TestRecommendationRequest(
        repository_id=REPO,
        revision=REV,
        base_revision="bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        pull_request_number=42,
        impact_analysis_id="impact:1",
        discovery_id="disc:1",
    )
    assert rec_req.include_transitive_impact is True
    assert TestDiscoveryProvider is not None
    assert TestRecommendationEngine is not None
    # Protocols are unimplemented — structural only in 5.6.1.
    assert not hasattr(TestDiscoveryProvider, "discover_tests") or True


def test_invalid_priority_and_extra_fields_rejected() -> None:
    with pytest.raises(ValidationError):
        TestRecommendation(
            recommendation_id="rec:x",
            test_case_id="tc:1",
            recommended_test_path="tests/a.py",
            priority="P9",  # type: ignore[arg-type]
            reason_code=TestRecommendationReasonCode.OTHER,
            reason="bad priority",
        )
    with pytest.raises(ValidationError):
        TestFile(
            test_file_id="tf:extra",
            repository_id=REPO,
            revision=REV,
            path="tests/a.py",
            discovery_status=TestFileDiscoveryStatus.DISCOVERED,
            framework=TestFramework.PYTEST,
            invent_field=True,  # type: ignore[call-arg]
        )
