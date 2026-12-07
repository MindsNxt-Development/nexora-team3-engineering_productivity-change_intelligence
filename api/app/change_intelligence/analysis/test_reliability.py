"""Phase 5.6.6 — pure static reliability assessment.

Reads Phase 5.6.2–5.6.5 results. It does not discover tests, build
relationships, map impact, prioritize tests, execute repository code, or
execute tests. It does not change recommendation scores or priorities.

Overall reliability caps
------------------------
The assessment starts at ``high`` and applies the strongest matching cap.
``insufficient_evidence`` is stronger than ``low``, which is stronger than
``medium``.

Insufficient evidence:
- A required upstream result is missing.
- Repository or revision identity does not match across inputs.
- Discovery failed or was not implemented.
- Relationship analysis failed.
- Impact mapping failed.
- Recommendation failed.
- There are no recommendations and an upstream stage is partial, failed, or
  missing.

Low:
- Discovery, relationship analysis, impact mapping, or recommendations are
  partial.
- Unresolved, ambiguous, and unsupported dynamic observations together number
  three or more.
- Every recommendation has low confidence.

Medium:
- Any unresolved, ambiguous, or dynamic observation is present.
- A dependency path is missing, or repository inventory or traversal is
  incomplete.
- A supplied change summary contains an unmapped production file or symbol.
- No change summary was supplied, so unmapped targets were not verified.
- Any recommendation confidence is below high.
- The recommendation result is empty after complete upstream analysis.
- Some discovered tests have no production relationship after successful
  analysis.

An empty recommendation result is never high. A high-confidence
recommendation does not raise the overall status by itself.

Per-recommendation confidence is copied from Phase 5.6.5. Distinct evidence
sites are counted after evidence-id deduplication and do not raise confidence
again.
"""

from __future__ import annotations

from hashlib import sha1

from app.change_intelligence.analysis.test_relationships import is_test_support_path
from app.change_intelligence.schemas.repository_impact import (
    BaseHeadChangeSummary,
    FileRevisionChangeKind,
)
from app.change_intelligence.schemas.test_impact import (
    TestImpactMapping,
    TestImpactMappingResult,
    TestImpactMappingStatus,
    TestImpactType,
)
from app.change_intelligence.schemas.test_prioritization import TestPrioritizationResult
from app.change_intelligence.schemas.test_recommendation import (
    TestCodeRelationshipType,
    TestDiscoveryResult,
    TestDiscoveryStatus,
    TestEvidenceReference,
    TestFileDiscoveryStatus,
    TestFramework,
    TestRecommendationConfidence,
    TestRelationshipAnalysisResult,
    TestRelationshipAnalysisStatus,
    TestRelationshipObservation,
    TestRelationshipObservationKind,
)
from app.change_intelligence.schemas.test_reliability import (
    DiscoveryCompletenessAssessment,
    ImpactMappingCompletenessAssessment,
    RecommendationConfidenceAssessment,
    RecommendationEvidenceQuality,
    RecommendationReliabilityStatus,
    RelationshipCompletenessAssessment,
    RelationshipObservationReference,
    StaticCompletenessStatus,
    TestReliabilityAssessmentResult,
    UnmappedChangedTarget,
)

_RANK = {
    RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE: 0,
    RecommendationReliabilityStatus.LOW: 1,
    RecommendationReliabilityStatus.MEDIUM: 2,
    RecommendationReliabilityStatus.HIGH: 3,
}
_UNRESOLVED = {
    TestRelationshipObservationKind.UNRESOLVED_IMPORT,
    TestRelationshipObservationKind.UNRESOLVED_IMPORTED_NAME,
    TestRelationshipObservationKind.UNRESOLVED_REFERENCE,
}
_AMBIGUOUS = {
    TestRelationshipObservationKind.AMBIGUOUS_IMPORT,
    TestRelationshipObservationKind.AMBIGUOUS_REFERENCE,
}
_DYNAMIC = {
    TestRelationshipObservationKind.DYNAMIC_IMPORT,
    TestRelationshipObservationKind.DYNAMIC_REFERENCE,
    TestRelationshipObservationKind.UNSUPPORTED_RECEIVER,
}
_NUMEROUS = 3
_STATIC_LIMIT = (
    "This assessment uses static evidence only. It is not measured line or "
    "branch coverage, test execution, defect detection, or a failure probability"
)


