"""Configuration for the hunk-level scope judge.

Values come from application settings so the dashboard and API use the same
configured provider model. Empty judge-model overrides fall back to that model.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.config import get_settings


@dataclass(frozen=True)
class ScopeJudgeSettings:
    model: str
    fallback_model: str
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
    chunk_max_chars: int = 24000
    fulfilment_votes: int = 2


def _provider_model() -> str:
    settings = get_settings()
    provider = (settings.llm_provider or "").strip().lower()
    if provider == "nvidia":
        return (settings.nvidia_model or "").strip()
    if provider == "gemini":
        return (settings.gemini_model or "").strip()
    return (settings.openai_model or "").strip()


def load_scope_judge_settings() -> ScopeJudgeSettings:
    get_settings.cache_clear()
    settings = get_settings()
    override = (settings.ci_scope_judge_model or "").strip()
    model = override or _provider_model()
    fallback = (settings.judge_fallback_model or "").strip()
    return ScopeJudgeSettings(
        model=model,
        fallback_model=fallback,
        temperature=float(settings.ci_scope_judge_temperature),
        max_tokens=int(settings.ci_scope_judge_max_tokens),
        timeout_seconds=float(settings.ci_scope_judge_timeout_seconds),
        prompt_max_chars=int(settings.ci_scope_prompt_max_chars),
        hunk_context_lines=int(settings.ci_scope_hunk_context_lines),
        self_consistency_runs=max(1, int(settings.attribution_votes)),
        fulfilment_temperature=float(settings.ci_fulfilment_judge_temperature),
        fulfilment_max_tokens=int(settings.ci_fulfilment_judge_max_tokens),
        fulfilment_timeout_seconds=float(settings.ci_fulfilment_judge_timeout_seconds),
        fulfilment_prompt_max_chars=int(settings.ci_fulfilment_prompt_max_chars),
        chunk_max_chars=int(settings.ci_scope_chunk_max_chars),
        fulfilment_votes=min(3, max(1, int(settings.fulfilment_votes))),
    )
