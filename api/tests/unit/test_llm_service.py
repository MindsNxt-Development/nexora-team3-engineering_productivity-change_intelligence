"""Language-model client tests. Responses are mocked; no network and no real key."""

from __future__ import annotations

import json

import httpx
import pytest

from app.core.config import Settings
from app.llm.errors import LLMRequestError
from app.llm.factory import build_llm_service
from app.llm.models import LLMCompletionRequest, LLMMessage
from app.llm.openai_compatible import OpenAICompatibleLLMProvider
from app.llm.service import LLMService

_KEY = "sk-test-secret"
_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
_BASE = "https://integrate.api.nvidia.com/v1"


def _provider(
    handler: httpx.MockTransport | None = None,
    *,
    api_key: str = _KEY,
) -> OpenAICompatibleLLMProvider:
    return OpenAICompatibleLLMProvider(
        base_url=_BASE,
        api_key=api_key,
        model=_MODEL,
        timeout_seconds=2,
        transport=handler,
    )


def _service(handler: httpx.MockTransport) -> LLMService:
    return LLMService(_provider(handler))


@pytest.mark.asyncio
async def test_missing_key_does_not_call_the_network() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("The client called the network without an API key.")

    service = LLMService(_provider(httpx.MockTransport(handler), api_key=""))
    result = await service.check_connection()
    assert result.status == "not_configured"
    assert result.configured is False
    assert result.reachable is False
    assert _KEY not in json.dumps(result.as_dict())


def _ok_response() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": _MODEL,
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "OK"},
                }
            ],
        },
    )


@pytest.mark.asyncio
async def test_completion_uses_openai_compatible_chat_endpoint() -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            {
                "url": str(request.url),
                "authorization": request.headers.get("authorization"),
                "body": json.loads(request.content.decode()),
            }
        )
        return _ok_response()

    service = LLMService(_provider(httpx.MockTransport(handler)), health_timeout_seconds=20)
    completion = await service.complete(
        LLMCompletionRequest(messages=(LLMMessage(role="user", content="Ping"),), max_tokens=64)
    )
    report = await service.check_connection()

    assert seen[0]["url"] == f"{_BASE}/chat/completions"
    assert seen[0]["authorization"] == f"Bearer {_KEY}"
    analysis = seen[0]["body"]
    probe = seen[1]["body"]
    assert isinstance(analysis, dict)
    assert isinstance(probe, dict)
    assert analysis["model"] == _MODEL
    assert analysis["stream"] is False
    assert "reasoning_effort" not in analysis
    assert analysis["max_tokens"] == 64
    assert probe["messages"] == [{"role": "user", "content": "OK"}]
    assert probe["max_tokens"] == 8
    assert probe["stream"] is False
    assert probe["reasoning_effort"] == "none"
    assert probe["chat_template_kwargs"] == {"enable_thinking": False}
    assert completion.content == "OK"
    assert completion.model == _MODEL
    assert report.status == "ok"
    assert report.reachable is True
    assert report.configured is True
    assert report.latency_ms is not None
    assert _KEY not in json.dumps(report.as_dict())


@pytest.mark.asyncio
async def test_timeout_is_reported_without_the_api_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    report = await _service(httpx.MockTransport(handler)).check_connection()
    assert report.status == "timeout"
    assert report.reachable is False
    assert report.configured is True
    assert _KEY not in (report.detail or "")


@pytest.mark.asyncio
async def test_auth_failure_redacts_the_api_key() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": {"message": f"rejected credential {_KEY}"}},
        )

    report = await _service(httpx.MockTransport(handler)).check_connection()
    assert report.status == "auth_error"
    assert report.reachable is False
    assert report.detail is not None
    assert _KEY not in report.detail
    assert "[REDACTED]" in report.detail


@pytest.mark.asyncio
async def test_upstream_unavailable_and_invalid_payload() -> None:
    def unavailable(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"message": "overloaded"}})

    report = await _service(httpx.MockTransport(unavailable)).check_connection()
    assert report.status == "unavailable"
    assert report.detail == "overloaded"

    def malformed(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})

    report = await _service(httpx.MockTransport(malformed)).check_connection()
    assert report.status == "invalid_response"
    assert report.reachable is False


@pytest.mark.asyncio
async def test_connection_failure_and_empty_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    report = await _service(httpx.MockTransport(handler)).check_connection()
    assert report.status == "unavailable"
    assert report.reachable is False

    with pytest.raises(LLMRequestError):
        await _service(httpx.MockTransport(handler)).complete(
            LLMCompletionRequest(messages=())
        )


def test_inference_timeout_is_separate_from_the_health_probe() -> None:
    settings = Settings(
        llm_provider="nvidia",
        nvidia_api_key="configured-for-wiring-only",
        nvidia_model=_MODEL,
        nvidia_base_url=_BASE,
        nvidia_api_timeout_seconds=120,
        nvidia_health_timeout_seconds=20,
    )
    service = build_llm_service(settings)
    probe = service._probe()
    provider = service._provider
    assert isinstance(provider, OpenAICompatibleLLMProvider)
    assert provider._timeout_seconds == 120
    assert provider._include_nvidia_thinking_kwargs is True
    assert probe.timeout_seconds == 20
    assert probe.max_tokens == 8
    assert probe.disable_thinking is True
    assert probe.messages[0].content == "OK"
