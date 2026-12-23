"""Deterministic Module 11 readiness fixtures.

Each scenario builds a ``ReadinessDecisionRequest`` for one coherent change:

* Modules 1–6: produced by the **real** context / code-change services over the
  existing mock providers (Phase 1–4 fixtures), so mapping projections and scope
  classifications are genuine upstream outputs.
* Module 7 impact and Module 8 risk: schema-valid fixtures pinned to the same
  repository / PR / revisions (the mock snapshot repository is a different
  repository, so live impact output cannot describe these PRs).
* Module 9: existing Phase 5.6.6 fixture builders moved onto this identity, with
  reliability computed by the **real** ``assess_test_reliability``.
* Module 10: computed by the **real** ``assess_validation_evidence``.

No live GitHub / CI / network access. Nothing here executes tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import BaseModel

from app.change_intelligence.analysis.test_reliability import assess_test_reliability
from app.change_intelligence.analysis.validation_evidence import (
    assess_validation_evidence,
)
from app.change_intelligence.providers import mock_test_reliability_fixtures as m9
from app.change_intelligence.providers.mock import (
    AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER,
    PHASE4_IN_SCOPE_PR,
    PHASE4_UNRELATED_PR,
    REPOSITORY_ID,
    create_mock_providers,
)
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationCheckEvidence,
    ContinuousIntegrationCheckRequirement,
    ContinuousIntegrationCheckStatus,
    ContinuousIntegrationRequirementProvenance,
    ContinuousIntegrationValidationAvailability,
    ContinuousIntegrationValidationResult,
)
from app.change_intelligence.schemas.context import AnalysisContext
from app.change_intelligence.schemas.impact import (
    ImpactAnalysisStatus,
    ImpactConfidence,
    ImpactCoverage,
    ImpactEffectKind,
    ImpactFinding,
    ImpactRelationshipKind,
    RepositoryImpactAnalysisResult,
)
from app.change_intelligence.schemas.readiness import ReadinessDecisionRequest
from app.change_intelligence.analysis.scope_comparison import (
    build_scope_result_from_phase4,
)
from app.change_intelligence.schemas.analysis import (
    ChangeClassification,
    CodeChangeAnalysisResponse,
)
from app.change_intelligence.schemas.repository_impact import (
    BaseHeadChangeSummary,
    TraversalCompleteness,
    TraversalReport,
    UnifiedImpactAnalysisResult,
    UnresolvedDependencyNote,
)
from app.change_intelligence.schemas.semantic_scope import (
    OverallSemanticScopeClassification,
    ScopeDecisionRecord,
    SemanticScopeAnalysis,
    SemanticScopeSummary,
)
from app.change_intelligence.schemas.risk import (
    DEFAULT_RISK_DIMENSION_WEIGHTS,
    ChangeRiskAssessment,
    DimensionEvidenceStatus,
    DimensionRiskAssessment,
    RiskAssessmentStatus,
    RiskConfidence,
    RiskDimension,
    RiskFactor,
    RiskLevel,
    compute_risk_evidence_coverage,
)
from app.change_intelligence.schemas.test_pipeline import (
    TestPipelineStatus,
    TestRecommendationPipelineResult,
)
from app.change_intelligence.schemas.test_prioritization import (
    TestPrioritizationStatus,
    TestPriorityLabel,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestDiscoveryStatus,
    TestRecommendationPriority,
)
from app.change_intelligence.schemas.validation_evidence import (
    RecommendationValidationLink,
    TestExecutionRecord,
    ValidationEvidenceRequest,
    ValidationEvidenceResult,
    ValidationExecutionStatus,
    ValidationObservedResult,
)
from app.change_intelligence.services.change_analysis import ChangeAnalysisService
from app.change_intelligence.services.context_assembly import ChangeIntelligenceService
from app.change_intelligence.storage.mapping_review_store import (
    create_in_memory_mapping_review_store,
)

FIXTURE_TIME = datetime(2026, 3, 5, 12, 0, tzinfo=UTC)
OTHER_REPOSITORY_ID = "github:repository:readiness-other"
OTHER_REVISION = "9" * 40
REQUIRED_CHECKS = ["unit-tests", "lint"]

Status = ContinuousIntegrationCheckStatus
Requirement = ContinuousIntegrationCheckRequirement

P0_RECOMMENDATION_ID = "testrec:login"
P2_RECOMMENDATION_ID = "testrec:billing"


@dataclass(frozen=True)
class ReadinessWorld:
    repository_id: str
    pull_request_number: int
    base_revision: str
    head_revision: str
    context: AnalysisContext
    code_change: CodeChangeAnalysisResponse


async def build_world(
    pull_request_number: int = PHASE4_IN_SCOPE_PR,
    *,
    providers=None,
    mapping_review_store=None,
) -> ReadinessWorld:
    """Real Modules 1–6 output for one mock PR (optionally with a review store)."""
    providers = providers or create_mock_providers()
    context_service = ChangeIntelligenceService(
        providers,
        mapping_review_store=mapping_review_store or create_in_memory_mapping_review_store(),
    )
    analysis = ChangeAnalysisService(context_service, providers)
    context = await context_service.get_context(REPOSITORY_ID, pull_request_number)
    code_change = await analysis.analyze_pull_request(REPOSITORY_ID, pull_request_number)
    return ReadinessWorld(
        repository_id=REPOSITORY_ID,
        pull_request_number=pull_request_number,
        base_revision=context.base_branch.commit_sha,
        head_revision=context.head_branch.commit_sha,
        context=context,
        code_change=code_change,
    )


def rebase_identity(model: BaseModel, world: ReadinessWorld) -> BaseModel:
    """Move a Phase 5.6.6 fixture onto the world's repository/revisions."""
    raw = (
        model.model_dump_json()
        .replace(m9.REPO, world.repository_id)
        .replace(m9.BASE, world.base_revision)
        .replace(m9.HEAD, world.head_revision)
    )
    return type(model).model_validate_json(raw)


