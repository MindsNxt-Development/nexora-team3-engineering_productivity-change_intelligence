"""Deterministic Phase 5.6.6 reliability fixtures. No repository execution."""

from __future__ import annotations

from app.change_intelligence.schemas.impact import DependencyPathHop
from app.change_intelligence.schemas.repository_impact import (
    BaseHeadChangeSummary,
    SymbolRevisionChange,
    SymbolRevisionChangeKind,
)
from app.change_intelligence.schemas.test_impact import (
    TestImpactMapping,
    TestImpactMappingCoverage,
    TestImpactMappingResult,
    TestImpactMappingStatus,
    TestImpactType,
)
from app.change_intelligence.schemas.test_prioritization import (
    PrioritizedTestRecommendation,
    TestPrioritizationCoverage,
    TestPrioritizationResult,
    TestPrioritizationStatus,
    TestPriorityLabel,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestCase,
    TestCaseKind,
    TestCodeRelationship,
    TestCodeRelationshipType,
    TestDiscoveryCoverage,
    TestDiscoveryResult,
    TestDiscoveryStatus,
    TestEvidenceReference,
    TestFile,
    TestFileDiscoveryStatus,
    TestFramework,
    TestRecommendationConfidence,
    TestRecommendationPriority,
    TestRelationshipAnalysisResult,
    TestRelationshipAnalysisStatus,
    TestRelationshipCoverage,
    TestRelationshipObservation,
    TestRelationshipObservationKind,
    TestRelationshipResolutionStatus,
    TestRelationshipScope,
    TestRelationshipStrength,
    TestRelationshipTargetKind,
)

REPO = "github:repository:ci-fixture-test-reliability"
BASE = "e" * 40
HEAD = "f" * 40


def evidence(evidence_id: str = "ev:login") -> TestEvidenceReference:
    return TestEvidenceReference(
        evidence_id=evidence_id,
        reference=evidence_id,
        summary=f"static site {evidence_id}",
        file_path="tests/test_auth.py",
        start_line=12,
    )


def discovery_result(
    *,
    status: TestDiscoveryStatus = TestDiscoveryStatus.COMPLETE,
    files: list[TestFile] | None = None,
    cases: list[TestCase] | None = None,
    coverage: TestDiscoveryCoverage | None = None,
    repository_id: str = REPO,
    revision: str = HEAD,
    unsupported_paths: list[str] | None = None,
    unavailable_paths: list[str] | None = None,
    parse_failed_paths: list[str] | None = None,
    limitations: list[str] | None = None,
) -> TestDiscoveryResult:
    files = [] if status == TestDiscoveryStatus.EMPTY else list(files or [])
    cases = [] if status == TestDiscoveryStatus.EMPTY else list(cases or [])
    if coverage is None:
        coverage = TestDiscoveryCoverage(
            eligible_paths_considered=len(files) or (0 if status == TestDiscoveryStatus.EMPTY else 1),
            test_files_discovered=sum(
                item.discovery_status == TestFileDiscoveryStatus.DISCOVERED for item in files
            ),
            test_cases_discovered=len(cases),
            unsupported_files=len(unsupported_paths or []),
            unavailable_files=len(unavailable_paths or []),
            parse_failures=len(parse_failed_paths or []),
        )
    return TestDiscoveryResult(
        discovery_id="disc:reliability",
        repository_id=repository_id,
        revision=revision,
        status=status,
        test_files=files,
        test_cases=cases,
        coverage=coverage,
        unsupported_paths=list(unsupported_paths or []),
        unavailable_paths=list(unavailable_paths or []),
        parse_failed_paths=list(parse_failed_paths or []),
        limitations=list(limitations or []),
        explanation=f"discovery {status.value}",
    )


def test_file(
    path: str = "tests/test_auth.py",
    *,
    status: TestFileDiscoveryStatus = TestFileDiscoveryStatus.DISCOVERED,
    framework: TestFramework = TestFramework.PYTEST,
    limitations: list[str] | None = None,
    repository_id: str = REPO,
) -> TestFile:
    return TestFile(
        test_file_id="tf:" + path,
        repository_id=repository_id,
        revision=HEAD,
        path=path,
        discovery_status=status,
        framework=framework,
        evidence=[evidence("ev:file:" + path)],
        limitations=list(limitations or []),
        explanation=f"{status.value} {path}",
    )


