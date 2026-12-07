"""End-to-end acceptance for one coherent checkout pull request."""

from __future__ import annotations

import inspect
from datetime import UTC, datetime

import pytest

from app.change_intelligence.api.router import router
from app.change_intelligence.persistence.memory_analysis_report_store import (
    InMemoryAnalysisReportStore,
)
from app.change_intelligence.providers.e2e_checkout_fixture import (
    ALT_HEAD_REVISION,
    ASSIGNEE_ID,
    BASE_BRANCH_TIP,
    BASE_REVISION,
    COMMIT_AUTHOR_LOGIN,
    CONTRIBUTOR_LOGIN,
    FAILED_CHECK_PULL_REQUEST_NUMBER,
    HEAD_REVISION,
    MISSING_IMPORT,
    OLDER_HEAD_REVISION,
    OTHER_PULL_REQUEST_ID,
    OTHER_PULL_REQUEST_NUMBER,
    OTHER_REPOSITORY_ID,
    PR_CREATOR_LOGIN,
    PULL_REQUEST_ID,
    PULL_REQUEST_NUMBER,
    REPOSITORY_ID,
    TASK_CREATOR_ID,
    TASK_ID,
    E2ECheckoutOptions,
    build_checkout_source_records,
    pull_request_id_for,
)
from app.change_intelligence.schemas.analysis_report import (
    AnalysisReportRequest,
    ReportSection,
    StageExecutionStatus,
)
from app.change_intelligence.schemas.readiness import (
    ReadinessSourceModule,
    ReadinessStatus,
    SourceIdentityStatus,
)
from app.change_intelligence.schemas.risk import RiskDimension
from app.change_intelligence.services.acceptance_pipeline import (
    AcceptancePipelineRequest,
    AcceptanceStageOverride,
    create_acceptance_pipeline,
)
from app.change_intelligence.services.analysis_report import AnalysisReportService
from app.change_intelligence.core.errors import ChangeIntelligenceConflictError

FIRST_AT = datetime(2026, 3, 5, 12, 0, tzinfo=UTC)
RETRY_AT = datetime(2026, 4, 1, 8, 0, tzinfo=UTC)


def _pipeline(options: E2ECheckoutOptions | None = None, store=None):
    return create_acceptance_pipeline(options=options, store=store)


async def _run(
    options: E2ECheckoutOptions | None = None,
    store=None,
    *,
    number: int = PULL_REQUEST_NUMBER,
    head_revision: str | None = None,
    override: AcceptanceStageOverride | None = None,
    generated_at: datetime | None = None,
):
    selected = options or E2ECheckoutOptions()
    default_head = (
        selected.active_head
        if number == PULL_REQUEST_NUMBER
        else build_checkout_source_records(selected).head_revision(number)
    )
    return await _pipeline(selected, store).run(
        AcceptancePipelineRequest(
            repository_id=REPOSITORY_ID,
            pull_request_id=pull_request_id_for(number),
            pull_request_number=number,
            base_revision=BASE_REVISION,
            head_revision=head_revision or default_head,
            generated_at=generated_at,
            override=override,
        )
    )


def _by_name(result, name: str):
    return next(item for item in result.stage_executions if item.name == name)


def _snapshot_stage(snapshot, name: str):
    return next(stage for stage in snapshot.stages if stage.name == name)


def _section(snapshot, section_id: str):
    return next(section for section in snapshot.report_sections if section.section_id == section_id)


def _fact(section, name: str):
    return next(fact for fact in section.facts if fact.name == name)


