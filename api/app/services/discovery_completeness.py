"""DORA Discovery Phase 5 — catalogue-wide discovery completeness rules.

Status derivation (exact contract):

``failed``
  Discovery could not execute successfully (catalogue fetch failed, or a hard
  error aborted refresh before usable classifier results).

``incomplete``
  Discovery ran but could not sufficiently inspect the catalogue scope:
  - catalogue itself incomplete/truncated with zero successfully inspected repos, or
  - every attempted repository failed / was inaccessible, or
  - rate limiting prevented any successful inspection.

``partial``
  At least one repository was successfully inspected, but the scan is not full:
  - catalogue truncated/incomplete, and/or
  - repository discovery budget capped unmatched repos (skipped), and/or
  - some repositories failed, and/or
  - some inspected repositories are incomplete (workflow pagination / YAML budget /
    rate limit / permission mid-scan), and/or
  - rate limiting occurred while some repos still succeeded.

``complete``
  All of:
  - catalogue ``discovery_complete`` and not truncated
  - no repository budget skips
  - every in-scope repository inspected
  - every inspected repository ``discovery_complete``
  - no failures, rate limits, or permission blocks
  - no workflow/YAML truncation on any repository

Stale reconciliation is allowed **only** when status is ``complete``.
"""

from __future__ import annotations

from typing import Literal

from app.schemas.workflow_discovery import CatalogueWorkflowDiscoveryResult

DiscoveryStatus = Literal["complete", "partial", "incomplete", "failed"]


def _count_outcomes(
    discovery: CatalogueWorkflowDiscoveryResult,
) -> tuple[int, int, int]:
    """Prefer explicit aggregates; fall back to per-repo outcomes for older mocks."""
    inspected = sum(1 for item in discovery.repositories if item.outcome == "inspected")
    failed = sum(1 for item in discovery.repositories if item.outcome == "failed")
    skipped = sum(1 for item in discovery.repositories if item.outcome == "skipped")
    if (
        discovery.repositories_inspected
        or discovery.repositories_failed
        or discovery.repositories_skipped
    ):
        return (
            discovery.repositories_inspected,
            discovery.repositories_failed,
            discovery.repositories_skipped,
        )
    return inspected, failed, skipped


def derive_discovery_status(
    *,
    catalogue_complete: bool,
    catalogue_truncated: bool,
    discovery: CatalogueWorkflowDiscoveryResult | None,
    hard_failure: bool = False,
) -> DiscoveryStatus:
    """Combine catalogue + classifier outcomes into a single status."""
    if hard_failure or discovery is None:
        return "failed"

    inspected, failed, skipped = _count_outcomes(discovery)
    budget_truncated = discovery.repository_budget_truncated or (
        skipped > 0
        and any(
            item.outcome_reason == "skipped_repository_budget"
            for item in discovery.repositories
        )
    )
    any_repo_incomplete = any(
        item.outcome == "inspected" and not item.discovery_complete
        for item in discovery.repositories
    )
    any_repo_truncated = any(
        item.outcome == "inspected" and item.truncated for item in discovery.repositories
    )
    catalogue_ok = catalogue_complete and not catalogue_truncated

    # Zero matched repositories with a healthy catalogue is a complete empty scan.
    if (
        catalogue_ok
        and discovery.selected_repository_count == 0
        and inspected == 0
        and failed == 0
        and skipped == 0
        and not discovery.rate_limited
        and not hard_failure
    ):
        return "complete"

    if (
        catalogue_ok
        and not budget_truncated
        and skipped == 0
        and failed == 0
        and not discovery.rate_limited
        and not any_repo_truncated
        and inspected > 0
        and not any_repo_incomplete
        and all(
            item.outcome == "inspected" and item.discovery_complete
            for item in discovery.repositories
        )
    ):
        return "complete"

    if inspected == 0:
        # Ran but nothing usable was inspected.
        return "incomplete"

    return "partial"


def stale_reconciliation_allowed(status: DiscoveryStatus) -> bool:
    """Phase 5 safety: never stale/disable DORA on non-complete discovery."""
    return status == "complete"