def _digest(*parts: object) -> str:
    return sha1("|".join(str(part) for part in parts).encode()).hexdigest()[:16]


def _worse(
    current: RecommendationReliabilityStatus,
    cap: RecommendationReliabilityStatus,
) -> RecommendationReliabilityStatus:
    return current if _RANK[current] <= _RANK[cap] else cap


def _texts(item: object) -> str:
    limitations = getattr(item, "limitations", []) or []
    explanation = getattr(item, "explanation", "") or ""
    return " ".join([*limitations, explanation]).lower()


def _observation_ref(
    observation: TestRelationshipObservation,
) -> RelationshipObservationReference:
    return RelationshipObservationReference(
        observation_id=observation.observation_id,
        kind=observation.kind,
        scope=observation.scope,
        test_file_path=observation.test_file_path,
        test_case_id=observation.test_case_id,
        resolution_status=observation.resolution_status,
        explanation=observation.explanation,
    )


def _collect_observations(
    relationships: TestRelationshipAnalysisResult | None,
    mapping: TestImpactMappingResult | None,
    recommendations: TestPrioritizationResult | None,
) -> list[RelationshipObservationReference]:
    seen: dict[str, RelationshipObservationReference] = {}
    groups: list[list[TestRelationshipObservation]] = []
    if relationships is not None:
        groups.append(relationships.observations)
    if mapping is not None:
        groups.append(mapping.unmapped_observations)
    if recommendations is not None:
        groups.append(recommendations.unranked_observations)
    for group in groups:
        for observation in group:
            seen.setdefault(observation.observation_id, _observation_ref(observation))
    return sorted(
        seen.values(),
        key=lambda item: (item.test_file_path, item.observation_id),
    )


def _assess_discovery(
    discovery: TestDiscoveryResult | None,
) -> DiscoveryCompletenessAssessment:
    if discovery is None:
        return DiscoveryCompletenessAssessment(
            status=StaticCompletenessStatus.NOT_PERFORMED,
            limitations=["Test discovery result is missing"],
            explanation="Analysis not performed: test discovery was not supplied",
        )
    coverage = discovery.coverage
    truncated = sorted(
        {
            item.path
            for item in discovery.test_files
            if "truncated" in _texts(item)
        }
    )
    parse_failed = sorted(
        set(discovery.parse_failed_paths)
        | {
            item.path
            for item in discovery.test_files
            if item.discovery_status == TestFileDiscoveryStatus.PARSE_FAILED
        }
    )
    unavailable = sorted(
        set(discovery.unavailable_paths)
        | {
            item.path
            for item in discovery.test_files
            if item.discovery_status == TestFileDiscoveryStatus.UNAVAILABLE
        }
    )
    unsupported = sorted(
        (
            set(discovery.unsupported_paths)
            | {
                item.path
                for item in discovery.test_files
                if item.discovery_status == TestFileDiscoveryStatus.UNSUPPORTED
            }
        )
        - set(truncated)
    )
    case_paths = {case.file_path for case in discovery.test_cases}
    files_without_cases = sorted(
        item.path
        for item in discovery.test_files
        if item.discovery_status
        in {
            TestFileDiscoveryStatus.DISCOVERED,
            TestFileDiscoveryStatus.PARTIALLY_DISCOVERED,
        }
        and item.path not in case_paths
    )
    unsupported_frameworks = sorted(
        item.path
        for item in discovery.test_files
        if item.framework == TestFramework.UNSUPPORTED
    )
    gaps = bool(
        coverage.parse_failures
        or coverage.unavailable_files
        or coverage.unsupported_files
        or coverage.partially_discovered_files
        or truncated
        or parse_failed
        or unavailable
        or unsupported
        or files_without_cases
        or unsupported_frameworks
    )
    if discovery.status == TestDiscoveryStatus.FAILED:
        status = StaticCompletenessStatus.FAILED
    elif discovery.status == TestDiscoveryStatus.NOT_IMPLEMENTED:
        status = StaticCompletenessStatus.NOT_PERFORMED
    elif discovery.status == TestDiscoveryStatus.EMPTY:
        status = StaticCompletenessStatus.EMPTY
    elif discovery.status == TestDiscoveryStatus.PARTIAL or gaps:
        status = StaticCompletenessStatus.PARTIAL
    elif not discovery.test_cases:
        status = StaticCompletenessStatus.EMPTY
    else:
        status = StaticCompletenessStatus.COMPLETE
    limitations: list[str] = []
    if status == StaticCompletenessStatus.EMPTY:
        limitations.append(
            "Empty but complete discovery finished without test cases. "
            "Zero discovered tests does not prove the repository has no tests"
        )
    if status == StaticCompletenessStatus.FAILED:
        limitations.extend(discovery.limitations or ["Test discovery failed"])
    if truncated:
        limitations.append("Truncated test files were not fully discovered")
    if parse_failed:
        limitations.append("One or more test files failed to parse")
    if unsupported or unsupported_frameworks:
        limitations.append("Unsupported test files or frameworks were skipped")
    if unavailable:
        limitations.append("Some candidate test files were missing")
    explanation = (
        f"Discovery completeness is {status.value} "
        f"(upstream {discovery.status.value}). "
        f"Coverage reports {coverage.test_files_discovered} discovered files and "
        f"{coverage.test_cases_discovered} test cases, with "
        f"{coverage.parse_failures} parse failures, "
        f"{coverage.unsupported_files} unsupported files, and "
        f"{coverage.unavailable_files} unavailable files."
    )
    if status == StaticCompletenessStatus.EMPTY:
        explanation += (
            " Empty but complete discovery is different from failed or partial discovery."
        )
    return DiscoveryCompletenessAssessment(
        status=status,
        upstream_status=discovery.status,
        discovery_id=discovery.discovery_id,
        eligible_paths_considered=coverage.eligible_paths_considered,
        test_files_discovered=coverage.test_files_discovered,
        test_cases_discovered=coverage.test_cases_discovered,
        unsupported_files=coverage.unsupported_files,
        unavailable_files=coverage.unavailable_files,
        parse_failures=coverage.parse_failures,
        partially_discovered_files=coverage.partially_discovered_files,
        truncated_paths=truncated,
        unsupported_paths=unsupported,
        unavailable_paths=unavailable,
        parse_failed_paths=parse_failed,
        files_without_test_cases=files_without_cases,
        unsupported_framework_paths=unsupported_frameworks,
        inventory_complete=status
        in {StaticCompletenessStatus.COMPLETE, StaticCompletenessStatus.EMPTY},
        limitations=list(dict.fromkeys(limitations)),
        explanation=explanation,
    )


