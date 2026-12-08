"""Phase 5.6.5 — pure deterministic test recommendation and prioritization.

Consumes a Phase 5.6.4 mapping result. It does not rediscover tests, resolve
relationships, traverse dependencies, execute repository code, or execute tests.

Scoring and aggregation
-----------------------
Evidence points are fixed:

- direct function call: 100
- direct method call: 100
- direct class instantiation: 100
- direct symbol reference: 75
- direct symbol import: 65
- direct module import: 60
- non-weak transitive relationship: 45
- weak relationship (low confidence or an explicit weak/inferred limitation): 25

A mapping with confidence ``none``, or a relationship type outside this table,
receives no points and cannot become a recommendation.

Logical recommendation identity is repository + head revision + test file +
scope + test case + direct/transitive impact type. Different cases, scopes,
and impact types are never merged.

Within one identity:

1. Evidence is deduplicated by evidence ID. Repeated IDs add nothing.
2. Points are awarded once per relationship type, not once per evidence site
   or dependency path.
3. The numeric score is the maximum category score. Categories are not summed,
   so additional evidence cannot inflate the score without limit.
4. Every distinct changed path, symbol, relationship, mapping, and evidence
   reference is retained.
5. Two or more distinct evidence sites supporting the governing category may
   raise confidence by one step. Priority is calculated before that raise, so
   confidence strengthening cannot change priority.

Priority, using the governing (maximum-point) category and its original
confidence:

- P0 Critical: direct high-confidence function call, method call, or
  instantiation of a changed symbol.
- P1 High: direct module import, symbol import, or symbol reference; or a
  non-weak transitive call, method call, or instantiation.
- P2 Medium: another transitive relationship, or a direct call/instantiation
  whose confidence is only medium.
- P3 Low: weak/low-confidence evidence.

Any other combination receives the nearest lower priority and records that the
classification was conservative.

Ordering is priority (P0 first), score descending, file, scope, qualified test
name, direct before transitive, then recommendation ID.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha1

from app.change_intelligence.schemas.test_impact import (
    TestImpactMapping,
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
    TestRecommendationScoreComponent,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestCodeRelationshipType,
    TestDiscoveryStatus,
    TestEvidenceReference,
    TestRecommendationConfidence,
    TestRecommendationPriority,
    TestRelationshipAnalysisStatus,
    TestRelationshipScope,
    TestRelationshipTargetKind,
)

EVIDENCE_POINTS: dict[tuple[TestImpactType, TestCodeRelationshipType], int] = {
    (TestImpactType.DIRECT, TestCodeRelationshipType.CALLS_FUNCTION): 100,
    (TestImpactType.DIRECT, TestCodeRelationshipType.CALLS_METHOD): 100,
    (TestImpactType.DIRECT, TestCodeRelationshipType.INSTANTIATES_CLASS): 100,
    (TestImpactType.DIRECT, TestCodeRelationshipType.REFERENCES_SYMBOL): 75,
    (TestImpactType.DIRECT, TestCodeRelationshipType.IMPORTS_SYMBOL): 65,
    (TestImpactType.DIRECT, TestCodeRelationshipType.IMPORTS_MODULE): 60,
}
TRANSITIVE_POINTS = 45
WEAK_POINTS = 25

_PRIORITY_ORDER = {
    TestRecommendationPriority.P0: 0,
    TestRecommendationPriority.P1: 1,
    TestRecommendationPriority.P2: 2,
    TestRecommendationPriority.P3: 3,
}
_SCOPE_ORDER = {
    TestRelationshipScope.TEST_CASE: 0,
    TestRelationshipScope.TEST_CLASS: 1,
    TestRelationshipScope.FILE: 2,
}
_IMPACT_ORDER = {TestImpactType.DIRECT: 0, TestImpactType.TRANSITIVE: 1}
_CONFIDENCE_ORDER = [
    TestRecommendationConfidence.NONE,
    TestRecommendationConfidence.LOW,
    TestRecommendationConfidence.MEDIUM,
    TestRecommendationConfidence.HIGH,
]
_STRONG_TRANSITIVE = {
    TestCodeRelationshipType.CALLS_FUNCTION,
    TestCodeRelationshipType.CALLS_METHOD,
    TestCodeRelationshipType.INSTANTIATES_CLASS,
}
_DIRECT_SYMBOL_OR_MODULE = {
    TestCodeRelationshipType.REFERENCES_SYMBOL,
    TestCodeRelationshipType.IMPORTS_SYMBOL,
    TestCodeRelationshipType.IMPORTS_MODULE,
}
_SYMBOL_TARGETS = {
    TestRelationshipTargetKind.FUNCTION,
    TestRelationshipTargetKind.METHOD,
    TestRelationshipTargetKind.CLASS,
}

_STATIC_LIMITATION = (
    "Static relationship evidence does not prove behavioural coverage, test "
    "execution, or that this recommendation detects a defect"
)


def _digest(*parts: object) -> str:
    return sha1("|".join(str(part) for part in parts).encode()).hexdigest()[:16]


def _is_weak(mapping: TestImpactMapping) -> bool:
    if mapping.confidence == TestRecommendationConfidence.LOW:
        return True
    return any(
        "weak" in limitation.lower() or "inferred" in limitation.lower()
        for limitation in mapping.limitations
    )


def evidence_points(mapping: TestImpactMapping) -> int | None:
    """Return approved points for one mapping, or None when it cannot be scored."""
    if mapping.confidence == TestRecommendationConfidence.NONE:
        return None
    if _is_weak(mapping):
        return WEAK_POINTS
    if mapping.impact_type == TestImpactType.TRANSITIVE:
        return TRANSITIVE_POINTS
    return EVIDENCE_POINTS.get((mapping.impact_type, mapping.relationship_type))


def classify_priority(
    mapping: TestImpactMapping,
    points: int,
) -> tuple[TestRecommendationPriority, TestPriorityLabel, str]:
    """Classify one governing mapping without using confidence boosts."""
    if points == WEAK_POINTS or mapping.confidence == TestRecommendationConfidence.LOW:
        return (
            TestRecommendationPriority.P3,
            TestPriorityLabel.LOW,
            "P3 Low: weak but relevant static relationship",
        )
    direct_changed_symbol = (
        mapping.impact_type == TestImpactType.DIRECT
        and mapping.confidence == TestRecommendationConfidence.HIGH
        and mapping.target_kind in _SYMBOL_TARGETS
        and mapping.relationship_type in _STRONG_TRANSITIVE
        and points == 100
    )
    if direct_changed_symbol:
        return (
            TestRecommendationPriority.P0,
            TestPriorityLabel.CRITICAL,
            "P0 Critical: direct high-confidence relationship to a changed "
            "production symbol",
        )
    if (
        mapping.impact_type == TestImpactType.DIRECT
        and mapping.relationship_type in _DIRECT_SYMBOL_OR_MODULE
    ):
        return (
            TestRecommendationPriority.P1,
            TestPriorityLabel.HIGH,
            "P1 High: direct module or symbol relationship",
        )
    if (
        mapping.impact_type == TestImpactType.TRANSITIVE
        and mapping.relationship_type in _STRONG_TRANSITIVE
        and mapping.confidence
        in {TestRecommendationConfidence.HIGH, TestRecommendationConfidence.MEDIUM}
    ):
        return (
            TestRecommendationPriority.P1,
            TestPriorityLabel.HIGH,
            "P1 High: strong transitive call or instantiation relationship",
        )
    if (
        mapping.impact_type == TestImpactType.TRANSITIVE
        or mapping.confidence == TestRecommendationConfidence.MEDIUM
    ):
        return (
            TestRecommendationPriority.P2,
            TestPriorityLabel.MEDIUM,
            "P2 Medium: indirect or medium-confidence relationship",
        )
    return (
        TestRecommendationPriority.P3,
        TestPriorityLabel.LOW,
        "P3 Low: classification was not unambiguous, so the lower priority was used",
    )


def _raise_confidence(
    confidence: TestRecommendationConfidence,
) -> TestRecommendationConfidence:
    index = _CONFIDENCE_ORDER.index(confidence)
    return _CONFIDENCE_ORDER[min(index + 1, len(_CONFIDENCE_ORDER) - 1)]


@dataclass
class _Group:
    mappings: list[TestImpactMapping] = field(default_factory=list)


def _target_name(mapping: TestImpactMapping) -> str:
    return mapping.target_symbol_name or mapping.target_module_id or mapping.target_file_path


def _relationship_summary(mappings: list[TestImpactMapping], governing: TestImpactMapping) -> str:
    """Name each target under its own relationship, governing relationship first.

    Example: "direct calls_function evidence for charge_card; direct
    instantiates_class evidence for GatewayTimeout".
    """
    targets: dict[tuple[str, str], set[str]] = {}
    for mapping in mappings:
        key = (mapping.impact_type.value, mapping.relationship_type.value)
        targets.setdefault(key, set()).add(_target_name(mapping))
    first = (governing.impact_type.value, governing.relationship_type.value)
    order = sorted(targets, key=lambda key: (key != first, key))
    return "; ".join(
        f"{impact} {relationship} evidence for {', '.join(sorted(targets[(impact, relationship)]))}"
        for impact, relationship in order
    )


def _failed(
    *,
    repository_id: str,
    base_revision: str,
    revision: str,
    analyzed_at: datetime,
    mapping: TestImpactMappingResult | None,
    limitations: list[str],
    explanation: str,
) -> TestPrioritizationResult:
    return TestPrioritizationResult(
        result_id="testpri:" + _digest(repository_id, base_revision, revision, "failed"),
        repository_id=repository_id,
        base_revision=base_revision,
        revision=revision,
        status=TestPrioritizationStatus.FAILED,
        analyzed_at=analyzed_at,
        impact_mapping_id=mapping.result_id if mapping else None,
        coverage=TestPrioritizationCoverage(
            impact_mapping_status=mapping.status if mapping else None,
            limitations=limitations,
            explanation="Recommendation inputs were missing, failed, or inconsistent",
        ),
        limitations=limitations,
        explanation=explanation,
    )


def prioritize_tests(
    mapping_result: TestImpactMappingResult | None,
    *,
    expected_repository_id: str | None = None,
    expected_base_revision: str | None = None,
    expected_revision: str | None = None,
    analyzed_at: datetime | None = None,
) -> TestPrioritizationResult:
    """Prioritize tests from one validated Phase 5.6.4 mapping result."""
    analyzed_at = analyzed_at or datetime.now(tz=UTC)
    if mapping_result is None:
        return _failed(
            repository_id=expected_repository_id or "unknown",
            base_revision=expected_base_revision or "unknown",
            revision=expected_revision or "unknown",
            analyzed_at=analyzed_at,
            mapping=None,
            limitations=["Phase 5.6.4 test impact mapping result is missing"],
            explanation="No reliable recommendation can be made without impact mappings",
        )

    repository_id = mapping_result.repository_id
    base_revision = mapping_result.base_revision
    revision = mapping_result.revision
    mismatches = []
    if expected_repository_id and expected_repository_id != repository_id:
        mismatches.append("Mapping repository does not match the recommendation request")
    if expected_base_revision and expected_base_revision != base_revision:
        mismatches.append("Mapping base revision does not match the recommendation request")
    if expected_revision and expected_revision != revision:
        mismatches.append("Mapping head revision does not match the recommendation request")
    if mismatches:
        return _failed(
            repository_id=expected_repository_id or repository_id,
            base_revision=expected_base_revision or base_revision,
            revision=expected_revision or revision,
            analyzed_at=analyzed_at,
            mapping=mapping_result,
            limitations=mismatches,
            explanation="Supplied impact mapping identity is inconsistent",
        )
    if mapping_result.status == TestImpactMappingStatus.FAILED:
        return _failed(
            repository_id=repository_id,
            base_revision=base_revision,
            revision=revision,
            analyzed_at=analyzed_at,
            mapping=mapping_result,
            limitations=[
                *mapping_result.limitations,
                "Impact mapping failed, so recommendations were not produced",
            ],
            explanation="No reliable recommendation can be made from failed impact mapping",
        )

    grouped: dict[tuple, _Group] = defaultdict(_Group)
    considered = 0
    for mapping in mapping_result.mappings:
        points = evidence_points(mapping)
        if points is None:
            continue
        considered += 1
        key = (
            mapping.test_file_path,
            mapping.scope.value,
            mapping.test_case_id or "",
            mapping.impact_type.value,
        )
        grouped[key].mappings.append(mapping)

    recommendations: list[PrioritizedTestRecommendation] = []
    for group in grouped.values():
        by_type: dict[TestCodeRelationshipType, list[TestImpactMapping]] = defaultdict(list)
        evidence_by_id: dict[str, TestEvidenceReference] = {}
        for mapping in group.mappings:
            by_type[mapping.relationship_type].append(mapping)
            for evidence in mapping.relationship_evidence:
                evidence_by_id.setdefault(evidence.evidence_id, evidence)

        components: list[TestRecommendationScoreComponent] = []
        for relationship_type, mappings in by_type.items():
            scored = [
                (mapping, points)
                for mapping in mappings
                if (points := evidence_points(mapping)) is not None
            ]
            if not scored:
                continue
            representative, points = max(scored, key=lambda item: (item[1], item[0].mapping_id))
            unique_evidence = {
                evidence.evidence_id
                for mapping in mappings
                for evidence in mapping.relationship_evidence
            }
            components.append(
                TestRecommendationScoreComponent(
                    relationship_type=relationship_type,
                    impact_type=representative.impact_type,
                    points=points,
                    evidence_count=max(1, len(unique_evidence)),
                    selected=False,
                    explanation=(
                        f"{relationship_type.value} / {representative.impact_type.value}: "
                        f"{points} points; {len(unique_evidence)} distinct evidence site(s) "
                        "do not add further points"
                    ),
                )
            )
        if not components:
            continue
        governing_points = max(component.points for component in components)
        candidates = [
            mapping
            for mapping in group.mappings
            if evidence_points(mapping) == governing_points
        ]
        governing = max(
            candidates,
            key=lambda mapping: (
                _PRIORITY_ORDER[classify_priority(mapping, governing_points)[0]],
                -_CONFIDENCE_ORDER.index(mapping.confidence),
                mapping.mapping_id,
            ),
        )
        priority, label, priority_reason = classify_priority(governing, governing_points)
        governing_evidence = {
            evidence.evidence_id
            for mapping in candidates
            if classify_priority(mapping, governing_points)[0] == priority
            for evidence in mapping.relationship_evidence
        }
        original_confidence = governing.confidence
        confidence = original_confidence
        confidence_note = "Confidence is the minimum confidence of the governing evidence."
        if (
            len(governing_evidence) >= 2
            and original_confidence != TestRecommendationConfidence.NONE
        ):
            confidence = _raise_confidence(original_confidence)
            confidence_note = (
                f"Multiple distinct governing evidence sites strengthen confidence "
                f"from {original_confidence.value} to {confidence.value}; priority stays "
                f"{priority.value} because it was assigned from the original evidence."
            )
        components = [
            component.model_copy(update={"selected": component.points == governing_points})
            for component in components
        ]
        changed_paths = sorted(
            {
                path
                for mapping in group.mappings
                for path in (mapping.changed_path, mapping.target_file_path)
                if path
            }
        )
        changed_symbols = sorted({_target_name(mapping) for mapping in group.mappings})
        relationship_ids = sorted({mapping.relationship_id for mapping in group.mappings})
        mapping_ids = sorted({mapping.mapping_id for mapping in group.mappings})
        evidence = sorted(
            evidence_by_id.values(),
            key=lambda item: (item.file_path or "", item.start_line or 0, item.evidence_id),
        )
        identity = (
            repository_id,
            revision,
            governing.test_file_path,
            governing.scope.value,
            governing.test_case_id or "",
            governing.impact_type.value,
        )
        score_explanation = (
            f"Score {governing_points} is the maximum approved evidence category. "
            + " ".join(component.explanation for component in components)
            + " Duplicate evidence and additional dependency paths are not summed."
        )
        explanation = (
            f"Recommend {governing.test_qualname or governing.test_name or governing.test_file_path} "
            f"because it has {_relationship_summary(group.mappings, governing)}. "
            f"{score_explanation} {priority_reason} "
            f"{confidence_note} {_STATIC_LIMITATION}."
        )
        recommendations.append(
            PrioritizedTestRecommendation(
                recommendation_id="testrec:" + _digest(*identity),
                repository_id=repository_id,
                base_revision=base_revision,
                revision=revision,
                test_file_id=governing.test_file_id,
                test_file_path=governing.test_file_path,
                test_case_id=governing.test_case_id,
                test_name=governing.test_name,
                test_qualname=governing.test_qualname,
                scope=governing.scope,
                score=governing_points,
                priority=priority,
                priority_label=label,
                impact_type=governing.impact_type,
                changed_paths=changed_paths,
                changed_symbols=changed_symbols,
                relationship_types=sorted(
                    {mapping.relationship_type for mapping in group.mappings},
                    key=lambda item: item.value,
                ),
                relationship_ids=relationship_ids,
                mapping_ids=mapping_ids,
                confidence=confidence,
                score_components=sorted(
                    components,
                    key=lambda item: (-item.points, item.relationship_type.value),
                ),
                evidence=evidence,
                score_explanation=score_explanation,
                priority_explanation=priority_reason,
                explanation=explanation,
                limitations=[
                    _STATIC_LIMITATION,
                    "Priority is a deterministic evidence classification, not a "
                    "failure prediction or execution order",
                    *governing.limitations,
                ],
            )
        )

    recommendations.sort(
        key=lambda item: (
            _PRIORITY_ORDER[item.priority],
            -item.score,
            item.test_file_path,
            _SCOPE_ORDER[item.scope],
            item.test_qualname or item.test_name or "",
            _IMPACT_ORDER[item.impact_type],
            item.recommendation_id,
        )
    )
    observations = sorted(
        mapping_result.unmapped_observations,
        key=lambda item: (
            item.test_file_path,
            item.line or 0,
            item.column or 0,
            item.kind.value,
            item.observation_id,
        ),
    )
    coverage_in = mapping_result.coverage
    relationship_supports_empty = (
        mapping_result.status == TestImpactMappingStatus.EMPTY
        and not mapping_result.mappings
        and coverage_in.relationship_status
        in {
            TestRelationshipAnalysisStatus.COMPLETE,
            TestRelationshipAnalysisStatus.EMPTY,
        }
    )
    incomplete_reasons: list[str] = []
    unscored = len(mapping_result.mappings) - considered
    if unscored:
        incomplete_reasons.append(
            f"{unscored} mapping(s) used unsupported or unresolved evidence and were not scored"
        )
    if mapping_result.status == TestImpactMappingStatus.PARTIAL:
        incomplete_reasons.append("Impact mapping was partial")
    if coverage_in.discovery_status != TestDiscoveryStatus.COMPLETE:
        incomplete_reasons.append(
            "Test discovery is missing or incomplete"
            if coverage_in.discovery_status
            in {None, TestDiscoveryStatus.FAILED, TestDiscoveryStatus.NOT_IMPLEMENTED}
            else f"Test discovery status is {coverage_in.discovery_status.value}"
        )
    if coverage_in.relationship_status == TestRelationshipAnalysisStatus.COMPLETE:
        pass
    elif relationship_supports_empty:
        pass
    else:
        incomplete_reasons.append(
            "Relationship analysis is missing or incomplete"
            if coverage_in.relationship_status
            in {None, TestRelationshipAnalysisStatus.FAILED}
            else (
                f"Relationship analysis status is {coverage_in.relationship_status.value}"
            )
        )
    if coverage_in.repository_inventory_incomplete:
        incomplete_reasons.append("Repository inventory was incomplete")
    if coverage_in.traversal_incomplete:
        incomplete_reasons.append("Impact traversal was incomplete")
    if coverage_in.missing_dependency_paths:
        incomplete_reasons.append(
            f"{coverage_in.missing_dependency_paths} dependency path(s) were missing"
        )
    if observations:
        incomplete_reasons.append(
            f"{len(observations)} unresolved, ambiguous, or unsupported "
            "observation(s) were retained without recommendation"
        )
    limitations = [
        _STATIC_LIMITATION,
        "Recommendations do not approve a change, predict failures, or claim "
        "that no other tests are useful",
        *mapping_result.limitations,
        *incomplete_reasons,
    ]
    limitations = list(dict.fromkeys(limitations))

    if recommendations and not incomplete_reasons:
        status = TestPrioritizationStatus.COMPLETE
        summary = f"Produced {len(recommendations)} recommendation(s)"
    elif mapping_result.status == TestImpactMappingStatus.EMPTY and not incomplete_reasons:
        status = TestPrioritizationStatus.EMPTY
        summary = (
            "Complete discovery, relationship analysis, and impact mapping found "
            "no relevant tests. This empty result does not mean no tests are needed "
            "outside the analyzed evidence"
        )
        limitations.append(summary)
    else:
        status = TestPrioritizationStatus.PARTIAL
        if recommendations:
            summary = (
                f"Produced {len(recommendations)} recommendation(s) from incomplete inputs"
            )
        else:
            summary = (
                "No confident recommendation can be made from the incomplete or "
                "unresolved evidence; this is not a conclusion that no tests are needed"
            )
            limitations.append(summary)

    coverage = TestPrioritizationCoverage(
        discovery_status=coverage_in.discovery_status,
        relationship_status=coverage_in.relationship_status,
        impact_mapping_status=mapping_result.status,
        repository_inventory_incomplete=coverage_in.repository_inventory_incomplete,
        traversal_incomplete=coverage_in.traversal_incomplete,
        missing_dependency_paths=coverage_in.missing_dependency_paths,
        recommendations_emitted=len(recommendations),
        unranked_observations=0 if status == TestPrioritizationStatus.EMPTY else len(observations),
        mappings_considered=len(mapping_result.mappings),
        mappings_recommended=considered,
        limitations=incomplete_reasons,
    )
    fingerprint = "|".join(
        [
            *(item.recommendation_id for item in recommendations),
            *(item.observation_id for item in observations),
        ]
    )
    return TestPrioritizationResult(
        result_id="testpri:"
        + _digest(
            repository_id,
            base_revision,
            revision,
            mapping_result.result_id,
            fingerprint,
        ),
        repository_id=repository_id,
        base_revision=base_revision,
        revision=revision,
        status=status,
        analyzed_at=analyzed_at,
        impact_mapping_id=mapping_result.result_id,
        recommendations=recommendations,
        unranked_observations=[] if status == TestPrioritizationStatus.EMPTY else observations,
        coverage=coverage,
        limitations=limitations,
        explanation=(
            f"{summary}; retained "
            f"{0 if status == TestPrioritizationStatus.EMPTY else len(observations)} "
            "unranked observation(s)"
        ),
    )
