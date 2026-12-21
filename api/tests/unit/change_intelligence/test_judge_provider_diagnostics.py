"""Scope judges keep provider diagnostics and stop calling after a provider failure."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.hunk_inventory import parse_file_hunks
from app.change_intelligence.analysis.scope_attribution_judge import attribute_hunks
from app.change_intelligence.analysis.scope_judge_settings import ScopeJudgeSettings
from app.llm.errors import (
    LLMInsufficientQuotaError,
    LLMProviderErrorDetails,
    LLMRateLimitError,
)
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


class _Failing:
    model = "gpt-4.1"
    provider_name = "test"

    def __init__(self, exc: Exception) -> None:
        self.exc = exc
        self.calls = 0

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        self.calls += 1
        raise self.exc

    def connection_report(self, **kwargs):
        raise AssertionError("unused")


def _hunks(count: int):
    hunks = []
    for index in range(count):
        hunks.extend(parse_file_hunks(f"src/service_{index}.py", PATCH))
    return hunks


@pytest.mark.asyncio
async def test_rate_limit_diagnostics_reach_the_attribution_result() -> None:
    exc = LLMRateLimitError(
        "Rate limit reached for gpt-4.1.",
        details=LLMProviderErrorDetails(
            status_code=429,
            error_type="tokens",
            error_code="rate_limit_exceeded",
            retry_after_seconds=7.0,
            rate_limit_headers={"x-ratelimit-remaining-tokens": "0"},
        ),
        retryable=True,
    )
    result = await attribute_hunks(
        LLMService(_Failing(exc)),
        _hunks(1),
        title="Compute",
        description=None,
        criteria=[("req:ac:example:1", "The service returns the computed value.")],
        settings=_settings(),
    )
    assert result["analysis_failed"] is True
    assert result["analysis_failure_reason"] == "AI provider unavailable: rate limit"
    diagnostics = result["analysis_failure_diagnostics"]
    assert diagnostics["classification"] == "rate_limit_exceeded"
    assert diagnostics["status_code"] == 429
    assert diagnostics["error_code"] == "rate_limit_exceeded"
    assert diagnostics["retry_after_seconds"] == 7.0
    assert diagnostics["rate_limit_headers"] == {"x-ratelimit-remaining-tokens": "0"}


@pytest.mark.asyncio
async def test_quota_failure_stops_remaining_chunks() -> None:
    provider = _Failing(
        LLMInsufficientQuotaError(
            "You exceeded your current quota.",
            details=LLMProviderErrorDetails(status_code=429, error_code="insufficient_quota"),
        )
    )
    hunks = _hunks(3)
    result = await attribute_hunks(
        LLMService(provider),
        hunks,
        title="Compute",
        description=None,
        criteria=[("req:ac:example:1", "The service returns the computed value.")],
        # A tiny prompt budget forces one chunk per hunk.
        settings=_settings(prompt_max_chars=1000, self_consistency_runs=2),
    )
    assert result["analysis_failed"] is True
    assert result["analysis_failure_reason"] == "AI provider unavailable: insufficient quota"
    assert result["analysis_failure_diagnostics"]["classification"] == "insufficient_quota"
    assert provider.calls == 1
    assert len(result["attributions"]) == len(hunks)
    assert all(not item.judged for item in result["attributions"])
