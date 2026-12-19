"""Record per-call model usage for pipeline accounting."""

from __future__ import annotations

import time
from typing import Any

from app.llm.models import LLMCompletion, LLMCompletionRequest, LLMConnectionReport
from app.llm.service import LLMService


class UsageRecordingLLM:
    """Delegate completions and remember tokens, latency, and call kind."""

    def __init__(self, inner: LLMService) -> None:
        self._inner = inner
        self.calls: list[dict[str, Any]] = []

    @property
    def model(self) -> str:
        return self._inner.model

    @property
    def provider_name(self) -> str:
        return self._inner.provider_name

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        started = time.monotonic()
        completion = await self._inner.complete(request)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        kind = request.call_kind or _infer_kind(request)
        self.calls.append(
            {
                "kind": kind,
                "model": completion.model or request.model or self.model,
                "prompt_tokens": completion.prompt_tokens,
                "completion_tokens": completion.completion_tokens,
                "latency_ms": elapsed_ms,
            }
        )
        return completion

    def connection_report(self, **kwargs: Any) -> LLMConnectionReport:
        return self._inner.connection_report(**kwargs)

    def summary(self) -> dict[str, Any]:
        prompt = sum(int(item.get("prompt_tokens") or 0) for item in self.calls)
        completion = sum(int(item.get("completion_tokens") or 0) for item in self.calls)
        latency = sum(int(item.get("latency_ms") or 0) for item in self.calls)
        by_kind: dict[str, dict[str, int]] = {}
        for item in self.calls:
            bucket = by_kind.setdefault(
                str(item.get("kind") or "other"),
                {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "latency_ms": 0},
            )
            bucket["calls"] += 1
            bucket["prompt_tokens"] += int(item.get("prompt_tokens") or 0)
            bucket["completion_tokens"] += int(item.get("completion_tokens") or 0)
            bucket["latency_ms"] += int(item.get("latency_ms") or 0)
        return {
            "calls": list(self.calls),
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
            "latency_ms": latency,
            "by_kind": by_kind,
        }


def _infer_kind(request: LLMCompletionRequest) -> str:
    user = ""
    for message in request.messages:
        if message.role == "user":
            user = message.content
            break
    if '"hunks"' in user and "acceptance_criteria" in user:
        return "attribution"
    if "implementation_hunks" in user or '"requirement"' in user:
        return "fulfilment"
    return "sidecar"
