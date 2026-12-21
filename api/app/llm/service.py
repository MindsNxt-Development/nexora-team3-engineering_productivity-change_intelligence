"""Provider-independent language-model service.

Callers ask for a completion or a connectivity probe. They do not choose an
HTTP client or see the API key. Module analysis is not invoked from here.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from app.llm.errors import (
    LLMAuthError,
    LLMError,
    LLMInsufficientQuotaError,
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
    LLMMessage,
)
from app.llm.provider import LLMProvider
from app.llm.retry import RateLimitRetryPolicy

logger = logging.getLogger(__name__)


class LLMService:
    """Small facade over any object that implements the provider contract."""

    def __init__(
        self,
        provider: LLMProvider,
        *,
        health_timeout_seconds: float = 20.0,
        retry_policy: RateLimitRetryPolicy | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._provider = provider
        self._health_timeout_seconds = health_timeout_seconds
        self._retry_policy = retry_policy
        self._sleep = sleep or asyncio.sleep

    @property
    def model(self) -> str:
        return self._provider.model

    @property
    def provider_name(self) -> str:
        return self._provider.provider_name

    def _probe(self) -> LLMCompletionRequest:
        return LLMCompletionRequest(
            messages=(LLMMessage(role="user", content="OK"),),
            temperature=0,
            max_tokens=8,
            disable_thinking=True,
            timeout_seconds=self._health_timeout_seconds,
        )

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        if not request.messages:
            raise LLMRequestError("A language model request needs at least one message.")
        retries = 0
        while True:
            try:
                return await self._provider.complete(request)
            except LLMRateLimitError as exc:
                policy = self._retry_policy
                delay = None if policy is None else policy.delay_for(retries + 1, exc)
                if delay is None:
                    raise
                retries += 1
                logger.warning(
                    "LLM rate limit; retry %s/%s in %.1fs model=%s call_kind=%s code=%s",
                    retries,
                    policy.max_retries,
                    delay,
                    request.model or self.model,
                    request.call_kind,
                    exc.details.error_code if exc.details is not None else None,
                )
                await self._sleep(delay)

    async def check_connection(self) -> LLMConnectionReport:
        """One short completion. Failures become a report and are not retried."""
        started = time.perf_counter()
        try:
            completion = await self._provider.complete(self._probe())
        except LLMNotConfiguredError as exc:
            return self._provider.connection_report(
                status="not_configured",
                configured=False,
                reachable=False,
                detail=exc.message,
            )
        except LLMError as exc:
            return self._provider.connection_report(
                status=_status_for(exc),
                configured=True,
                reachable=False,
                latency_ms=_elapsed(started),
                detail=exc.message,
            )
        return self._provider.connection_report(
            status="ok",
            configured=True,
            reachable=True,
            latency_ms=_elapsed(started),
            detail=None if completion.content.strip() else "The model returned an empty completion.",
        )


def _elapsed(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))


def _status_for(exc: LLMError) -> LLMConnectionStatus:
    if isinstance(exc, LLMAuthError):
        return "auth_error"
    if isinstance(exc, LLMTimeoutError):
        return "timeout"
    if isinstance(exc, (LLMRateLimitError, LLMInsufficientQuotaError)):
        return "rate_limit"
    if isinstance(exc, LLMRequestError):
        return "request_error"
    if isinstance(exc, LLMResponseError):
        return "invalid_response"
    if isinstance(exc, LLMUnavailableError):
        return "unavailable"
    return "unavailable"
