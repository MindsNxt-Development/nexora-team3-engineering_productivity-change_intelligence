"""Build the configured language-model service.

The current deployment uses NVIDIA's OpenAI-compatible endpoint. Another
provider can be supplied to LLMService without changing callers.
"""

from __future__ import annotations

from app.core.config import Settings, get_settings
from app.llm.openai_compatible import OpenAICompatibleLLMProvider
from app.llm.service import LLMService


def build_llm_service(settings: Settings | None = None) -> LLMService:
    resolved = settings or get_settings()
    provider = OpenAICompatibleLLMProvider(
        base_url=resolved.nvidia_base_url,
        api_key=resolved.nvidia_api_key,
        model=resolved.nvidia_model,
        timeout_seconds=resolved.nvidia_api_timeout_seconds,
    )
    return LLMService(
        provider,
        health_timeout_seconds=resolved.nvidia_health_timeout_seconds,
    )
