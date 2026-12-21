"""Quota / spend-limit 429s switch to JUDGE_FALLBACK_MODEL at once; rate limits retry first."""

from __future__ import annotations

import json
import re

import httpx
import pytest

from app.change_intelligence.analysis.fulfilment_judge import judge_fulfilment_batch
from app.change_intelligence.analysis.hunk_inventory import parse_file_hunks
from app.change_intelligence.analysis.scope_attribution_judge import attribute_hunks
from app.change_intelligence.analysis.scope_judge_settings import ScopeJudgeSettings
from app.llm.errors import LLMProviderErrorDetails
from app.llm.openai_compatible import OpenAICompatibleLLMProvider, classify_rate_limit_response
from app.llm.retry import RateLimitRetryPolicy
from app.llm.service import LLMService

_PRIMARY = "gpt-4.1"
_FALLBACK = "fallback-judge"
_AC = "req:ac:example:1"
_PATCH = """@@ -1,2 +1,3 @@
 def compute():
+    return 1
     return 0
"""


def _spend_limit() -> httpx.Response:
    return httpx.Response(
        429,
        json={
            "error": {
                "message": "Your API key has reached its configured spend limit.",
                "type": "insufficient_quota",
                "param": None,
                "code": "api_key_spend_limit_exceeded",
            }
        },
    )


def _rate_limited() -> httpx.Response:
    return httpx.Response(
        429,
        headers={"retry-after": "1", "x-ratelimit-remaining-tokens": "0"},
        json={
            "error": {
                "message": "Rate limit reached for gpt-4.1 on tokens per min (TPM).",
                "type": "tokens",
                "param": None,
                "code": "rate_limit_exceeded",
            }
        },
    )


def _ok(content: dict) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": _FALLBACK,
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content)}}],
        },
    )


def _attribution_reply(body: str) -> dict:
    hunk_ids = sorted(set(re.findall(r"src/service_\d+\.py#\d+", body)))
    return {
        "hunks": [
            {
                "hunk_id": hunk_id,
                "role": "implements",
                "serves_criteria": [_AC],
                "what_it_does": "Returns one.",
                "evidence_lines": ["+    return 1"],
            }
            for hunk_id in hunk_ids
        ]
    }


class _Sleeps:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


def _service(handler, sleeps: _Sleeps) -> LLMService:
    provider = OpenAICompatibleLLMProvider(
        base_url="https://api.openai.com/v1",
        api_key="sk-test",
        model=_PRIMARY,
        timeout_seconds=2,
        transport=httpx.MockTransport(handler),
        include_nvidia_thinking_kwargs=False,
    )
    return LLMService(provider, retry_policy=RateLimitRetryPolicy(max_retries=2), sleep=sleeps)


def _settings(**overrides) -> ScopeJudgeSettings:
    values = dict(
        model=_PRIMARY,
        fallback_model=_FALLBACK,
        temperature=0.0,
        max_tokens=1000,
        timeout_seconds=5.0,
        prompt_max_chars=1000,
        hunk_context_lines=2,
        self_consistency_runs=1,
        fulfilment_temperature=0.0,
        fulfilment_max_tokens=1000,
        fulfilment_timeout_seconds=5.0,
        fulfilment_prompt_max_chars=20000,
    )
    values.update(overrides)
    return ScopeJudgeSettings(**values)


def _hunks(count: int):
    hunks = []
    for index in range(count):
        hunks.extend(parse_file_hunks(f"src/service_{index}.py", _PATCH))
    return hunks


def test_spend_limit_code_is_classified_as_quota() -> None:
    details = LLMProviderErrorDetails(status_code=429, error_code="api_key_spend_limit_exceeded")
    assert classify_rate_limit_response(details, "limit reached") == "insufficient_quota"
    details = LLMProviderErrorDetails(status_code=429, error_code="rate_limit_exceeded")
    assert classify_rate_limit_response(details, "slow down") == "rate_limit_exceeded"


@pytest.mark.asyncio
async def test_spend_limit_switches_attribution_to_the_fallback_without_retry() -> None:
    models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        models.append(body["model"])
        if body["model"] == _PRIMARY:
            return _spend_limit()
        return _ok(_attribution_reply(json.dumps(body["messages"])))

    sleeps = _Sleeps()
    # A tiny prompt budget gives one chunk per hunk.
    result = await attribute_hunks(
        _service(handler, sleeps),
        _hunks(2),
        title="Compute",
        description=None,
        criteria=[(_AC, "The service returns one.")],
        settings=_settings(),
    )
    # One primary call, no retry wait, then the fallback for this and every later chunk.
    assert models == [_PRIMARY, _FALLBACK, _FALLBACK]
    assert sleeps.delays == []
    assert result["analysis_failed"] is False
    assert result["model"] == _FALLBACK
    assert result["fallbacks"] == [
        {
            "stage": "attribution",
            "fallback_from": _PRIMARY,
            "fallback_to": _FALLBACK,
            "reason": "AI provider unavailable: insufficient quota",
        }
    ]
    assert all(item.judged and item.role == "implements" for item in result["attributions"])


@pytest.mark.asyncio
async def test_rate_limit_keeps_the_bounded_retry_on_the_primary() -> None:
    models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        models.append(body["model"])
        if len(models) == 1:
            return _rate_limited()
        return _ok(_attribution_reply(json.dumps(body["messages"])))

    sleeps = _Sleeps()
    result = await attribute_hunks(
        _service(handler, sleeps),
        _hunks(1),
        title="Compute",
        description=None,
        criteria=[(_AC, "The service returns one.")],
        settings=_settings(),
    )
    assert models == [_PRIMARY, _PRIMARY]
    assert sleeps.delays == [1.0]
    assert result["fallbacks"] == []
    assert result["model"] == _PRIMARY


@pytest.mark.asyncio
async def test_spend_limit_switches_fulfilment_and_names_the_model() -> None:
    models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        models.append(body["model"])
        if body["model"] == _PRIMARY:
            return _spend_limit()
        return _ok(
            {
                "criteria": [
                    {
                        "requirement_id": _AC,
                        "cases": [],
                        "rationale": "Returns one.",
                        "missing_behaviour": [],
                        "notes": [],
                        "baseline_lines": [],
                        "label": "delivered_by_pr",
                    }
                ]
            }
        )

    sleeps = _Sleeps()
    rows, _prompt, _reply, error, _diagnostics, judge_run = await judge_fulfilment_batch(
        _service(handler, sleeps),
        title="Compute",
        description=None,
        criteria=[{"requirement_id": _AC, "statement": "The service returns one."}],
        settings=_settings(),
    )
    assert models == [_PRIMARY, _FALLBACK]
    assert sleeps.delays == []
    assert error is None
    assert rows[_AC]["label"] == "delivered_by_pr"
    assert judge_run == {
        "model": _FALLBACK,
        "fallback": {
            "fallback_from": _PRIMARY,
            "fallback_to": _FALLBACK,
            "reason": "AI provider unavailable: insufficient quota",
        },
    }
