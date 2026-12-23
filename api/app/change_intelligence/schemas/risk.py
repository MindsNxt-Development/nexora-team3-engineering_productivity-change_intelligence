"""Phase 5.5.1 — canonical change-risk schemas and scoring contracts.

Data shapes and aggregation rules only. No dimension evaluators, no CI/historical
provider implementations, no public API, and no production-failure probability claims.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field, model_validator

from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationCheckEvidence,
    ContinuousIntegrationCheckRequirement,
    ContinuousIntegrationCheckStatus,
    ContinuousIntegrationProvider,
    ContinuousIntegrationRequirementProvenance,
    ContinuousIntegrationValidationAvailability,
    ContinuousIntegrationValidationResult,
)
from app.change_intelligence.schemas.context import CanonicalContext
from app.change_intelligence.schemas.historical_reliability import (
    HistoricalReliabilityProvider,
    HistoricalReliabilityResult,
)

# Re-export for Phase 5.5.1 import paths. Prefer schemas.historical_reliability.

# Legacy alias: Phase 5.5.1 used ContinuousIntegrationRunStatus.
ContinuousIntegrationRunStatus = ContinuousIntegrationCheckStatus


# ---------------------------------------------------------------------------
# Dimensions & qualitative enums
# ---------------------------------------------------------------------------


class RiskDimension(StrEnum):
    """Risk dimensions for Change Intelligence risk assessment.

    The current factors are behaviour_change, interface_change, cross_task_risk,
    blast_radius, scope_deviation, validation and change_size. historical_reliability
    joins them only when a real history provider is configured. The legacy values
    remain so previously stored assessments can still be read.
    """

    BEHAVIOUR_CHANGE = "behaviour_change"
    INTERFACE_CHANGE = "interface_change"
    CROSS_TASK_RISK = "cross_task_risk"
    BLAST_RADIUS = "blast_radius"
    VALIDATION = "validation"
    DEPENDENCY_EXPOSURE = "dependency_exposure"
    CI_VALIDATION = "ci_validation"
    HISTORICAL_RELIABILITY = "historical_reliability"
    CHANGE_COMPLEXITY = "change_complexity"
    SCOPE_DEVIATION = "scope_deviation"
    CHANGE_SIZE = "change_size"


ACTIVE_RISK_DIMENSIONS: tuple[RiskDimension, ...] = (
    RiskDimension.BEHAVIOUR_CHANGE,
    RiskDimension.INTERFACE_CHANGE,
    RiskDimension.CROSS_TASK_RISK,
    RiskDimension.BLAST_RADIUS,
    RiskDimension.SCOPE_DEVIATION,
    RiskDimension.VALIDATION,
    RiskDimension.CHANGE_SIZE,
)
LEGACY_RISK_DIMENSIONS: tuple[RiskDimension, ...] = (
    RiskDimension.DEPENDENCY_EXPOSURE,
    RiskDimension.CI_VALIDATION,
    RiskDimension.HISTORICAL_RELIABILITY,
    RiskDimension.CHANGE_COMPLEXITY,
    RiskDimension.SCOPE_DEVIATION,
    RiskDimension.CHANGE_SIZE,
)


class RiskConfidence(StrEnum):
    """Qualitative confidence in a risk claim — separate from the risk level.

    Never interpret confidence as a probability of production failure.
    """

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    NONE = "none"


class RiskLevel(StrEnum):
    """Overall (or dimension) risk level labels.

    ``insufficient_evidence`` is not a severity between low and critical — it means
    weighted evidence coverage is below the configured threshold.
    """

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class DimensionEvidenceStatus(StrEnum):
    """Whether a dimension has enough evidence to emit a score."""

    AVAILABLE = "available"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class RiskEvidenceSourceKind(StrEnum):
    """Where risk evidence originated — reuses Phase 3–5 artifacts by reference."""

    IMPACT_FINDING = "impact_finding"
    CHANGE_SUMMARY = "change_summary"
    DEPENDENCY_GRAPH = "dependency_graph"
    EXTRACTION = "extraction"
    SCOPE_COMPARISON = "scope_comparison"
    PHASE4_ANALYSIS = "phase4_analysis"
    MAPPING_PROJECTION = "mapping_projection"
    CI_RUN = "ci_run"
    HISTORICAL_INCIDENT = "historical_incident"
    HISTORICAL_CHANGE = "historical_change"
    CONFIGURATION = "configuration"
    OTHER = "other"


class RiskAssessmentStatus(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    FAILED = "failed"
    NOT_IMPLEMENTED = "not_implemented"


# Default weights (must sum to 1.0). Configurable via RiskWeightConfig.
# Behaviour change and cross-task risk carry the most weight because they describe
# unintended effects on existing behaviour. Interface change and blast radius describe
# how far that effect can travel. Scope deviation and validation are process evidence.
# Change size is the weakest predictor of harm, so it has the smallest weight.
DEFAULT_RISK_DIMENSION_WEIGHTS: dict[RiskDimension, float] = {
    RiskDimension.BEHAVIOUR_CHANGE: 0.25,
    RiskDimension.CROSS_TASK_RISK: 0.20,
    RiskDimension.INTERFACE_CHANGE: 0.15,
    RiskDimension.BLAST_RADIUS: 0.15,
    RiskDimension.SCOPE_DEVIATION: 0.10,
    RiskDimension.VALIDATION: 0.10,
    RiskDimension.CHANGE_SIZE: 0.05,
}

# Used only when a real (non-mock) historical reliability provider is configured.
# Historical reliability then takes a share of the weight; otherwise it is excluded.
HISTORICAL_RISK_DIMENSION_WEIGHTS: dict[RiskDimension, float] = {
    RiskDimension.BEHAVIOUR_CHANGE: 0.22,
    RiskDimension.CROSS_TASK_RISK: 0.18,
    RiskDimension.INTERFACE_CHANGE: 0.13,
    RiskDimension.BLAST_RADIUS: 0.13,
    RiskDimension.HISTORICAL_RELIABILITY: 0.12,
    RiskDimension.SCOPE_DEVIATION: 0.09,
    RiskDimension.VALIDATION: 0.09,
    RiskDimension.CHANGE_SIZE: 0.04,
}

LEGACY_RISK_DIMENSION_WEIGHTS: dict[RiskDimension, float] = {
    RiskDimension.DEPENDENCY_EXPOSURE: 0.20,
    RiskDimension.CI_VALIDATION: 0.20,
    RiskDimension.HISTORICAL_RELIABILITY: 0.20,
    RiskDimension.CHANGE_COMPLEXITY: 0.15,
    RiskDimension.SCOPE_DEVIATION: 0.15,
    RiskDimension.CHANGE_SIZE: 0.10,
}

# Overall policy for the redesigned factors:
# overall = 0.6 × max(scored break-risk factors) + 0.4 × weighted average of all
# scored factors. Break-risk factors are behaviour change, interface change,
# cross-task risk, blast radius, and validation. Scope deviation and change size
# are process/review signals and contribute only through the weighted average.
# The average uses weights renormalised over the scored factors. If no break-risk
# factor is scored, the overall score is the weighted average.
# Coverage is reported, but the overall score is withheld only when Scope Validation
# or Impact Analysis failed. Zero means coverage alone never withholds the score.
DEFAULT_MINIMUM_WEIGHTED_EVIDENCE_COVERAGE: float = 0.0

# Default score→level bands for overall aggregation when coverage is sufficient.
# Inclusive upper bounds: 0–24 low, 25–49 medium, 50–74 high, 75–100 critical.
# Dimension evaluators (Phase 5.5.2+) own how raw signals become 0–100 scores.
DEFAULT_OVERALL_SCORE_BANDS: tuple[tuple[float, RiskLevel], ...] = (
    (24.0, RiskLevel.LOW),
    (49.0, RiskLevel.MEDIUM),
    (74.0, RiskLevel.HIGH),
    (100.0, RiskLevel.CRITICAL),
)


# ---------------------------------------------------------------------------
# Configuration contracts
# ---------------------------------------------------------------------------


class RiskWeightConfig(CanonicalContext):
    """Validated dimension weights. Missing evidence never becomes a zero score."""

    schema_version: Literal["5.5.1"] = "5.5.1"
    weights: dict[RiskDimension, float] = Field(
        default_factory=lambda: dict(DEFAULT_RISK_DIMENSION_WEIGHTS)
    )
    minimum_weighted_evidence_coverage: float = Field(
        default=DEFAULT_MINIMUM_WEIGHTED_EVIDENCE_COVERAGE,
        ge=0.0,
        le=1.0,
    )
    overall_score_bands: list[tuple[float, RiskLevel]] = Field(
        default_factory=lambda: list(DEFAULT_OVERALL_SCORE_BANDS)
    )
    explanation: str = Field(
        default=(
            "Default Change Intelligence risk weights. Missing dimension evidence "
            "reduces coverage; it does not contribute a zero risk score."
        ),
        min_length=1,
    )

    @model_validator(mode="after")
    def _validate_weights_and_bands(self) -> RiskWeightConfig:
        present = set(self.weights)
        accepted = (
            set(DEFAULT_RISK_DIMENSION_WEIGHTS),
            set(HISTORICAL_RISK_DIMENSION_WEIGHTS),
            set(LEGACY_RISK_DIMENSION_WEIGHTS),
        )
        expected = next((item for item in accepted if present == item), set(DEFAULT_RISK_DIMENSION_WEIGHTS))
        if present != expected:
            missing = sorted(d.value for d in expected - present)
            extra = sorted(d.value for d in present - expected)
            raise ValueError(
                f"weights must include every RiskDimension exactly once; "
                f"missing={missing}, extra={extra}"
            )
        for dimension, weight in self.weights.items():
            if weight < 0.0 or weight > 1.0:
                raise ValueError(
                    f"weight for {dimension.value} must be in [0, 1], got {weight}"
                )
        total = sum(self.weights.values())
        if abs(total - 1.0) > 1e-9:
            raise ValueError(f"weights must sum to 1.0 (±1e-9), got {total}")
        if not self.overall_score_bands:
            raise ValueError("overall_score_bands must not be empty")
        previous = -1.0
        for upper, level in self.overall_score_bands:
            if upper < previous:
                raise ValueError("overall_score_bands upper bounds must be non-decreasing")
            if level == RiskLevel.INSUFFICIENT_EVIDENCE:
                raise ValueError(
                    "overall_score_bands must not include insufficient_evidence; "
                    "that level is reserved for coverage failure"
                )
            previous = upper
        if self.overall_score_bands[-1][0] < 100.0 - 1e-9:
            raise ValueError("final overall_score_bands upper bound must be >= 100")
        return self


def default_risk_weight_config() -> RiskWeightConfig:
    return RiskWeightConfig()


# ---------------------------------------------------------------------------
# Evidence & factors
# ---------------------------------------------------------------------------


class RiskEvidence(CanonicalContext):
    """Traceable evidence contributing to a risk dimension (by reference)."""

    evidence_id: str = Field(min_length=1)
    dimension: RiskDimension
    source_kind: RiskEvidenceSourceKind
    reference: str = Field(
        min_length=1,
        description="Opaque id pointing at an existing CI artifact (finding_id, run id, …)",
    )
    summary: str = Field(min_length=1)
    confidence: RiskConfidence = RiskConfidence.MEDIUM
    revision: str | None = None
    file_path: str | None = None
    related_finding_id: str | None = None
    related_analysis_id: str | None = None
    explanation: str | None = None


class RiskFactor(CanonicalContext):
    """A discrete contributing factor within a dimension (not an overall score)."""

    factor_id: str = Field(min_length=1)
    dimension: RiskDimension
    code: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    direction: Literal["increases_risk", "decreases_risk", "neutral", "unknown"] = (
        "unknown"
    )
    evidence_ids: list[str] = Field(default_factory=list)
    confidence: RiskConfidence = RiskConfidence.LOW
    explanation: str | None = None


class DimensionRiskAssessment(CanonicalContext):
    """Per-dimension assessment. Score is absent when evidence is insufficient."""

    dimension: RiskDimension
    weight: float = Field(ge=0.0, le=1.0)
    # Score only when status allows; missing evidence must NOT become 0.
    score: float | None = Field(default=None, ge=0.0, le=100.0)
    status: DimensionEvidenceStatus
    confidence: RiskConfidence
    evidence: list[RiskEvidence] = Field(default_factory=list)
    factors: list[RiskFactor] = Field(default_factory=list)
    explanation: str = Field(min_length=1)
    limitations: list[str] = Field(default_factory=list)
    scored: bool = False
    # Why an unscored factor was not scored, e.g. "No CI evidence" or "Not configured".
    unscored_reason: str | None = None

    @model_validator(mode="after")
    def _score_consistency(self) -> DimensionRiskAssessment:
        if self.scored:
            if self.score is None:
                raise ValueError("scored=True requires a numeric score in [0, 100]")
            if self.status in {
                DimensionEvidenceStatus.UNAVAILABLE,
                DimensionEvidenceStatus.INSUFFICIENT_EVIDENCE,
            }:
                raise ValueError(
                    f"scored=True is incompatible with status={self.status.value}"
                )
        else:
            if self.score is not None:
                raise ValueError(
                    "score must be null when scored=False "
                    "(missing evidence must never become a zero-risk score)"
                )
        return self


class RiskEvidenceCoverage(CanonicalContext):
    """Weighted evidence coverage across dimensions."""

    total_weight: float = Field(ge=0.0, le=1.0, default=1.0)
    covered_weight: float = Field(ge=0.0, le=1.0, default=0.0)
    coverage_ratio: float = Field(ge=0.0, le=1.0, default=0.0)
    minimum_required_ratio: float = Field(
        ge=0.0, le=1.0, default=DEFAULT_MINIMUM_WEIGHTED_EVIDENCE_COVERAGE
    )
    meets_minimum: bool = False
    scored_dimensions: list[RiskDimension] = Field(default_factory=list)
    unscored_dimensions: list[RiskDimension] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


class ChangeRiskAssessment(CanonicalContext):
    """Unified risk assessment envelope (aggregated in Phase 5.5.5)."""

    assessment_id: str = Field(min_length=1)
    schema_version: Literal["5.5.1", "5.5.5"] = "5.5.1"
    status: RiskAssessmentStatus
    analyzed_at: datetime
    repository_id: str = Field(min_length=1)
    base_revision: str | None = None
    head_revision: str | None = None
    pull_request_id: str | None = None
    pull_request_number: int | None = Field(default=None, ge=1)
    task_id: str | None = None
    phase4_analysis_id: str | None = None
    impact_analysis_id: str | None = None

    weight_config: RiskWeightConfig = Field(default_factory=default_risk_weight_config)
    dimensions: list[DimensionRiskAssessment] = Field(default_factory=list)

    # Overall fields — distinct from per-dimension scores.
    overall_score: float | None = Field(default=None, ge=0.0, le=100.0)
    overall_level: RiskLevel
    overall_confidence: RiskConfidence
    coverage: RiskEvidenceCoverage

    explanation: str = Field(min_length=1)
    limitations: list[str] = Field(default_factory=list)
    # Unscored factors and why each was not scored.
    unscored_factors: dict[str, str] = Field(default_factory=dict)
    # Highest weighted contributions, in plain language.
    top_reasons: list[str] = Field(default_factory=list)
    # Explicit non-claims for consumers.
    claims_production_failure_probability: Literal[False] = False

    @model_validator(mode="after")
    def _overall_consistency(self) -> ChangeRiskAssessment:
        if self.overall_level == RiskLevel.INSUFFICIENT_EVIDENCE:
            if self.overall_score is not None:
                raise ValueError(
                    "overall_score must be null when overall_level is "
                    "insufficient_evidence"
                )
            if self.coverage.meets_minimum:
                raise ValueError(
                    "overall_level insufficient_evidence requires "
                    "coverage.meets_minimum=False"
                )
        elif self.status != RiskAssessmentStatus.NOT_IMPLEMENTED:
            if self.overall_score is None and self.status == RiskAssessmentStatus.COMPLETE:
                raise ValueError(
                    "COMPLETE assessments with a scored overall_level require overall_score"
                )
        dim_set = {item.dimension for item in self.dimensions}
        weighted = set(self.weight_config.weights)
        if self.dimensions and not (
            dim_set == weighted
            or dim_set == weighted | {RiskDimension.HISTORICAL_RELIABILITY}
        ):
            # Allow partial lists only when status is not_implemented / failed / insufficient.
            if self.status == RiskAssessmentStatus.COMPLETE:
                raise ValueError(
                    "COMPLETE assessments must include every weighted RiskDimension entry"
                )
        return self


class RiskAssessmentRequest(CanonicalContext):
    """Request contract for a future risk assessment service (no HTTP route yet)."""

    repository_id: str = Field(min_length=1)
    base_revision: str | None = None
    head_revision: str | None = None
    pull_request_number: int | None = Field(default=None, ge=1)
    task_id: str | None = None
    impact_analysis_id: str | None = None
    phase4_analysis_id: str | None = None
    # Optional precomputed Phase 5.4 payload reference (not embedded by default).
    include_ci_validation: bool = True
    include_historical_reliability: bool = True
    weight_config: RiskWeightConfig | None = None
    explanation: str | None = None


# ---------------------------------------------------------------------------
# Aggregation helpers (contracts — not dimension evaluators)
# ---------------------------------------------------------------------------


def compute_risk_evidence_coverage(
    dimensions: list[DimensionRiskAssessment],
    *,
    weight_config: RiskWeightConfig | None = None,
) -> RiskEvidenceCoverage:
    """Compute weighted evidence coverage from dimension assessments.

    Unscored dimensions contribute 0 to covered_weight — they do not inject a
    zero risk score into overall aggregation.
    """
    config = weight_config or default_risk_weight_config()
    scored: list[RiskDimension] = []
    unscored: list[RiskDimension] = []
    covered = 0.0
    limitations: list[str] = []

    by_dim = {item.dimension: item for item in dimensions}
    for dimension in config.weights:
        weight = config.weights[dimension]
        item = by_dim.get(dimension)
        if item is not None and item.scored and item.score is not None:
            scored.append(dimension)
            covered += weight
        else:
            unscored.append(dimension)
            if item is None:
                limitations.append(f"Dimension '{dimension.value}' not assessed")
            else:
                reason = item.unscored_reason or f"status={item.status.value}"
                limitations.append(
                    f"Dimension '{dimension.value}' unscored ({reason})"
                )
    historical = by_dim.get(RiskDimension.HISTORICAL_RELIABILITY)
    if (
        RiskDimension.HISTORICAL_RELIABILITY not in config.weights
        and historical is not None
        and not historical.scored
    ):
        unscored.append(RiskDimension.HISTORICAL_RELIABILITY)
        limitations.append(
            "Dimension 'historical_reliability' excluded from weights and coverage "
            f"({historical.unscored_reason or 'Not configured'})"
        )

    total = sum(config.weights.values())
    ratio = covered / total if total else 0.0
    meets = ratio + 1e-12 >= config.minimum_weighted_evidence_coverage
    return RiskEvidenceCoverage(
        total_weight=total,
        covered_weight=round(covered, 12),
        coverage_ratio=round(ratio, 12),
        minimum_required_ratio=config.minimum_weighted_evidence_coverage,
        meets_minimum=meets,
        scored_dimensions=scored,
        unscored_dimensions=unscored,
        limitations=limitations,
        explanation=(
            f"Weighted evidence coverage {ratio:.0%}; "
            f"scored={len(scored)}, unscored={len(unscored)}. "
            "Unscored factors are listed with their reason and are never counted as 0."
        ),
    )


def _scope_validation_available(dimensions: list[DimensionRiskAssessment]) -> bool:
    item = next((d for d in dimensions if d.dimension == RiskDimension.SCOPE_DEVIATION), None)
    return item is not None and item.scored


def _impact_available(dimensions: list[DimensionRiskAssessment]) -> bool:
    impact_dimensions = {
        RiskDimension.BEHAVIOUR_CHANGE,
        RiskDimension.INTERFACE_CHANGE,
        RiskDimension.BLAST_RADIUS,
        RiskDimension.CHANGE_SIZE,
    }
    present = [d for d in dimensions if d.dimension in impact_dimensions]
    return bool(present) and any(d.scored for d in present)


# Break-risk factors: the only factors that can set the worst-issue term.
BREAK_RISK_DIMENSIONS: frozenset[RiskDimension] = frozenset(
    {
        RiskDimension.BEHAVIOUR_CHANGE,
        RiskDimension.INTERFACE_CHANGE,
        RiskDimension.CROSS_TASK_RISK,
        RiskDimension.BLAST_RADIUS,
        RiskDimension.VALIDATION,
    }
)


def aggregate_overall_risk_score(
    dimensions: list[DimensionRiskAssessment],
    *,
    weight_config: RiskWeightConfig | None = None,
) -> tuple[float | None, RiskLevel, RiskEvidenceCoverage]:
    """Aggregate scored dimensions into an overall score/level.

    If weighted coverage is below the configured minimum, returns
    ``(None, insufficient_evidence, coverage)`` — never a fabricated low score.
    Only scored dimensions participate in the weighted average (renormalized over
    covered weight).
    """
    config = weight_config or default_risk_weight_config()
    coverage = compute_risk_evidence_coverage(dimensions, weight_config=config)
    if not coverage.meets_minimum or coverage.covered_weight <= 0:
        return None, RiskLevel.INSUFFICIENT_EVIDENCE, coverage
    if RiskDimension.BEHAVIOUR_CHANGE in config.weights and (
        not _scope_validation_available(dimensions) or not _impact_available(dimensions)
    ):
        coverage = coverage.model_copy(update={"meets_minimum": False})
        return None, RiskLevel.INSUFFICIENT_EVIDENCE, coverage

    by_dim = {item.dimension: item for item in dimensions}
    weighted_sum = 0.0
    break_scores: list[float] = []
    for dimension in coverage.scored_dimensions:
        item = by_dim[dimension]
        assert item.score is not None
        weighted_sum += config.weights[dimension] * item.score
        if dimension in BREAK_RISK_DIMENSIONS:
            break_scores.append(item.score)
    average = weighted_sum / coverage.covered_weight
    if RiskDimension.BEHAVIOUR_CHANGE in config.weights and break_scores:
        # The worst break-risk factor is not averaged away. Sixty percent of the
        # overall score is the highest scored break-risk factor (behaviour change,
        # interface change, cross-task risk, blast radius, validation). The
        # remaining forty percent is the weighted average of all scored factors,
        # with weights renormalised over those scored factors. Scope deviation
        # and change size are process/review signals and enter only through that
        # average.
        worst = max(break_scores)
        overall = 0.6 * worst + 0.4 * average
    else:
        overall = average
    level = _level_for_score(overall, config.overall_score_bands)
    return round(overall, 6), level, coverage


def _level_for_score(
    score: float, bands: list[tuple[float, RiskLevel]]
) -> RiskLevel:
    for upper, level in bands:
        if score <= upper + 1e-9:
            return level
    return bands[-1][1]


# ---------------------------------------------------------------------------
# Provider input contracts (protocols only — no implementations in 5.5.1)
# ---------------------------------------------------------------------------


class ContinuousIntegrationRunSummary(CanonicalContext):
    """Legacy run-level summary — prefer ContinuousIntegrationCheckEvidence."""

    run_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    revision: str | None = None
    pull_request_number: int | None = Field(default=None, ge=1)
    status: ContinuousIntegrationCheckStatus
    workflow_name: str | None = None
    conclusion: str | None = None
    url: str | None = None
    analyzed_at: datetime | None = None
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


class HistoricalReliabilitySummary(CanonicalContext):
    """Legacy aggregate summary — prefer HistoricalReliabilityResult (Phase 5.5.4)."""

    summary_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    window_description: str = Field(min_length=1)
    change_count: int | None = Field(default=None, ge=0)
    incident_count: int | None = Field(default=None, ge=0)
    revert_count: int | None = Field(default=None, ge=0)
    related_path_prefixes: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)
    available: bool = False


@runtime_checkable
class DimensionRiskEvaluator(Protocol):
    """Request-only evaluator protocol (Phase 5.5.1). Prefer ImpactAwareDimensionRiskEvaluator."""

    dimension: RiskDimension

    def evaluate(self, request: RiskAssessmentRequest) -> DimensionRiskAssessment: ...


class RiskEvaluationContext(CanonicalContext):
    """Phase 5.5.2 evaluation input — reuses Phase 5.4 unified impact when present."""

    request: RiskAssessmentRequest
    # Populated by callers; evaluators must tolerate None (insufficient evidence).
    impact_analysis_id: str | None = None
    # Opaque handle: callers pass the UnifiedImpactAnalysisResult via service layer.
    # Kept optional on the schema to avoid circular imports in type checkers; runtime
    # objects are accepted through ``impact`` on the evaluator context dataclass.


@runtime_checkable
class ImpactAwareDimensionRiskEvaluator(Protocol):
    """Phase 5.5.2 evaluator interface over Phase 5.4 impact + request context."""

    dimension: RiskDimension

    def evaluate_dimension(
        self, context: object
    ) -> DimensionRiskAssessment: ...


@runtime_checkable
class RiskAggregationContract(Protocol):
    """Future aggregator — coverage and overall level rules only."""

    def aggregate(
        self,
        dimensions: list[DimensionRiskAssessment],
        *,
        weight_config: RiskWeightConfig,
    ) -> tuple[float | None, RiskLevel, RiskEvidenceCoverage]: ...
