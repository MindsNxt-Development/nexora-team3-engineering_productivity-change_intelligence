"""Build the configured language-model service.

Callers receive ``LLMService`` only. Provider choice is configuration-driven:
NVIDIA Nemotron (default), Google Gemini, or OpenAI via OpenAI-compatible
Chat Completions. There is no silent fallback when the selected provider is
misconfigured.
"""

from __future__ import annotations

from app.core.config import Settings, get_settings
from app.llm.errors import LLMConfigurationError
from app.llm.openai_compatible import OpenAICompatibleLLMProvider
from app.llm.retry import RateLimitRetryPolicy
from app.llm.service import LLMService

_SUPPORTED_PROVIDERS = frozenset({"nvidia", "gemini", "openai"})


def normalize_llm_provider(raw: str | None) -> str:
    """Return a normalised provider id or raise ``LLMConfigurationError``."""
    provider = (raw or "").strip().lower()
    if provider not in _SUPPORTED_PROVIDERS:
        supported = ", ".join(sorted(_SUPPORTED_PROVIDERS))
        raise LLMConfigurationError(
            f"Unsupported LLM_PROVIDER={raw!r}. Supported values: {supported}."
        )
    return provider


def rate_limit_retry_policy(settings: Settings) -> RateLimitRetryPolicy:
    return RateLimitRetryPolicy(
        max_retries=int(settings.llm_rate_limit_max_retries),
        base_delay_seconds=float(settings.llm_rate_limit_base_delay_seconds),
        max_delay_seconds=float(settings.llm_rate_limit_max_delay_seconds),
    )


def build_llm_service(settings: Settings | None = None) -> LLMService:
    """Build the LLM service for the configured ``LLM_PROVIDER``."""
    resolved = settings or get_settings()
    provider_id = normalize_llm_provider(resolved.llm_provider)
    if provider_id == "gemini":
        return _gemini_service(resolved)
    if provider_id == "openai":
        return _openai_service(resolved)
    return _nvidia_service(resolved)


def build_nvidia_llm_service(settings: Settings | None = None) -> LLMService:
    """Always build the NVIDIA Nemotron client (legacy ``/health/nemotron``)."""
    return _nvidia_service(settings or get_settings())


def _nvidia_service(settings: Settings) -> LLMService:
    provider = OpenAICompatibleLLMProvider(
        base_url=settings.nvidia_base_url,
        api_key=settings.nvidia_api_key,
        model=settings.nvidia_model,
        timeout_seconds=settings.nvidia_api_timeout_seconds,
        include_nvidia_thinking_kwargs=True,
    )
    return LLMService(
        provider,
        health_timeout_seconds=settings.nvidia_health_timeout_seconds,
        retry_policy=rate_limit_retry_policy(settings),
    )


def _gemini_service(settings: Settings) -> LLMService:
    provider = OpenAICompatibleLLMProvider(
        base_url=settings.gemini_base_url,
        api_key=settings.gemini_api_key,
        model=settings.gemini_model,
        timeout_seconds=settings.gemini_api_timeout_seconds,
        include_nvidia_thinking_kwargs=False,
    )
    return LLMService(
        provider,
        health_timeout_seconds=settings.gemini_health_timeout_seconds,
        retry_policy=rate_limit_retry_policy(settings),
    )


def _openai_service(settings: Settings) -> LLMService:
    provider = OpenAICompatibleLLMProvider(
        base_url=settings.openai_base_url,
        api_key=settings.openai_api_key,
        model=settings.openai_model,
        timeout_seconds=settings.openai_api_timeout_seconds,
        # Official OpenAI Chat Completions must not receive NVIDIA thinking kwargs.
        include_nvidia_thinking_kwargs=False,
    )
    return LLMService(
        provider,
        health_timeout_seconds=settings.openai_health_timeout_seconds,
        retry_policy=rate_limit_retry_policy(settings),
    )