# ------------------------------------------------------------------ impact


def _fixture_scope(world: ReadinessWorld):
    """Attach a published scope verdict from Module 5 file classifications.

    Readiness consumes ``scope_decision``. These fixtures do not run the live
    hunk judge, so the verdict is derived from the already-computed file labels.
    """
    scope = build_scope_result_from_phase4(
        world.code_change,
        pull_request_number=world.pull_request_number,
        requested=True,
    )
    files = list(scope.file_classifications)
    labels = {item.classification for item in files}
    if not files or scope.availability.value != "available":
        verdict = "insufficient_evidence"
        overall = OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE
    elif labels <= {ChangeClassification.IN_SCOPE}:
        verdict = "in_scope"
        overall = OverallSemanticScopeClassification.FULLY_ADDRESSED
    elif ChangeClassification.IN_SCOPE in labels or ChangeClassification.PARTIALLY_IN_SCOPE in labels:
        verdict = "partially_in_scope"
        overall = OverallSemanticScopeClassification.PARTIALLY_ADDRESSED
    elif labels <= {ChangeClassification.OUT_OF_SCOPE}:
        verdict = "out_of_scope"
        overall = OverallSemanticScopeClassification.UNSUPPORTED
    else:
        verdict = "insufficient_evidence"
        overall = OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE
    semantic = SemanticScopeAnalysis(
        overall_classification=overall,
        summary=SemanticScopeSummary(explanation="Fixture scope roll-up for readiness."),
        explanation="Fixture semantic scope for readiness scenarios.",
        scope_decision=ScopeDecisionRecord(
            scope_verdict=verdict,  # type: ignore[arg-type]
            confidence="high" if verdict != "insufficient_evidence" else "low",
        ),
    )
    return scope.model_copy(update={"semantic_scope": semantic})


