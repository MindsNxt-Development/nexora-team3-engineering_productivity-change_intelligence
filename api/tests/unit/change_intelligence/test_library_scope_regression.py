"""Live-capture regression for the borrowing-limit acceptance cases.

Offline assertions read captures produced by ``scripts/capture_scope_cases.py``.
The live test is skipped unless ``NEXORA_LIVE_SCOPE_REGRESSION=1``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app.change_intelligence.persistence.memory_analysis_report_store import (
    InMemoryAnalysisReportStore,
)
from app.change_intelligence.providers.e2e_checkout_fixture import LIBRARY_REPOSITORY_ID
from app.change_intelligence.services.acceptance_pipeline import (
    AcceptancePipelineRequest,
    create_acceptance_pipeline,
)
from app.change_intelligence.services.poc_dashboard import _present
from app.change_intelligence.storage.mapping_review_store import (
    create_in_memory_mapping_review_store,
)
from app.llm.factory import build_llm_service
from tests.unit.change_intelligence.library_scope_harness import GENERATED_AT

CAPTURE_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "scope_cases"
EXPECTED = {
    1: "in_scope",
    2: "out_of_scope",
    3: "partially_in_scope",
    4: "out_of_scope",
}


def _capture(number: int) -> dict:
    path = CAPTURE_ROOT / f"pr{number}.json"
    if not path.exists():
        pytest.skip("live scope captures have not been recorded yet")
    return json.loads(path.read_text(encoding="utf-8"))


def _scope_verdict(presented) -> str:
    semantic = presented.scope.semantic
    decision = None if semantic is None else semantic.scope_decision
    if isinstance(decision, dict) and decision.get("scope_verdict"):
        return str(decision["scope_verdict"])
    if presented.scope.scope_verdict:
        return presented.scope.scope_verdict
    return "insufficient_evidence"


@pytest.mark.parametrize("number", [1, 2, 3, 4])
def test_captured_library_pull_request_matches_acceptance_verdict(number: int) -> None:
    record = _capture(number)
    decision = record["scope_decision"]
    assert record["task_id"] == "team2:task:enforce-member-borrowing-limits"
    assert decision["scope_verdict"] == EXPECTED[number]
    if number == 1:
        assert "No tests added for in-scope changes" in (decision.get("limitations") or [])
    if number == 3:
        hunks = decision.get("hunk_attributions") or []
        assert any(
            item.get("role") == "unrelated" and str(item.get("path") or "").endswith("notifications.py")
            for item in hunks
        )
    if number == 4:
        source = [
            item
            for item in decision.get("hunk_attributions") or []
            if str(item.get("path") or "").endswith("loans.py")
        ]
        assert source
        assert all(not item.get("serves_criteria") for item in source)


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
