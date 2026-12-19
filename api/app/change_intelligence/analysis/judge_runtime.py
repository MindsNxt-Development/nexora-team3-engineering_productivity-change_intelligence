"""Judge model routing, provider-failure classification, and fallback retry."""

from __future__ import annotations

from dataclasses import replace

from app.change_intelligence.analysis.scope_judge_settings import ScopeJudgeSettings
from app.core.config import get_settings
from app.llm.errors import (
    LLMAuthError,
    LLMError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.llm.service import LLMService

_PROVIDER_ERRORS = (
    LLMRateLimitError,
    LLMTimeoutError,
    LLMAuthError,
    LLMUnavailableError,
)


def is_provider_error(exc: BaseException) -> bool:
    return isinstance(exc, _PROVIDER_ERRORS)


def provider_failure_reason(exc: BaseException) -> str:
    text = str(exc).lower()
    if "no credits" in text or "credit" in text:
        return "AI provider unavailable: no credits"
    if isinstance(exc, LLMRateLimitError):
        return "AI provider unavailable: rate limit"
    if isinstance(exc, LLMTimeoutError):
        return "AI provider unavailable: timeout"
    if isinstance(exc, LLMAuthError):
        return "AI provider unavailable: authentication failed"
    if isinstance(exc, LLMUnavailableError):
        return "AI provider unavailable"
    if isinstance(exc, LLMError):
        return "AI provider unavailable"
    return "AI provider unavailable"


def llm_for_judge_model(model: str, primary: LLMService) -> LLMService:
    """Use the matching provider client when the judge model is not the primary model.

    Tests clear provider keys, so an unconfigured alternate client is not selected.
    """
    requested = (model or "").strip()
    if not requested or requested == (primary.model or "").strip():
        return primary
    settings = get_settings()
    nvidia_model = (settings.nvidia_model or "").strip()
    openai_model = (settings.openai_model or "").strip()
    gemini_model = (settings.gemini_model or "").strip()
    from app.llm.factory import (
        build_llm_service,
        build_nvidia_llm_service,
    )

    if (requested == nvidia_model or requested.startswith("nvidia/")) and (
        settings.nvidia_api_key or ""
    ).strip():
        return build_nvidia_llm_service(settings)
    if requested == openai_model or requested.startswith("gpt-"):
        if (settings.openai_api_key or "").strip():
            openai_settings = settings.model_copy(update={"llm_provider": "openai"})
            return build_llm_service(openai_settings)
    if requested == gemini_model and (settings.gemini_api_key or "").strip():
        gemini_settings = settings.model_copy(update={"llm_provider": "gemini"})
        return build_llm_service(gemini_settings)
    return primary


def fallback_settings(settings: ScopeJudgeSettings) -> ScopeJudgeSettings | None:
    fallback = (settings.fallback_model or "").strip()
    if not fallback or fallback == settings.model:
        return None
    return replace(settings, model=fallback)
