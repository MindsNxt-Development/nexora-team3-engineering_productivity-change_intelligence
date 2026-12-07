"""Language-model explanations attached beside deterministic pipeline results.

These records are not evidence for readiness, risk, impact, validation, test
recommendations, or Module 12. Every item passed the grounding checks of the
Module 4, 5, 6, or 9 enricher that made it.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.change_intelligence.schemas.context import CanonicalContext

ModelExplanationModule = Literal[
    "task_understanding", "code_change", "scope", "test_recommendations"
]
ModelExplanationStatus = Literal[
    "applied",
    "no_grounded_output",
    "rejected",
    "timeout",
    "unavailable",
    "not_configured",
    "skipped",
]

MODEL_EXPLANATION_NOTICE = (
    "Model explanations come from the configured language model. They were accepted only "
    "when grounded in task text, changed-file evidence, or test recommendation evidence. "
    "They do not change scope classification, impact, risk, test recommendations, "
    "validation, readiness, or the Module 12 report."
)


class ModelExplanationItem(CanonicalContext):
    kind: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    reference: str = Field(min_length=1)


class ModuleModelExplanation(CanonicalContext):
    module: ModelExplanationModule
    status: ModelExplanationStatus
    model_calls: int = Field(ge=0, default=0)
    items: list[ModelExplanationItem] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class PipelineModelExplanations(CanonicalContext):
    provider: str
    model: str
    model_calls: int = Field(ge=0, default=0)
    notice: str = MODEL_EXPLANATION_NOTICE
    modules: list[ModuleModelExplanation] = Field(default_factory=list)
