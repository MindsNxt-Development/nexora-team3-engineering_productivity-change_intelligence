"""Registry for Phase 5.5.2–5.5.4 dimension risk evaluators.

Overall aggregation lives in ``aggregation.ChangeRiskAggregationService`` (5.5.5).
"""

from __future__ import annotations

from app.change_intelligence.analysis.risk.change_complexity import (
    ChangeComplexityEvaluator,
)
from app.change_intelligence.analysis.risk.change_size import ChangeSizeEvaluator
from app.change_intelligence.analysis.risk.ci_validation import CiValidationEvaluator
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.analysis.risk.dependency_exposure import (
    DependencyExposureEvaluator,
)
from app.change_intelligence.analysis.risk.historical_reliability import (
    HistoricalReliabilityEvaluator,
)
from app.change_intelligence.analysis.risk.scope_deviation import ScopeDeviationEvaluator
from app.change_intelligence.analysis.risk.thresholds import (
    RepositoryRiskEvaluatorThresholds,
    default_repository_risk_evaluator_thresholds,
)
from app.change_intelligence.schemas.risk import (
    DimensionRiskAssessment,
    RiskDimension,
)


class RepositoryRiskEvaluatorRegistry:
    """Holds implemented risk dimension evaluators (no overall aggregation)."""

    def __init__(
        self,
        evaluators: list | None = None,
        *,
        thresholds: RepositoryRiskEvaluatorThresholds | None = None,
    ) -> None:
        self._thresholds = thresholds or default_repository_risk_evaluator_thresholds()
        self._evaluators = list(evaluators or create_default_repository_risk_evaluators())
        dims = [e.dimension for e in self._evaluators]
        if len(dims) != len(set(dims)):
            raise ValueError("Duplicate risk evaluator dimensions registered")

    @property
    def thresholds(self) -> RepositoryRiskEvaluatorThresholds:
        return self._thresholds

    def evaluators(self) -> list:
        return list(self._evaluators)

    def evaluate_all(
        self, context: RiskEvaluationInput
    ) -> list[DimensionRiskAssessment]:
        """Run each evaluator independently; preserve stable dimension order."""
        if context.thresholds is None:
            context = context.with_thresholds(self._thresholds)
        results = [evaluator.evaluate_dimension(context) for evaluator in self._evaluators]
        return sorted(results, key=lambda item: item.dimension.value)

    def evaluate_dimension(
        self, dimension: RiskDimension, context: RiskEvaluationInput
    ) -> DimensionRiskAssessment:
        for evaluator in self._evaluators:
            if evaluator.dimension == dimension:
                if context.thresholds is None:
                    context = context.with_thresholds(self._thresholds)
                return evaluator.evaluate_dimension(context)
        raise KeyError(f"No evaluator registered for {dimension.value}")


def create_default_repository_risk_evaluators() -> list:
    """Four repo evaluators + CI validation + historical reliability."""
    return [
        DependencyExposureEvaluator(),
        ChangeComplexityEvaluator(),
        ScopeDeviationEvaluator(),
        ChangeSizeEvaluator(),
        CiValidationEvaluator(),
        HistoricalReliabilityEvaluator(),
    ]