def _assess_relationships(
    relationships: TestRelationshipAnalysisResult | None,
    observations: list[RelationshipObservationReference],
) -> RelationshipCompletenessAssessment:
    if relationships is None:
        return RelationshipCompletenessAssessment(
            status=StaticCompletenessStatus.NOT_PERFORMED,
            limitations=["Relationship analysis result is missing"],
            explanation="Analysis not performed: relationship analysis was not supplied",
        )
    coverage = relationships.coverage
    unresolved = [item for item in observations if item.kind in _UNRESOLVED]
    ambiguous = [item for item in observations if item.kind in _AMBIGUOUS]
    dynamic = [item for item in observations if item.kind in _DYNAMIC]
    blocking = unresolved or ambiguous or dynamic
    if relationships.status == TestRelationshipAnalysisStatus.FAILED:
        status = StaticCompletenessStatus.FAILED
    elif relationships.status == TestRelationshipAnalysisStatus.EMPTY:
        status = StaticCompletenessStatus.EMPTY
    elif relationships.status == TestRelationshipAnalysisStatus.PARTIAL or blocking:
        status = StaticCompletenessStatus.PARTIAL
    else:
        status = StaticCompletenessStatus.COMPLETE
    limitations: list[str] = []
    if status == StaticCompletenessStatus.FAILED:
        limitations.extend(relationships.limitations or ["Relationship analysis failed"])
        limitations.append("Analysis failed")
    if status == StaticCompletenessStatus.EMPTY:
        limitations.append(
            "No relationship found after successful analysis. "
            "Absence of a relationship does not prove a test is irrelevant"
        )
    if coverage.test_cases_without_relationships:
        limitations.append(
            "No relationship found after successful analysis for "
            f"{coverage.test_cases_without_relationships} test case(s). "
            "That absence does not prove those tests are irrelevant"
        )
    if unresolved:
        limitations.append(
            f"Relationship unresolved for {len(unresolved)} observation(s)"
        )
    if ambiguous:
        limitations.append(f"Relationship ambiguous for {len(ambiguous)} observation(s)")
    if dynamic:
        limitations.append(
            f"Unsupported dynamic references: {len(dynamic)} observation(s)"
        )
    explanation = (
        f"Relationship completeness is {status.value} "
        f"(upstream {relationships.status.value}). "
        f"{coverage.test_cases_with_relationships} test case(s) have resolved "
        f"relationships and {coverage.test_cases_without_relationships} do not. "
        f"{len(unresolved)} unresolved, {len(ambiguous)} ambiguous, and "
        f"{len(dynamic)} unsupported dynamic observation(s) were retained."
    )
    if status == StaticCompletenessStatus.EMPTY or coverage.test_cases_without_relationships:
        explanation += (
            " No relationship found after successful analysis does not prove a test is irrelevant."
        )
    if unresolved:
        explanation += " Relationship unresolved observations were not recommended."
    if ambiguous:
        explanation += " Relationship ambiguous observations were not recommended."
    if dynamic:
        explanation += " Unsupported dynamic references were not treated as relationships."
    return RelationshipCompletenessAssessment(
        status=status,
        upstream_status=relationships.status,
        analysis_id=relationships.analysis_id,
        test_cases_considered=coverage.test_cases_considered,
        test_cases_with_relationships=coverage.test_cases_with_relationships,
        test_cases_without_relationships=coverage.test_cases_without_relationships,
        unresolved_observations=len(unresolved),
        ambiguous_observations=len(ambiguous),
        dynamic_observations=len(dynamic),
        file_level_observations=sum(
            item.scope.value == "file" for item in observations
        ),
        class_level_observations=sum(
            item.scope.value == "test_class" for item in observations
        ),
        external_or_stdlib_observations=coverage.external_or_stdlib_observations,
        analysis_performed=True,
        limitations=list(dict.fromkeys(limitations)),
        explanation=explanation,
    )


