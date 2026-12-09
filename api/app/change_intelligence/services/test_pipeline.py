"""Phase 5.6.7 thin orchestration of the existing test recommendation pipeline.

Runs discovery, relationship analysis, impact mapping, prioritization, and
reliability assessment. It does not reimplement those stages, execute
repository code, or execute tests.
"""

from __future__ import annotations

from hashlib import sha1

from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.analysis.test_impact_mapping import map_test_impact
from app.change_intelligence.schemas.repository_impact import (
    BaseHeadChangeSummary,
    UnifiedImpactAnalysisResult,
)
from app.change_intelligence.schemas.test_impact import (
    TestImpactMappingRequest,
    TestImpactMappingResult,
)
from app.change_intelligence.schemas.test_pipeline import (
    PipelineStageReport,
    TestPipelineStatus,
    TestRecommendationPipelineRequest,
    TestRecommendationPipelineResult,
)
from app.change_intelligence.schemas.test_prioritization import (
    TestPrioritizationRequest,
    TestPrioritizationResult,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestDiscoveryRequest,
    TestDiscoveryResult,
    TestRelationshipAnalysisResult,
)
from app.change_intelligence.schemas.test_reliability import (
    TestReliabilityAssessmentRequest,
    TestReliabilityAssessmentResult,
)
from app.change_intelligence.services.test_discovery import TestDiscoveryService
from app.change_intelligence.services.test_prioritization import (
    TestPrioritizationService,
)
from app.change_intelligence.services.test_relationships import (
    TestRelationshipAnalysisService,
)
from app.change_intelligence.services.test_reliability import (
    TestReliabilityAssessmentService,
)

_STATIC_LIMITATION = (
    "The pipeline performs static analysis only and does not execute "
    "repository code or tests"
)


def _digest(*parts: object) -> str:
    return sha1("|".join(str(part) for part in parts).encode()).hexdigest()[:16]


def _mismatch(label: str, actual_repo: str, actual_revision: str, request: TestRecommendationPipelineRequest, *, base: str | None = None) -> str | None:
    if actual_repo != request.repository_id or actual_revision != request.head_revision:
        return f"{label} repository or revision does not match the pipeline request"
    if base is not None and base != request.base_revision:
        return f"{label} base revision does not match the pipeline request"
    return None


def _stage(name: str, result: object | None) -> PipelineStageReport:
    if result is None:
        return PipelineStageReport(
            stage=name,
            status="not_run",
            limitations=[f"{name} was not run"],
        )
    status = getattr(result, "status", None)
    status_value = status.value if hasattr(status, "value") else str(status)
    result_id = (
        getattr(result, "result_id", None)
        or getattr(result, "discovery_id", None)
        or getattr(result, "analysis_id", None)
    )
    return PipelineStageReport(
        stage=name,
        status=status_value,
        result_id=result_id,
        limitations=list(getattr(result, "limitations", []) or []),
    )


def _overall(
    *,
    problems: list[str],
    discovery: TestDiscoveryResult | None,
    relationships: TestRelationshipAnalysisResult | None,
    mapping: TestImpactMappingResult | None,
    recommendations: TestPrioritizationResult | None,
) -> TestPipelineStatus:
    if problems or any(
        item is None for item in (discovery, relationships, mapping, recommendations)
    ):
        return TestPipelineStatus.FAILED
    values = [
        discovery.status.value,
        relationships.status.value,
        mapping.status.value,
        recommendations.status.value,
    ]
    if "failed" in values:
        return TestPipelineStatus.FAILED
    if "partial" in values:
        return TestPipelineStatus.PARTIAL
    if recommendations.status.value == "empty":
        return TestPipelineStatus.EMPTY
    return TestPipelineStatus.COMPLETE


