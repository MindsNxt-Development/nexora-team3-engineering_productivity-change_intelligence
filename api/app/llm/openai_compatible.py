"""OpenAI-compatible chat completions client.

NVIDIA Nemotron, Google Gemini, and OpenAI are configurations of this client.
The API key is sent only as a bearer token and is removed from any error text.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from app.core.security import redact_secrets
from app.llm.errors import (
    LLMAuthError,
    LLMNotConfiguredError,
    LLMRateLimitError,
    LLMRequestError,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.llm.models import (
    LLMCompletion,
    LLMCompletionRequest,
    LLMConnectionReport,
    LLMConnectionStatus,
)

_MAX_DETAIL = 300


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
        detail = self._error_detail(response)
        if response.status_code in {401, 403}:
            raise LLMAuthError(detail or "Language model API rejected the credentials.")
        if response.status_code == 429:
            raise LLMRateLimitError(detail or "Language model API rate limit was reached.")
        if response.status_code in {408, 504}:
            raise LLMTimeoutError(detail or "Language model request timed out.")
        if 400 <= response.status_code < 500:
            raise LLMRequestError(detail or "Language model API rejected the request.")
        raise LLMUnavailableError(detail or "Language model API is unavailable.")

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

    def _error_detail(self, response: httpx.Response) -> str:
        message = f"Language model API returned HTTP {response.status_code}."
        try:
            payload = response.json()
        except json.JSONDecodeError:
            return message
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict) and isinstance(error.get("message"), str):
                message = error["message"]
            elif isinstance(payload.get("message"), str):
                message = payload["message"]
        return self._redact(message)[:_MAX_DETAIL]

    def _redact(self, text: str) -> str:
        return redact_secrets(text, self._api_key)
