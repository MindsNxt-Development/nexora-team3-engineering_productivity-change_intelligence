"""HTTP 429 diagnostics, classification, and bounded retry. Responses are mocked."""

from __future__ import annotations

import logging
import random

import httpx
import pytest

from app.change_intelligence.analysis.judge_runtime import (
    provider_failure_diagnostics,
    provider_failure_reason,
)
from app.core.config import Settings
from app.llm.errors import (
    LLMInsufficientQuotaError,
    LLMProviderErrorDetails,
    LLMRateLimitError,
    LLMUnavailableError,
)
from app.llm.factory import build_llm_service
from app.llm.models import LLMCompletionRequest, LLMMessage
from app.llm.openai_compatible import OpenAICompatibleLLMProvider
from app.llm.retry import RateLimitRetryPolicy
from app.llm.service import LLMService

_KEY = "sk-proj-test-secret-value"
_MODEL = "gpt-4.1"
_BASE = "https://api.openai.com/v1"

_RATE_LIMIT_HEADERS = {
    "x-ratelimit-limit-requests": "5000",
    "x-ratelimit-limit-tokens": "30000",
    "x-ratelimit-remaining-requests": "4999",
    "x-ratelimit-remaining-tokens": "0",
    "x-ratelimit-reset-requests": "12ms",
    "x-ratelimit-reset-tokens": "6m0s",
    "x-request-id": "req_abc123",
}


def _request() -> LLMCompletionRequest:
    return LLMCompletionRequest(
        messages=(LLMMessage(role="user", content="judge this"),),
        max_tokens=64,
        call_kind="attribution",
    )


def _provider(handler) -> OpenAICompatibleLLMProvider:
    return OpenAICompatibleLLMProvider(
        base_url=_BASE,
        api_key=_KEY,
        model=_MODEL,
        timeout_seconds=2,
        transport=httpx.MockTransport(handler),
        include_nvidia_thinking_kwargs=False,
    )


def _ok() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": _MODEL,
            "choices": [{"finish_reason": "stop", "message": {"content": "OK"}}],
        },
    )


def _rate_limited(retry_after: str | None = "2") -> httpx.Response:
    headers = dict(_RATE_LIMIT_HEADERS)
    if retry_after is not None:
        headers["retry-after"] = retry_after
    return httpx.Response(
        429,
        headers=headers,
        json={
            "error": {
                "message": "Rate limit reached for gpt-4.1 on tokens per min (TPM): "
                "Limit 30000, Used 30000, Requested 9000.",
                "type": "tokens",
                "param": None,
                "code": "rate_limit_exceeded",
            }
        },
    )


def _insufficient_quota() -> httpx.Response:
    return httpx.Response(
        429,
        headers={"x-request-id": "req_quota"},
        json={
            "error": {
                "message": "You exceeded your current quota, please check your plan "
                "and billing details.",
                "type": "insufficient_quota",
                "param": None,
                "code": "insufficient_quota",
            }
        },
    )


class _Sleeps:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


@pytest.mark.asyncio
async def test_rate_limit_429_preserves_status_type_code_and_headers(caplog, monkeypatch) -> None:
    # Alembic's fileConfig in other tests disables loggers that already exist.
    monkeypatch.setattr(logging.getLogger("app.llm.openai_compatible"), "disabled", False)
    caplog.set_level(logging.WARNING)
    seen_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("authorization"))
        return _rate_limited()

    with pytest.raises(LLMRateLimitError) as caught:
        await _provider(handler).complete(_request())

    exc = caught.value
    assert exc.classification == "rate_limit_exceeded"
    assert exc.retryable is True
    details = exc.details
    assert details is not None
    assert details.status_code == 429
    assert details.error_type == "tokens"
    assert details.error_code == "rate_limit_exceeded"
    assert details.retry_after_seconds == 2.0
    assert details.request_id == "req_abc123"
    for name in (
        "x-ratelimit-limit-tokens",
        "x-ratelimit-remaining-tokens",
        "x-ratelimit-reset-tokens",
        "x-ratelimit-limit-requests",
        "x-ratelimit-remaining-requests",
        "x-ratelimit-reset-requests",
        "retry-after",
    ):
        assert details.rate_limit_headers[name] == (
            _RATE_LIMIT_HEADERS.get(name) or "2"
        )
    assert "Rate limit reached" in exc.message

    logged = caplog.text
    assert "status=429" in logged
    assert "code=rate_limit_exceeded" in logged
    assert "x-ratelimit-remaining-tokens" in logged
    assert _KEY not in logged
    assert "Bearer" not in logged
    assert "judge this" not in logged
    assert seen_auth == [f"Bearer {_KEY}"]


@pytest.mark.asyncio
async def test_insufficient_quota_is_not_classified_as_rate_limit() -> None:
    with pytest.raises(LLMInsufficientQuotaError) as caught:
        await _provider(lambda _r: _insufficient_quota()).complete(_request())

    exc = caught.value
    assert not isinstance(exc, LLMRateLimitError)
    assert exc.classification == "insufficient_quota"
    assert exc.details is not None
    assert exc.details.error_code == "insufficient_quota"
    assert exc.details.error_type == "insufficient_quota"
    assert provider_failure_reason(exc) == "AI provider unavailable: insufficient quota"
    diagnostics = provider_failure_diagnostics(exc)
    assert diagnostics is not None
    assert diagnostics["classification"] == "insufficient_quota"
    assert diagnostics["status_code"] == 429
    assert diagnostics["error_code"] == "insufficient_quota"


