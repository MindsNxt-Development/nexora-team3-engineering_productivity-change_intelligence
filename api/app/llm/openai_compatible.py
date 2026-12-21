"""OpenAI-compatible chat completions client.

NVIDIA Nemotron, Google Gemini, and OpenAI are configurations of this client.
The API key is sent only as a bearer token and is removed from any error text.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from app.core.security import redact_secrets
from app.llm.errors import (
    LLMAuthError,
    LLMInsufficientQuotaError,
    LLMNotConfiguredError,
    LLMProviderErrorDetails,
    LLMRateLimitError,
    LLMRequestError,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
    ProviderErrorClassification,
)
from app.llm.models import (
    LLMCompletion,
    LLMCompletionRequest,
    LLMConnectionReport,
    LLMConnectionStatus,
)

_MAX_DETAIL = 300
_MAX_HEADER_VALUE = 64

# Response headers that describe limits only. Request headers are never read.
_RATE_LIMIT_HEADERS = (
    "x-ratelimit-limit-requests",
    "x-ratelimit-limit-tokens",
    "x-ratelimit-remaining-requests",
    "x-ratelimit-remaining-tokens",
    "x-ratelimit-reset-requests",
    "x-ratelimit-reset-tokens",
    "retry-after",
    "retry-after-ms",
)

_RATE_LIMIT_TYPES = frozenset(
    {"tokens", "requests", "tokens_usage_based", "requests_usage_based"}
)

logger = logging.getLogger(__name__)


class OpenAICompatibleLLMProvider:
    """POST ``{base_url}/chat/completions`` using the OpenAI chat schema."""

    provider_name = "openai-compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
        # NVIDIA Nemotron accepts reasoning_effort + chat_template_kwargs.
        # Gemini's OpenAI-compatible API must not receive those NVIDIA-only fields.
        include_nvidia_thinking_kwargs: bool = True,
    ) -> None:
        self._base_url = base_url.strip().rstrip("/")
        self._api_key = api_key.strip()
        self.model = model.strip()
        self._timeout_seconds = timeout_seconds
        self._transport = transport
        self._include_nvidia_thinking_kwargs = include_nvidia_thinking_kwargs

    def connection_report(
        self,
        *,
        status: LLMConnectionStatus,
        configured: bool,
        reachable: bool,
        latency_ms: int | None = None,
        detail: str | None = None,
    ) -> LLMConnectionReport:
        return LLMConnectionReport(
            status=status,
            configured=configured,
            reachable=reachable,
            provider=self.provider_name,
            model=self.model,
            latency_ms=latency_ms,
            detail=self._redact(detail) if detail else None,
        )

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        self._require_configuration()
        payload: dict[str, Any] = {
            "model": (request.model or self.model).strip() or self.model,
            "messages": [
                {"role": message.role, "content": message.content}
                for message in request.messages
            ],
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens
        if request.response_format is not None:
            payload["response_format"] = request.response_format
        # OpenAI-compatible chat endpoints often default to streaming; this client
        # always reads one JSON body.
        payload["stream"] = False
        if request.disable_thinking and self._include_nvidia_thinking_kwargs:
            payload["reasoning_effort"] = "none"
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        timeout_seconds = (
            request.timeout_seconds
            if request.timeout_seconds is not None
            else self._timeout_seconds
        )
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(timeout_seconds),
                transport=self._transport,
                follow_redirects=False,
                trust_env=False,
            ) as http:
                response = await http.post(
                    "/chat/completions",
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Accept": "application/json",
                        "User-Agent": "nexora-llm",
                    },
                )
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError() from exc
        except httpx.HTTPError as exc:
            raise LLMUnavailableError("Unable to reach the language model API.") from exc
        self._raise_for_status(response)
        return self._parse_completion(response)

    def _require_configuration(self) -> None:
        if not self._api_key or not self.model or not self._base_url:
            raise LLMNotConfiguredError()
        if not self._base_url.startswith(("https://", "http://")):
            raise LLMNotConfiguredError("Language model base URL must be an HTTP URL.")

    def _raise_for_status(self, response: httpx.Response) -> None:
        if response.status_code < 400:
            return
        status = response.status_code
        error = _error_object(response)
        detail = self._error_detail(error, status)
        details = self._error_details(response, error)
        classification: ProviderErrorClassification = "provider_error"
        if status == 429:
            classification = classify_rate_limit_response(details, detail)
        logger.warning(
            "LLM provider error status=%s classification=%s type=%s code=%s "
            "retry_after_seconds=%s request_id=%s rate_limit=%s model=%s message=%s",
            status,
            classification,
            details.error_type,
            details.error_code,
            details.retry_after_seconds,
            details.request_id,
            details.rate_limit_headers,
            self.model,
            detail,
        )
        if status in {401, 403}:
            raise LLMAuthError(
                detail or "Language model API rejected the credentials.", details=details
            )
        if status == 429:
            if classification == "insufficient_quota":
                raise LLMInsufficientQuotaError(
                    detail or "Language model API quota is exhausted.", details=details
                )
            if classification == "rate_limit_exceeded":
                raise LLMRateLimitError(
                    detail or "Language model API rate limit was reached.",
                    details=details,
                    retryable=_rate_limit_is_transient(detail),
                )
            raise LLMUnavailableError(
                detail or "Language model API returned HTTP 429.", details=details
            )
        if status in {408, 504}:
            raise LLMTimeoutError(detail or "Language model request timed out.", details=details)
        if 400 <= status < 500:
            raise LLMRequestError(
                detail or "Language model API rejected the request.", details=details
            )
        raise LLMUnavailableError(detail or "Language model API is unavailable.", details=details)

    def _parse_completion(self, response: httpx.Response) -> LLMCompletion:
        try:
            payload = response.json()
        except json.JSONDecodeError as exc:
            raise LLMResponseError("Language model response was not JSON.") from exc
        if not isinstance(payload, dict):
            raise LLMResponseError("Language model response was not a JSON object.")
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LLMResponseError("Language model response did not include a completion choice.")
        message = choices[0].get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            content = "".join(
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            )
        if not isinstance(content, str):
            raise LLMResponseError("Language model response did not include message content.")
        finish = choices[0].get("finish_reason")
        model = payload.get("model")
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        return LLMCompletion(
            content=content,
            model=model if isinstance(model, str) and model else self.model,
            finish_reason=finish if isinstance(finish, str) else None,
            prompt_tokens=prompt_tokens if isinstance(prompt_tokens, int) else None,
            completion_tokens=completion_tokens if isinstance(completion_tokens, int) else None,
        )

    def _error_detail(self, error: dict[str, Any], status: int) -> str:
        message = f"Language model API returned HTTP {status}."
        if isinstance(error.get("message"), str) and error["message"].strip():
            message = error["message"]
        return self._redact(message)[:_MAX_DETAIL]

    def _error_details(
        self, response: httpx.Response, error: dict[str, Any]
    ) -> LLMProviderErrorDetails:
        headers = {}
        for name in _RATE_LIMIT_HEADERS:
            value = response.headers.get(name)
            if value is not None:
                headers[name] = self._redact(value.strip())[:_MAX_HEADER_VALUE]
        request_id = response.headers.get("x-request-id")
        return LLMProviderErrorDetails(
            status_code=response.status_code,
            error_type=self._safe_token(error.get("type") or error.get("status")),
            error_code=self._safe_token(error.get("code")),
            retry_after_seconds=parse_retry_after(response.headers),
            request_id=self._redact(request_id.strip())[:_MAX_HEADER_VALUE]
            if request_id
            else None,
            rate_limit_headers=headers,
        )

    def _safe_token(self, value: object) -> str | None:
        if not isinstance(value, str) or not value.strip():
            return None
        return self._redact(value.strip())[:_MAX_HEADER_VALUE]

    def _redact(self, text: str) -> str:
        return redact_secrets(text, self._api_key)


def _error_object(response: httpx.Response) -> dict[str, Any]:
    """Return the provider's ``error`` object (OpenAI, Gemini list form, or flat)."""
    try:
        payload = response.json()
    except (json.JSONDecodeError, ValueError):
        return {}
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        payload = payload[0]
    if not isinstance(payload, dict):
        return {}
    error = payload.get("error")
    if isinstance(error, dict):
        return error
    if isinstance(payload.get("message"), str):
        return {"message": payload["message"]}
    return {}


