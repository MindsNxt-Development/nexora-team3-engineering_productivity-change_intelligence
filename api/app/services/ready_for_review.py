"""Module 2 Phase 2b — ready-for-review timestamp selection.

Independently testable. Uses Phase 2a normalized timeline events.
Does not fabricate timestamps.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from app.services.timeline_events import NormalizedTimelineEvent

READY_EVENT = "ready_for_review"
DRAFT_EVENT = "convert_to_draft"
TIMELINE_USABLE = frozenset({"succeeded_empty", "succeeded_with_events"})
TIMELINE_INCOMPLETE = frozenset({"pages_capped"})
TIMELINE_FAILED = frozenset({"failed", "not_attempted"})

BASIS_READY = "ready_for_review"
BASIS_CREATED = "created_at"


def ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


@dataclass(frozen=True, slots=True)
class ReadyForReviewSelection:
    """Outcome of ready-for-review timestamp selection for one PR."""

    ready_at: datetime | None
    basis: str
    used_fallback: bool
    reason: str | None
    timeline_complete: bool


def select_ready_for_review_at(
    *,
    events: list[NormalizedTimelineEvent],
    created_at: datetime | None,
    merged_at: datetime | None,
    draft: bool,
    timeline_status: str,
    as_of: datetime,
) -> ReadyForReviewSelection:
    """Select the ready-for-review timestamp for a PR.

    Rules:
    - Sort ready/convert-to-draft events chronologically.
    - For merged PRs, only events strictly before merged_at.
    - For open PRs, only events at/before as_of; pick latest uninterrupted ready period.
    - Last ready_for_review not followed by a later convert_to_draft before the cutoff.
    - Non-draft with no ready event → created_at fallback (not a retrieval failure).
    - Timeline failed/incomplete → created_at Phase 1 fallback with reason.
    """
    as_of_utc = ensure_utc(as_of)
    created = ensure_utc(created_at) if created_at is not None else None
    merged = ensure_utc(merged_at) if merged_at is not None else None

    if timeline_status in TIMELINE_FAILED:
        return _created_fallback(
            created,
            reason="timeline_failed",
            timeline_complete=False,
        )
    if timeline_status in TIMELINE_INCOMPLETE:
        return _created_fallback(
            created,
            reason="timeline_incomplete",
            timeline_complete=False,
        )
    if timeline_status not in TIMELINE_USABLE:
        return _created_fallback(
            created,
            reason="timeline_unavailable",
            timeline_complete=False,
        )

    cutoff = merged if merged is not None else as_of_utc
    draft_ready_events = [
        event
        for event in events
        if event.event_type in {READY_EVENT, DRAFT_EVENT}
        and ensure_utc(event.created_at) < cutoff
    ]
    draft_ready_events.sort(key=lambda item: (ensure_utc(item.created_at), item.event_id or 0))

    last_ready: datetime | None = None
    for event in draft_ready_events:
        if event.event_type == READY_EVENT:
            last_ready = ensure_utc(event.created_at)
        elif event.event_type == DRAFT_EVENT:
            last_ready = None

    if last_ready is not None:
        return ReadyForReviewSelection(
            ready_at=last_ready,
            basis=BASIS_READY,
            used_fallback=False,
            reason=None,
            timeline_complete=True,
        )

    # Successful timeline with no uninterrupted ready period.
    if created is not None and not draft:
        return ReadyForReviewSelection(
            ready_at=created,
            basis=BASIS_CREATED,
            used_fallback=True,
            reason="no_ready_event_non_draft",
            timeline_complete=True,
        )
    if created is not None:
        return ReadyForReviewSelection(
            ready_at=created,
            basis=BASIS_CREATED,
            used_fallback=True,
            reason="no_ready_event",
            timeline_complete=True,
        )
    return ReadyForReviewSelection(
        ready_at=None,
        basis=BASIS_CREATED,
        used_fallback=True,
        reason="missing_created_at",
        timeline_complete=True,
    )


def _created_fallback(
    created: datetime | None,
    *,
    reason: str,
    timeline_complete: bool,
) -> ReadyForReviewSelection:
    return ReadyForReviewSelection(
        ready_at=created,
        basis=BASIS_CREATED,
        used_fallback=True,
        reason=reason,
        timeline_complete=timeline_complete,
    )