@pytest.mark.asyncio
async def test_coherent_pull_request_reaches_an_immutable_snapshot() -> None:
    store = InMemoryAnalysisReportStore()
    result = await _run(store=store, generated_at=FIRST_AT)
    snapshot = result.snapshot

    assert result.report_error is None
    assert snapshot is not None
    assert result.task_id == TASK_ID
    assert result.head_commit_sha == HEAD_REVISION
    assert result.base_branch_tip == BASE_BRANCH_TIP
    assert snapshot.base_revision == BASE_REVISION
    assert snapshot.head_revision == HEAD_REVISION
    assert snapshot.base_revision != result.base_branch_tip
    assert snapshot.repository_id == REPOSITORY_ID
    assert snapshot.pull_request_id == PULL_REQUEST_ID
    assert snapshot.pull_request_number == PULL_REQUEST_NUMBER
    assert snapshot.task_id == TASK_ID
    assert store.get(snapshot.snapshot_id).snapshot_id == snapshot.snapshot_id

    context = result.context
    assert context is not None
    assert context.task_association.task_id == TASK_ID
    assert context.task_association.status.value == "resolved"
    assert context.pull_request.creator.login == PR_CREATOR_LOGIN
    assert context.commits[0].author.login == COMMIT_AUTHOR_LOGIN
    assert context.pull_request.contributors[0].login == CONTRIBUTOR_LOGIN
    assert context.task_assignee.employee_id == ASSIGNEE_ID
    assert context.task.created_by_employee_id == TASK_CREATOR_ID
    assert len({PR_CREATOR_LOGIN, COMMIT_AUTHOR_LOGIN, CONTRIBUTOR_LOGIN, ASSIGNEE_ID}) == 4

    for name in ("context", "impact", "risk", "tests", "validation", "readiness"):
        stage = _snapshot_stage(snapshot, name)
        assert stage.identity_status == "matched"
        assert stage.evidence_accepted is True
        assert _by_name(result, name).execution_status == StageExecutionStatus.COMPLETED
    code_change = _snapshot_stage(snapshot, "code_change")
    assert code_change.identity_status == "revision_unverifiable"
    assert code_change.evidence_accepted is False
    assert code_change.present is True
    assert snapshot.completeness == "incomplete"
    assert result.readiness is not None
    assert result.readiness.claims_production_safety is False
    assert result.readiness.performs_automatic_actions is False
    assert snapshot.readiness_status == result.readiness.status.value
    assert {section.section_id for section in snapshot.report_sections} == {
        "pr_overview",
        "task_understanding",
        "code_change_scope",
        "impact",
        "risk",
        "test_recommendations",
        "validation",
        "readiness",
        "decision_items",
        "provenance",
    }
    overview = _section(snapshot, "pr_overview")
    assert _fact(overview, "head_commit_sha").value == HEAD_REVISION
    assert _fact(overview, "base_branch_tip").value == BASE_BRANCH_TIP
    assert _fact(overview, "task_id").value == TASK_ID
    assert all("production-safety guarantee" not in section.summary.lower() for section in snapshot.report_sections)
    assert not any(
        "report" in route.path or "snapshot" in route.path or "acceptance" in route.path
        for route in router.routes
    )


@pytest.mark.asyncio
async def test_missing_explicit_mapping_is_not_guessed() -> None:
    result = await _run(E2ECheckoutOptions(explicit_mapping=False))
    assert result.task_id is None
    assert result.context is not None
    assert result.context.task is None
    assert result.context.task_association.status.value != "resolved"
    assert result.context.task_association.task_id is None
    assert result.code_change is not None
    assert result.code_change.analyses == [] or all(
        item.task_id is None for item in result.code_change.analyses
    )
    assert result.readiness is not None
    assert result.readiness.task_id is None
    text = " ".join(
        [result.readiness.summary, result.readiness.explanation]
        + [item.description for item in result.readiness.missing_evidence]
        + [item.description for item in result.readiness.blockers]
    ).lower()
    assert "task" in text or "mapping" in text
    mapping = _section(result.snapshot, "task_understanding")
    assert mapping.evidence_accepted is False
    assert TASK_ID not in mapping.summary


@pytest.mark.asyncio
async def test_repository_mismatch_is_rejected() -> None:
    result = await _run(
        override=AcceptanceStageOverride(stage="impact", repository_id=OTHER_REPOSITORY_ID)
    )
    stage = _snapshot_stage(result.snapshot, "impact")
    assert stage.identity_status == "repository_mismatch"
    assert stage.evidence_accepted is False
    assert stage.present is True
    assert stage.result_id == result.impact.analysis_id
    provenance = next(
        item
        for item in result.readiness.provenance
        if item.source_module == ReadinessSourceModule.IMPACT_ANALYSIS
    )
    assert provenance.identity_status == SourceIdentityStatus.REPOSITORY_MISMATCH
    assert result.snapshot.completeness == "incomplete"


@pytest.mark.asyncio
async def test_pull_request_mismatch_remains_traceable() -> None:
    result = await _run(
        override=AcceptanceStageOverride(
            stage="impact",
            pull_request_id=OTHER_PULL_REQUEST_ID,
            pull_request_number=OTHER_PULL_REQUEST_NUMBER,
        )
    )
    stage = _snapshot_stage(result.snapshot, "impact")
    assert stage.identity_status == "pull_request_mismatch"
    assert stage.evidence_accepted is False
    assert result.impact.pull_request_number == OTHER_PULL_REQUEST_NUMBER
    assert result.impact.analysis_id == stage.result_id
    assert result.snapshot.pull_request_number == PULL_REQUEST_NUMBER


@pytest.mark.asyncio
async def test_head_revision_mismatch_is_rejected() -> None:
    result = await _run(
        override=AcceptanceStageOverride(stage="impact", head_revision=OLDER_HEAD_REVISION)
    )
    stage = _snapshot_stage(result.snapshot, "impact")
    assert stage.identity_status == "revision_mismatch"
    assert stage.evidence_accepted is False
    assert result.impact.head_revision == OLDER_HEAD_REVISION
    assert result.snapshot.head_revision == HEAD_REVISION
    assert "revision_mismatch" in _section(result.snapshot, "impact").summary or _fact(
        _section(result.snapshot, "impact"), "identity_status"
    ).value == "revision_mismatch"