def _changed_paths(summary: BaseHeadChangeSummary) -> list[str]:
    paths = set(summary.added_files) | set(summary.modified_files) | set(summary.deleted_files)
    for change in summary.file_changes:
        if change.change_kind not in {
            FileRevisionChangeKind.UNCHANGED,
            FileRevisionChangeKind.COMPARISON_UNAVAILABLE,
        }:
            paths.add(change.path)
    return sorted(path for path in paths if not is_test_support_path(path))


def _file_mapped(path: str, mappings: list[TestImpactMapping]) -> bool:
    return any(path == item.changed_path or path == item.target_file_path for item in mappings)


def _symbol_mapped(symbol: object, mappings: list[TestImpactMapping]) -> bool:
    ids = {
        getattr(symbol, "head_symbol_id", None),
        getattr(symbol, "base_symbol_id", None),
    } - {None}
    for mapping in mappings:
        if ids and mapping.target_symbol_id in ids:
            return True
        if (
            mapping.target_symbol_name
            and mapping.target_symbol_name == symbol.name
            and mapping.target_file_path == symbol.file_path
        ):
            return True
    return False


def _assess_mapping(
    mapping: TestImpactMappingResult | None,
    change_summary: BaseHeadChangeSummary | None,
) -> tuple[ImpactMappingCompletenessAssessment, list[UnmappedChangedTarget]]:
    if mapping is None:
        return (
            ImpactMappingCompletenessAssessment(
                status=StaticCompletenessStatus.NOT_PERFORMED,
                limitations=["Test impact mapping result is missing"],
                explanation="Impact mapping was not supplied, so changed targets were not mapped",
            ),
            [],
        )
    coverage = mapping.coverage
    direct = sum(item.impact_type == TestImpactType.DIRECT for item in mapping.mappings)
    transitive = sum(
        item.impact_type == TestImpactType.TRANSITIVE for item in mapping.mappings
    )
    unavailable = list(change_summary.unavailable_files) if change_summary else []
    inventory_incomplete = coverage.repository_inventory_incomplete or bool(unavailable)
    gaps = bool(
        coverage.missing_dependency_paths
        or inventory_incomplete
        or coverage.traversal_incomplete
    )
    if mapping.status == TestImpactMappingStatus.FAILED:
        status = StaticCompletenessStatus.FAILED
    elif mapping.status == TestImpactMappingStatus.EMPTY:
        status = StaticCompletenessStatus.EMPTY
    elif mapping.status == TestImpactMappingStatus.PARTIAL or gaps:
        status = StaticCompletenessStatus.PARTIAL
    else:
        status = StaticCompletenessStatus.COMPLETE
    unmapped: list[UnmappedChangedTarget] = []
    unmapped_files: list[str] = []
    unmapped_symbols: list[str] = []
    limitations: list[str] = []
    if change_summary is None:
        limitations.append(
            "No change summary was supplied, so unmapped changed targets were "
            "not independently verified"
        )
    else:
        for path in _changed_paths(change_summary):
            if not _file_mapped(path, mapping.mappings):
                unmapped_files.append(path)
                unmapped.append(
                    UnmappedChangedTarget(
                        target_kind="file",
                        path=path,
                        explanation=(
                            f"No test mapping references changed production file {path}. "
                            "This does not mean the target has no tests"
                        ),
                    )
                )
        for symbol in change_summary.symbol_changes:
            if is_test_support_path(symbol.file_path):
                continue
            if _symbol_mapped(symbol, mapping.mappings):
                continue
            label = symbol.head_symbol_id or symbol.name
            unmapped_symbols.append(label)
            unmapped.append(
                UnmappedChangedTarget(
                    target_kind="symbol",
                    path=symbol.file_path,
                    symbol_id=symbol.head_symbol_id or symbol.base_symbol_id,
                    symbol_name=symbol.name,
                    explanation=(
                        f"No test mapping references changed production symbol {symbol.name}. "
                        "This does not mean the target has no tests"
                    ),
                )
            )
    if coverage.missing_dependency_paths:
        limitations.append(
            f"{coverage.missing_dependency_paths} dependency path(s) were missing"
        )
    if inventory_incomplete:
        limitations.append("Repository inventory or changed-file evidence was incomplete")
    if coverage.traversal_incomplete:
        limitations.append("Impact traversal was incomplete")
    if unmapped:
        limitations.append(
            f"{len(unmapped)} changed production target(s) have no reliable test mapping"
        )
    if status == StaticCompletenessStatus.FAILED:
        limitations.extend(mapping.limitations or ["Impact mapping failed"])
    explanation = (
        f"Impact-mapping completeness is {status.value} "
        f"(upstream {mapping.status.value}). "
        f"The mapping list contains {direct} direct and {transitive} transitive "
        f"mappings. Coverage reports {coverage.missing_dependency_paths} missing "
        "dependency paths. Unmapped targets are not claimed to have no tests."
    )
    assessment = ImpactMappingCompletenessAssessment(
        status=status,
        upstream_status=mapping.status,
        result_id=mapping.result_id,
        direct_mappings=direct,
        transitive_mappings=transitive,
        missing_dependency_paths=coverage.missing_dependency_paths,
        repository_inventory_incomplete=inventory_incomplete,
        traversal_incomplete=coverage.traversal_incomplete,
        change_summary_supplied=change_summary is not None,
        unmapped_changed_files=unmapped_files,
        unmapped_changed_symbols=unmapped_symbols,
        limitations=list(dict.fromkeys(limitations)),
        explanation=explanation,
    )
    return assessment, unmapped