def impact_result(
    world: ReadinessWorld,
    *,
    status: ImpactAnalysisStatus = ImpactAnalysisStatus.COMPLETE,
    traversal: TraversalCompleteness = TraversalCompleteness.COMPLETE,
    incomplete_coverage: bool = False,
    head_revision: str | None = None,
    unresolved: int = 0,
) -> UnifiedImpactAnalysisResult:
    head = head_revision or world.head_revision
    analysis_id = f"impact:readiness:{world.pull_request_number}:{head[:8]}:{status.value}"
    findings = [
        ImpactFinding(
            finding_id="finding:auth:changed",
            impacted_path="shopcore/auth.py",
            changed_path="shopcore/auth.py",
            relationship_kind=ImpactRelationshipKind.CHANGED_COMPONENT,
            confidence=ImpactConfidence.HIGH,
            impact_effect=ImpactEffectKind.DIRECT,
            depth=0,
            explanation="Changed module",
        ),
        ImpactFinding(
            finding_id="finding:billing:import",
            impacted_path="shopcore/billing.py",
            changed_path="shopcore/auth.py",
            relationship_kind=ImpactRelationshipKind.CONFIRMED_IMPORT,
            confidence=ImpactConfidence.HIGH,
            impact_effect=ImpactEffectKind.INDIRECT,
            depth=1,
            explanation="billing imports auth",
        ),
    ]
    coverage = ImpactCoverage(
        languages_supported=["python"],
        languages_analyzed=["python"],
        incomplete_coverage=incomplete_coverage,
        missing_files=["shopcore/legacy.py"] if incomplete_coverage else [],
    )
    return UnifiedImpactAnalysisResult(
        analysis_id=analysis_id,
        status=status,
        analyzed_at=FIXTURE_TIME,
        repository_id=world.repository_id,
        base_revision=world.base_revision,
        head_revision=head,
        pull_request_number=world.pull_request_number,
        change_summary=BaseHeadChangeSummary(
            repository_id=world.repository_id,
            base_revision=world.base_revision,
            head_revision=head,
            modified_files=["shopcore/auth.py"],
            explanation="fixture change summary",
        ),
        impact=RepositoryImpactAnalysisResult(
            analysis_id=analysis_id,
            status=status,
            analyzed_at=FIXTURE_TIME,
            repository_id=world.repository_id,
            pull_request_number=world.pull_request_number,
            base_revision=world.base_revision,
            head_revision=head,
            findings=findings,
            coverage=coverage,
            explanation="fixture impact",
        ),
        findings=findings,
        traversal=TraversalReport(
            completeness=traversal,
            max_depth_configured=8,
            max_nodes_configured=500,
            nodes_visited=2,
            truncated=traversal != TraversalCompleteness.COMPLETE,
        ),
        unresolved_dependencies=[
            UnresolvedDependencyNote(
                label=f"dynamic_import_{index}",
                source_file_path="shopcore/auth.py",
                explanation="dynamic import",
            )
            for index in range(unresolved)
        ],
        coverage=coverage,
        scope=_fixture_scope(world),
        explanation="fixture unified impact",
    )


# -------------------------------------------------------------------- risk


def risk_assessment(
    world: ReadinessWorld,
    *,
    level: RiskLevel = RiskLevel.LOW,
    score: float | None = 10.0,
    confidence: RiskConfidence = RiskConfidence.HIGH,
    status: RiskAssessmentStatus = RiskAssessmentStatus.COMPLETE,
    impact_analysis_id: str | None = None,
    unscored: tuple[RiskDimension, ...] = (),
    head_revision: str | None = None,
) -> ChangeRiskAssessment:
    from app.change_intelligence.schemas.risk import LEGACY_RISK_DIMENSION_WEIGHTS, RiskWeightConfig

    legacy_config = RiskWeightConfig(
        weights=dict(LEGACY_RISK_DIMENSION_WEIGHTS),
        minimum_weighted_evidence_coverage=0.70,
    )
    dims: list[DimensionRiskAssessment] = []
    for dim in LEGACY_RISK_DIMENSION_WEIGHTS:
        weight = LEGACY_RISK_DIMENSION_WEIGHTS[dim]
        if dim in unscored or score is None:
            dims.append(
                DimensionRiskAssessment(
                    dimension=dim,
                    weight=weight,
                    status=DimensionEvidenceStatus.UNAVAILABLE,
                    confidence=RiskConfidence.NONE,
                    explanation=f"{dim.value} evidence unavailable (fixture)",
                )
            )
            continue
        dims.append(
            DimensionRiskAssessment(
                dimension=dim,
                weight=weight,
                score=score,
                scored=True,
                status=DimensionEvidenceStatus.AVAILABLE,
                confidence=confidence,
                factors=[
                    RiskFactor(
                        factor_id=f"risk-f:{dim.value}",
                        dimension=dim,
                        code=f"{dim.value}_fixture",
                        summary=f"{dim.value} fixture factor",
                    )
                ],
                explanation=f"{dim.value} fixture score {score}",
            )
        )
    coverage = compute_risk_evidence_coverage(dims, weight_config=legacy_config)
    insufficient = level == RiskLevel.INSUFFICIENT_EVIDENCE
    return ChangeRiskAssessment(
        assessment_id=f"risk:readiness:{world.pull_request_number}:{level.value}:{status.value}",
        schema_version="5.5.5",
        weight_config=legacy_config,
        status=status,
        analyzed_at=FIXTURE_TIME,
        repository_id=world.repository_id,
        base_revision=world.base_revision,
        head_revision=head_revision or world.head_revision,
        pull_request_number=world.pull_request_number,
        impact_analysis_id=impact_analysis_id,
        dimensions=dims,
        overall_score=None if insufficient else score,
        overall_level=level,
        overall_confidence=confidence,
        coverage=coverage,
        explanation=f"fixture risk {level.value}",
    )


