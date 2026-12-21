"""Bounded retry for transient provider rate limits.

Only ``LLMRateLimitError`` with ``retryable=True`` is retried. Quota
exhaustion, authentication, timeouts, and unclassified provider errors are
raised immediately.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from app.llm.errors import LLMRateLimitError


@dataclass(frozen=True)
class RateLimitRetryPolicy:
    max_retries: int = 2
    base_delay_seconds: float = 2.0
    max_delay_seconds: float = 30.0
    jitter_ratio: float = 0.2

    def delay_for(
        self,
        retry_number: int,
        exc: LLMRateLimitError,
        *,
        rng: random.Random | None = None,
    ) -> float | None:
        """Seconds to wait before retry ``retry_number`` (1-based), or None to stop.

        A Retry-After longer than ``max_delay_seconds`` stops retrying instead of
        holding the analysis request open.
        """
        if retry_number < 1 or retry_number > self.max_retries or not exc.retryable:
            return None
        retry_after = exc.details.retry_after_seconds if exc.details is not None else None
        if retry_after is not None:
            if retry_after > self.max_delay_seconds:
                return None
            return max(0.0, retry_after)
        delay = min(
            self.max_delay_seconds,
            self.base_delay_seconds * (2 ** (retry_number - 1)),
        )
        jitter = delay * self.jitter_ratio * (rng or random).random()
        return min(self.max_delay_seconds, delay + jitter)