def test_case(
    case_id: str = "tc:login",
    *,
    path: str = "tests/test_auth.py",
    name: str = "test_login",
    repository_id: str = REPO,
) -> TestCase:
    return TestCase(
        test_case_id=case_id,
        repository_id=repository_id,
        revision=HEAD,
        test_file_id="tf:" + path,
        file_path=path,
        name=name,
        qualname=name,
        kind=TestCaseKind.FUNCTION,
        framework=TestFramework.PYTEST,
    )


def relationship_result(
    *,
    status: TestRelationshipAnalysisStatus = TestRelationshipAnalysisStatus.COMPLETE,
    relationships: list[TestCodeRelationship] | None = None,
    observations: list[TestRelationshipObservation] | None = None,
    coverage: TestRelationshipCoverage | None = None,
    repository_id: str = REPO,
    limitations: list[str] | None = None,
) -> TestRelationshipAnalysisResult:
    relationships = [] if status == TestRelationshipAnalysisStatus.EMPTY else list(relationships or [])
    observations = [] if status == TestRelationshipAnalysisStatus.EMPTY else list(observations or [])
    if coverage is None:
        if status == TestRelationshipAnalysisStatus.EMPTY:
            coverage = TestRelationshipCoverage()
        else:
            coverage = TestRelationshipCoverage(
                test_cases_considered=1,
                test_cases_with_relationships=1 if relationships else 0,
                test_cases_without_relationships=0 if relationships else 1,
            )
    return TestRelationshipAnalysisResult(
        analysis_id="relanalysis:reliability",
        repository_id=repository_id,
        revision=HEAD,
        status=status,
        discovery_id="disc:reliability",
        relationships=relationships,
        observations=observations,
        coverage=coverage,
        limitations=list(
            limitations
            or (["relationship analysis failed"] if status == TestRelationshipAnalysisStatus.FAILED else [])
        ),
        explanation=f"relationships {status.value}",
    )


def code_relationship() -> TestCodeRelationship:
    return TestCodeRelationship(
        relationship_id="rel:login",
        test_case_id="tc:login",
        test_file_id="tf:tests/test_auth.py",
        test_file_path="tests/test_auth.py",
        target_file_path="shopcore/auth.py",
        target_module_id="shopcore.auth",
        target_symbol_id="sym:login",
        target_symbol_name="login",
        relationship_type=TestCodeRelationshipType.CALLS_FUNCTION,
        strength=TestRelationshipStrength.STRONG,
        resolution_status=TestRelationshipResolutionStatus.RESOLVED,
        confidence=TestRecommendationConfidence.HIGH,
        scope=TestRelationshipScope.TEST_CASE,
        target_kind=TestRelationshipTargetKind.FUNCTION,
        explanation="resolved direct call",
    )


def observation(
    kind: TestRelationshipObservationKind,
    *,
    observation_id: str = "obs:1",
    scope: TestRelationshipScope = TestRelationshipScope.TEST_CASE,
    case_id: str | None = "tc:login",
    path: str = "tests/test_auth.py",
) -> TestRelationshipObservation:
    resolution = (
        TestRelationshipResolutionStatus.AMBIGUOUS
        if "ambiguous" in kind.value
        else TestRelationshipResolutionStatus.UNSUPPORTED
        if kind in {
            TestRelationshipObservationKind.DYNAMIC_IMPORT,
            TestRelationshipObservationKind.DYNAMIC_REFERENCE,
            TestRelationshipObservationKind.UNSUPPORTED_RECEIVER,
        }
        else TestRelationshipResolutionStatus.UNRESOLVED
    )
    return TestRelationshipObservation(
        observation_id=observation_id,
        kind=kind,
        scope=scope,
        test_file_id="tf:" + path,
        test_file_path=path,
        test_case_id=None if scope == TestRelationshipScope.FILE else case_id,
        resolution_status=resolution,
        name="login",
        explanation=f"{kind.value} kept as an observation",
    )


