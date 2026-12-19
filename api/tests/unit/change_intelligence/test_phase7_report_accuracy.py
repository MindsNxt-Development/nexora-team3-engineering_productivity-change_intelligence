"""Phase 7: report accuracy for the POC screen.

Impact status, coverage gaps, per-file scope evidence, run timestamps, symbol
change detection, and readable readiness wording. Every expectation is derived
from Modules 1–12 output, not from fixture labels.
"""

from __future__ import annotations

import ast
import re
from datetime import UTC, datetime, timedelta

import pytest

from app.change_intelligence.analysis.readiness import _impact_gap_condition
from app.change_intelligence.api.dependencies import create_test_pipeline_service
from app.change_intelligence.persistence.memory_analysis_report_store import (
    InMemoryAnalysisReportStore,
)
from app.change_intelligence.providers.e2e_checkout_fixture import (
    BASE_REVISION,
    EMPLOYEE_B_PULL_REQUEST_NUMBER,
    FAILED_CHECK_PULL_REQUEST_NUMBER,
    GATEWAY_PATH,
    INVENTORY_PATH,
    MISSING_IMPORT,
    PROFILE_PATH,
    PULL_REQUEST_NUMBER,
    REPOSITORY_ID,
    UNMAPPED_PULL_REQUEST_NUMBER,
    CheckoutSourceRecords,
    build_checkout_source_records,
    pull_request_id_for,
)
from app.change_intelligence.providers.mock_test_pipeline_fixtures import (
    TEST_PIPELINE_BASE_REVISION,
    TEST_PIPELINE_HEAD_REVISION,
    TEST_PIPELINE_REPOSITORY_ID,
)
from app.change_intelligence.schemas.impact import (
    ImpactAnalysisStatus,
    ImpactCoverage,
    ImpactCoverageGap,
    ImpactCoverageGapKind,
)
from app.change_intelligence.schemas.readiness import ReadinessStatus
from app.change_intelligence.schemas.repository_impact import TraversalCompleteness
from app.change_intelligence.schemas.test_pipeline import TestRecommendationPipelineRequest
from app.change_intelligence.services import poc_dashboard
from app.change_intelligence.services.acceptance_pipeline import (
    AcceptancePipelineRequest,
    create_acceptance_pipeline,
)
from app.change_intelligence.storage.mapping_review_store import (
    create_in_memory_mapping_review_store,
)

pytestmark = pytest.mark.asyncio


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


def _pipeline(records: CheckoutSourceRecords, *, store=None, clock=None):
    return create_acceptance_pipeline(
        records=records,
        store=store if store is not None else InMemoryAnalysisReportStore(),
        mapping_review_store=create_in_memory_mapping_review_store(),
        clock=clock,
    )


async def _run(pipeline, records: CheckoutSourceRecords, number: int):
    return await pipeline.run(
        AcceptancePipelineRequest(
            repository_id=REPOSITORY_ID,
            pull_request_id=pull_request_id_for(number),
            pull_request_number=number,
            base_revision=BASE_REVISION,
            head_revision=records.head_revision(number),
        )
    )


async def _dashboard(records: CheckoutSourceRecords | None = None, **kwargs):
    rows = await poc_dashboard.build_poc_dashboard(
        records or build_checkout_source_records(),
        store=kwargs.pop("store", InMemoryAnalysisReportStore()),
        **kwargs,
    )
    return rows, {row.pull_request_number: row for row in rows.pull_requests}


# 1. Impact status ---------------------------------------------------------------


async def test_impact_status_follows_module_7_not_generic_limitations() -> None:
    _, rows = await _dashboard()

    assert rows[PULL_REQUEST_NUMBER].impact.status == "complete"
    assert rows[EMPLOYEE_B_PULL_REQUEST_NUMBER].impact.status == "complete"
    assert rows[FAILED_CHECK_PULL_REQUEST_NUMBER].impact.status == "partial"
    for row in rows.values():
        assert row.impact.limitations, "generic method notes are still reported"
        if row.impact.status == "complete":
            assert row.impact.coverage_gaps == []