def classify_rate_limit_response(
    details: LLMProviderErrorDetails, message: str
) -> ProviderErrorClassification:
    """Classify an HTTP 429. Explicit provider codes win over message text."""
    code = (details.error_code or "").strip().lower()
    error_type = (details.error_type or "").strip().lower()
    if code == "insufficient_quota" or error_type == "insufficient_quota":
        return "insufficient_quota"
    # Spend/billing limits (e.g. api_key_spend_limit_exceeded) do not clear by waiting.
    if "spend_limit" in code or "billing_hard_limit" in code:
        return "insufficient_quota"
    if code == "rate_limit_exceeded" or error_type in _RATE_LIMIT_TYPES:
        return "rate_limit_exceeded"
    if code or (error_type and error_type != "resource_exhausted"):
        return "provider_error"
    lowered = (message or "").lower()
    if any(marker in lowered for marker in ("quota", "billing", "credit")):
        return "insufficient_quota"
    if (
        "rate limit" in lowered
        or "too many requests" in lowered
        or details.retry_after_seconds is not None
        or any(name.startswith("x-ratelimit-") for name in details.rate_limit_headers)
    ):
        return "rate_limit_exceeded"
    return "provider_error"


def _rate_limit_is_transient(message: str) -> bool:
    """A single request above the per-minute token limit will fail again after waiting."""
    return "request too large" not in (message or "").lower()


def parse_retry_after(headers: httpx.Headers) -> float | None:
    """Seconds from ``retry-after-ms`` or ``Retry-After`` (seconds or HTTP date)."""
    raw_ms = headers.get("retry-after-ms")
    if raw_ms:
        try:
            value = float(raw_ms) / 1000.0
        except ValueError:
            value = None
        if value is not None and value >= 0:
            return value
    raw = headers.get("retry-after")
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        try:
            when = parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        return max(0.0, (when - datetime.now(UTC)).total_seconds())
    return value if value >= 0 else None
