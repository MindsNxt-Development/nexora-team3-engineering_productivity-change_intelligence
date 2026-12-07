"""Provider contract. Callers depend on this, not on a vendor SDK."""

from __future__ import annotations

from typing import Protocol

from app.llm.models import (
    LLMCompletion,
    LLMCompletionRequest,
    LLMConnectionReport,
    LLMConnectionStatus,
)


class LLMProvider(Protocol):
    """One OpenAI-compatible, or otherwise adapted, chat provider."""

    model: str
    provider_name: str

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        """Return one completion or raise an LLMError."""

    def connection_report(
        self,
        *,
        status: LLMConnectionStatus,
        configured: bool,
        reachable: bool,
        latency_ms: int | None = None,
        detail: str | None = None,
    ) -> LLMConnectionReport:
        """Build a probe result that cannot carry the API key."""