@pytest.mark.asyncio
async def test_missing_risk_head_revision_is_unverifiable() -> None:
    result = await _run(override=AcceptanceStageOverride(stage="risk", clear_head_revision=True))
    stage = _snapshot_stage(result.snapshot, "risk")
    assert result.risk.head_revision is None
    assert stage.identity_status == "revision_unverifiable"
    assert stage.evidence_accepted is False
    assert stage.present is True
    assert _by_name(result, "risk").execution_status == StageExecutionStatus.COMPLETED


@pytest.mark.asyncio
async def test_unresolved_import_is_not_invented() -> None:
    result = await _run(number=FAILED_CHECK_PULL_REQUEST_NUMBER)
    assert any(
        item.label == MISSING_IMPORT for item in result.impact.unresolved_dependencies
    )
    assert result.impact.coverage.incomplete_coverage is True
    graph = result.impact.head_dependency_graph
    assert graph is not None
    unresolved = [
        edge
        for edge in graph.edges
        if edge.unresolved_label == MISSING_IMPORT
    ]
    assert unresolved
    assert all(edge.target_node_id is None for edge in unresolved)
    assert all(edge.resolution_status == "unresolved" for edge in unresolved)
    assert not any(
        node.module_id == MISSING_IMPORT for node in graph.nodes if getattr(node, "module_id", None)
    )


@pytest.mark.asyncio
async def test_no_discovered_tests_is_not_successful_execution() -> None:
    result = await _run(E2ECheckoutOptions(include_tests=False))
    assert result.tests is not None
    assert result.tests.discovery is not None
    assert result.tests.discovery.test_cases == []
    assert result.tests.status.value in {"empty", "partial", "failed"}
    assert result.validation is not None
    assert result.validation.recommendation_traces == [] or all(
        trace.covered is False for trace in result.validation.recommendation_traces
    )
    assert result.readiness is not None
    assert result.readiness.status != ReadinessStatus.READY


@pytest.mark.asyncio
async def test_recommendations_without_execution_are_not_covered() -> None:
    result = await _run(E2ECheckoutOptions(test_reports_available=False))
    assert result.tests is not None
    assert result.tests.recommendations is not None
    assert result.tests.recommendations.recommendations
    assert result.validation is not None
    assert result.validation.recommendation_traces
    assert all(trace.covered is False for trace in result.validation.recommendation_traces)
    covered = _fact(_section(result.snapshot, "validation"), "recommendation_traces")
    assert all("covered=False" in item for item in covered.items)


@pytest.mark.asyncio
async def test_failed_required_check_is_not_ready() -> None:
    result = await _run(E2ECheckoutOptions(fail_required_check=True))
    failed = [
        check
        for check in result.validation.checks
        if check.name == "checkout-tests" and check.observed_result.value == "failed"
    ]
    assert failed
    assert any(item.category == "required_check_failed" for item in result.readiness.blockers)
    assert result.readiness.status == ReadinessStatus.NOT_READY
    ci = next(
        dimension
        for dimension in result.risk.dimensions
        if dimension.dimension == RiskDimension.CI_VALIDATION
    )
    evidence = " ".join(item.explanation for item in ci.evidence).lower()
    assert "fail" in evidence or ci.scored is True
    assert result.snapshot.readiness_status == "not_ready"


@pytest.mark.asyncio
async def test_missing_risk_evidence_is_not_scored_as_zero() -> None:
    result = await _run(
        E2ECheckoutOptions(ci_available=False, historical_available=False)
    )
    dimensions = {item.dimension: item for item in result.risk.dimensions}
    for name in (RiskDimension.CI_VALIDATION, RiskDimension.HISTORICAL_RELIABILITY):
        assert dimensions[name].scored is False
        assert dimensions[name].score is None
    assert 0.0 not in {
        dimensions[RiskDimension.CI_VALIDATION].score,
        dimensions[RiskDimension.HISTORICAL_RELIABILITY].score,
    }
    assert result.readiness.status in {
        ReadinessStatus.NOT_READY,
        ReadinessStatus.INSUFFICIENT_EVIDENCE,
        ReadinessStatus.CONDITIONALLY_READY,
    }
    assert result.readiness.status != ReadinessStatus.READY


