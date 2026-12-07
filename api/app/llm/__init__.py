"""Provider-independent language-model access."""

from app.llm.factory import build_llm_service
from app.llm.service import LLMService

__all__ = ["LLMService", "build_llm_service"]