def mapping(
    *,
    mapping_id: str = "map:login",
    impact_type: TestImpactType = TestImpactType.DIRECT,
    relationship_type: TestCodeRelationshipType = TestCodeRelationshipType.CALLS_FUNCTION,
    symbol_name: str = "login",
    symbol_id: str | None = "sym:login",
    target_kind: TestRelationshipTargetKind = TestRelationshipTargetKind.FUNCTION,
    target_path: str = "shopcore/auth.py",
    confidence: TestRecommendationConfidence = TestRecommendationConfidence.HIGH,
) -> TestImpactMapping:
    transitive = impact_type == TestImpactType.TRANSITIVE
    module_target = target_kind == TestRelationshipTargetKind.MODULE
    return TestImpactMapping(
        mapping_id=mapping_id,
        repository_id=REPO,
        revision=HEAD,
        test_file_id="tf:tests/test_auth.py",
        test_file_path="tests/test_auth.py",
        test_case_id="tc:login",
        test_name="test_login",
        test_qualname="test_login",
        scope=TestRelationshipScope.TEST_CASE,
        target_file_path=target_path,
        target_module_id="shopcore.auth",
        target_symbol_id=None if module_target else symbol_id,
        target_symbol_name=None if module_target else symbol_name,
        target_kind=target_kind,
        impact_type=impact_type,
        relationship_id="rel:" + mapping_id,
        relationship_type=relationship_type,
        impact_finding_id="finding:1" if transitive else None,
        changed_path=target_path,
        confidence=confidence,
        relationship_evidence=[evidence()],
        dependency_path=[
            DependencyPathHop(
                from_node_id="node:auth",
                to_node_id="node:billing",
                from_file_path=target_path,
                explanation="static hop",
            )
        ]
        if transitive
        else [],
        explanation=f"{impact_type.value} mapping",
    )


def mapping_result(
    mappings: list[TestImpactMapping] | None = None,
    *,
    status: TestImpactMappingStatus | None = None,
    observations: list[TestRelationshipObservation] | None = None,
    missing_paths: int = 0,
    inventory_incomplete: bool = False,
    traversal_incomplete: bool = False,
    repository_id: str = REPO,
    base_revision: str = BASE,
    revision: str = HEAD,
) -> TestImpactMappingResult:
    mappings = list(mappings or [])
    observations = list(observations or [])
    if status is None:
        status = (
            TestImpactMappingStatus.COMPLETE
            if mappings
            else TestImpactMappingStatus.EMPTY
        )
    if status == TestImpactMappingStatus.EMPTY:
        mappings = []
        observations = []
    return TestImpactMappingResult(
        result_id="impact:reliability",
        repository_id=repository_id,
        base_revision=base_revision,
        revision=revision,
        status=status,
        mappings=mappings,
        unmapped_observations=observations,
        coverage=TestImpactMappingCoverage(
            discovery_status=TestDiscoveryStatus.COMPLETE,
            relationship_status=TestRelationshipAnalysisStatus.COMPLETE,
            direct_mappings=sum(item.impact_type == TestImpactType.DIRECT for item in mappings),
            transitive_mappings=sum(
                item.impact_type == TestImpactType.TRANSITIVE for item in mappings
            ),
            missing_dependency_paths=missing_paths,
            repository_inventory_incomplete=inventory_incomplete,
            traversal_incomplete=traversal_incomplete,
            mappings_emitted=len(mappings),
        ),
        limitations=["impact mapping failed"] if status == TestImpactMappingStatus.FAILED else [],
        explanation=f"mapping {status.value}",
    )