def _evidence_quality(recommendation: object) -> RecommendationEvidenceQuality:
    if recommendation.confidence == TestRecommendationConfidence.LOW:
        return RecommendationEvidenceQuality.WEAK
    if recommendation.impact_type == TestImpactType.TRANSITIVE:
        return RecommendationEvidenceQuality.TRANSITIVE
    types = set(recommendation.relationship_types)
    if types == {TestCodeRelationshipType.IMPORTS_MODULE}:
        return RecommendationEvidenceQuality.DIRECT_MODULE
    return RecommendationEvidenceQuality.DIRECT_SYMBOL


def _relevant(
    recommendation: object,
    observations: list[RelationshipObservationReference],
) -> list[RelationshipObservationReference]:
    matched = []
    for observation in observations:
        if observation.test_file_path != recommendation.test_file_path:
            continue
        if (
            observation.test_case_id is not None
            and recommendation.test_case_id is not None
            and observation.test_case_id != recommendation.test_case_id
        ):
            continue
        matched.append(observation)
    return matched


def _assess_recommendations(
    recommendations: TestPrioritizationResult | None,
    observations: list[RelationshipObservationReference],
    discovery: DiscoveryCompletenessAssessment,
    relationships: RelationshipCompletenessAssessment,
    mapping: ImpactMappingCompletenessAssessment,
) -> list[RecommendationConfidenceAssessment]:
    if recommendations is None:
        return []
    assessed: list[RecommendationConfidenceAssessment] = []
    for item in recommendations.recommendations:
        relevant = _relevant(item, observations)
        evidence: dict[str, TestEvidenceReference] = {}
        for reference in item.evidence:
            evidence.setdefault(reference.evidence_id, reference)
        limitations = [
            _STATIC_LIMIT,
            "Assessed confidence equals the Phase 5.6.5 confidence. "
            "Distinct evidence sites are counted and do not raise confidence again",
        ]
        if discovery.status == StaticCompletenessStatus.PARTIAL:
            limitations.append("This recommendation is affected by partial test discovery")
        if discovery.status in {
            StaticCompletenessStatus.FAILED,
            StaticCompletenessStatus.NOT_PERFORMED,
        }:
            limitations.append("This recommendation is affected by missing or failed discovery")
        if relevant:
            limitations.append(
                "Unresolved or ambiguous relationship observations affect this recommendation"
            )
        if mapping.missing_dependency_paths and item.impact_type == TestImpactType.TRANSITIVE:
            limitations.append("A missing dependency path limits this transitive recommendation")
        if mapping.status == StaticCompletenessStatus.PARTIAL:
            limitations.append("Impact mapping was partial for this recommendation")
        quality = _evidence_quality(item)
        assessed.append(
            RecommendationConfidenceAssessment(
                recommendation_id=item.recommendation_id,
                score=item.score,
                priority=item.priority,
                priority_label=item.priority_label,
                confidence=item.confidence,
                evidence_quality=quality,
                impact_type=item.impact_type,
                distinct_evidence_sites=len(evidence),
                relevant_observation_ids=[ref.observation_id for ref in relevant],
                evidence=sorted(
                    evidence.values(),
                    key=lambda ref: (
                        ref.file_path or "",
                        ref.start_line or 0,
                        ref.evidence_id,
                    ),
                ),
                limitations=list(dict.fromkeys(limitations)),
                explanation=(
                    f"Recommendation {item.recommendation_id} keeps score {item.score} "
                    f"and priority {item.priority.value}. Confidence remains "
                    f"{item.confidence.value}. Evidence quality is {quality.value} "
                    f"from {item.impact_type.value} evidence at "
                    f"{len(evidence)} distinct site(s). "
                    f"Relationship analysis status is {relationships.status.value}."
                ),
            )
        )
    assessed.sort(key=lambda item: item.recommendation_id)
    return assessed


