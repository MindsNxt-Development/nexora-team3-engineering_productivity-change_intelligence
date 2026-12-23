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

    # --- Behaviour change ---
    # A new exception changes the caller's contract: callers that do not handle it fail.
    behaviour_new_raise_points: float = 15.0
    # A changed return value changes what every caller receives.
    behaviour_return_changed_points: float = 12.0
    # Changed parameters break existing call conventions.
    behaviour_params_changed_points: float = 10.0
    # Changed defaults silently change calls that omit the argument.
    behaviour_defaults_changed_points: float = 8.0
    # New input validation or normalisation changes which inputs are accepted.
    behaviour_validation_points: float = 12.0
    # Other executable body edits can still change behaviour, but less specifically.
    behaviour_other_body_points: float = 6.0
    # One symbol cannot exceed this before caller scaling.
    behaviour_symbol_fact_cap: float = 30.0
    # Each effective product caller adds 15% exposure.
    behaviour_caller_scale: float = 0.15
    # Modified public symbols are treated as having at least two effective callers,
    # because callers outside this repository are unknown.
    behaviour_public_minimum_exposure: float = 2.0
    # Exposure beyond ten effective callers is treated as saturated.
    behaviour_exposure_cap: float = 10.0
    # Transitive callers are half as exposed as direct callers.
    behaviour_transitive_caller_weight: float = 0.5

    # --- Interface change ---
    # Removing or renaming a symbol breaks every caller that still uses the old name.
    interface_removed_points: float = 25.0
    # A signature change breaks callers that rely on the previous signature.
    interface_signature_points: float = 15.0
    # Unresolved internal callers of the old interface.
    interface_unresolved_caller_points: float = 20.0
    # Another open pull request still references the old interface.
    interface_other_open_pr_points: float = 25.0
    # When every in-repo caller was updated, residual risk remains for external callers.
    interface_all_callers_updated_factor: float = 0.6
    # When no in-repo caller exists, the interface change is still not zero.
    interface_no_caller_factor: float = 0.5
    # Adding an optional member with a default leaves existing constructions valid.
    interface_optional_member_points: float = 10.0
    # Removing or renaming a member, or adding a required member, breaks existing users.
    interface_breaking_member_points: float = 70.0
    # Changing a member's type is a moderate interface change before reader scaling.
    interface_member_type_points: float = 40.0
    # A type change with no product readers still carries half of its moderate points.
    interface_member_type_unread_factor: float = 0.5
    # Four product readers of the changed member saturate the type-change scale.
    interface_member_reader_saturation: float = 4.0
    # A breaking signature change that still has an unresolved caller is more exposed.
    interface_breaking_exposure_points: float = 15.0
    # When every in-repo caller was updated, a breaking signature change keeps most
    # of its high risk for callers outside this repository.
    interface_breaking_updated_factor: float = 0.8

    # --- Cross-task ---
    # Regression on a Done task, a textual or semantic conflict, and behaviour change
    # on another task are each high.
    cross_task_high_points: float = 60.0
    # Same-function clean merge is a coordination concern, not a break.
    cross_task_low_points: float = 15.0
    # Possibly impacted is a weak signal.
    cross_task_possibly_points: float = 8.0
    # Implementing another task is a small process signal.
    cross_task_implements_points: float = 5.0
    # A Done task's behaviour is already relied on, so its findings keep full weight.
    cross_task_done_weight: float = 1.0
    # Work in progress is partly relied on.
    cross_task_in_progress_weight: float = 0.8
    # Unstarted work is less exposed to a regression.
    cross_task_todo_weight: float = 0.6

    # --- Blast radius ---
    blast_direct_bands: list[CountScoreBand] = Field(
        default_factory=lambda: [
            CountScoreBand(max_count=0, points=0),
            CountScoreBand(max_count=2, points=20),
            CountScoreBand(max_count=5, points=35),
            CountScoreBand(max_count=10, points=50),
            CountScoreBand(max_count=10**9, points=60),
        ]
    )
    blast_transitive_bands: list[CountScoreBand] = Field(
        default_factory=lambda: [
            CountScoreBand(max_count=0, points=0),
            CountScoreBand(max_count=3, points=10),
            CountScoreBand(max_count=8, points=20),
            CountScoreBand(max_count=10**9, points=30),
        ]
    )
    # Unresolved internal references are uncertain reach, so they add a little.
    blast_unresolved_internal_bands: list[CountScoreBand] = Field(
        default_factory=lambda: [
            CountScoreBand(max_count=0, points=0),
            CountScoreBand(max_count=3, points=5),
            CountScoreBand(max_count=10**9, points=10),
        ]
    )

    # --- Scope deviation ---
    # The share of unrelated non-test lines can add at most 50 points, so a fully
    # unrelated change is high risk even when the verdict base is 20.
    scope_unrelated_share_points: float = 50.0

    # --- Validation ---
    # An in-scope behaviour change with no test hunk serving it is a material gap.
    validation_untested_behaviour_points: float = 40.0
    # CI and tests are equally weighted parts of validation.
    validation_ci_share: float = 0.5
    validation_test_share: float = 0.5

    # --- Change size (production lines and files) ---
    size_production_line_bands: list[CountScoreBand] = Field(
        default_factory=lambda: [
            CountScoreBand(max_count=0, points=0),
            CountScoreBand(max_count=20, points=10),
            CountScoreBand(max_count=50, points=20),
            CountScoreBand(max_count=150, points=35),
            CountScoreBand(max_count=400, points=50),
            CountScoreBand(max_count=10**9, points=65),
        ]
    )
    size_production_file_bands: list[CountScoreBand] = Field(
        default_factory=lambda: [
            CountScoreBand(max_count=0, points=0),
            CountScoreBand(max_count=1, points=5),
            CountScoreBand(max_count=3, points=10),
            CountScoreBand(max_count=6, points=20),
            CountScoreBand(max_count=10**9, points=30),
        ]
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
            "blast_direct_bands",
            "blast_transitive_bands",
            "blast_unresolved_internal_bands",
            "size_production_line_bands",
            "size_production_file_bands",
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
