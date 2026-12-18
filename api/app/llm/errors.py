"""Errors for the language-model client. Messages must not contain API keys."""

from __future__ import annotations

from app.core.exceptions import AppError


class LLMError(AppError):
    """Base error for a provider-independent language-model call."""

    def __init__(self, message: str, *, code: str = "llm_error") -> None:
        super().__init__(message, code=code)


class LLMNotConfiguredError(LLMError):
    def __init__(self, message: str = "Language model API key is not configured.") -> None:
        super().__init__(message, code="llm_not_configured")


class LLMConfigurationError(LLMError):
    """Invalid LLM provider selection or other non-secret configuration problems."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="llm_configuration_error")


class LLMAuthError(LLMError):
    def __init__(self, message: str = "Language model API rejected the credentials.") -> None:
        super().__init__(message, code="llm_auth_error")


class LLMTimeoutError(LLMError):
    def __init__(self, message: str = "Language model request timed out.") -> None:
        super().__init__(message, code="llm_timeout")


class LLMRateLimitError(LLMError):
    def __init__(self, message: str = "Language model API rate limit was reached.") -> None:
        super().__init__(message, code="llm_rate_limit")


class LLMRequestError(LLMError):
    def __init__(self, message: str = "Language model API rejected the request.") -> None:
        super().__init__(message, code="llm_request_error")


class LLMUnavailableError(LLMError):
    def __init__(self, message: str = "Language model API is unavailable.") -> None:
        super().__init__(message, code="llm_unavailable")


class LLMResponseError(LLMError):
    def __init__(self, message: str = "Language model response was not usable.") -> None:
        super().__init__(message, code="llm_response_error")