async def test_unmapped_pull_request_impact_status_is_the_engine_result() -> None:
    records = build_checkout_source_records()
    result = await _run(_pipeline(records), records, UNMAPPED_PULL_REQUEST_NUMBER)
    _, rows = await _dashboard(records)

    expected = (
        "complete"
        if result.impact.status == ImpactAnalysisStatus.COMPLETE
        and not result.impact.coverage.incomplete_coverage
        and result.impact.traversal.completeness == TraversalCompleteness.COMPLETE
        else "partial"
    )
    assert rows[UNMAPPED_PULL_REQUEST_NUMBER].impact.status == expected
    assert rows[UNMAPPED_PULL_REQUEST_NUMBER].task.task_id is None


async def test_failed_or_untraversed_impact_is_insufficient_evidence() -> None:
    records = build_checkout_source_records()
    impact = (await _run(_pipeline(records), records, PULL_REQUEST_NUMBER)).impact

    failed = impact.model_copy(update={"status": ImpactAnalysisStatus.FAILED})
    not_run = impact.model_copy(
        update={
            "traversal": impact.traversal.model_copy(
                update={"completeness": TraversalCompleteness.NOT_RUN}
            )
        }
    )
    truncated = impact.model_copy(
        update={"traversal": impact.traversal.model_copy(update={"truncated": True})}
    )

    assert poc_dashboard._impact_status(impact)[0] == "complete"
    assert poc_dashboard._impact_status(failed)[0] == "insufficient_evidence"
    assert poc_dashboard._impact_status(not_run)[0] == "insufficient_evidence"
    assert poc_dashboard._impact_status(truncated)[0] == "partial"


# 2. Incomplete impact explanation -----------------------------------------------


async def test_unresolved_internal_import_is_exposed_as_a_coverage_gap() -> None:
    _, rows = await _dashboard()
    impact = rows[FAILED_CHECK_PULL_REQUEST_NUMBER].impact

    [gap] = impact.coverage_gaps
    assert gap.kind == ImpactCoverageGapKind.UNRESOLVED_INTERNAL_IMPORTS.value
    assert gap.items == [MISSING_IMPORT]
    assert gap.source_paths == [INVENTORY_PATH]
    assert MISSING_IMPORT in gap.explanation and INVENTORY_PATH in gap.explanation
    assert "edge:" not in gap.explanation


async def test_readiness_names_the_unresolved_import_instead_of_missing_files() -> None:
    _, rows = await _dashboard()
    row = rows[FAILED_CHECK_PULL_REQUEST_NUMBER]
    titles = [item.title for item in row.readiness.conditions]

    coverage = next(title for title in titles if title.startswith("Impact coverage is incomplete"))
    assert MISSING_IMPORT in coverage
    assert not any("missing/truncated" in title for title in titles)
    assert row.readiness_status == ReadinessStatus.NOT_READY.value


def test_gap_condition_only_mentions_files_when_files_are_missing() -> None:
    imports_only = ImpactCoverage(
        incomplete_coverage=True,
        gaps=[
            ImpactCoverageGap(
                kind=ImpactCoverageGapKind.UNRESOLVED_INTERNAL_IMPORTS,
                items=["shopcore.audit"],
                source_paths=["shopcore/checkout.py"],
            )
        ],
    )
    files_only = ImpactCoverage(incomplete_coverage=True, missing_files=["shopcore/legacy.py"])
    unexplained = ImpactCoverage(incomplete_coverage=True)

    description, reason, _, evidence = _impact_gap_condition(imports_only)
    assert "shopcore.audit" in description and "file" not in description
    assert "shopcore/checkout.py imports shopcore.audit" in reason
    assert evidence == ["shopcore.audit"]

    description, reason, _, evidence = _impact_gap_condition(files_only)
    assert "1 file was not fully analysed" in description
    assert "import" not in description
    assert evidence == ["shopcore/legacy.py"]

    description, _, _, _ = _impact_gap_condition(unexplained)
    assert description == "Impact coverage is incomplete"


# 3. Per-file scope evidence ----------------------------------------------------


