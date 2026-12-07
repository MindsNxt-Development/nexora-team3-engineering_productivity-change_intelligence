"""Phase 5.5.6 — end-to-end change risk assessment run contracts.

Internal orchestration only — no public HTTP route in this phase.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.change_intelligence.schemas.context import CanonicalContext
from app.change_intelligence.schemas.risk import (
    ChangeRiskAssessment,
    RiskWeightConfig,
)


class ChangeRiskAssessmentRunRequest(CanonicalContext):
    """Request to run the full internal risk-assessment pipeline."""

    schema_version: Literal["5.5.6"] = "5.5.6"
    repository_id: str = Field(min_length=1)
    base_revision: str = Field(min_length=1)
    head_revision: str = Field(min_length=1)
    pull_request_number: int | None = Field(default=None, ge=1)
    task_id: str | None = None
    paths: list[str] | None = None
    include_scope: bool = True
    include_ci_validation: bool = True
    include_historical_reliability: bool = True
    weight_config: RiskWeightConfig | None = None
    explanation: str | None = None


class ChangeRiskAssessmentRunResult(CanonicalContext):
    """Unified assessment plus orchestration provenance/limitations."""

    schema_version: Literal["5.5.6"] = "5.5.6"
    request: ChangeRiskAssessmentRunRequest
    assessment: ChangeRiskAssessment
    impact_analysis_id: str | None = None
    phase4_analysis_id: str | None = None
    ci_validation_available: bool = False
    historical_reliability_available: bool = False
    orchestration_limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)
