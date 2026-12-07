"""Deterministic Phase 5.6.5 recommendation fixtures. No repository execution."""

from __future__ import annotations

from datetime import UTC, datetime

from app.change_intelligence.schemas.impact import DependencyPathHop
from app.change_intelligence.schemas.test_impact import (
    TestImpactMapping,
    TestImpactMappingCoverage,
    TestImpactMappingResult,
    TestImpactMappingStatus,
    TestImpactType,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestCodeRelationshipType,
    TestDiscoveryStatus,
    TestEvidenceReference,
    TestRecommendationConfidence,
    TestRelationshipAnalysisStatus,
    TestRelationshipObservation,
    TestRelationshipObservationKind,
    TestRelationshipResolutionStatus,
    TestRelationshipScope,
    TestRelationshipTargetKind,
)

REPO = "github:repository:ci-fixture-test-prioritization"
BASE = "c" * 40
HEAD = "d" * 40
FIXED_AT = datetime(2026, 12, 5, tzinfo=UTC)


def evidence(evidence_id: str, *, line: int = 10) -> TestEvidenceReference:
    return TestEvidenceReference(
        evidence_id=evidence_id,
        reference=evidence_id,
        summary=f"static site {evidence_id}",
        file_path="tests/test_auth.py",
        start_line=line,
    )


def mapping(
    *,
    mapping_id: str = "map:login",
    relationship_id: str = "rel:login",
    relationship_type: TestCodeRelationshipType = TestCodeRelationshipType.CALLS_FUNCTION,
    impact_type: TestImpactType = TestImpactType.DIRECT,
    confidence: TestRecommendationConfidence = TestRecommendationConfidence.HIGH,
    scope: TestRelationshipScope = TestRelationshipScope.TEST_CASE,
    test_case_id: str | None = "tc:login",
    test_name: str | None = "test_login",
    test_qualname: str | None = "test_login",
    test_file_path: str = "tests/test_auth.py",
    symbol_name: str = "login",
    symbol_id: str | None = "sym:login",
    target_kind: TestRelationshipTargetKind = TestRelationshipTargetKind.FUNCTION,
    target_path: str = "shopcore/auth.py",
    changed_path: str | None = "shopcore/auth.py",
    evidence_ids: tuple[str, ...] = ("ev:login",),
    limitations: list[str] | None = None,
    finding_id: str | None = None,
) -> TestImpactMapping:
    transitive = impact_type == TestImpactType.TRANSITIVE
    module_target = target_kind == TestRelationshipTargetKind.MODULE
    return TestImpactMapping(
        mapping_id=mapping_id,
        repository_id=REPO,
        revision=HEAD,
        test_file_id="tf:" + test_file_path,
        test_file_path=test_file_path,
        test_case_id=None if scope == TestRelationshipScope.FILE else test_case_id,
        test_name=test_name,
        test_qualname=test_qualname,
        scope=scope,
        target_file_path=target_path,
        target_module_id=target_path.replace("/", ".").removesuffix(".py"),
        target_symbol_id=None if module_target else symbol_id,
        target_symbol_name=None if module_target else symbol_name,
        target_kind=target_kind,
        impact_type=impact_type,
        relationship_id=relationship_id,
        relationship_type=relationship_type,
        impact_finding_id=finding_id or ("finding:1" if transitive else None),
        changed_path=changed_path,
        confidence=confidence,
        relationship_evidence=[
            evidence(evidence_id, line=10 + index)
            for index, evidence_id in enumerate(evidence_ids)
        ],
        dependency_path=(
            [
                DependencyPathHop(
                    from_node_id="node:auth",
                    to_node_id="node:billing",
                    from_file_path=target_path,
                    to_file_path=changed_path,
                    explanation="static dependency hop",
                )
            ]
            if transitive
            else []
        ),
        limitations=list(limitations or []),
        explanation=f"{impact_type.value} {relationship_type.value}",
    )


def mapping_result(
    mappings: list[TestImpactMapping],
    *,
    status: TestImpactMappingStatus | None = None,
    observations: list[TestRelationshipObservation] | None = None,
    discovery_status: TestDiscoveryStatus | None = TestDiscoveryStatus.COMPLETE,
    relationship_status: TestRelationshipAnalysisStatus | None = (
        TestRelationshipAnalysisStatus.COMPLETE
    ),
    inventory_incomplete: bool = False,
    traversal_incomplete: bool = False,
    missing_paths: int = 0,
    result_id: str = "impact:prioritization",
) -> TestImpactMappingResult:
    observations = list(observations or [])
    if status is None:
        status = (
            TestImpactMappingStatus.COMPLETE
            if mappings
            else TestImpactMappingStatus.EMPTY
        )
    return TestImpactMappingResult(
        result_id=result_id,
        repository_id=REPO,
        base_revision=BASE,
        revision=HEAD,
        status=status,
        mappings=mappings,
        unmapped_observations=[]
        if status == TestImpactMappingStatus.EMPTY
        else observations,
        coverage=TestImpactMappingCoverage(
            discovery_status=discovery_status,
            relationship_status=relationship_status,
            repository_inventory_incomplete=inventory_incomplete,
            traversal_incomplete=traversal_incomplete,
            missing_dependency_paths=missing_paths,
            mappings_emitted=len(mappings),
        ),
        limitations=["mapping fixture"]
        if status == TestImpactMappingStatus.FAILED
        else [],
        explanation="fixture impact mapping",
    )


def observation(
    kind: TestRelationshipObservationKind,
    observation_id: str = "obs:1",
) -> TestRelationshipObservation:
    status = (
        TestRelationshipResolutionStatus.AMBIGUOUS
        if "ambiguous" in kind.value
        else TestRelationshipResolutionStatus.UNRESOLVED
    )
    return TestRelationshipObservation(
        observation_id=observation_id,
        kind=kind,
        scope=TestRelationshipScope.TEST_CASE,
        test_file_id="tf:tests/test_auth.py",
        test_file_path="tests/test_auth.py",
        test_case_id="tc:login",
        resolution_status=status,
        confidence=TestRecommendationConfidence.NONE,
        name="dynamic_login",
        explanation=f"{kind.value} retained without a recommendation",
    )
