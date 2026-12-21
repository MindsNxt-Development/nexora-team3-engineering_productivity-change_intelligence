"""Errors for the language-model client. Messages must not contain API keys."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from app.core.exceptions import AppError

ProviderErrorClassification = Literal[
    "rate_limit_exceeded",
    "insufficient_quota",
    "provider_error",
]


@dataclass(frozen=True)
class LLMProviderErrorDetails:
    """Safe, non-secret facts about a failed provider response.

    Holds the HTTP status, the provider's ``error.type`` / ``error.code``,
    Retry-After, and rate-limit response headers. Never holds request content,
    API keys, or authorization headers.
    """

    status_code: int | None = None
    error_type: str | None = None
    error_code: str | None = None
    retry_after_seconds: float | None = None
    request_id: str | None = None
    rate_limit_headers: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "status_code": self.status_code,
            "error_type": self.error_type,
            "error_code": self.error_code,
            "retry_after_seconds": self.retry_after_seconds,
            "request_id": self.request_id,
            "rate_limit_headers": dict(self.rate_limit_headers),
        }


class LLMError(AppError):
    """Base error for a provider-independent language-model call."""

    classification: ProviderErrorClassification = "provider_error"

    def __init__(
        self,
        message: str,
        *,
        code: str = "llm_error",
        details: LLMProviderErrorDetails | None = None,
    ) -> None:
        super().__init__(message, code=code)
        self.details = details


class LLMNotConfiguredError(LLMError):
    def __init__(self, message: str = "Language model API key is not configured.") -> None:
        super().__init__(message, code="llm_not_configured")


class LLMConfigurationError(LLMError):
    """Invalid LLM provider selection or other non-secret configuration problems."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="llm_configuration_error")


class LLMAuthError(LLMError):
    def __init__(
        self,
        message: str = "Language model API rejected the credentials.",
        *,
        details: LLMProviderErrorDetails | None = None,
    ) -> None:
        super().__init__(message, code="llm_auth_error", details=details)


class LLMTimeoutError(LLMError):
    def __init__(
        self,
        message: str = "Language model request timed out.",
        *,
        details: LLMProviderErrorDetails | None = None,
    ) -> None:
        super().__init__(message, code="llm_timeout", details=details)


class LLMRateLimitError(LLMError):
    """A transient request/token rate limit (OpenAI ``rate_limit_exceeded``).

    ``retryable`` is false when waiting cannot help, for example a single
    request larger than the per-minute token limit.
    """

    classification: ProviderErrorClassification = "rate_limit_exceeded"

    def __init__(
        self,
        message: str = "Language model API rate limit was reached.",
        *,
        details: LLMProviderErrorDetails | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message, code="llm_rate_limit", details=details)
        self.retryable = retryable


class LLMInsufficientQuotaError(LLMError):
    """Billing quota or credits are exhausted (OpenAI ``insufficient_quota``). Never retried."""

    classification: ProviderErrorClassification = "insufficient_quota"

    def __init__(
        self,
        message: str = "Language model API quota is exhausted.",
        *,
        details: LLMProviderErrorDetails | None = None,
    ) -> None:
        super().__init__(message, code="llm_insufficient_quota", details=details)


class LLMRequestError(LLMError):
    def __init__(
        self,
        message: str = "Language model API rejected the request.",
        *,
        details: LLMProviderErrorDetails | None = None,
    ) -> None:
        super().__init__(message, code="llm_request_error", details=details)


class LLMUnavailableError(LLMError):
    def __init__(
        self,
        message: str = "Language model API is unavailable.",
        *,
        details: LLMProviderErrorDetails | None = None,
    ) -> None:
        super().__init__(message, code="llm_unavailable", details=details)


class LLMResponseError(LLMError):
    def __init__(self, message: str = "Language model response was not usable.") -> None:
        super().__init__(message, code="llm_response_error")