class TestRecommendationPipelineService:
    """Run the existing Phase 5.6.2–5.6.6 services in order."""

    __test__ = False

    def __init__(
        self,
        discovery_service: TestDiscoveryService,
        relationship_service: TestRelationshipAnalysisService,
        impact_service: RepositoryImpactService,
        prioritizer: TestPrioritizationService,
        reliability_service: TestReliabilityAssessmentService,
    ) -> None:
        self._discovery = discovery_service
        self._relationships = relationship_service
        self._impact = impact_service
        self._prioritizer = prioritizer
        self._reliability = reliability_service

    async def run(
        self,
        request: TestRecommendationPipelineRequest,
        *,
        impact: UnifiedImpactAnalysisResult | None = None,
    ) -> TestRecommendationPipelineResult:
        """``impact`` reuses an existing Module 7 result for the same repository and revisions."""
        supplied_impact = (
            impact
            if impact is not None
            and impact.repository_id == request.repository_id
            and impact.base_revision == request.base_revision
            and impact.head_revision == request.head_revision
            else None
        )
        problems: list[str] = []
        discovery = request.discovery
        relationships = request.relationships
        mapping = request.impact_mapping
        recommendations = request.recommendations
        impact = None

        if discovery is not None:
            problem = _mismatch(
                "Discovery",
                discovery.repository_id,
                discovery.revision,
                request,
            )
            if problem:
                problems.append(problem)
        elif request.run_missing_stages:
            discovery = await self._discovery.discover_tests(
                TestDiscoveryRequest(
                    repository_id=request.repository_id,
                    revision=request.head_revision,
                    paths=request.test_paths,
                )
            )
        else:
            problems.append("Discovery result was not supplied")

        discovery_blocked = discovery is None or any(
            item.startswith("Discovery") for item in problems
        )
        if relationships is not None:
            problem = _mismatch(
                "Relationship analysis",
                relationships.repository_id,
                relationships.revision,
                request,
            )
            if problem:
                problems.append(problem)
            elif (
                discovery is not None
                and relationships.discovery_id
                and relationships.discovery_id != discovery.discovery_id
            ):
                problems.append(
                    "Relationship analysis does not reference the discovery result"
                )
        elif discovery_blocked or not request.run_missing_stages:
            if relationships is None and not discovery_blocked:
                problems.append("Relationship analysis result was not supplied")
        else:
            relationships = await self._relationships.analyze_discovery(
                discovery,
                extraction_paths=request.extraction_paths,
            )

        relationship_blocked = relationships is None or any(
            item.startswith("Relationship") for item in problems
        )
        if mapping is not None:
            problem = _mismatch(
                "Impact mapping",
                mapping.repository_id,
                mapping.revision,
                request,
                base=mapping.base_revision,
            )
            if problem:
                problems.append(problem)
        elif (
            discovery_blocked
            or relationship_blocked
            or not request.run_missing_stages
        ):
            if mapping is None and not (discovery_blocked or relationship_blocked):
                problems.append("Impact mapping result was not supplied")
        else:
            impact = supplied_impact or await self._impact.analyze(
                repository_id=request.repository_id,
                base_revision=request.base_revision,
                head_revision=request.head_revision,
                paths=request.test_paths,
                include_scope=False,
            )
            mapping = map_test_impact(
                impact=impact,
                discovery=discovery,
                relationships=relationships,
            )

        mapping_blocked = mapping is None or any(
            item.startswith("Impact mapping") for item in problems
        )
        if recommendations is not None:
            problem = _mismatch(
                "Recommendations",
                recommendations.repository_id,
                recommendations.revision,
                request,
                base=recommendations.base_revision,
            )
            if problem:
                problems.append(problem)
        elif mapping_blocked or not request.run_missing_stages:
            if recommendations is None and not mapping_blocked:
                problems.append("Recommendation result was not supplied")
        else:
            recommendations = await self._prioritizer.recommend(
                TestPrioritizationRequest(
                    repository_id=request.repository_id,
                    base_revision=request.base_revision,
                    head_revision=request.head_revision,
                    test_paths=request.test_paths,
                    mapping_result=mapping,
                )
            )

        change_summary: BaseHeadChangeSummary | None = request.change_summary
        if change_summary is not None:
            if (
                change_summary.repository_id != request.repository_id
                or change_summary.base_revision != request.base_revision
                or change_summary.head_revision != request.head_revision
            ):
                problems.append(
                    "Change summary repository or revision does not match the pipeline request"
                )
        elif request.include_change_summary and impact is not None:
            change_summary = impact.change_summary

        reliability: TestReliabilityAssessmentResult | None = None
        if request.run_missing_stages or any(
            item is not None
            for item in (discovery, relationships, mapping, recommendations)
        ):
            reliability = await self._reliability.assess(
                TestReliabilityAssessmentRequest(
                    repository_id=request.repository_id,
                    base_revision=request.base_revision,
                    head_revision=request.head_revision,
                    discovery=discovery,
                    relationships=relationships,
                    impact_mapping=mapping,
                    recommendations=recommendations,
                    change_summary=change_summary,
                )
            )

        status = _overall(
            problems=problems,
            discovery=discovery,
            relationships=relationships,
            mapping=mapping,
            recommendations=recommendations,
        )
        stages = [
            _stage("discovery", discovery),
            _stage("relationships", relationships),
            _stage("impact_mapping", mapping),
            _stage("prioritization", recommendations),
            _stage("reliability", reliability),
        ]
        limitations = [_STATIC_LIMITATION, *problems]
        if discovery is not None and discovery.status.value == "empty":
            limitations.append(
                "Empty discovery is not proof that no tests are required"
            )
        if discovery is not None and discovery.status.value == "failed":
            limitations.append("Discovery failed and was not replaced with an empty success")
        if relationships is not None and relationships.status.value == "failed":
            limitations.append(
                "Relationship analysis failed and was not replaced with an empty success"
            )
        if mapping is not None and mapping.status.value == "failed":
            limitations.append(
                "Impact mapping failed and was not replaced with an empty success"
            )
        if recommendations is not None and recommendations.status.value == "failed":
            limitations.append(
                "Prioritization failed and was not replaced with an empty success"
            )
        if reliability is not None and reliability.status.value == "insufficient_evidence":
            limitations.append(
                "Reliability assessment reported insufficient evidence"
            )
        limitations = list(dict.fromkeys(limitations))
        stage_text = ", ".join(f"{item.stage}={item.status}" for item in stages)
        explanation = f"Pipeline status is {status.value}: {stage_text}."
        if status == TestPipelineStatus.EMPTY:
            explanation += (
                " Empty discovery or empty recommendations are not proof that no tests are required."
            )
        return TestRecommendationPipelineResult(
            result_id="testpipe:"
            + _digest(
                request.repository_id,
                request.base_revision,
                request.head_revision,
                *(item.result_id or item.status for item in stages),
            ),
            repository_id=request.repository_id,
            base_revision=request.base_revision,
            revision=request.head_revision,
            status=status,
            stages=stages,
            discovery=discovery,
            relationships=relationships,
            impact_mapping=mapping,
            recommendations=recommendations,
            reliability=reliability,
            limitations=limitations,
            explanation=explanation,
        )