@pytest.mark.asyncio
async def test_rate_limit_reason_and_diagnostics_keep_the_code() -> None:
    with pytest.raises(LLMRateLimitError) as caught:
        await _provider(lambda _r: _rate_limited()).complete(_request())
    assert provider_failure_reason(caught.value) == "AI provider unavailable: rate limit"
    diagnostics = provider_failure_diagnostics(caught.value)
    assert diagnostics is not None
    assert diagnostics["classification"] == "rate_limit_exceeded"
    assert diagnostics["error_type"] == "tokens"
    assert diagnostics["retry_after_seconds"] == 2.0
    assert diagnostics["rate_limit_headers"]["x-ratelimit-limit-tokens"] == "30000"


@pytest.mark.asyncio
async def test_no_credits_message_without_code_is_quota_not_rate_limit() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={"error": {"message": "You have no credits remaining. Add credits."}},
        )

    with pytest.raises(LLMInsufficientQuotaError) as caught:
        await _provider(handler).complete(_request())
    assert provider_failure_reason(caught.value) == "AI provider unavailable: no credits"


@pytest.mark.asyncio
async def test_unknown_429_code_is_an_unclassified_provider_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={"error": {"message": "Slow down.", "type": "server", "code": "engine_overloaded"}},
        )

    with pytest.raises(LLMUnavailableError) as caught:
        await _provider(handler).complete(_request())
    assert caught.value.classification == "provider_error"
    assert caught.value.details is not None
    assert caught.value.details.error_code == "engine_overloaded"
    assert (
        provider_failure_reason(caught.value)
        == "AI provider unavailable: HTTP 429 engine_overloaded"
    )


@pytest.mark.asyncio
async def test_request_larger_than_tpm_limit_is_not_retryable() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={
                "error": {
                    "message": "Request too large for gpt-4.1 on tokens per min (TPM): "
                    "Limit 30000, Requested 41000.",
                    "type": "tokens",
                    "code": "rate_limit_exceeded",
                }
            },
        )

    with pytest.raises(LLMRateLimitError) as caught:
        await _provider(handler).complete(_request())
    assert caught.value.retryable is False


@pytest.mark.asyncio
async def test_retry_after_is_respected_then_success() -> None:
    calls = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _rate_limited("3") if calls["n"] == 1 else _ok()

    sleeps = _Sleeps()
    service = LLMService(
        _provider(handler),
        retry_policy=RateLimitRetryPolicy(max_retries=2, max_delay_seconds=30),
        sleep=sleeps,
    )
    completion = await service.complete(_request())
    assert completion.content == "OK"
    assert calls["n"] == 2
    assert sleeps.delays == [3.0]


@pytest.mark.asyncio
async def test_retries_stop_at_the_limit() -> None:
    calls = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _rate_limited("1")

    sleeps = _Sleeps()
    service = LLMService(
        _provider(handler),
        retry_policy=RateLimitRetryPolicy(max_retries=2),
        sleep=sleeps,
    )
    with pytest.raises(LLMRateLimitError):
        await service.complete(_request())
    assert calls["n"] == 3
    assert sleeps.delays == [1.0, 1.0]


@pytest.mark.asyncio
async def test_insufficient_quota_is_never_retried() -> None:
    calls = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _insufficient_quota()

    sleeps = _Sleeps()
    service = LLMService(
        _provider(handler),
        retry_policy=RateLimitRetryPolicy(max_retries=5),
        sleep=sleeps,
    )
    with pytest.raises(LLMInsufficientQuotaError):
        await service.complete(_request())
    assert calls["n"] == 1
    assert sleeps.delays == []


@pytest.mark.asyncio
async def test_retry_after_longer_than_the_cap_fails_fast() -> None:
    calls = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _rate_limited("360")

    sleeps = _Sleeps()
    service = LLMService(
        _provider(handler),
        retry_policy=RateLimitRetryPolicy(max_retries=2, max_delay_seconds=30),
        sleep=sleeps,
    )
    with pytest.raises(LLMRateLimitError):
        await service.complete(_request())
    assert calls["n"] == 1
    assert sleeps.delays == []


@pytest.mark.asyncio
async def test_without_policy_nothing_is_retried() -> None:
    calls = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _rate_limited("1")

    with pytest.raises(LLMRateLimitError):
        await LLMService(_provider(handler)).complete(_request())
    assert calls["n"] == 1


def test_backoff_without_retry_after_is_exponential_and_bounded() -> None:
    policy = RateLimitRetryPolicy(
        max_retries=4, base_delay_seconds=2.0, max_delay_seconds=10.0, jitter_ratio=0.2
    )
    exc = LLMRateLimitError(
        "limited",
        details=LLMProviderErrorDetails(status_code=429, error_code="rate_limit_exceeded"),
        retryable=True,
    )
    rng = random.Random(0)
    delays = [policy.delay_for(n, exc, rng=rng) for n in (1, 2, 3, 4, 5)]
    assert 2.0 <= delays[0] <= 2.4
    assert 4.0 <= delays[1] <= 4.8
    assert 8.0 <= delays[2] <= 9.6
    assert delays[3] == 10.0
    assert delays[4] is None


def test_non_retryable_rate_limit_has_no_delay() -> None:
    policy = RateLimitRetryPolicy()
    assert policy.delay_for(1, LLMRateLimitError("limited")) is None


def test_factory_wires_the_configured_retry_policy() -> None:
    settings = Settings(
        llm_provider="openai",
        openai_api_key="configured-for-wiring-only",
        openai_model=_MODEL,
        llm_rate_limit_max_retries=1,
        llm_rate_limit_max_delay_seconds=12.0,
    )
    service = build_llm_service(settings)
    assert service._retry_policy == RateLimitRetryPolicy(
        max_retries=1, base_delay_seconds=2.0, max_delay_seconds=12.0
    )