# ------------------------------------------------------------------- tests


def build_test_pipeline(
    world: ReadinessWorld,
    *,
    discovery_status: TestDiscoveryStatus = TestDiscoveryStatus.COMPLETE,
    empty_recommendations: bool = False,
) -> TestRecommendationPipelineResult:
    if discovery_status == TestDiscoveryStatus.COMPLETE:
        discovery = m9.complete_discovery()
    else:
        discovery = m9.discovery_result(
            status=discovery_status,
            files=[m9.test_file()],
            cases=[m9.test_case()],
            unavailable_paths=["tests/test_billing.py"],
            limitations=[f"discovery {discovery_status.value} (fixture)"],
        )
    relationships = m9.complete_relationships()
    if empty_recommendations:
        mapping = m9.mapping_result(status=None)  # EMPTY
        recs = m9.recommendation_result(status=TestPrioritizationStatus.EMPTY)
    else:
        mapping = m9.mapping_result([m9.mapping()])
        recs = m9.recommendation_result(
            [
                m9.recommendation(recommendation_id=P0_RECOMMENDATION_ID),
                m9.recommendation(
                    recommendation_id=P2_RECOMMENDATION_ID,
                    score=40,
                    priority=TestRecommendationPriority.P2,
                    label=TestPriorityLabel.MEDIUM,
                    case_id="tc:billing",
                ),
            ]
        )
    discovery = rebase_identity(discovery, world)
    relationships = rebase_identity(relationships, world)
    mapping = rebase_identity(mapping, world)
    recs = rebase_identity(recs, world)
    reliability = assess_test_reliability(
        repository_id=world.repository_id,
        base_revision=world.base_revision,
        head_revision=world.head_revision,
        discovery=discovery,
        relationships=relationships,
        impact_mapping=mapping,
        recommendations=recs,
        analyzed_at=FIXTURE_TIME,
    )
    status = (
        TestPipelineStatus.COMPLETE
        if discovery_status == TestDiscoveryStatus.COMPLETE
        else TestPipelineStatus.FAILED
        if discovery_status == TestDiscoveryStatus.FAILED
        else TestPipelineStatus.PARTIAL
    )
    return TestRecommendationPipelineResult(
        result_id=f"testpipe:readiness:{world.pull_request_number}",
        repository_id=world.repository_id,
        base_revision=world.base_revision,
        revision=world.head_revision,
        status=status,
        analyzed_at=FIXTURE_TIME,
        discovery=discovery,
        relationships=relationships,
        impact_mapping=mapping,
        recommendations=recs,
        reliability=reliability,
        limitations=["discovery failed (fixture)"] if status == TestPipelineStatus.FAILED else [],
        explanation="fixture test recommendation pipeline",
    )


# -------------------------------------------------------------- validation


def ci_check(
    world: ReadinessWorld,
    check_id: str,
    name: str,
    status: ContinuousIntegrationCheckStatus,
    *,
    requirement: ContinuousIntegrationCheckRequirement = Requirement.REQUIRED,
) -> ContinuousIntegrationCheckEvidence:
    finished = status not in {Status.PENDING, Status.MISSING}
    return ContinuousIntegrationCheckEvidence(
        check_id=check_id,
        name=name,
        status=status,
        repository_id=world.repository_id,
        pull_request_number=world.pull_request_number,
        commit_sha=world.head_revision,
        expected_commit_sha=world.head_revision,
        started_at=FIXTURE_TIME if status != Status.MISSING else None,
        completed_at=FIXTURE_TIME if finished else None,
        url=f"https://example.invalid/checks/{check_id}",
        external_id=f"run-{check_id}",
        requirement=requirement,
        requirement_provenance=ContinuousIntegrationRequirementProvenance.CONFIGURED_LIST,
        workflow_name="ci",
        explanation=f"{name} -> {status.value}",
    )


