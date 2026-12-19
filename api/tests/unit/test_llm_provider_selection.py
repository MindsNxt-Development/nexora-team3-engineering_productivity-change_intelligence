"""LLM provider selection (NVIDIA default; Gemini/OpenAI alternatives). No live network."""

from __future__ import annotations

import json

import httpx
import pytest

from app.core.config import Settings
from app.llm.errors import LLMConfigurationError, LLMRequestError
from app.llm.factory import build_llm_service, build_nvidia_llm_service, normalize_llm_provider
from app.llm.models import LLMCompletionRequest, LLMMessage
from app.llm.openai_compatible import OpenAICompatibleLLMProvider
from app.llm.service import LLMService

_NVIDIA_KEY = "nvapi-test-secret"
_GEMINI_KEY = "AIza-test-secret"
_OPENAI_KEY = "sk-test-secret"
_NVIDIA_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
_NVIDIA_BASE = "https://integrate.api.nvidia.com/v1"
_GEMINI_MODEL = "gemini-2.5-flash"
_GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"
_OPENAI_MODEL = "gpt-4o-mini"
_OPENAI_BASE = "https://api.openai.com/v1"


def _ok_response(model: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": model,
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "OK"},
                }
            ],
        },
    )


def _settings(**overrides: object) -> Settings:
    base = dict(
        llm_provider="nvidia",
        nvidia_api_key=_NVIDIA_KEY,
        nvidia_model=_NVIDIA_MODEL,
        nvidia_base_url=_NVIDIA_BASE,
        nvidia_api_timeout_seconds=120,
        nvidia_health_timeout_seconds=20,
        gemini_api_key=_GEMINI_KEY,
        gemini_model=_GEMINI_MODEL,
        gemini_base_url=_GEMINI_BASE + "/",
        gemini_api_timeout_seconds=90,
        gemini_health_timeout_seconds=15,
        openai_api_key=_OPENAI_KEY,
        openai_model=_OPENAI_MODEL,
        openai_base_url=_OPENAI_BASE,
        openai_api_timeout_seconds=90,
        openai_health_timeout_seconds=15,
    )
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def test_nvidia_is_the_default_provider() -> None:
    # Assert the Settings field default — local .env may override LLM_PROVIDER.
    assert Settings.model_fields["llm_provider"].default == "nvidia"
    assert normalize_llm_provider("NVIDIA") == "nvidia"
    assert normalize_llm_provider(" nvidia ") == "nvidia"


def test_invalid_provider_raises_configuration_error() -> None:
    with pytest.raises(LLMConfigurationError, match="Unsupported LLM_PROVIDER"):
        normalize_llm_provider("anthropic")
    with pytest.raises(LLMConfigurationError, match="Unsupported LLM_PROVIDER"):
        build_llm_service(_settings(llm_provider="anthropic"))


def test_explicit_nvidia_selection_uses_nvidia_settings() -> None:
    service = build_llm_service(_settings(llm_provider="nvidia"))
    provider = service._provider
    assert isinstance(provider, OpenAICompatibleLLMProvider)
    assert provider.model == _NVIDIA_MODEL
    assert provider._base_url == _NVIDIA_BASE
    assert provider._timeout_seconds == 120
    assert provider._include_nvidia_thinking_kwargs is True
    assert service._health_timeout_seconds == 20


def test_gemini_selection_uses_gemini_settings() -> None:
    service = build_llm_service(_settings(llm_provider="gemini"))
    provider = service._provider
    assert isinstance(provider, OpenAICompatibleLLMProvider)
    assert provider.model == _GEMINI_MODEL
    assert provider._base_url == _GEMINI_BASE
    assert provider._timeout_seconds == 90
    assert provider._include_nvidia_thinking_kwargs is False
    assert service._health_timeout_seconds == 15


def test_openai_selection_uses_openai_settings() -> None:
    service = build_llm_service(_settings(llm_provider="openai"))
    provider = service._provider
    assert isinstance(provider, OpenAICompatibleLLMProvider)
    assert provider.model == _OPENAI_MODEL
    assert provider._base_url == _OPENAI_BASE
    assert provider._timeout_seconds == 90
    assert provider._include_nvidia_thinking_kwargs is False
    assert service._health_timeout_seconds == 15
    assert normalize_llm_provider("OpenAI") == "openai"


@pytest.mark.asyncio
async def test_missing_gemini_key_is_not_configured() -> None:
    service = build_llm_service(_settings(llm_provider="gemini", gemini_api_key=""))
    report = await service.check_connection()
    assert report.status == "not_configured"
    assert report.configured is False
    assert report.reachable is False
    assert _GEMINI_KEY not in json.dumps(report.as_dict())


@pytest.mark.asyncio
async def test_missing_openai_key_is_not_configured() -> None:
    service = build_llm_service(_settings(llm_provider="openai", openai_api_key=""))
    report = await service.check_connection()
    assert report.status == "not_configured"
    assert report.configured is False
    assert report.reachable is False
    assert _OPENAI_KEY not in json.dumps(report.as_dict())


