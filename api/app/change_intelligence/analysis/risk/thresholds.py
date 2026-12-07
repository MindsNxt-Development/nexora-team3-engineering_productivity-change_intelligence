"""Configurable scoring bands for Phase 5.5.2 repository risk evaluators.

Rationale (documented, not silent):
- Bands are step functions over structural counts from Phase 5.4 evidence.
- Steps are intentionally coarse so small fixture noise does not swing scores.
- Caps prevent any single signal from dominating a dimension.
- Incomplete/unresolved evidence raises score modestly AND lowers confidence —
  it never fabricates a zero-risk score when evidence is missing entirely.
"""

from __future__ import annotations

from pydantic import Field, model_validator

from app.change_intelligence.schemas.context import CanonicalContext


class CountScoreBand(CanonicalContext):
    """Inclusive upper bound → points contributed (non-decreasing bounds)."""

    max_count: int = Field(ge=0)
    points: float = Field(ge=0.0, le=100.0)


class RepositoryRiskEvaluatorThresholds(CanonicalContext):
    """Thresholds for the four Phase 5.5.2 evaluators."""

    # --- Dependency exposure ---
    # Direct dependents (unique impacted paths at depth == 1).
    dependency_direct_bands: list[CountScoreBand] = Field(
        default_factory=lambda: [
            CountScoreBand(max_count=0, points=0),
            CountScoreBand(max_count=2, points=15),
            CountScoreBand(max_count=5, points=30),
            CountScoreBand(max_count=10, points=45),
            CountScoreBand(max_count=10**9, points=55),
        ]
    )
    # Transitive dependents (unique paths at depth >= 2).
    dependency_transitive_bands: list[CountScoreBand] = Field(
        default_factory=lambda: [
            CountScoreBand(max_count=0, points=0),
            CountScoreBand(max_count=3, points=10),
            CountScoreBand(max_count=8, points=20),
            CountScoreBand(max_count=10**9, points=30),
        ]
    )
    # Max traversal depth reached among impact findings.
    dependency_depth_bands: list[CountScoreBand] = Field(
        default_factory=lambda: [
            CountScoreBand(max_count=1, points=0),
            CountScoreBand(max_count=2, points=5),
            CountScoreBand(max_count=4, points=10),
            CountScoreBand(max_count=10**9, points=15),
        ]
    )
    # Unresolved / ambiguous dependency notes + unresolved findings.
    dependency_unresolved_bands: list[CountScoreBand] = Field(
        default_factory=lambda: [
            CountScoreBand(max_count=0, points=0),
            CountScoreBand(max_count=3, points=8),
            CountScoreBand(max_count=10, points=15),
            CountScoreBand(max_count=10**9, points=20),
        ]
    )
    dependency_incomplete_coverage_points: float = Field(default=10.0, ge=0.0, le=30.0)
    dependency_score_cap: float = Field(default=100.0, ge=1.0, le=100.0)

    # --- Change complexity (not file-count alone) ---
    complexity_module_bands: list[CountScoreBand] = Field(
        default_factory=lambda: [
            CountScoreBand(max_count=1, points=10),
            CountScoreBand(max_count=3, points=25),
            CountScoreBand(max_count=6, points=40),
            CountScoreBand(max_count=10**9, points=50),
        ]
    )
    complexity_symbol_churn_bands: list[CountScoreBand] = Field(
        default_factory=lambda: [
            CountScoreBand(max_count=0, points=0),
            CountScoreBand(max_count=5, points=10),
            CountScoreBand(max_count=15, points=20),
            CountScoreBand(max_count=10**9, points=30),
        ]
    )
    complexity_direct_dependency_touch_points: float = Field(
        default=15.0, ge=0.0, le=40.0
    )
    complexity_indirect_dependency_touch_points: float = Field(
        default=25.0, ge=0.0, le=40.0
    )
    complexity_uncertainty_bands: list[CountScoreBand] = Field(
        default_factory=lambda: [
            CountScoreBand(max_count=0, points=0),
            CountScoreBand(max_count=2, points=5),
            CountScoreBand(max_count=5, points=10),
            CountScoreBand(max_count=10**9, points=15),
        ]
    )
    complexity_score_cap: float = Field(default=100.0, ge=1.0, le=100.0)

    # --- Scope deviation ---
    # Points per classified file when mapping is usable (confirmed classifications only).
    scope_out_of_scope_points_per_file: float = Field(default=12.0, ge=0.0, le=40.0)
    scope_partial_points_per_file: float = Field(default=6.0, ge=0.0, le=30.0)
    scope_uncertain_points_per_file: float = Field(default=4.0, ge=0.0, le=20.0)
    scope_score_cap: float = Field(default=100.0, ge=1.0, le=100.0)
    # Overall classification boosts when Phase 4 reports aggregate labels.
    scope_overall_out_of_scope_points: float = Field(default=20.0, ge=0.0, le=40.0)
    scope_overall_partial_points: float = Field(default=10.0, ge=0.0, le=30.0)
    scope_overall_uncertain_points: float = Field(default=8.0, ge=0.0, le=20.0)

    # --- Change size ---
    size_file_change_bands: list[CountScoreBand] = Field(
        default_factory=lambda: [
            CountScoreBand(max_count=0, points=0),
            CountScoreBand(max_count=2, points=15),
            CountScoreBand(max_count=5, points=30),
            CountScoreBand(max_count=10, points=45),
            CountScoreBand(max_count=10**9, points=55),
        ]
    )
    size_symbol_change_bands: list[CountScoreBand] = Field(
        default_factory=lambda: [
            CountScoreBand(max_count=0, points=0),
            CountScoreBand(max_count=5, points=10),
            CountScoreBand(max_count=20, points=20),
            CountScoreBand(max_count=10**9, points=30),
        ]
    )
    size_module_distribution_bands: list[CountScoreBand] = Field(
        default_factory=lambda: [
            CountScoreBand(max_count=1, points=0),
            CountScoreBand(max_count=3, points=10),
            CountScoreBand(max_count=10**9, points=15),
        ]
    )
    size_score_cap: float = Field(default=100.0, ge=1.0, le=100.0)

    # --- CI validation (Phase 5.5.3) ---
    # Required failures weigh more than optional failures (explicit product rule).
    ci_required_failed_points: float = Field(default=40.0, ge=0.0, le=100.0)
    ci_optional_failed_points: float = Field(default=15.0, ge=0.0, le=100.0)
    ci_unknown_requirement_failed_points: float = Field(default=20.0, ge=0.0, le=100.0)
    ci_pending_points: float = Field(default=12.0, ge=0.0, le=50.0)
    ci_cancelled_required_points: float = Field(default=18.0, ge=0.0, le=50.0)
    ci_cancelled_optional_points: float = Field(default=8.0, ge=0.0, le=50.0)
    ci_skipped_required_points: float = Field(default=16.0, ge=0.0, le=50.0)
    ci_skipped_optional_points: float = Field(default=4.0, ge=0.0, le=30.0)
    # Missing ≠ passed and ≠ failed; treated as incomplete validation evidence.
    ci_missing_required_points: float = Field(default=22.0, ge=0.0, le=50.0)
    ci_missing_optional_points: float = Field(default=6.0, ge=0.0, le=30.0)
    ci_stale_check_points: float = Field(default=10.0, ge=0.0, le=40.0)
    ci_missing_required_config_points: float = Field(default=8.0, ge=0.0, le=30.0)
    ci_all_required_passed_baseline: float = Field(default=0.0, ge=0.0, le=20.0)
    ci_score_cap: float = Field(default=100.0, ge=1.0, le=100.0)

    # --- Historical reliability (Phase 5.5.4) ---
    # Distinct event types; production incidents weigh most, then rollbacks,
    # deployment failures, then historical CI failures.
    hr_production_incident_points: float = Field(default=35.0, ge=0.0, le=100.0)
    hr_rollback_points: float = Field(default=28.0, ge=0.0, le=100.0)
    hr_deployment_failure_points: float = Field(default=22.0, ge=0.0, le=100.0)
    hr_ci_failure_points: float = Field(default=12.0, ge=0.0, le=100.0)
    hr_recent_days: int = Field(default=30, ge=1)
    hr_medium_days: int = Field(default=90, ge=1)
    hr_recent_multiplier: float = Field(default=1.0, ge=0.0, le=1.0)
    hr_medium_multiplier: float = Field(default=0.6, ge=0.0, le=1.0)
    hr_older_multiplier: float = Field(default=0.3, ge=0.0, le=1.0)
    hr_stale_feed_points: float = Field(default=8.0, ge=0.0, le=30.0)
    hr_incomplete_feed_points: float = Field(default=6.0, ge=0.0, le=30.0)
    hr_minimum_associated_events_to_score: int = Field(default=1, ge=1)
    hr_minimum_examined_for_clean_score: int = Field(default=5, ge=1)
    hr_score_cap: float = Field(default=100.0, ge=1.0, le=100.0)

    rationale: str = Field(
        default=(
            "Bands map Phase 5.4 structural counts to dimension points. "
            "Missing impact/scope evidence yields unscored assessments, never a "
            "synthetic zero-risk score. Large size alone is capped and explained "
            "as exposure volume, not automatic high risk. "
            "CI validation (5.5.3): required failures outweigh optional failures; "
            "missing/pending checks are incomplete validation, not silent pass/fail; "
            "green CI is not deployment-safety proof. "
            "Historical reliability (5.5.4): only explicitly associated events; "
            "recency-weighted; insufficient samples unscored; never causal."
        ),
        min_length=1,
    )

    @model_validator(mode="after")
    def _bands_non_decreasing(self) -> RepositoryRiskEvaluatorThresholds:
        for name in (
            "dependency_direct_bands",
            "dependency_transitive_bands",
            "dependency_depth_bands",
            "dependency_unresolved_bands",
            "complexity_module_bands",
            "complexity_symbol_churn_bands",
            "complexity_uncertainty_bands",
            "size_file_change_bands",
            "size_symbol_change_bands",
            "size_module_distribution_bands",
        ):
            bands: list[CountScoreBand] = getattr(self, name)
            previous = -1
            for band in bands:
                if band.max_count < previous:
                    raise ValueError(f"{name} max_count must be non-decreasing")
                previous = band.max_count
        return self


def default_repository_risk_evaluator_thresholds() -> RepositoryRiskEvaluatorThresholds:
    return RepositoryRiskEvaluatorThresholds()


def points_for_count(count: int, bands: list[CountScoreBand]) -> float:
    """Return points for the first band whose max_count >= count."""
    for band in bands:
        if count <= band.max_count:
            return band.points
    return bands[-1].points if bands else 0.0