async def test_out_of_scope_files_carry_their_own_evidence() -> None:
    records = build_checkout_source_records()
    result = await _run(_pipeline(records), records, EMPLOYEE_B_PULL_REQUEST_NUMBER)
    _, rows = await _dashboard(records)
    scope = rows[EMPLOYEE_B_PULL_REQUEST_NUMBER].scope
    module5 = {item.path: item for item in result.code_change.analyses[0].file_analyses}

    assert scope.scope_verdict == "insufficient_evidence"
    assert {item.path for item in scope.files} == set(module5)
    assert len(scope.task_requirements) == 4
    by_path = {item.path: item for item in scope.files}
    for path, item in by_path.items():
        assert item.classification == module5[path].classification.value
        assert item.certainty == module5[path].certainty.value
        assert item.explanation == module5[path].explanation
        assert item.matched_requirements == []
        assert item.unmatched_requirements == scope.task_requirements
    assert {s.name for s in by_path[PROFILE_PATH].changed_symbols} >= {"normalize_phone", "update_phone"}
    assert [s.name for s in by_path[GATEWAY_PATH].changed_symbols] == ["charge_card"]
    gateway_commits = [
        evidence.detail
        for evidence in module5[GATEWAY_PATH].evidence
        if evidence.kind == "commit_message"
    ]
    assert gateway_commits
    assert by_path[GATEWAY_PATH].commit_messages == gateway_commits


async def test_in_scope_term_overlaps_are_labelled_with_the_shared_terms() -> None:
    _, rows = await _dashboard()
    scope = rows[PULL_REQUEST_NUMBER].scope

    assert all(item.classification == "in_scope" for item in scope.files)
    for item in scope.files:
        assert item.matched_requirements
        for match in item.matched_requirements:
            assert match.statement in scope.task_requirements
            assert match.shared_terms
        assert set(item.unmatched_requirements).isdisjoint(
            {match.statement for match in item.matched_requirements}
        )


# 4. Run timestamps -------------------------------------------------------------


async def test_unchanged_content_reuses_the_snapshot_but_records_a_new_run() -> None:
    records = build_checkout_source_records()
    store = InMemoryAnalysisReportStore()
    clock = _Clock()
    pipeline = _pipeline(records, store=store, clock=clock)

    first = await _run(pipeline, records, PULL_REQUEST_NUMBER)
    second = await _run(pipeline, records, PULL_REQUEST_NUMBER)

    assert second.snapshot.snapshot_id == first.snapshot.snapshot_id
    assert second.snapshot.generated_at == first.snapshot.generated_at
    assert second.run_started_at > first.run_completed_at
    assert second.run_completed_at > first.run_completed_at


async def test_changed_content_records_a_new_snapshot_and_a_new_run() -> None:
    records = build_checkout_source_records()
    store = InMemoryAnalysisReportStore()
    clock = _Clock()
    pipeline = _pipeline(records, store=store, clock=clock)

    first = await _run(pipeline, records, PULL_REQUEST_NUMBER)
    records.ci_runs[PULL_REQUEST_NUMBER].checks[0].status = records.ci_runs[
        FAILED_CHECK_PULL_REQUEST_NUMBER
    ].checks[0].status
    second = await _run(pipeline, records, PULL_REQUEST_NUMBER)

    assert second.snapshot.snapshot_id != first.snapshot.snapshot_id
    assert second.snapshot.content_hash != first.snapshot.content_hash
    assert second.snapshot.generated_at >= first.snapshot.generated_at
    assert second.run_completed_at > first.run_completed_at
    assert store.get(first.snapshot.snapshot_id) == first.snapshot


async def test_dashboard_separates_last_run_from_report_snapshot_time() -> None:
    records = build_checkout_source_records()
    store = InMemoryAnalysisReportStore()
    first, first_rows = await _dashboard(records, store=store, clock=_Clock())
    later = _Clock()
    later.now += timedelta(hours=1)
    second, second_rows = await _dashboard(records, store=store, clock=later)

    assert second.last_run_at > first.last_run_at
    assert second.generated_at == first.generated_at
    for number, row in second_rows.items():
        assert row.report_generated_at == first_rows[number].report_generated_at
        assert row.last_run_at > first_rows[number].last_run_at
    assert second.last_run_at == max(row.last_run_at for row in second_rows.values())


# 7. Symbol change detection -----------------------------------------------------


