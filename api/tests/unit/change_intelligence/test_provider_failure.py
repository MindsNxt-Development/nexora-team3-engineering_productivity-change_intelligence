"""Provider failures publish analysis_failed and keep the last good dashboard."""

from __future__ import annotations

import json

import pytest

from app.change_intelligence.analysis.hunk_inventory import parse_file_hunks
from app.change_intelligence.analysis.scope_attribution_judge import attribute_hunks
from app.change_intelligence.analysis.scope_judge_settings import ScopeJudgeSettings
from app.change_intelligence.schemas.poc_dashboard import (
    PocDashboardResponse,
    PocPullRequest,
    PocScopeView,
    PocSemanticScopeView,
)
from app.change_intelligence.services import poc_dashboard
from app.llm.errors import LLMRateLimitError
from app.llm.models import LLMCompletion, LLMCompletionRequest
from app.llm.service import LLMService

PATCH = """@@ -1,2 +1,3 @@
 def compute():
+    return 1
     return 0
"""


def _settings(**overrides) -> ScopeJudgeSettings:
    values = dict(
        model="gpt-4.1",
        fallback_model="",
        temperature=0.0,
        max_tokens=1000,
        timeout_seconds=5.0,
        prompt_max_chars=20000,
        hunk_context_lines=2,
        self_consistency_runs=1,
        fulfilment_temperature=0.0,
        fulfilment_max_tokens=1000,
        fulfilment_timeout_seconds=5.0,
        fulfilment_prompt_max_chars=20000,
    )
    values.update(overrides)
    return ScopeJudgeSettings(**values)


class _RateLimited:
    model = "gpt-4.1"
    provider_name = "test"

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        raise LLMRateLimitError("You have no credits remaining.")

    def connection_report(self, **kwargs):
        raise AssertionError("unused")


class _FallbackOk:
    model = "nvidia/nemotron-3-ultra-550b-a55b"
    provider_name = "test"

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        self.calls += 1
        user = next(item.content for item in request.messages if item.role == "user")
        payload = json.loads(user)
        hunks = []
        for hunk in payload.get("hunks") or []:
            changed = list(hunk.get("changed_lines") or ["+    return 1"])
            hunks.append(
                {
                    "hunk_id": hunk["hunk_id"],
                    "what_it_does": "Returns the computed value.",
                    "role": "implements",
                    "serves_criteria": ["req:ac:example:1"],
                    "evidence_lines": [changed[0]],
                    "evidence_by_criterion": [
                        {
                            "criterion_id": "req:ac:example:1",
                            "evidence_lines": [changed[0]],
                        }
                    ],
                }
            )
        return LLMCompletion(content=json.dumps({"hunks": hunks}), model=self.model)

    def connection_report(self, **kwargs):
        raise AssertionError("unused")


@pytest.mark.asyncio
async def test_provider_error_marks_analysis_failed_not_a_scope_verdict() -> None:
    hunks = parse_file_hunks("src/service.py", PATCH)
    result = await attribute_hunks(
        LLMService(_RateLimited()),
        hunks,
        title="Compute",
        description=None,
        criteria=[("req:ac:example:1", "The service returns the computed value.")],
        settings=_settings(),
    )
    assert result["analysis_failed"] is True
    assert result["analysis_failure_reason"] == "AI provider unavailable: no credits"
    assert all(not item.judged for item in result["attributions"])


@pytest.mark.asyncio
async def test_provider_error_retries_once_with_fallback_model(monkeypatch) -> None:
    hunks = parse_file_hunks("src/service.py", PATCH)
    fallback = _FallbackOk()

    def _route(model, primary):
        if model.startswith("nvidia/"):
            return LLMService(fallback)
        return primary

    monkeypatch.setattr(
        "app.change_intelligence.analysis.judge_runtime.llm_for_judge_model",
        _route,
    )
    monkeypatch.setattr(
        "app.change_intelligence.analysis.scope_attribution_judge.llm_for_judge_model",
        _route,
        raising=False,
    )
    result = await attribute_hunks(
        LLMService(_RateLimited()),
        hunks,
        title="Compute",
        description=None,
        criteria=[("req:ac:example:1", "The service returns the computed value.")],
        settings=_settings(fallback_model="nvidia/nemotron-3-ultra-550b-a55b"),
    )
    assert result["analysis_failed"] is False
    assert result["model"] == "nvidia/nemotron-3-ultra-550b-a55b"
    assert fallback.calls == 1
    assert result["attributions"][0].judged is True


def _dashboard(*, verdict: str | None, status: str, reason: str | None = None) -> PocDashboardResponse:
    semantic = PocSemanticScopeView(
        available=True,
        overall="fully_addressed" if status == "ok" else "insufficient_evidence",
        summary="Scope.",
        requirements=[],
        scope_decision={
            "scope_verdict": verdict,
            "analysis_status": status,
            "analysis_failure_reason": reason,
        },
    )
    pull = PocPullRequest.model_construct(
        pull_request_number=1,
        title="Example",
        readiness_status="not_ready",
        scope=PocScopeView(semantic=semantic, scope_verdict=verdict),
    )
    return PocDashboardResponse(
        data_source="test",
        hierarchy_notes=[],
        pull_requests=[pull],
        last_run_at=None,
        generated_at=None,
    )


@pytest.mark.asyncio
async def test_failed_refresh_keeps_last_successful_dashboard(monkeypatch) -> None:
    poc_dashboard.clear_poc_dashboard_cache()
    good = _dashboard(verdict="in_scope", status="ok")
    failed = _dashboard(
        verdict=None,
        status="analysis_failed",
        reason="AI provider unavailable: no credits",
    )
    calls = {"n": 0}

    async def _build(**kwargs):
        calls["n"] += 1
        return good if calls["n"] == 1 else failed

    monkeypatch.setattr(poc_dashboard, "build_poc_dashboard", _build)
    first = await poc_dashboard.get_poc_dashboard(refresh=True, pull_request_number=1)
    assert first.pull_requests[0].scope.semantic.scope_decision["scope_verdict"] == "in_scope"
    second = await poc_dashboard.get_poc_dashboard(refresh=True, pull_request_number=1)
    assert second.showing_cached_result is True
    assert second.latest_refresh_failed is True
    assert second.latest_refresh_failure_reason == "AI provider unavailable: no credits"
    assert second.pull_requests[0].scope.semantic.scope_decision["scope_verdict"] == "in_scope"
    cached = await poc_dashboard.get_poc_dashboard(refresh=False, pull_request_number=1)
    assert cached.pull_requests[0].scope.semantic.scope_decision["scope_verdict"] == "in_scope"
    poc_dashboard.clear_poc_dashboard_cache()