@pytest.mark.asyncio
async def test_gemini_transport_payload_and_auth() -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            {
                "url": str(request.url),
                "authorization": request.headers.get("authorization"),
                "body": json.loads(request.content.decode()),
            }
        )
        return _ok_response(_GEMINI_MODEL)

    provider = OpenAICompatibleLLMProvider(
        base_url=_GEMINI_BASE + "/",
        api_key=_GEMINI_KEY,
        model=_GEMINI_MODEL,
        timeout_seconds=2,
        transport=httpx.MockTransport(handler),
        include_nvidia_thinking_kwargs=False,
    )
    service = LLMService(provider, health_timeout_seconds=20)
    completion = await service.complete(
        LLMCompletionRequest(
            messages=(LLMMessage(role="user", content="Ping"),),
            temperature=0,
            max_tokens=64,
            disable_thinking=True,
        )
    )
    report = await service.check_connection()

    assert seen[0]["url"] == f"{_GEMINI_BASE}/chat/completions"
    assert seen[0]["authorization"] == f"Bearer {_GEMINI_KEY}"
    analysis = seen[0]["body"]
    probe = seen[1]["body"]
    assert isinstance(analysis, dict)
    assert isinstance(probe, dict)
    assert analysis["model"] == _GEMINI_MODEL
    assert analysis["stream"] is False
    assert analysis["temperature"] == 0
    assert analysis["max_tokens"] == 64
    assert "reasoning_effort" not in analysis
    assert "chat_template_kwargs" not in analysis
    assert "reasoning_effort" not in probe
    assert "chat_template_kwargs" not in probe
    assert probe["stream"] is False
    assert completion.content == "OK"
    assert report.status == "ok"
    assert _GEMINI_KEY not in json.dumps(report.as_dict())


@pytest.mark.asyncio
async def test_openai_transport_payload_and_auth() -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            {
                "url": str(request.url),
                "authorization": request.headers.get("authorization"),
                "body": json.loads(request.content.decode()),
            }
        )
        return _ok_response(_OPENAI_MODEL)

    provider = OpenAICompatibleLLMProvider(
        base_url=_OPENAI_BASE,
        api_key=_OPENAI_KEY,
        model=_OPENAI_MODEL,
        timeout_seconds=2,
        transport=httpx.MockTransport(handler),
        include_nvidia_thinking_kwargs=False,
    )
    service = LLMService(provider, health_timeout_seconds=20)
    completion = await service.complete(
        LLMCompletionRequest(
            messages=(LLMMessage(role="user", content="Ping"),),
            temperature=0,
            max_tokens=64,
            disable_thinking=True,
        )
    )
    report = await service.check_connection()

    assert seen[0]["url"] == f"{_OPENAI_BASE}/chat/completions"
    assert seen[0]["authorization"] == f"Bearer {_OPENAI_KEY}"
    analysis = seen[0]["body"]
    assert isinstance(analysis, dict)
    assert analysis["model"] == _OPENAI_MODEL
    assert analysis["stream"] is False
    assert "reasoning_effort" not in analysis
    assert "chat_template_kwargs" not in analysis
    assert completion.content == "OK"
    assert report.status == "ok"
    assert _OPENAI_KEY not in json.dumps(report.as_dict())

    await service.complete(
        LLMCompletionRequest(
            messages=(LLMMessage(role="user", content="Ping"),),
            temperature=0,
            max_tokens=16,
            model="override-model",
        )
    )
    assert seen[2]["body"]["model"] == "override-model"


@pytest.mark.asyncio
async def test_nvidia_thinking_kwargs_remain_unchanged() -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content.decode()))
        return _ok_response(_NVIDIA_MODEL)

    provider = OpenAICompatibleLLMProvider(
        base_url=_NVIDIA_BASE,
        api_key=_NVIDIA_KEY,
        model=_NVIDIA_MODEL,
        timeout_seconds=2,
        transport=httpx.MockTransport(handler),
        include_nvidia_thinking_kwargs=True,
    )
    await LLMService(provider, health_timeout_seconds=20).check_connection()
    assert seen[0]["reasoning_effort"] == "none"
    assert seen[0]["chat_template_kwargs"] == {"enable_thinking": False}


@pytest.mark.asyncio
async def test_gemini_nvidia_and_openai_error_mapping_redacts_secrets() -> None:
    async def _assert_auth_redaction(
        *,
        api_key: str,
        include_nvidia_thinking_kwargs: bool,
    ) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                401,
                json={"error": {"message": f"rejected credential {api_key}"}},
            )

        provider = OpenAICompatibleLLMProvider(
            base_url=_GEMINI_BASE,
            api_key=api_key,
            model=_GEMINI_MODEL,
            timeout_seconds=2,
            transport=httpx.MockTransport(handler),
            include_nvidia_thinking_kwargs=include_nvidia_thinking_kwargs,
        )
        report = await LLMService(provider).check_connection()
        assert report.status == "auth_error"
        assert report.detail is not None
        assert api_key not in report.detail
        assert "[REDACTED]" in report.detail

    await _assert_auth_redaction(
        api_key=_GEMINI_KEY, include_nvidia_thinking_kwargs=False
    )
    await _assert_auth_redaction(
        api_key=_NVIDIA_KEY, include_nvidia_thinking_kwargs=True
    )
    await _assert_auth_redaction(
        api_key=_OPENAI_KEY, include_nvidia_thinking_kwargs=False
    )


@pytest.mark.asyncio
async def test_gemini_unavailable_and_empty_request() -> None:
    def unavailable(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"message": "overloaded"}})

    gemini = OpenAICompatibleLLMProvider(
        base_url=_GEMINI_BASE,
        api_key=_GEMINI_KEY,
        model=_GEMINI_MODEL,
        timeout_seconds=2,
        transport=httpx.MockTransport(unavailable),
        include_nvidia_thinking_kwargs=False,
    )
    report = await LLMService(gemini).check_connection()
    assert report.status == "unavailable"
    assert report.detail == "overloaded"

    with pytest.raises(LLMRequestError):
        await LLMService(gemini).complete(LLMCompletionRequest(messages=()))


def test_build_nvidia_service_ignores_gemini_provider_selection() -> None:
    service = build_nvidia_llm_service(_settings(llm_provider="gemini"))
    provider = service._provider
    assert isinstance(provider, OpenAICompatibleLLMProvider)
    assert provider.model == _NVIDIA_MODEL
    assert provider._include_nvidia_thinking_kwargs is True