@pytest.mark.asyncio
async def test_retry_is_idempotent_and_changed_content_is_a_new_snapshot() -> None:
    store = InMemoryAnalysisReportStore()
    reports = AnalysisReportService(store)
    first = await _run(store=store, generated_at=FIRST_AT)
    second = await _run(store=store, generated_at=RETRY_AT)
    assert second.snapshot.snapshot_id == first.snapshot.snapshot_id
    assert second.snapshot.content_hash == first.snapshot.content_hash
    assert second.snapshot.generated_at == first.snapshot.generated_at

    changed = await _run(
        E2ECheckoutOptions(fail_required_check=True),
        store=store,
        generated_at=RETRY_AT,
    )
    assert changed.snapshot.analysis_id == first.snapshot.analysis_id
    assert changed.snapshot.content_hash != first.snapshot.content_hash
    assert changed.snapshot.snapshot_id != first.snapshot.snapshot_id
    stored = reports.get(first.snapshot.snapshot_id)
    assert stored.content_hash == first.snapshot.content_hash
    assert stored.readiness_status == first.snapshot.readiness_status
    assert stored.generated_at == FIRST_AT
    with pytest.raises(ChangeIntelligenceConflictError, match="immutable"):
        store.update(stored.snapshot_id)

    same_identity = dict(
        repository_id=REPOSITORY_ID,
        pull_request_id=PULL_REQUEST_ID,
        pull_request_number=PULL_REQUEST_NUMBER,
        base_revision=BASE_REVISION,
        head_revision=HEAD_REVISION,
        task_id=TASK_ID,
    )
    original_section = ReportSection(
        section_id="pr_overview",
        title="PR overview",
        source_stage="context",
        present=False,
        evidence_accepted=False,
        summary="Supplied section A.",
    )
    replaced_section = original_section.model_copy(update={"summary": "Supplied section B."})
    section_first = reports.record(
        AnalysisReportRequest(
            **same_identity,
            generated_at=FIRST_AT,
            report_sections=[original_section],
        )
    )
    section_retry = reports.record(
        AnalysisReportRequest(
            **same_identity,
            generated_at=RETRY_AT,
            report_sections=[original_section],
        )
    )
    section_changed = reports.record(
        AnalysisReportRequest(
            **same_identity,
            generated_at=RETRY_AT,
            report_sections=[replaced_section],
        )
    )
    assert section_retry.snapshot_id == section_first.snapshot_id
    assert section_retry.generated_at == section_first.generated_at
    assert section_changed.content_hash != section_first.content_hash
    assert reports.get(section_first.snapshot_id).report_sections[0].summary == "Supplied section A."
    page = reports.list_snapshots(repository_id=REPOSITORY_ID, pull_request_number=PULL_REQUEST_NUMBER)
    assert page.total >= 3
    signature = inspect.signature(AnalysisReportService.list_snapshots)
    assert "task_id" not in signature.parameters
    assert "readiness_status" not in signature.parameters


@pytest.mark.asyncio
async def test_revision_comparison_does_not_hide_evidence_changes() -> None:
    store = InMemoryAnalysisReportStore()
    reports = AnalysisReportService(store)
    left = await _run(store=store, generated_at=FIRST_AT)
    right = await _run(
        E2ECheckoutOptions(active_head=ALT_HEAD_REVISION),
        store=store,
        head_revision=ALT_HEAD_REVISION,
        generated_at=RETRY_AT,
    )
    comparison = reports.compare(left.snapshot.snapshot_id, right.snapshot.snapshot_id)
    assert comparison.revision_changed is True
    assert comparison.evidence_changed is True
    assert "risk" in comparison.changed_stages
    assert "readiness" in comparison.changed_stages
    assert comparison.risk_changed is True
    assert comparison.readiness_changed is True
    assert "does not hide" in comparison.summary


@pytest.mark.asyncio
async def test_failed_upstream_stage_is_not_replaced_with_success() -> None:
    result = await _run(E2ECheckoutOptions(raise_on_pull_request=True))
    context = _by_name(result, "context")
    code_change = _by_name(result, "code_change")
    assert context.execution_status == StageExecutionStatus.FAILED
    assert "ProviderError" in context.reason
    assert code_change.execution_status == StageExecutionStatus.BLOCKED
    assert code_change.blocked_by == "context"
    assert result.context is None
    assert result.code_change is None
    assert result.snapshot is not None
    assert _snapshot_stage(result.snapshot, "context").present is False
    stored_context = next(
        item for item in result.snapshot.stage_executions if item.name == "context"
    )
    stored_code = next(
        item for item in result.snapshot.stage_executions if item.name == "code_change"
    )
    assert stored_context.execution_status == StageExecutionStatus.FAILED
    assert stored_code.execution_status == StageExecutionStatus.BLOCKED
    assert stored_context.identity_status == "not_supplied"
    assert "Checkout fixture provider failed" in stored_context.reason
    assert result.impact is not None
    assert result.report_error is None
