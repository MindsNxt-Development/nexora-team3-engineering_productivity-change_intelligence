"""Module 11 — Readiness & Decision Engine.

Deterministic, evidence-driven readiness over Modules 1–10 outputs. No
rescoring, no re-prioritization, no execution, no persistence, no route.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.change_intelligence.analysis.readiness import decide_readiness
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.api.dependencies import (
    create_readiness_decision_service,
    get_change_risk_aggregation_service,
    get_readiness_decision_service,
)
from app.change_intelligence.providers.mock import (
    AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER,
    PHASE4_IN_SCOPE_PR,
    REPOSITORY_ID,
    create_mock_providers,
)
from app.change_intelligence.providers.mock_readiness_fixtures import (
    P0_RECOMMENDATION_ID,
    P2_RECOMMENDATION_ID,
    SCENARIO_EXPECTATIONS,
    Requirement,
    Status,
    build_world,
    ci_check,
    executed_tests,
    impact_result,
    passing_checks,
    ready_request,
    risk_assessment,
    scenario,
    build_test_pipeline,
    validation_evidence,
)
from app.change_intelligence.providers.mock_repository_snapshot import (
    SNAPSHOT_BASE_REVISION,
    SNAPSHOT_HEAD_REVISION,
    SNAPSHOT_REPOSITORY_ID,
)
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationValidationAvailability,
    ContinuousIntegrationValidationResult,
)
from app.change_intelligence.schemas.mapping_review import (
    ConfirmMappingRequest,
    RejectMappingRequest,
    ReviewerAuthenticity,
    ReviewerIdentity,
)
from app.change_intelligence.schemas.readiness import (
    BlockerSeverity,
    DimensionReadinessStatus,
    MissingEvidenceKind,
    ReadinessDecisionEngine,
    ReadinessDecisionRequest,
    ReadinessDecisionResult,
    ReadinessDimension,
    ReadinessPolicy,
    ReadinessSourceModule,
    ReadinessStatus,
    SourceIdentityStatus,
)
from app.change_intelligence.schemas.risk import (
    RiskAssessmentRequest,
    RiskConfidence,
    RiskLevel,
)
from app.change_intelligence.schemas.test_recommendation import TestDiscoveryStatus
from app.change_intelligence.schemas.validation_evidence import (
    TestExecutionRecord,
    ValidationExecutionStatus,
    ValidationObservedResult,
)
from app.change_intelligence.services.mapping_review import MappingReviewService
from app.change_intelligence.services.readiness import ReadinessDecisionService
from app.change_intelligence.storage.mapping_review_store import (
    create_in_memory_mapping_review_store,
)

APP_ROOT = Path(__file__).resolve().parents[3] / "app" / "change_intelligence"
MODULE11_SOURCES = [
    APP_ROOT / "schemas" / "readiness.py",
    APP_ROOT / "analysis" / "readiness.py",
    APP_ROOT / "services" / "readiness.py",
    APP_ROOT / "providers" / "mock_readiness_fixtures.py",
]
REVIEWER = ReviewerIdentity(
    reviewer_id="dev:reviewer:fixture",
    display_name="Fixture Reviewer",
    authenticity=ReviewerAuthenticity.DEVELOPMENT_TEST,
)


@pytest.fixture
async def world():
    return await build_world()


def _categories(items) -> set[str]:
    return {item.category for item in items}


def _dim(result: ReadinessDecisionResult, dim: ReadinessDimension):
    return next(d for d in result.dimensions if d.dimension == dim)


# ============================================================ scenarios


@pytest.mark.parametrize("name", sorted(SCENARIO_EXPECTATIONS))
async def test_scenario_expected_status(name):
    result = decide_readiness(await scenario(name))
    assert result.status.value == SCENARIO_EXPECTATIONS[name], (
        name,
        [m.description for m in result.missing_evidence],
        [b.description for b in result.blockers],
        [c.description for c in result.conditions],
    )


def test_all_four_statuses_covered_by_fixtures():
    assert set(SCENARIO_EXPECTATIONS.values()) == {s.value for s in ReadinessStatus}


# ====================================================== decision policy


async def test_ready_explains_why_and_warnings_do_not_change_status():
    result = decide_readiness(await scenario("ready"))
    assert result.status == ReadinessStatus.READY
    assert not result.blockers and not result.conditions and not result.missing_evidence
    assert result.warnings  # context data-quality notes from the real Module 1–3 output
    assert any("warning" in line for line in result.rationale)
    assert all(d.status == DimensionReadinessStatus.READY for d in result.dimensions)
    assert len(result.dimensions) == 6


async def test_conditional_lists_every_condition_with_action():
    result = decide_readiness(await scenario("conditional_optional_missing"))
    assert result.status == ReadinessStatus.CONDITIONALLY_READY
    assert "optional_check_missing" in _categories(result.conditions)
    for item in result.conditions:
        assert item.recommended_action and item.reason and item.source_module
    validation = _dim(result, ReadinessDimension.VALIDATION)
    assert set(validation.condition_ids) == {
        c.condition_id for c in result.conditions if c.dimension == ReadinessDimension.VALIDATION
    }


async def test_required_check_failure_is_referenced_blocker():
    result = decide_readiness(await scenario("not_ready_required_failure"))
    blocker = next(b for b in result.blockers if b.category == "required_check_failed")
    assert blocker.severity == BlockerSeverity.CRITICAL
    assert blocker.source_module == ReadinessSourceModule.VALIDATION_EVIDENCE
    assert "chk-unit" in blocker.source_evidence_ids
    assert blocker.source_result_id and blocker.suggested_action and blocker.blocking_reason


async def test_low_risk_does_not_override_failed_required_check():
    result = decide_readiness(await scenario("low_risk_required_failure"))
    assert result.status == ReadinessStatus.NOT_READY
    risk_dim = _dim(result, ReadinessDimension.RISK)
    assert risk_dim.status == DimensionReadinessStatus.READY
    assert any("Risk level low" in f for f in risk_dim.findings)


async def test_critical_risk_blocks_only_with_sufficient_confidence(world):
    impact = impact_result(world)
    confident = ready_request(
        world,
        impact=impact,
        risk=risk_assessment(world, level=RiskLevel.CRITICAL, score=90.0, impact_analysis_id=impact.analysis_id),
    )
    assert decide_readiness(confident).status == ReadinessStatus.NOT_READY
    unconfident = confident.model_copy(
        update={
            "risk": risk_assessment(
                world,
                level=RiskLevel.CRITICAL,
                score=90.0,
                confidence=RiskConfidence.LOW,
                impact_analysis_id=impact.analysis_id,
            )
        }
    )
    result = decide_readiness(unconfident)
    assert result.status == ReadinessStatus.CONDITIONALLY_READY
    assert "risk_blocking_level_unconfirmed" in _categories(result.conditions)


async def test_high_risk_condition_preserved_alongside_insufficient_evidence():
    result = decide_readiness(await scenario("high_risk_incomplete_evidence"))
    assert result.status == ReadinessStatus.INSUFFICIENT_EVIDENCE
    assert "risk_review_level" in _categories(result.conditions)
    assert "discovery_failed" in _categories(result.missing_evidence)


async def test_blocker_precedence_over_missing_evidence(world):
    tests = build_test_pipeline(world)
    failed = [ci_check(world, "chk-unit", "unit-tests", Status.FAILED), *passing_checks(world)[1:]]
    request = ready_request(
        world, tests=tests, validation=validation_evidence(world, tests, checks=failed)
    ).model_copy(update={"risk": None})
    result = decide_readiness(request)
    assert result.status == ReadinessStatus.NOT_READY
    assert "upstream_result_missing" in _categories(result.missing_evidence)
    assert any("do not soften" in line for line in result.rationale)


async def test_missing_upstream_never_defaulted():
    result = decide_readiness(await scenario("insufficient_missing_upstream"))
    assert result.status == ReadinessStatus.INSUFFICIENT_EVIDENCE
    for dim in (ReadinessDimension.IMPACT, ReadinessDimension.RISK):
        d = _dim(result, dim)
        assert d.status == DimensionReadinessStatus.INSUFFICIENT_EVIDENCE
        assert d.evidence_completeness.value == "unavailable"
    provenance = {p.source_module: p for p in result.provenance}
    assert provenance[ReadinessSourceModule.RISK_ASSESSMENT].identity_status == SourceIdentityStatus.NOT_SUPPLIED
    assert "risk_assessment" not in result.upstream_confidence


async def test_missing_ci_evidence_is_not_passing(world):
    tests = build_test_pipeline(world)
    envelope = ContinuousIntegrationValidationResult(
        repository_id=world.repository_id,
        pull_request_number=world.pull_request_number,
        head_commit_sha=world.head_revision,
        availability=ContinuousIntegrationValidationAvailability.UNAVAILABLE,
        checks=[],
        explanation="unavailable",
    )
    from app.change_intelligence.analysis.validation_evidence import assess_validation_evidence
    from app.change_intelligence.schemas.validation_evidence import ValidationEvidenceRequest

    validation = assess_validation_evidence(
        ValidationEvidenceRequest(
            repository_id=world.repository_id,
            revision=world.head_revision,
            pull_request_number=world.pull_request_number,
            recommendations=tests.recommendations,
        ),
        ci_validation=envelope,
    )
    result = decide_readiness(ready_request(world, tests=tests, validation=validation))
    assert result.status == ReadinessStatus.INSUFFICIENT_EVIDENCE
    assert "ci_provider_unavailable" in _categories(result.missing_evidence)


async def test_conflicting_evidence_is_preserved_not_a_blocker():
    result = decide_readiness(await scenario("conflicting_validation_evidence"))
    assert result.status == ReadinessStatus.INSUFFICIENT_EVIDENCE
    assert not result.blockers
    item = next(m for m in result.missing_evidence if m.category == "check_conflicting_results")
    assert item.kind == MissingEvidenceKind.CONFLICTING
    assert "failed" in item.description and "passed" in item.description


async def test_identity_mismatch_never_combined():
    result = decide_readiness(await scenario("insufficient_identity_mismatch"))
    mismatched = {
        m.dimension for m in result.missing_evidence if m.kind == MissingEvidenceKind.IDENTITY_MISMATCH
    }
    assert mismatched == {ReadinessDimension.IMPACT, ReadinessDimension.VALIDATION}
    provenance = {p.source_module: p.identity_status for p in result.provenance}
    assert provenance[ReadinessSourceModule.IMPACT_ANALYSIS] == SourceIdentityStatus.REVISION_MISMATCH
    assert provenance[ReadinessSourceModule.VALIDATION_EVIDENCE] == SourceIdentityStatus.REPOSITORY_MISMATCH
    # Content of mismatched sources is not evaluated, so no findings come from them.
    assert _dim(result, ReadinessDimension.IMPACT).findings == []


async def test_risk_without_revision_is_unverifiable(world):
    request = ready_request(world)
    request = request.model_copy(update={"risk": request.risk.model_copy(update={"head_revision": None})})
    result = decide_readiness(request)
    assert result.status == ReadinessStatus.INSUFFICIENT_EVIDENCE
    assert any(m.kind == MissingEvidenceKind.IDENTITY_UNVERIFIABLE for m in result.missing_evidence)


async def test_risk_impact_cross_reference_conflict(world):
    request = ready_request(world)
    request = request.model_copy(
        update={"risk": risk_assessment(world, impact_analysis_id="impact:some-other-analysis")}
    )
    result = decide_readiness(request)
    assert "risk_impact_mismatch" in _categories(result.missing_evidence)


async def test_risk_insufficient_evidence_propagates(world):
    request = ready_request(world).model_copy(
        update={
            "risk": risk_assessment(
                world, level=RiskLevel.INSUFFICIENT_EVIDENCE, score=None, confidence=RiskConfidence.NONE
            )
        }
    )
    result = decide_readiness(request)
    assert result.status == ReadinessStatus.INSUFFICIENT_EVIDENCE
    assert "risk_insufficient_evidence" in _categories(result.missing_evidence)


async def test_ambiguous_mapping_not_treated_as_confirmed():
    result = decide_readiness(await scenario("ambiguous_mapping"))
    assert result.task_id is None
    assert "task_mapping_unavailable" in _categories(result.missing_evidence)
    assert "scope_without_confirmed_task" in _categories(result.missing_evidence)
    assert not any(b.dimension == ReadinessDimension.SCOPE for b in result.blockers)


async def test_requested_task_conflicting_with_mapping(world):
    request = ready_request(world, task_id="team2:task:some-other-task")
    result = decide_readiness(request)
    assert "task_identity_conflict" in _categories(result.missing_evidence)


async def test_out_of_scope_blocker_respects_policy():
    request = await scenario("not_ready_out_of_scope")
    blocked = decide_readiness(request)
    assert "scope_out_of_scope" in _categories(blocked.blockers)
    relaxed = decide_readiness(
        request.model_copy(update={"policy": ReadinessPolicy(out_of_scope_blocks=False)})
    )
    assert not relaxed.blockers
    assert "scope_out_of_scope_unconfirmed" in _categories(relaxed.conditions)


async def test_partial_impact_is_not_described_as_complete():
    result = decide_readiness(await scenario("partial_dependency_analysis"))
    impact_dim = _dim(result, ReadinessDimension.IMPACT)
    assert impact_dim.evidence_completeness.value == "partial"
    assert {"impact_partial", "impact_traversal_limited", "impact_inventory_incomplete"} <= _categories(
        result.conditions
    )
    assert "unresolved_dependencies" in _categories(result.warnings)


async def test_empty_recommendations_do_not_mean_no_tests_required():
    result = decide_readiness(await scenario("empty_recommendations"))
    assert result.status == ReadinessStatus.CONDITIONALLY_READY
    item = next(c for c in result.conditions if c.category == "recommendations_empty")
    assert item.requires_human_review
    assert "does not mean no tests are required" in item.reason


async def test_high_priority_recommendation_not_assumed_executed():
    result = decide_readiness(await scenario("recommendation_linked_not_executed"))
    item = next(c for c in result.conditions if c.category == "recommendation_linked_not_executed")
    assert P0_RECOMMENDATION_ID in item.source_evidence_ids


async def test_unknown_execution_is_insufficient():
    result = decide_readiness(await scenario("test_execution_unknown_result"))
    item = next(m for m in result.missing_evidence if m.category == "recommendation_linked_execution_unknown")
    assert item.kind == MissingEvidenceKind.EXECUTION_UNKNOWN


async def test_failed_recommended_test_blocks_and_low_priority_gap_is_warning(world):
    tests = build_test_pipeline(world)
    execs = [
        TestExecutionRecord(
            test_execution_id="texec:tc:login",
            repository_id=world.repository_id,
            revision=world.head_revision,
            test_case_id="tc:login",
            execution_status=ValidationExecutionStatus.EXECUTED,
            result=ValidationObservedResult.FAILED,
            source_reference="junit#login",
        )
    ]
    result = decide_readiness(
        ready_request(world, tests=tests, validation=validation_evidence(world, tests, test_executions=execs))
    )
    assert result.status == ReadinessStatus.NOT_READY
    assert "recommended_test_failed" in _categories(result.blockers)
    # P2 recommendation without evidence is a warning only (policy relevance P0/P1).
    p2 = [w for w in result.warnings if P2_RECOMMENDATION_ID in w.source_evidence_ids]
    assert p2 and p2[0].category == "recommendation_no_execution_evidence"


async def test_traceability_mismatch_and_absence(world):
    tests = build_test_pipeline(world)
    validation = validation_evidence(world, tests)
    other = validation.model_copy(update={"recommendation_result_id": "testpri:other"})
    assert "traceability_result_mismatch" in _categories(
        decide_readiness(ready_request(world, tests=tests, validation=other)).missing_evidence
    )
    absent = validation.model_copy(update={"recommendation_result_id": None, "recommendation_traces": []})
    assert "traceability_not_assessed" in _categories(
        decide_readiness(ready_request(world, tests=tests, validation=absent)).missing_evidence
    )


async def test_required_check_configuration_policy(world):
    tests = build_test_pipeline(world)
    validation = validation_evidence(world, tests)
    unknown = validation.model_copy(update={"required_checks_configured": False})
    strict = decide_readiness(ready_request(world, tests=tests, validation=unknown))
    assert "required_checks_unknown" in _categories(strict.missing_evidence)
    relaxed = decide_readiness(
        ready_request(
            world,
            tests=tests,
            validation=unknown,
            policy=ReadinessPolicy(require_required_check_configuration=False),
        )
    )
    assert "required_checks_unknown" not in _categories(relaxed.missing_evidence)


async def test_unknown_requirement_failure_is_condition_not_blocker(world):
    tests = build_test_pipeline(world)
    checks = [
        *passing_checks(world),
        ci_check(world, "chk-int", "integration", Status.FAILED, requirement=Requirement.UNKNOWN),
    ]
    result = decide_readiness(
        ready_request(world, tests=tests, validation=validation_evidence(world, tests, checks=checks))
    )
    assert not result.blockers
    assert "unknown_requirement_check_failed" in _categories(result.conditions)


async def test_pending_required_check_is_insufficient(world):
    tests = build_test_pipeline(world)
    checks = [ci_check(world, "chk-unit", "unit-tests", Status.PENDING), *passing_checks(world)[1:]]
    result = decide_readiness(
        ready_request(world, tests=tests, validation=validation_evidence(world, tests, checks=checks))
    )
    assert result.status == ReadinessStatus.INSUFFICIENT_EVIDENCE
    assert "required_check_pending" in _categories(result.missing_evidence)


async def test_incomplete_discovery_condition():
    result = decide_readiness(await scenario("incomplete_test_discovery"))
    assert "discovery_partial" in _categories(result.conditions)


async def test_missing_pull_request_number(world):
    result = decide_readiness(ready_request(world, pull_request_number=None))
    assert "pull_request_identity" in _categories(result.missing_evidence)


# ======================================================== determinism


async def test_deterministic_output_and_stable_ids():
    first = decide_readiness(await scenario("conditional_optional_missing"))
    # A fresh world re-runs Phase 4 (whose analysis_id is a random uuid4).
    second = decide_readiness(await scenario("conditional_optional_missing"))
    assert first.decision_id == second.decision_id
    assert [c.condition_id for c in first.conditions] == [c.condition_id for c in second.conditions]
    assert [w.warning_id for w in first.warnings] == [w.warning_id for w in second.warnings]
    assert first.status == second.status and first.rationale == second.rationale


async def test_ordering_independent_of_input_order(world):
    tests = build_test_pipeline(world)
    checks = [
        ci_check(world, "chk-unit", "unit-tests", Status.FAILED),
        *passing_checks(world)[1:],
        ci_check(world, "chk-e2e", "e2e", Status.MISSING, requirement=Requirement.OPTIONAL),
    ]
    a = decide_readiness(ready_request(world, tests=tests, validation=validation_evidence(world, tests, checks=checks)))
    b = decide_readiness(
        ready_request(world, tests=tests, validation=validation_evidence(world, tests, checks=list(reversed(checks))))
    )
    assert a.model_dump(mode="json") == b.model_dump(mode="json")


async def test_decision_id_changes_with_decision_content(world):
    ready = decide_readiness(ready_request(world))
    conditional = decide_readiness(await scenario("conditional_optional_missing"))
    assert ready.decision_id != conditional.decision_id
    assert ready.decision_id.startswith("readiness:")


async def test_items_sorted_by_dimension_then_category():
    result = decide_readiness(await scenario("high_risk_incomplete_evidence"))
    order = [d.value for d in ReadinessDimension]
    for items in (result.blockers, result.conditions, result.warnings, result.missing_evidence):
        keys = [(order.index(i.dimension.value), i.category) for i in items]
        assert keys == sorted(keys)


# ================================================== separation of concerns


async def test_confidence_and_coverage_kept_separate_from_status():
    result = decide_readiness(await scenario("ready"))
    assert result.upstream_confidence["risk_assessment"] == "high"
    assert "test_recommendation_reliability" in result.upstream_confidence
    assert "meets_minimum=True" in result.upstream_evidence_coverage["risk_assessment"]
    fields = set(ReadinessDecisionResult.model_fields)
    assert not {"score", "readiness_score", "decision_confidence"} & fields
    assert result.claims_production_safety is False
    assert result.performs_automatic_actions is False


# ======================================================== integration


async def test_real_module8_risk_output_consumed_unchanged(world):
    impact = impact_result(world)
    tests = build_test_pipeline(world)
    validation = validation_evidence(world, tests)
    ci = ContinuousIntegrationValidationResult(
        repository_id=world.repository_id,
        pull_request_number=world.pull_request_number,
        head_commit_sha=world.head_revision,
        availability=ContinuousIntegrationValidationAvailability.AVAILABLE,
        checks=passing_checks(world),
        required_checks_configured=True,
        required_check_names=["unit-tests", "lint"],
        explanation="fixture",
    )
    risk = get_change_risk_aggregation_service().assess(
        RiskEvaluationInput(
            request=RiskAssessmentRequest(
                repository_id=world.repository_id,
                base_revision=world.base_revision,
                head_revision=world.head_revision,
                pull_request_number=world.pull_request_number,
                impact_analysis_id=impact.analysis_id,
            ),
            impact=impact,
            ci_validation=ci,
        )
    )
    before = risk.model_dump(mode="json")
    result = decide_readiness(
        ready_request(world, impact=impact, risk=risk, tests=tests, validation=validation)
    )
    assert risk.model_dump(mode="json") == before
    risk_dim = _dim(result, ReadinessDimension.RISK)
    assert risk.assessment_id in risk_dim.source_result_ids
    assert result.upstream_confidence["risk_assessment"] == risk.overall_confidence.value


async def test_upstream_outputs_not_mutated():
    request = await scenario("recommendation_linked_not_executed")
    snapshots = {
        name: getattr(request, name).model_dump(mode="json")
        for name in ("context", "code_change", "impact", "risk", "tests", "validation")
    }
    decide_readiness(request)
    for name, dumped in snapshots.items():
        assert getattr(request, name).model_dump(mode="json") == dumped, name
    priorities = [r.priority for r in request.tests.recommendations.recommendations]
    assert priorities == [r.priority for r in request.tests.recommendations.recommendations]


async def test_mapping_review_decisions_respected():
    for action, expect_available in (("confirm", True), ("reject", False)):
        providers = create_mock_providers()
        store = create_in_memory_mapping_review_store()
        reviews = MappingReviewService(providers, store)
        await reviews.refresh_from_sources()
        mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
        listed = await reviews.list_unresolved()
        item = next(i for i in listed.items if i.mapping_id == mapping_id)
        if action == "confirm":
            await reviews.confirm(
                mapping_id,
                ConfirmMappingRequest(
                    reviewer=REVIEWER, candidate_id=item.candidates[0].candidate_id, rationale="confirm"
                ),
            )
        else:
            await reviews.reject(mapping_id, RejectMappingRequest(reviewer=REVIEWER, rationale="reject"))
        world = await build_world(
            AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER, providers=providers, mapping_review_store=store
        )
        result = decide_readiness(ready_request(world))
        unavailable = "task_mapping_unavailable" in _categories(result.missing_evidence)
        assert unavailable is not expect_available, action
        if expect_available:
            assert result.task_id == item.candidates[0].target_entity_id


async def test_service_uses_supplied_results_without_running_stages(world):
    class Exploding:
        def __getattr__(self, name):
            raise AssertionError(f"upstream service called: {name}")

    service = ReadinessDecisionService(
        context_service=Exploding(),
        change_analysis_service=Exploding(),
        impact_service=Exploding(),
        risk_service=Exploding(),
        test_pipeline_service=Exploding(),
        validation_service=Exploding(),
    )
    assert isinstance(service, ReadinessDecisionEngine)
    request = ready_request(world).model_copy(update={"run_missing_stages": True})
    result = await service.decide(request)
    assert result.status == ReadinessStatus.READY
    assert not any(p.generated_by_service for p in result.provenance)


async def test_service_runs_missing_stages_through_existing_services():
    world = await build_world()
    service = create_readiness_decision_service()
    result = await service.decide(
        ReadinessDecisionRequest(
            repository_id=world.repository_id,
            base_revision=world.base_revision,
            head_revision=world.head_revision,
            pull_request_number=world.pull_request_number,
            run_missing_stages=True,
        )
    )
    generated = {p.source_module for p in result.provenance if p.generated_by_service}
    assert ReadinessSourceModule.CONTEXT_MAPPING in generated
    assert ReadinessSourceModule.CODE_CHANGE_ANALYSIS in generated
    # The mock snapshot/CI fixtures describe other repositories/revisions, so
    # the engine must not combine them into a positive decision.
    assert result.status != ReadinessStatus.READY


async def test_service_records_upstream_failure_explicitly(world):
    class FailingRisk:
        async def assess(self, request):
            raise RuntimeError("risk backend down")

    service = ReadinessDecisionService(risk_service=FailingRisk())
    request = ready_request(world).model_copy(update={"risk": None, "run_missing_stages": True})
    result = await service.decide(request)
    assert result.status == ReadinessStatus.INSUFFICIENT_EVIDENCE
    assert any("risk backend down" in note for note in result.limitations)
    assert "upstream_result_missing" in _categories(
        [m for m in result.missing_evidence if m.dimension == ReadinessDimension.RISK]
    )


async def test_snapshot_repository_end_to_end_without_context():
    service = create_readiness_decision_service()
    result = await service.decide(
        ReadinessDecisionRequest(
            repository_id=SNAPSHOT_REPOSITORY_ID,
            base_revision=SNAPSHOT_BASE_REVISION,
            head_revision=SNAPSHOT_HEAD_REVISION,
            run_missing_stages=True,
        )
    )
    assert result.status == ReadinessStatus.INSUFFICIENT_EVIDENCE
    generated = {p.source_module for p in result.provenance if p.generated_by_service}
    assert {ReadinessSourceModule.IMPACT_ANALYSIS, ReadinessSourceModule.RISK_ASSESSMENT} <= generated
    mapping_missing = [
        m for m in result.missing_evidence if m.dimension == ReadinessDimension.MAPPING_CONTEXT
    ]
    assert "upstream_result_missing" in _categories(mapping_missing)
    assert any("not run" in note for note in result.limitations)


def test_dependency_injection_wiring():
    service = get_readiness_decision_service(
        context_service=None,
        change_analysis_service=None,
        impact_service=None,
        risk_service=None,
        test_pipeline_service=None,
        validation_service=None,
    )
    assert isinstance(service, ReadinessDecisionService)
    assert isinstance(create_readiness_decision_service(), ReadinessDecisionService)


# =============================================================== safety


def test_no_public_http_route():
    from app.main import app

    assert not any("readiness" in getattr(route, "path", "") for route in app.routes)


def test_module11_has_no_execution_network_llm_or_persistence():
    forbidden_modules = {
        "subprocess", "socket", "httpx", "requests", "urllib", "aiohttp", "os",
        "sqlalchemy", "openai", "anthropic",
    }
    for source in MODULE11_SOURCES:
        text = source.read_text()
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                names = {(node.module or "").split(".")[0]}
                assert "persistence" not in (node.module or ""), source.name
            else:
                continue
            assert not names & forbidden_modules, (source.name, names)
        for token in ("exec(", "eval(", "pytest.main", ".merge(", "approve(", "deploy("):
            assert token not in text, (source.name, token)


def test_policy_defaults_documented_and_upstream_thresholds_untouched():
    from app.change_intelligence.schemas.risk import (
        DEFAULT_MINIMUM_WEIGHTED_EVIDENCE_COVERAGE,
        DEFAULT_RISK_DIMENSION_WEIGHTS,
    )

    policy = ReadinessPolicy()
    assert policy.policy_version == "11.0-default"
    assert policy.risk_blocking_levels == [RiskLevel.CRITICAL]
    assert DEFAULT_MINIMUM_WEIGHTED_EVIDENCE_COVERAGE == 0.70
    assert abs(sum(DEFAULT_RISK_DIMENSION_WEIGHTS.values()) - 1.0) < 1e-9


async def test_fixture_requests_are_identity_consistent():
    for name in SCENARIO_EXPECTATIONS:
        request = await scenario(name)
        assert request.context is None or request.context.pull_request.number == request.pull_request_number


async def test_discovery_failure_marks_pipeline_failed(world):
    tests = build_test_pipeline(world, discovery_status=TestDiscoveryStatus.FAILED)
    result = decide_readiness(ready_request(world, tests=tests))
    assert {"discovery_failed", "test_pipeline_failed"} <= _categories(result.missing_evidence)
    assert executed_tests(world)[0].test_case_id == "tc:login"
    assert PHASE4_IN_SCOPE_PR == world.pull_request_number