def passing_checks(world: ReadinessWorld) -> list[ContinuousIntegrationCheckEvidence]:
    return [
        ci_check(world, "chk-unit", "unit-tests", Status.PASSED),
        ci_check(world, "chk-lint", "lint", Status.PASSED),
        ci_check(world, "chk-docs", "docs", Status.PASSED, requirement=Requirement.OPTIONAL),
    ]


def executed_tests(world: ReadinessWorld) -> list[TestExecutionRecord]:
    return [
        TestExecutionRecord(
            test_execution_id=f"texec:{case}",
            repository_id=world.repository_id,
            revision=world.head_revision,
            test_case_id=case,
            check_id="chk-unit",
            execution_status=ValidationExecutionStatus.EXECUTED,
            result=ValidationObservedResult.PASSED,
            source_reference=f"junit:unit-tests#{case}",
        )
        for case in ("tc:login", "tc:billing")
    ]


def validation_evidence(
    world: ReadinessWorld,
    tests: TestRecommendationPipelineResult | None,
    *,
    checks: list[ContinuousIntegrationCheckEvidence] | None = None,
    test_executions: list[TestExecutionRecord] | None = None,
    links: list[RecommendationValidationLink] | None = None,
    repository_id: str | None = None,
) -> ValidationEvidenceResult:
    repo = repository_id or world.repository_id
    envelope = ContinuousIntegrationValidationResult(
        repository_id=repo,
        pull_request_number=world.pull_request_number,
        head_commit_sha=world.head_revision,
        availability=ContinuousIntegrationValidationAvailability.AVAILABLE,
        checks=passing_checks(world) if checks is None else checks,
        required_checks_configured=True,
        required_check_names=list(REQUIRED_CHECKS),
        analyzed_at=FIXTURE_TIME,
        explanation="fixture CI envelope",
    )
    request = ValidationEvidenceRequest(
        repository_id=repo,
        revision=world.head_revision,
        base_revision=world.base_revision,
        pull_request_number=world.pull_request_number,
        ci_validation=envelope,
        recommendations=tests.recommendations if tests is not None else None,
        test_executions=executed_tests(world) if test_executions is None else test_executions,
        recommendation_links=list(links or []),
    )
    return assess_validation_evidence(request, ci_validation=envelope)


# --------------------------------------------------------------- scenarios


def ready_request(world: ReadinessWorld, **overrides) -> ReadinessDecisionRequest:
    impact = overrides.pop("impact", None) or impact_result(world)
    tests = overrides.pop("tests", None) or build_test_pipeline(world)
    base = dict(
        repository_id=world.repository_id,
        base_revision=world.base_revision,
        head_revision=world.head_revision,
        pull_request_number=world.pull_request_number,
        context=world.context,
        code_change=world.code_change,
        impact=impact,
        risk=risk_assessment(world, impact_analysis_id=impact.analysis_id),
        tests=tests,
        validation=validation_evidence(world, tests),
    )
    base.update(overrides)
    return ReadinessDecisionRequest(**base)