def _identity_problems(
    *,
    repository_id: str,
    base_revision: str,
    head_revision: str,
    discovery: TestDiscoveryResult | None,
    relationships: TestRelationshipAnalysisResult | None,
    mapping: TestImpactMappingResult | None,
    recommendations: TestPrioritizationResult | None,
    change_summary: BaseHeadChangeSummary | None,
) -> list[str]:
    problems: list[str] = []
    if discovery is not None and (
        discovery.repository_id != repository_id or discovery.revision != head_revision
    ):
        problems.append("Discovery repository or revision does not match the request")
    if relationships is not None and (
        relationships.repository_id != repository_id
        or relationships.revision != head_revision
    ):
        problems.append(
            "Relationship analysis repository or revision does not match the request"
        )
    if mapping is not None and (
        mapping.repository_id != repository_id
        or mapping.base_revision != base_revision
        or mapping.revision != head_revision
    ):
        problems.append("Impact mapping repository or revision does not match the request")
    if recommendations is not None and (
        recommendations.repository_id != repository_id
        or recommendations.base_revision != base_revision
        or recommendations.revision != head_revision
    ):
        problems.append(
            "Recommendation repository or revision does not match the request"
        )
    if change_summary is not None and (
        change_summary.repository_id != repository_id
        or change_summary.base_revision != base_revision
        or change_summary.head_revision != head_revision
    ):
        problems.append("Change summary repository or revision does not match the request")
    return problems


