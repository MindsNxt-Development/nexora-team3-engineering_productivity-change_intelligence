"""Library borrowing-limit regression: PR scope vs task fulfilment.

These assertions encode the ground-truth labels. Offline runs use captured
diffs and recorded LLM replies. The live test is skipped unless
``NEXORA_LIVE_SCOPE_REGRESSION=1``.
"""

from __future__ import annotations

import os
from typing import Any

import pytest

from app.change_intelligence.persistence.memory_analysis_report_store import (
    InMemoryAnalysisReportStore,
)
from app.change_intelligence.providers.e2e_checkout_fixture import (
    LIBRARY_REPOSITORY_ID,
    LIBRARY_TASK_ID,
)
from app.change_intelligence.services.acceptance_pipeline import (
    AcceptancePipelineRequest,
    create_acceptance_pipeline,
)
from app.change_intelligence.services.poc_dashboard import _present
from app.change_intelligence.storage.mapping_review_store import (
    create_in_memory_mapping_review_store,
)
from app.llm.factory import build_llm_service
from tests.unit.change_intelligence.library_scope_harness import (
    AC_IDS,
    BASE_SHA,
    GENERATED_AT,
    library_pull_request_id,
    library_source_records,
    recorded_llm,
)

FULFILMENT = {"implements", "partially_implements", "modified"}
PR1_AC3_OK = {"implements", "related_supporting"}


async def _run_offline(number: int):
    records = library_source_records()
    pipeline = create_acceptance_pipeline(
        records=records,
        llm=recorded_llm(number),
        store=InMemoryAnalysisReportStore(),
        mapping_review_store=create_in_memory_mapping_review_store(),
        data_mode="mock",
    )
    result = await pipeline.run(
        AcceptancePipelineRequest(
            repository_id=LIBRARY_REPOSITORY_ID,
            pull_request_id=library_pull_request_id(number),
            pull_request_number=number,
            base_revision=BASE_SHA,
            head_revision=records.head_revision(number) or "",
            generated_at=GENERATED_AT,
        )
    )
    presented = _present(result)
    return result, presented


def _ac_rows(result) -> dict[str, Any]:
    semantic = result.impact.scope.semantic_scope
    return {
        item.requirement_id: item
        for item in semantic.requirements
        if item.requirement_id in AC_IDS.values()
    }


def _scope_verdict(presented) -> str:
    semantic = presented.scope.semantic
    decision = None if semantic is None else semantic.scope_decision
    if isinstance(decision, dict) and decision.get("scope_verdict"):
        return str(decision["scope_verdict"])
    if presented.scope.scope_verdict:
        return presented.scope.scope_verdict
    return "insufficient_evidence"


def _trail(result) -> list[dict[str, Any]]:
    if result.snapshot is None:
        return []
    return [item.model_dump(mode="json") for item in result.snapshot.scope_assessment_traces]


@pytest.mark.xfail(reason="recorded replies stale; re-record after Phase 2", strict=False)
async def test_library_pr1_is_in_scope_for_borrowing_limits() -> None:
    result, presented = await _run_offline(1)
    assert result.task_id == LIBRARY_TASK_ID
    rows = _ac_rows(result)
    assert _scope_verdict(presented) == "in_scope"
    assert rows[AC_IDS[1]].classification.value == "implements"
    assert rows[AC_IDS[2]].classification.value == "implements"
    assert rows[AC_IDS[3]].classification.value in PR1_AC3_OK
    assert rows[AC_IDS[4]].classification.value == "related_supporting"
    traces = _trail(result)
    assert traces, "per-AC assessment traces must be persisted on the snapshot"
    for trace in traces:
        assert trace["final_label"]
        assert "overrides" in trace
        assert "label_before_post_processing" in trace
    changed = {item.path for item in result.context.changed_files}
    assert not any(path.startswith("tests/") for path in changed)
    limitations = []
    if presented.scope.semantic and presented.scope.semantic.scope_decision:
        limitations = list(presented.scope.semantic.scope_decision.get("limitations") or [])
    assert "No tests added for in-scope changes" in limitations


@pytest.mark.xfail(reason="recorded replies stale; re-record after Phase 2", strict=False)
async def test_library_pr2_catalogue_search_is_out_of_scope() -> None:
    result, presented = await _run_offline(2)
    assert result.task_id == LIBRARY_TASK_ID
    rows = _ac_rows(result)
    assert _scope_verdict(presented) == "out_of_scope"
    for requirement_id, row in rows.items():
        assert row.classification.value not in FULFILMENT, (
            f"{requirement_id} labelled {row.classification.value}"
        )
    assert rows[AC_IDS[1]].classification.value != "related_supporting"
    traces = _trail(result)
    assert traces
    assert all(item.get("prompt") for item in traces if item["requirement_id"] in AC_IDS.values())


@pytest.mark.xfail(reason="recorded replies stale; re-record after Phase 2", strict=False)
async def test_library_pr3_formatting_helper_is_out_of_scope() -> None:
    result, presented = await _run_offline(3)
    rows = _ac_rows(result)
    assert _scope_verdict(presented) == "out_of_scope"
    for row in rows.values():
        assert row.classification.value not in FULFILMENT
    assert rows[AC_IDS[1]].classification.value != "related_supporting"


@pytest.mark.skipif(
    os.environ.get("NEXORA_LIVE_SCOPE_REGRESSION") != "1",
    reason="Live GitHub + LLM regression is opt-in via NEXORA_LIVE_SCOPE_REGRESSION=1",
)
async def test_live_library_prs_match_ground_truth() -> None:
    from app.change_intelligence.providers.hybrid_runtime import (
        require_hybrid_github_client,
    )
    from app.core.config import get_settings

    settings = get_settings()
    client = require_hybrid_github_client(settings)
    llm = build_llm_service(settings)
    try:
        for number, expected in ((1, "in_scope"), (2, "out_of_scope")):
            pipeline = create_acceptance_pipeline(
                llm=llm,
                store=InMemoryAnalysisReportStore(),
                mapping_review_store=create_in_memory_mapping_review_store(),
                data_mode="hybrid",
                github_client=client,
            )
            payload = await client.get_pull_request(
                "Nishty-00", "library-manament-demo", number
            )
            base_revision = str((payload.get("base") or {}).get("sha") or "")
            head_revision = str((payload.get("head") or {}).get("sha") or "")
            result = await pipeline.run(
                AcceptancePipelineRequest(
                    repository_id=LIBRARY_REPOSITORY_ID,
                    pull_request_number=number,
                    base_revision=base_revision,
                    head_revision=head_revision,
                    generated_at=GENERATED_AT,
                )
            )
            presented = _present(result)
            assert _scope_verdict(presented) == expected
    finally:
        close = getattr(client, "aclose", None) or getattr(client, "close", None)
        if close is not None:
            maybe = close()
            if hasattr(maybe, "__await__"):
                await maybe