async def scenario(name: str) -> ReadinessDecisionRequest:
    """Build one named readiness scenario (see ``SCENARIO_EXPECTATIONS``)."""
    if name == "ambiguous_mapping":
        world = await build_world(AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER)
        return ready_request(world)
    if name == "not_ready_out_of_scope":
        world = await build_world(PHASE4_UNRELATED_PR)
        return ready_request(world)
    world = await build_world()
    if name == "ready":
        return ready_request(world)
    if name == "conditional_optional_missing":
        checks = passing_checks(world)[:2] + [
            ci_check(world, "chk-docs", "docs", Status.MISSING, requirement=Requirement.OPTIONAL)
        ]
        tests = build_test_pipeline(world)
        return ready_request(world, tests=tests, validation=validation_evidence(world, tests, checks=checks))
    if name in {"not_ready_required_failure", "low_risk_required_failure"}:
        checks = [
            ci_check(world, "chk-unit", "unit-tests", Status.FAILED),
            *passing_checks(world)[1:],
        ]
        tests = build_test_pipeline(world)
        return ready_request(world, tests=tests, validation=validation_evidence(world, tests, checks=checks))
    if name == "not_ready_critical_risk":
        impact = impact_result(world)
        return ready_request(
            world,
            impact=impact,
            risk=risk_assessment(
                world, level=RiskLevel.CRITICAL, score=88.0, impact_analysis_id=impact.analysis_id
            ),
        )
    if name == "insufficient_missing_upstream":
        return ready_request(world, impact=None).model_copy(update={"impact": None, "risk": None})
    if name == "insufficient_identity_mismatch":
        tests = build_test_pipeline(world)
        return ready_request(
            world,
            impact=impact_result(world, head_revision=OTHER_REVISION),
            tests=tests,
            validation=validation_evidence(world, tests, repository_id=OTHER_REPOSITORY_ID),
        )
    if name == "partial_dependency_analysis":
        return ready_request(
            world,
            impact=impact_result(
                world,
                status=ImpactAnalysisStatus.PARTIAL,
                traversal=TraversalCompleteness.DEPTH_LIMITED,
                incomplete_coverage=True,
                unresolved=2,
            ),
        )
    if name == "incomplete_test_discovery":
        return ready_request(world, tests=build_test_pipeline(world, discovery_status=TestDiscoveryStatus.PARTIAL))
    if name == "recommendation_linked_not_executed":
        tests = build_test_pipeline(world)
        not_run = [
            TestExecutionRecord(
                test_execution_id="texec:tc:login",
                repository_id=world.repository_id,
                revision=world.head_revision,
                test_case_id="tc:login",
                check_id="chk-unit",
                execution_status=ValidationExecutionStatus.NOT_EXECUTED,
                result=ValidationObservedResult.SKIPPED,
                source_reference="junit:unit-tests#tc:login",
            ),
            executed_tests(world)[1],
        ]
        return ready_request(
            world, tests=tests, validation=validation_evidence(world, tests, test_executions=not_run)
        )
    if name == "test_execution_unknown_result":
        tests = build_test_pipeline(world)
        checks = [
            *passing_checks(world),
            ci_check(world, "chk-auth", "auth-suite", Status.PENDING, requirement=Requirement.OPTIONAL),
        ]
        link = RecommendationValidationLink(
            link_id="link:login",
            repository_id=world.repository_id,
            revision=world.head_revision,
            recommendation_id=P0_RECOMMENDATION_ID,
            check_id="chk-auth",
            source_reference="ci-test-map:auth-suite",
        )
        return ready_request(
            world,
            tests=tests,
            validation=validation_evidence(
                world, tests, checks=checks, test_executions=executed_tests(world)[1:], links=[link]
            ),
        )
    if name == "conflicting_validation_evidence":
        tests = build_test_pipeline(world)
        checks = [
            ci_check(world, "chk-unit", "unit-tests", Status.FAILED),
            ci_check(world, "chk-unit", "unit-tests", Status.PASSED),
            *passing_checks(world)[1:],
        ]
        return ready_request(world, tests=tests, validation=validation_evidence(world, tests, checks=checks))
    if name == "high_risk_incomplete_evidence":
        impact = impact_result(world)
        return ready_request(
            world,
            impact=impact,
            risk=risk_assessment(
                world,
                level=RiskLevel.HIGH,
                score=62.0,
                confidence=RiskConfidence.LOW,
                status=RiskAssessmentStatus.PARTIAL,
                impact_analysis_id=impact.analysis_id,
                unscored=(RiskDimension.HISTORICAL_RELIABILITY,),
            ),
            tests=build_test_pipeline(world, discovery_status=TestDiscoveryStatus.FAILED),
        )
    if name == "empty_recommendations":
        tests = build_test_pipeline(world, empty_recommendations=True)
        return ready_request(world, tests=tests, validation=validation_evidence(world, tests, test_executions=[]))
    raise KeyError(name)


# Expected readiness per scenario (asserted by the Module 11 tests).
SCENARIO_EXPECTATIONS: dict[str, str] = {
    "ready": "ready",
    "conditional_optional_missing": "conditionally_ready",
    "not_ready_required_failure": "not_ready",
    "not_ready_critical_risk": "not_ready",
    "not_ready_out_of_scope": "not_ready",
    "insufficient_missing_upstream": "insufficient_evidence",
    "insufficient_identity_mismatch": "insufficient_evidence",
    "ambiguous_mapping": "insufficient_evidence",
    "partial_dependency_analysis": "conditionally_ready",
    "incomplete_test_discovery": "conditionally_ready",
    "recommendation_linked_not_executed": "conditionally_ready",
    "test_execution_unknown_result": "insufficient_evidence",
    "conflicting_validation_evidence": "insufficient_evidence",
    "low_risk_required_failure": "not_ready",
    "high_risk_incomplete_evidence": "insufficient_evidence",
    "empty_recommendations": "conditionally_ready",
}