def assess_test_reliability(
    *,
    repository_id: str,
    base_revision: str,
    head_revision: str,
    discovery: TestDiscoveryResult | None = None,
    relationships: TestRelationshipAnalysisResult | None = None,
    impact_mapping: TestImpactMappingResult | None = None,
    recommendations: TestPrioritizationResult | None = None,
    change_summary: BaseHeadChangeSummary | None = None,
    analyzed_at: object | None = None,
) -> TestReliabilityAssessmentResult:
    """Assess reliability from already-built upstream results."""
    observations = _collect_observations(relationships, impact_mapping, recommendations)
    discovery_assessment = _assess_discovery(discovery)
    relationship_assessment = _assess_relationships(relationships, observations)
    mapping_assessment, unmapped = _assess_mapping(impact_mapping, change_summary)
    recommendation_assessments = _assess_recommendations(
        recommendations,
        observations,
        discovery_assessment,
        relationship_assessment,
        mapping_assessment,
    )
    identity = _identity_problems(
        repository_id=repository_id,
        base_revision=base_revision,
        head_revision=head_revision,
        discovery=discovery,
        relationships=relationships,
        mapping=impact_mapping,
        recommendations=recommendations,
        change_summary=change_summary,
    )
    caps: list[tuple[RecommendationReliabilityStatus, str]] = []

    def cap(level: RecommendationReliabilityStatus, reason: str) -> None:
        caps.append((level, reason))

    if discovery is None:
        cap(
            RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE,
            "Missing required test discovery",
        )
    if relationships is None:
        cap(
            RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE,
            "Missing required relationship analysis",
        )
    if impact_mapping is None:
        cap(
            RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE,
            "Missing required impact mapping",
        )
    if recommendations is None:
        cap(
            RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE,
            "Missing required recommendation result",
        )
    for problem in identity:
        cap(RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE, problem)
    if discovery_assessment.status in {
        StaticCompletenessStatus.FAILED,
        StaticCompletenessStatus.NOT_PERFORMED,
    }:
        cap(
            RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE,
            "Failed or missing discovery cannot support high reliability",
        )
    if relationship_assessment.status in {
        StaticCompletenessStatus.FAILED,
        StaticCompletenessStatus.NOT_PERFORMED,
    }:
        cap(
            RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE,
            "Failed or missing relationship analysis cannot support high reliability",
        )
    if mapping_assessment.status in {
        StaticCompletenessStatus.FAILED,
        StaticCompletenessStatus.NOT_PERFORMED,
    }:
        cap(
            RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE,
            "Failed or missing impact mapping cannot support high reliability",
        )
    if (
        recommendations is not None
        and recommendations.status.value == "failed"
    ):
        cap(
            RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE,
            "Failed recommendations cannot support high reliability",
        )
    upstream_incomplete = any(
        item.status
        in {
            StaticCompletenessStatus.PARTIAL,
            StaticCompletenessStatus.FAILED,
            StaticCompletenessStatus.NOT_PERFORMED,
        }
        for item in (discovery_assessment, relationship_assessment, mapping_assessment)
    )
    emitted = recommendation_assessments
    if not emitted and (recommendations is None or upstream_incomplete):
        cap(
            RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE,
            "Empty recommendations caused by incomplete or missing upstream analysis",
        )
    elif not emitted:
        cap(
            RecommendationReliabilityStatus.MEDIUM,
            "An empty recommendation result does not receive high reliability",
        )
    if discovery_assessment.status == StaticCompletenessStatus.PARTIAL:
        cap(
            RecommendationReliabilityStatus.LOW,
            "Partial discovery reduces overall reliability",
        )
    if relationship_assessment.status == StaticCompletenessStatus.PARTIAL:
        cap(
            RecommendationReliabilityStatus.LOW,
            "Partial relationship analysis reduces overall reliability",
        )
    if mapping_assessment.status == StaticCompletenessStatus.PARTIAL:
        cap(
            RecommendationReliabilityStatus.LOW,
            "Partial impact mapping reduces overall reliability",
        )
    if recommendations is not None and recommendations.status.value == "partial":
        cap(
            RecommendationReliabilityStatus.LOW,
            "Partial recommendations reduce overall reliability",
        )
    blocking_count = (
        relationship_assessment.unresolved_observations
        + relationship_assessment.ambiguous_observations
        + relationship_assessment.dynamic_observations
    )
    if blocking_count >= _NUMEROUS:
        cap(
            RecommendationReliabilityStatus.LOW,
            "Numerous unresolved or ambiguous observations reduce overall reliability",
        )
    elif blocking_count:
        cap(
            RecommendationReliabilityStatus.MEDIUM,
            "Unresolved or ambiguous observations are visible and prevent high reliability",
        )
    if emitted and all(
        item.confidence == TestRecommendationConfidence.LOW for item in emitted
    ):
        cap(
            RecommendationReliabilityStatus.LOW,
            "Every recommendation has only weak low-confidence evidence",
        )
    elif emitted and any(
        item.confidence != TestRecommendationConfidence.HIGH for item in emitted
    ):
        cap(
            RecommendationReliabilityStatus.MEDIUM,
            "A recommendation below high confidence prevents high overall reliability",
        )
    if mapping_assessment.missing_dependency_paths:
        cap(
            RecommendationReliabilityStatus.MEDIUM,
            "Missing dependency paths prevent high reliability",
        )
    if (
        mapping_assessment.repository_inventory_incomplete
        or mapping_assessment.traversal_incomplete
    ):
        cap(
            RecommendationReliabilityStatus.MEDIUM,
            "Incomplete repository inventory or traversal prevents high reliability",
        )
    if unmapped:
        cap(
            RecommendationReliabilityStatus.MEDIUM,
            "Unmapped changed production targets prevent high reliability",
        )
    if change_summary is None:
        cap(
            RecommendationReliabilityStatus.MEDIUM,
            "No change summary was supplied, so unmapped targets were not verified",
        )
    if relationship_assessment.test_cases_without_relationships:
        cap(
            RecommendationReliabilityStatus.MEDIUM,
            "Some tests have no production relationship after analysis; "
            "that absence does not prove they are irrelevant",
        )
    status = RecommendationReliabilityStatus.HIGH
    for level, _reason in caps:
        status = _worse(status, level)
    if not caps:
        explanation = (
            "Overall reliability is high: discovery, relationship analysis, "
            "impact mapping, and recommendations are complete, every "
            "recommendation is high confidence, and every supplied changed "
            "production target is mapped. A high-confidence recommendation "
            "does not by itself create this status."
        )
    else:
        explanation = (
            f"Overall reliability is {status.value}. "
            + " ".join(reason for _level, reason in caps)
        )
    limitations = [
        _STATIC_LIMIT,
        *identity,
        *discovery_assessment.limitations,
        *relationship_assessment.limitations,
        *mapping_assessment.limitations,
        *(reason for _level, reason in caps),
    ]
    if status == RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE:
        limitations.append(
            "Insufficient evidence: the recommendation result is not reliable "
            "enough to treat as complete"
        )
    evidence: dict[str, TestEvidenceReference] = {}
    for item in recommendation_assessments:
        for reference in item.evidence:
            evidence.setdefault(reference.evidence_id, reference)
    if discovery is not None:
        for test_file in discovery.test_files:
            for reference in test_file.evidence:
                evidence.setdefault(reference.evidence_id, reference)
    fingerprint = "|".join(
        [
            *(item.recommendation_id for item in recommendation_assessments),
            *(item.observation_id for item in observations),
            *(f"{item.target_kind}:{item.path}:{item.symbol_id}" for item in unmapped),
        ]
    )
    return TestReliabilityAssessmentResult(
        result_id="testrel:"
        + _digest(
            repository_id,
            base_revision,
            head_revision,
            discovery.discovery_id if discovery else "",
            relationships.analysis_id if relationships else "",
            impact_mapping.result_id if impact_mapping else "",
            recommendations.result_id if recommendations else "",
            fingerprint,
        ),
        repository_id=repository_id,
        base_revision=base_revision,
        revision=head_revision,
        status=status,
        analyzed_at=analyzed_at,
        discovery=discovery_assessment,
        relationships=relationship_assessment,
        impact_mapping=mapping_assessment,
        recommendation_assessments=recommendation_assessments,
        unmapped_changed_targets=sorted(
            unmapped,
            key=lambda item: (item.target_kind, item.path, item.symbol_id or ""),
        ),
        unresolved_observations=[item for item in observations if item.kind in _UNRESOLVED],
        ambiguous_observations=[item for item in observations if item.kind in _AMBIGUOUS],
        evidence=sorted(
            evidence.values(),
            key=lambda item: (item.file_path or "", item.start_line or 0, item.evidence_id),
        ),
        applied_caps=[reason for _level, reason in caps],
        limitations=list(dict.fromkeys(limitations)),
        explanation=explanation,
    )
