"""Evaluation context for Phase 5.5.2 repository risk evaluators."""

from __future__ import annotations

from dataclasses import dataclass

from app.change_intelligence.analysis.risk.thresholds import (
    RepositoryRiskEvaluatorThresholds,
    default_repository_risk_evaluator_thresholds,
)
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationValidationResult,
)
from app.change_intelligence.schemas.historical_reliability import (
    HistoricalReliabilityResult,
)
from app.change_intelligence.schemas.repository_impact import UnifiedImpactAnalysisResult
from app.change_intelligence.schemas.risk import (
    DEFAULT_RISK_DIMENSION_WEIGHTS,
    RiskAssessmentRequest,
    RiskDimension,
    RiskWeightConfig,
    default_risk_weight_config,
)


@dataclass(frozen=True, slots=True)
class RiskEvaluationInput:
    """Runtime context passed to impact / CI / historical dimension evaluators."""

    request: RiskAssessmentRequest
    impact: UnifiedImpactAnalysisResult | None = None
    ci_validation: ContinuousIntegrationValidationResult | None = None
    historical_reliability: HistoricalReliabilityResult | None = None
    thresholds: RepositoryRiskEvaluatorThresholds | None = None
    weight_config: RiskWeightConfig | None = None

    def resolved_thresholds(self) -> RepositoryRiskEvaluatorThresholds:
        return self.thresholds or default_repository_risk_evaluator_thresholds()

    def resolved_weights(self) -> RiskWeightConfig:
        return (
            self.weight_config
            or self.request.weight_config
            or default_risk_weight_config()
        )

    def weight_for(self, dimension: RiskDimension) -> float:
        return self.resolved_weights().weights.get(
            dimension, DEFAULT_RISK_DIMENSION_WEIGHTS[dimension]
        )

    def with_thresholds(
        self, thresholds: RepositoryRiskEvaluatorThresholds
    ) -> RiskEvaluationInput:
        return RiskEvaluationInput(
            request=self.request,
            impact=self.impact,
            ci_validation=self.ci_validation,
            historical_reliability=self.historical_reliability,
            thresholds=thresholds,
            weight_config=self.weight_config,
        )