def recommendation(
    *,
    recommendation_id: str = "testrec:login",
    score: int = 100,
    priority: TestRecommendationPriority = TestRecommendationPriority.P0,
    label: TestPriorityLabel = TestPriorityLabel.CRITICAL,
    confidence: TestRecommendationConfidence = TestRecommendationConfidence.HIGH,
    impact_type: TestImpactType = TestImpactType.DIRECT,
    relationship_type: TestCodeRelationshipType = TestCodeRelationshipType.CALLS_FUNCTION,
    evidence_ids: tuple[str, ...] = ("ev:login",),
    case_id: str | None = "tc:login",
    scope: TestRelationshipScope = TestRelationshipScope.TEST_CASE,
) -> PrioritizedTestRecommendation:
    return PrioritizedTestRecommendation(
        recommendation_id=recommendation_id,
        repository_id=REPO,
        base_revision=BASE,
        revision=HEAD,
        test_file_id="tf:tests/test_auth.py",
        test_file_path="tests/test_auth.py",
        test_case_id=None if scope == TestRelationshipScope.FILE else case_id,
        test_name="test_login",
        test_qualname="test_login",
        scope=scope,
        score=score,
        priority=priority,
        priority_label=label,
        impact_type=impact_type,
        changed_paths=["shopcore/auth.py"],
        changed_symbols=["login"],
        relationship_types=[relationship_type],
        relationship_ids=["rel:login"],
        mapping_ids=["map:login"],
        confidence=confidence,
        evidence=[evidence(item) for item in evidence_ids],
        score_explanation=f"Score {score} from the approved evidence table",
        priority_explanation=f"{priority.value} {label.value}",
        explanation="static recommendation",
        limitations=["Static relationships do not prove behavioural coverage"],
    )


def recommendation_result(
    items: list[PrioritizedTestRecommendation] | None = None,
    *,
    status: TestPrioritizationStatus | None = None,
    repository_id: str = REPO,
    base_revision: str = BASE,
    revision: str = HEAD,
) -> TestPrioritizationResult:
    items = list(items or [])
    if status is None:
        status = (
            TestPrioritizationStatus.COMPLETE
            if items
            else TestPrioritizationStatus.EMPTY
        )
    if status == TestPrioritizationStatus.EMPTY:
        items = []
    return TestPrioritizationResult(
        result_id="testpri:reliability",
        repository_id=repository_id,
        base_revision=base_revision,
        revision=revision,
        status=status,
        recommendations=items,
        limitations=["recommendations failed"] if status == TestPrioritizationStatus.FAILED else [],
        explanation=f"recommendations {status.value}",
    )


def change_summary(
    *,
    files: list[str] | None = None,
    symbols: list[tuple[str, str, str]] | None = None,
    unavailable: list[str] | None = None,
    repository_id: str = REPO,
) -> BaseHeadChangeSummary:
    files = ["shopcore/auth.py"] if files is None else files
    symbols = [("sym:login", "login", "shopcore/auth.py")] if symbols is None else symbols
    return BaseHeadChangeSummary(
        repository_id=repository_id,
        base_revision=BASE,
        head_revision=HEAD,
        modified_files=files,
        unavailable_files=list(unavailable or []),
        symbol_changes=[
            SymbolRevisionChange(
                stable_key=symbol_id,
                change_kind=SymbolRevisionChangeKind.MODIFIED,
                file_path=path,
                name=name,
                kind="function",
                head_symbol_id=symbol_id,
                explanation=f"{name} changed",
            )
            for symbol_id, name, path in symbols
        ],
        explanation="changed production targets",
    )


def complete_discovery() -> TestDiscoveryResult:
    return discovery_result(
        files=[test_file()],
        cases=[test_case()],
    )


def complete_relationships() -> TestRelationshipAnalysisResult:
    return relationship_result(
        relationships=[code_relationship()],
        coverage=TestRelationshipCoverage(
            test_cases_considered=1,
            test_cases_with_relationships=1,
            test_cases_without_relationships=0,
        ),
    )


def empty_stack() -> dict[str, object]:
    return {
        "discovery": discovery_result(status=TestDiscoveryStatus.EMPTY),
        "relationships": relationship_result(status=TestRelationshipAnalysisStatus.EMPTY),
        "impact_mapping": mapping_result(status=TestImpactMappingStatus.EMPTY),
        "recommendations": recommendation_result(status=TestPrioritizationStatus.EMPTY),
        "change_summary": change_summary(files=[], symbols=[]),
    }
