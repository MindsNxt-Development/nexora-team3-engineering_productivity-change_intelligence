"""Configuration for the hunk-level scope judge.

Values come from the environment so model, temperature, token limits, and size
caps are not code constants in the decision path.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _float(name: str, default: float) -> float:
    raw = _env(name)
    if not raw:
        return default
    return float(raw)


def _int(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    return int(raw)


@dataclass(frozen=True)
class ScopeJudgeSettings:
    model: str
    temperature: float
    max_tokens: int
    timeout_seconds: float
    prompt_max_chars: int
    hunk_context_lines: int
    self_consistency_runs: int
    fulfilment_temperature: float
    fulfilment_max_tokens: int
    fulfilment_timeout_seconds: float
    fulfilment_prompt_max_chars: int


def load_scope_judge_settings() -> ScopeJudgeSettings:
    provider = _env("LLM_PROVIDER", "openai").lower()
    if provider == "nvidia":
        default_model = _env("NVIDIA_MODEL", "nvidia/nemotron-3-ultra-550b-a55b")
    elif provider == "gemini":
        default_model = _env("GEMINI_MODEL", "gemini-2.5-flash")
    else:
        default_model = _env("OPENAI_MODEL", "gpt-4o-mini")
    model = _env("CI_SCOPE_JUDGE_MODEL") or default_model
    return ScopeJudgeSettings(
        model=model,
        temperature=_float("CI_SCOPE_JUDGE_TEMPERATURE", 0.0),
        max_tokens=_int("CI_SCOPE_JUDGE_MAX_TOKENS", 8000),
        timeout_seconds=_float("CI_SCOPE_JUDGE_TIMEOUT_SECONDS", 240.0),
        prompt_max_chars=_int("CI_SCOPE_PROMPT_MAX_CHARS", 96000),
        hunk_context_lines=_int("CI_SCOPE_HUNK_CONTEXT_LINES", 8),
        self_consistency_runs=max(1, _int("CI_SCOPE_SELF_CONSISTENCY_RUNS", 1)),
        fulfilment_temperature=_float("CI_FULFILMENT_JUDGE_TEMPERATURE", 0.0),
        fulfilment_max_tokens=_int("CI_FULFILMENT_JUDGE_MAX_TOKENS", 16000),
        fulfilment_timeout_seconds=_float("CI_FULFILMENT_JUDGE_TIMEOUT_SECONDS", 240.0),
        fulfilment_prompt_max_chars=_int("CI_FULFILMENT_PROMPT_MAX_CHARS", 96000),
    )
