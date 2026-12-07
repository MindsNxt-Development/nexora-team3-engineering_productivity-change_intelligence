"""Phase 5.6.4 — pure deterministic test impact mapping.

Consumes Phase 5.4 impact, Phase 5.6.2 discovery, and Phase 5.6.3 resolved
relationships. It performs no parsing, resolution, test execution, or
repository I/O.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha1

from app.change_intelligence.schemas.impact import (
    ImpactAnalysisStatus,
    ImpactConfidence,
    ImpactEffectKind,
    ImpactFinding,
)
from app.change_intelligence.schemas.repository_impact import (
    TraversalCompleteness,
    UnifiedImpactAnalysisResult,
)
from app.change_intelligence.schemas.test_impact import (
    TestImpactMapping,
    TestImpactMappingCoverage,
    TestImpactMappingResult,
    TestImpactMappingStatus,
    TestImpactType,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestCase,
    TestCodeRelationship,
    TestCodeRelationshipType,
    TestDiscoveryResult,
    TestDiscoveryStatus,
    TestRecommendationConfidence,
    TestRelationshipAnalysisResult,
    TestRelationshipAnalysisStatus,
    TestRelationshipObservationKind,
    TestRelationshipScope,
    TestRelationshipStrength,
    TestRelationshipTargetKind,
)

_CONFIDENCE_RANK = {
    TestRecommendationConfidence.NONE: 0,
    TestRecommendationConfidence.LOW: 1,
    TestRecommendationConfidence.MEDIUM: 2,
    TestRecommendationConfidence.HIGH: 3,
}
_IMPACT_CONFIDENCE = {
    ImpactConfidence.NONE: TestRecommendationConfidence.NONE,
    ImpactConfidence.LOW: TestRecommendationConfidence.LOW,
    ImpactConfidence.MEDIUM: TestRecommendationConfidence.MEDIUM,
    ImpactConfidence.HIGH: TestRecommendationConfidence.HIGH,
}
_SCOPE_ORDER = {
    TestRelationshipScope.TEST_CASE: 0,
    TestRelationshipScope.TEST_CLASS: 1,
    TestRelationshipScope.FILE: 2,
}
_IMPACT_ORDER = {TestImpactType.DIRECT: 0, TestImpactType.TRANSITIVE: 1}

_BASE_LIMITATIONS = [
    "Test impact mappings are deterministic static evidence only; they do not "
    "prove test execution, behavioural coverage, or measured code coverage",
    "Mappings identify relevance only; they do not prioritize tests or define "
    "execution order",
    "File- and class-scope relationships remain at their original scope and are "
    "never copied onto individual test cases",
    "Unresolved, ambiguous, external, standard-library, and unsupported "
    "observations never produce confident mappings",
]


def _digest(*parts: object) -> str:
    return sha1("|".join(str(part) for part in parts).encode()).hexdigest()[:16]


def _minimum_confidence(
    *values: TestRecommendationConfidence,
) -> TestRecommendationConfidence:
    return min(values, key=lambda value: _CONFIDENCE_RANK[value])


def _relationship_confidence(
    relationship: TestCodeRelationship,
    *,
    impact_type: TestImpactType,
    finding: ImpactFinding | None,
) -> TestRecommendationConfidence:
    confidence = relationship.confidence
    if relationship.strength == TestRelationshipStrength.WEAK:
        confidence = _minimum_confidence(
            confidence, TestRecommendationConfidence.LOW
        )
    if finding is not None:
        confidence = _minimum_confidence(
            confidence, _IMPACT_CONFIDENCE[finding.confidence]
        )
    if impact_type == TestImpactType.TRANSITIVE:
        confidence = _minimum_confidence(
            confidence, TestRecommendationConfidence.MEDIUM
        )
    return confidence


@dataclass(frozen=True)
class _ImpactMatch:
    impact_type: TestImpactType
    finding: ImpactFinding | None
    changed_path: str
    explanation: str
    limitations: tuple[str, ...] = ()


def _finding_match(
    relationship: TestCodeRelationship,
    finding: ImpactFinding,
) -> bool:
    if relationship.target_kind == TestRelationshipTargetKind.MODULE:
        return finding.impacted_path == relationship.target_file_path
    return bool(
        relationship.target_symbol_id
        and finding.impacted_symbol is not None
        and finding.impacted_symbol.symbol_id == relationship.target_symbol_id
    )


def _matches_for_relationship(
    relationship: TestCodeRelationship,
    impact: UnifiedImpactAnalysisResult,
) -> list[_ImpactMatch]:
    matches: list[_ImpactMatch] = []

    # Exact changed-symbol identity. No name/path fallback is allowed.
    if relationship.target_kind != TestRelationshipTargetKind.MODULE:
        for change in impact.change_summary.symbol_changes:
            if (
                relationship.target_symbol_id
                and change.head_symbol_id == relationship.target_symbol_id
            ):
                matches.append(
                    _ImpactMatch(
                        impact_type=TestImpactType.DIRECT,
                        finding=None,
                        changed_path=change.file_path,
                        explanation=(
                            f"Resolved {relationship.relationship_type.value} "
                            f"relationship targets changed "
                            f"{relationship.target_kind.value} "
                            f"'{relationship.target_symbol_name or change.name}'"
                        ),
                    )
                )

    # A module relationship can match a changed file, but remains module-level.
    if relationship.target_kind == TestRelationshipTargetKind.MODULE:
        changed_files = {
            *impact.change_summary.added_files,
            *impact.change_summary.modified_files,
            *impact.change_summary.deleted_files,
        }
        if relationship.target_file_path in changed_files:
            matches.append(
                _ImpactMatch(
                    impact_type=TestImpactType.DIRECT,
                    finding=None,
                    changed_path=relationship.target_file_path or "",
                    explanation=(
                        "Resolved module import targets changed production module "
                        f"'{relationship.target_module_id}'"
                    ),
                    limitations=(
                        "Module-level impact does not prove that a particular "
                        "production symbol is tested",
                    ),
                )
            )

    for finding in impact.findings:
        if finding.resolution_status not in {None, "resolved"}:
            continue
        if not _finding_match(relationship, finding):
            continue
        impact_type = (
            TestImpactType.TRANSITIVE
            if finding.impact_effect == ImpactEffectKind.INDIRECT
            else TestImpactType.DIRECT
        )
        limitations: list[str] = []
        if impact_type == TestImpactType.TRANSITIVE and not finding.dependency_path:
            limitations.append(
                "Phase 5.4 identified transitive impact but supplied no dependency path"
            )
        matches.append(
            _ImpactMatch(
                impact_type=impact_type,
                finding=finding,
                changed_path=finding.changed_path or relationship.target_file_path or "",
                explanation=(
                    f"Relationship target is a Phase 5.4 "
                    f"{impact_type.value} impact finding: {finding.explanation}"
                ),
                limitations=tuple(limitations),
            )
        )

    # Deduplicate a changed-symbol/file match when its depth-0 changed-component
    # finding carries the same logical direct evidence. Prefer the finding.
    by_identity: dict[tuple[str, str], _ImpactMatch] = {}
    for match in matches:
        key = (match.impact_type.value, match.changed_path)
        prior = by_identity.get(key)
        if prior is None or (prior.finding is None and match.finding is not None):
            by_identity[key] = match
    return sorted(
        by_identity.values(),
        key=lambda item: (
            _IMPACT_ORDER[item.impact_type],
            item.changed_path,
            item.finding.finding_id if item.finding else "",
        ),
    )


def _build_mapping(
    *,
    relationship: TestCodeRelationship,
    match: _ImpactMatch,
    repository_id: str,
    revision: str,
    cases_by_id: dict[str, TestCase],
) -> TestImpactMapping:
    finding = match.finding
    case = cases_by_id.get(relationship.test_case_id or "")
    target_identity = (
        relationship.target_symbol_id
        or f"module:{relationship.target_module_id}:{relationship.target_file_path}"
    )
    mapping_id = "testimpact:" + _digest(
        repository_id,
        revision,
        relationship.test_file_path,
        relationship.scope.value,
        relationship.test_case_id or "",
        relationship.relationship_type.value,
        target_identity,
        match.impact_type.value,
        match.changed_path,
    )
    limitations = list(
        dict.fromkeys(
            [
                *relationship.limitations,
                *match.limitations,
                "Mapping confidence is qualitative relationship evidence, not a "
                "probability or measured test coverage",
            ]
        )
    )
    return TestImpactMapping(
        mapping_id=mapping_id,
        repository_id=repository_id,
        revision=revision,
        test_file_id=relationship.test_file_id or relationship.test_file_path or "",
        test_file_path=relationship.test_file_path or "",
        test_case_id=relationship.test_case_id,
        test_name=case.name if case else None,
        test_qualname=(case.qualname or case.name) if case else None,
        scope=relationship.scope,
        target_file_path=relationship.target_file_path or "",
        target_module_id=relationship.target_module_id,
        target_symbol_id=relationship.target_symbol_id,
        target_symbol_name=relationship.target_symbol_name,
        target_kind=relationship.target_kind,
        impact_type=match.impact_type,
        relationship_id=relationship.relationship_id,
        relationship_type=relationship.relationship_type,
        impact_finding_id=finding.finding_id if finding else None,
        changed_path=match.changed_path,
        confidence=_relationship_confidence(
            relationship, impact_type=match.impact_type, finding=finding
        ),
        relationship_evidence=sorted(
            relationship.evidence,
            key=lambda item: (
                item.file_path or "",
                item.start_line or 0,
                item.reference,
                item.evidence_id,
            ),
        ),
        impact_evidence=sorted(
            finding.evidence if finding else [],
            key=lambda item: (
                item.source_file_path or "",
                item.target_file_path or "",
                item.start_line or 0,
                item.method,
            ),
        ),
        dependency_path=list(finding.dependency_path) if finding else [],
        limitations=limitations,
        explanation=(
            f"{match.explanation}. Test evidence: {relationship.explanation}"
        ),
    )


def _failed_result(
    *,
    repository_id: str,
    base_revision: str,
    revision: str,
    impact: UnifiedImpactAnalysisResult | None,
    discovery: TestDiscoveryResult | None,
    relationships: TestRelationshipAnalysisResult | None,
    analyzed_at: datetime,
    limitations: list[str],
    explanation: str,
) -> TestImpactMappingResult:
    return TestImpactMappingResult(
        result_id="testimpactresult:"
        + _digest(repository_id, base_revision, revision, "failed"),
        repository_id=repository_id,
        base_revision=base_revision,
        revision=revision,
        status=TestImpactMappingStatus.FAILED,
        analyzed_at=analyzed_at,
        impact_analysis_id=impact.analysis_id if impact else None,
        discovery_id=discovery.discovery_id if discovery else None,
        relationship_analysis_id=relationships.analysis_id if relationships else None,
        coverage=TestImpactMappingCoverage(
            discovery_status=discovery.status if discovery else None,
            relationship_status=relationships.status if relationships else None,
            repository_impact_status=impact.status.value if impact else None,
            limitations=limitations,
            explanation="Required mapping input was unavailable or failed",
        ),
        limitations=limitations,
        explanation=explanation,
    )


def map_test_impact(
    *,
    impact: UnifiedImpactAnalysisResult | None,
    discovery: TestDiscoveryResult | None,
    relationships: TestRelationshipAnalysisResult | None,
    analyzed_at: datetime | None = None,
) -> TestImpactMappingResult:
    """Map resolved test relationships to exact Phase 5.4 impact identities."""
    analyzed_at = analyzed_at or datetime.now(tz=UTC)
    if impact is not None:
        repository_id = impact.repository_id
        base_revision = impact.base_revision
        revision = impact.head_revision
    elif discovery is not None:
        repository_id = discovery.repository_id
        base_revision = discovery.revision
        revision = discovery.revision
    elif relationships is not None:
        repository_id = relationships.repository_id
        base_revision = relationships.revision
        revision = relationships.revision
    else:
        return _failed_result(
            repository_id="unknown",
            base_revision="unknown",
            revision="unknown",
            impact=None,
            discovery=None,
            relationships=None,
            analyzed_at=analyzed_at,
            limitations=["Repository impact, discovery, and relationship inputs missing"],
            explanation="No test impact mapping inputs were supplied",
        )

    missing: list[str] = []
    if impact is None:
        missing.append("Phase 5.4 repository impact analysis is missing")
    if discovery is None:
        missing.append("Phase 5.6.2 test discovery result is missing")
    if relationships is None:
        missing.append("Phase 5.6.3 relationship analysis is missing")
    if missing:
        return _failed_result(
            repository_id=repository_id,
            base_revision=base_revision,
            revision=revision,
            impact=impact,
            discovery=discovery,
            relationships=relationships,
            analyzed_at=analyzed_at,
            limitations=missing,
            explanation="Required test impact mapping input is missing",
        )
    assert impact is not None and discovery is not None and relationships is not None

    identity_errors: list[str] = []
    if discovery.repository_id != impact.repository_id:
        identity_errors.append("Discovery repository identity does not match impact")
    if relationships.repository_id != impact.repository_id:
        identity_errors.append("Relationship repository identity does not match impact")
    if discovery.revision != impact.head_revision:
        identity_errors.append("Discovery revision does not match impact head revision")
    if relationships.revision != impact.head_revision:
        identity_errors.append(
            "Relationship revision does not match impact head revision"
        )
    if relationships.discovery_id != discovery.discovery_id:
        identity_errors.append(
            "Relationship analysis does not reference the supplied discovery result"
        )
    if identity_errors:
        return _failed_result(
            repository_id=repository_id,
            base_revision=base_revision,
            revision=revision,
            impact=impact,
            discovery=discovery,
            relationships=relationships,
            analyzed_at=analyzed_at,
            limitations=identity_errors,
            explanation="Input identities are inconsistent",
        )

    if impact.status in {
        ImpactAnalysisStatus.FAILED,
        ImpactAnalysisStatus.NOT_IMPLEMENTED,
    }:
        return _failed_result(
            repository_id=repository_id,
            base_revision=base_revision,
            revision=revision,
            impact=impact,
            discovery=discovery,
            relationships=relationships,
            analyzed_at=analyzed_at,
            limitations=[
                *impact.limitations,
                "Repository impact analysis failed",
            ],
            explanation="Cannot map tests without repository impact evidence",
        )
    if discovery.status in {
        TestDiscoveryStatus.FAILED,
        TestDiscoveryStatus.NOT_IMPLEMENTED,
    }:
        return _failed_result(
            repository_id=repository_id,
            base_revision=base_revision,
            revision=revision,
            impact=impact,
            discovery=discovery,
            relationships=relationships,
            analyzed_at=analyzed_at,
            limitations=[
                *discovery.limitations,
                "Test discovery failed or is not implemented",
            ],
            explanation="Cannot map tests without reliable discovery",
        )
    if relationships.status == TestRelationshipAnalysisStatus.FAILED:
        return _failed_result(
            repository_id=repository_id,
            base_revision=base_revision,
            revision=revision,
            impact=impact,
            discovery=discovery,
            relationships=relationships,
            analyzed_at=analyzed_at,
            limitations=[
                *relationships.limitations,
                "Relationship analysis failed",
            ],
            explanation="Cannot map tests without relationship analysis",
        )

    cases_by_id = {case.test_case_id: case for case in discovery.test_cases}
    mapping_by_id: dict[str, TestImpactMapping] = {}
    mapped_relationship_ids: set[str] = set()
    missing_paths = 0
    for relationship in relationships.relationships:
        for match in _matches_for_relationship(relationship, impact):
            mapping = _build_mapping(
                relationship=relationship,
                match=match,
                repository_id=repository_id,
                revision=revision,
                cases_by_id=cases_by_id,
            )
            prior = mapping_by_id.get(mapping.mapping_id)
            if prior is None:
                mapping_by_id[mapping.mapping_id] = mapping
            else:
                # Stable logical mapping: preserve distinct evidence only.
                relationship_evidence = {
                    item.evidence_id: item
                    for item in [
                        *prior.relationship_evidence,
                        *mapping.relationship_evidence,
                    ]
                }
                impact_evidence = {
                    (
                        item.source_file_path,
                        item.target_file_path,
                        item.start_line,
                        item.method,
                        item.explanation,
                    ): item
                    for item in [*prior.impact_evidence, *mapping.impact_evidence]
                }
                mapping_by_id[mapping.mapping_id] = prior.model_copy(
                    update={
                        "relationship_evidence": sorted(
                            relationship_evidence.values(),
                            key=lambda item: (
                                item.file_path or "",
                                item.start_line or 0,
                                item.evidence_id,
                            ),
                        ),
                        "impact_evidence": sorted(
                            impact_evidence.values(),
                            key=lambda item: (
                                item.source_file_path or "",
                                item.start_line or 0,
                                item.method,
                            ),
                        ),
                    }
                )
            mapped_relationship_ids.add(relationship.relationship_id)
            if (
                mapping.impact_type == TestImpactType.TRANSITIVE
                and not mapping.dependency_path
            ):
                missing_paths += 1

    mappings = sorted(
        mapping_by_id.values(),
        key=lambda item: (
            item.test_file_path,
            _SCOPE_ORDER[item.scope],
            item.test_qualname or item.test_case_id or "",
            _IMPACT_ORDER[item.impact_type],
            item.target_file_path,
            item.target_symbol_name or item.target_module_id or "",
            item.changed_path or "",
            item.mapping_id,
        ),
    )
    observations = sorted(
        relationships.observations,
        key=lambda item: (
            item.test_file_path,
            item.line or 0,
            item.column or 0,
            item.kind.value,
            item.observation_id,
        ),
    )
    blocking_observation_kinds = {
        TestRelationshipObservationKind.UNRESOLVED_IMPORT,
        TestRelationshipObservationKind.AMBIGUOUS_IMPORT,
        TestRelationshipObservationKind.UNRESOLVED_IMPORTED_NAME,
        TestRelationshipObservationKind.DYNAMIC_IMPORT,
        TestRelationshipObservationKind.UNRESOLVED_REFERENCE,
        TestRelationshipObservationKind.AMBIGUOUS_REFERENCE,
        TestRelationshipObservationKind.DYNAMIC_REFERENCE,
        TestRelationshipObservationKind.UNSUPPORTED_RECEIVER,
    }
    blocking_observations = [
        item for item in observations if item.kind in blocking_observation_kinds
    ]

    repository_incomplete = bool(
        impact.coverage.incomplete_coverage
        or impact.coverage.missing_files
        or impact.coverage.truncated_files
        or impact.coverage.unsupported_paths
        or impact.coverage.binary_paths
        or impact.change_summary.unavailable_files
    )
    traversal_incomplete = (
        impact.traversal.completeness != TraversalCompleteness.COMPLETE
        or impact.traversal.truncated
    )
    limitations = list(_BASE_LIMITATIONS)
    incomplete_reasons: list[str] = []
    if discovery.status == TestDiscoveryStatus.PARTIAL:
        incomplete_reasons.append("Test discovery was partial")
        limitations.extend(discovery.limitations)
    if relationships.status == TestRelationshipAnalysisStatus.PARTIAL:
        incomplete_reasons.append("Test relationship analysis was partial")
        limitations.extend(relationships.limitations)
    if impact.status == ImpactAnalysisStatus.PARTIAL:
        incomplete_reasons.append("Repository impact analysis was partial")
    if repository_incomplete:
        incomplete_reasons.append("Repository inventory/impact evidence was incomplete")
        limitations.extend(impact.coverage.limitations)
    if traversal_incomplete:
        incomplete_reasons.append(
            f"Impact traversal was {impact.traversal.completeness.value}"
        )
        limitations.extend(impact.traversal.limitations)
    if missing_paths:
        incomplete_reasons.append(
            f"{missing_paths} transitive mapping(s) lacked dependency paths"
        )
    if blocking_observations:
        limitations.append(
            f"{len(blocking_observations)} unresolved/ambiguous/unsupported "
            "relationship observation(s) retained without mapping"
        )
    limitations = list(dict.fromkeys(limitations))

    incomplete = bool(incomplete_reasons or blocking_observations)
    if mappings:
        status = (
            TestImpactMappingStatus.PARTIAL
            if incomplete
            else TestImpactMappingStatus.COMPLETE
        )
    else:
        status = (
            TestImpactMappingStatus.PARTIAL
            if incomplete
            else TestImpactMappingStatus.EMPTY
        )
        if status == TestImpactMappingStatus.EMPTY:
            limitations.append(
                "Complete inputs produced no test relationships matching changed "
                "or impacted production targets"
            )

    coverage = TestImpactMappingCoverage(
        discovery_status=discovery.status,
        relationship_status=relationships.status,
        repository_impact_status=impact.status.value,
        repository_inventory_incomplete=repository_incomplete,
        traversal_incomplete=traversal_incomplete,
        mappings_emitted=len(mappings),
        direct_mappings=sum(
            item.impact_type == TestImpactType.DIRECT for item in mappings
        ),
        transitive_mappings=sum(
            item.impact_type == TestImpactType.TRANSITIVE for item in mappings
        ),
        test_case_mappings=sum(
            item.scope == TestRelationshipScope.TEST_CASE for item in mappings
        ),
        test_class_mappings=sum(
            item.scope == TestRelationshipScope.TEST_CLASS for item in mappings
        ),
        file_mappings=sum(
            item.scope == TestRelationshipScope.FILE for item in mappings
        ),
        relationships_considered=len(relationships.relationships),
        relationships_mapped=len(mapped_relationship_ids),
        unresolved_observations_retained=len(blocking_observations),
        missing_dependency_paths=missing_paths,
        limitations=list(dict.fromkeys(incomplete_reasons)),
    )
    fingerprint = "|".join(
        [
            *(mapping.mapping_id for mapping in mappings),
            *(observation.observation_id for observation in observations),
        ]
    )
    return TestImpactMappingResult(
        result_id="testimpactresult:"
        + _digest(
            repository_id,
            base_revision,
            revision,
            impact.analysis_id,
            discovery.discovery_id,
            relationships.analysis_id,
            fingerprint,
        ),
        repository_id=repository_id,
        base_revision=base_revision,
        revision=revision,
        status=status,
        analyzed_at=analyzed_at,
        impact_analysis_id=impact.analysis_id,
        discovery_id=discovery.discovery_id,
        relationship_analysis_id=relationships.analysis_id,
        mappings=mappings,
        unmapped_observations=[] if status == TestImpactMappingStatus.EMPTY else observations,
        coverage=coverage,
        limitations=limitations,
        explanation=(
            f"Mapped {len(mappings)} test-scope relationship(s): "
            f"{coverage.direct_mappings} direct and "
            f"{coverage.transitive_mappings} transitive; retained "
            f"{len(observations)} unmapped observation(s)"
        ),
    )
