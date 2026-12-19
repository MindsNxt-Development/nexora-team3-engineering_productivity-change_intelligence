"""Provider-independent language-model request and result types."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

LLMRole = Literal["system", "user", "assistant"]
LLMConnectionStatus = Literal[
    "ok",
    "not_configured",
    "auth_error",
    "timeout",
    "rate_limit",
    "request_error",
    "unavailable",
    "invalid_response",
]


@dataclass(frozen=True, slots=True)
class LLMMessage:
    role: LLMRole
    content: str


@dataclass(frozen=True, slots=True)
class LLMCompletionRequest:
    messages: tuple[LLMMessage, ...]
    temperature: float | None = 0
    max_tokens: int | None = None
    # Health probes set this so a reasoning model does not spend the call on a thinking trace.
    disable_thinking: bool = False
    # Overrides the provider's inference timeout for this call only.
    timeout_seconds: float | None = None
    # Optional structured-output request. Providers that do not support it ignore it.
    response_format: dict | None = None
    # Overrides the provider model for this call only.
    model: str | None = None
    # Optional pipeline label used only for token/latency accounting.
    call_kind: str | None = None


@dataclass(frozen=True, slots=True)
class LLMCompletion:
    content: str
    model: str
    finish_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class LLMConnectionReport:
    """Result of a connectivity probe. Never includes an API key."""

    status: LLMConnectionStatus
    configured: bool
    reachable: bool
    provider: str
    model: str
    latency_ms: int | None = None
    detail: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "configured": self.configured,
            "reachable": self.reachable,
            "provider": self.provider,
            "model": self.model,
            "latency_ms": self.latency_ms,
            "detail": self.detail,
        }