def _symbol_sources(source: str) -> dict[str, str]:
    tree = ast.parse(source)
    out: dict[str, str] = {}

    def walk(nodes, prefix: str = "") -> None:
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + node.name
                out[name] = ast.get_source_segment(source, node)
                walk(node.body, name + ".")

    walk(tree.body)
    return out


async def test_unchanged_function_shifted_by_edits_above_it_is_not_modified() -> None:
    records = build_checkout_source_records()
    result = await _run(_pipeline(records), records, PULL_REQUEST_NUMBER)
    base = _symbol_sources(records.revisions[BASE_REVISION][INVENTORY_PATH])
    head = _symbol_sources(records.revisions[records.head_revision(PULL_REQUEST_NUMBER)][INVENTORY_PATH])
    changes = {
        (item.qualname or item.name): item.change_kind.value
        for item in result.impact.change_summary.symbol_changes
        if item.file_path == INVENTORY_PATH
    }

    assert base["available"] == head["available"]
    assert "available" not in changes
    for name, source in head.items():
        if name not in base:
            assert changes.get(name) == "added"
        elif base[name] != source:
            assert changes.get(name) == "modified"
        else:
            assert name not in changes


async def test_function_body_change_is_still_modified() -> None:
    records = build_checkout_source_records()
    head = records.head_revision(PULL_REQUEST_NUMBER)
    tree = records.revisions[head]
    records.revisions[head] = {
        **tree,
        INVENTORY_PATH: tree[INVENTORY_PATH].replace(
            "return STOCK_LEVELS.get(sku, 0)", "return max(STOCK_LEVELS.get(sku, 0), 0)"
        ),
    }
    result = await _run(_pipeline(records), records, PULL_REQUEST_NUMBER)
    changes = {
        (item.qualname or item.name): item.change_kind.value
        for item in result.impact.change_summary.symbol_changes
    }
    assert changes.get("available") == "modified"


async def test_symbol_change_fix_keeps_scenario_decisions() -> None:
    _, rows = await _dashboard()
    assert rows[PULL_REQUEST_NUMBER].readiness_status == "conditionally_ready"
    assert rows[UNMAPPED_PULL_REQUEST_NUMBER].readiness_status == "insufficient_evidence"
    assert rows[FAILED_CHECK_PULL_REQUEST_NUMBER].readiness_status == "not_ready"
    assert rows[EMPLOYEE_B_PULL_REQUEST_NUMBER].readiness_status == "conditionally_ready"
    assert rows[EMPLOYEE_B_PULL_REQUEST_NUMBER].scope.scope_verdict == "insufficient_evidence"


# 6. Readable wording ------------------------------------------------------------


async def test_module_9_explanation_pairs_each_target_with_its_relationship() -> None:
    result = await create_test_pipeline_service().run(
        TestRecommendationPipelineRequest(
            repository_id=TEST_PIPELINE_REPOSITORY_ID,
            base_revision=TEST_PIPELINE_BASE_REVISION,
            head_revision=TEST_PIPELINE_HEAD_REVISION,
        )
    )
    [authenticate] = [
        item
        for item in result.recommendations.recommendations
        if item.test_qualname == "test_authenticate"
    ]
    assert "calls_method evidence for AuthService.authenticate" in authenticate.explanation
    assert "instantiates_class evidence for AuthService" in authenticate.explanation
    assert "calls_method evidence for AuthService, AuthService.authenticate" not in (
        authenticate.explanation
    )


_RAW_CODE = re.compile(
    r"unavailable_\w+|impact_mapping|insufficient_evidence|testcase:|"
    r"\(P\d [^)]*\)|missing/truncated|— not a complete"
)


async def test_readiness_items_use_readable_wording() -> None:
    _, rows = await _dashboard()
    for row in rows.values():
        items = [*row.readiness.blockers, *row.readiness.conditions, *row.readiness.missing_evidence]
        for item in items:
            assert not _RAW_CODE.search(item.title), item.title
    titles = [item.title for item in rows[UNMAPPED_PULL_REQUEST_NUMBER].readiness.conditions]
    assert "The pull request's project mapping is unresolved" in titles
    other = rows[EMPLOYEE_B_PULL_REQUEST_NUMBER]
    assert other.scope.scope_verdict == "insufficient_evidence"
    assert any(
        "could not be judged" in item.title for item in other.readiness.conditions
    )
