"""Module 2 Phase 2c — PR reopening assessment from timeline events.

Independently testable. Counts only normalized `reopened` events.
Does not infer reopening from PR state, closed_at, merged_at, or created_at.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.services.timeline_events import NormalizedTimelineEvent

REOPEN_EVENT = "reopened"
TIMELINE_COMPLETE = frozenset({"succeeded_empty", "succeeded_with_events"})
TIMELINE_INCOMPLETE = frozenset({"pages_capped"})
TIMELINE_FAILED = frozenset({"failed", "not_attempted"})


def ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


@dataclass(frozen=True, slots=True)
class ReopeningAssessment:
    """Per-PR reopening outcome derived solely from timeline events."""

    reopen_count: int | None
    reopened_at_least_once: bool | None
    reopening_data_available: bool
    reopen_at_timestamps: tuple[datetime, ...] = ()
    reason: str | None = None


def _dedupe_reopen_events(
    events: list[NormalizedTimelineEvent],
) -> list[NormalizedTimelineEvent]:
    """Prefer unique event_id; fall back to (created_at, node_id)."""
    reopens = [event for event in events if event.event_type == REOPEN_EVENT]
    unique: list[NormalizedTimelineEvent] = []
    seen_ids: set[int] = set()
    seen_keys: set[tuple[datetime, str | None]] = set()
    for event in sorted(reopens, key=lambda item: (ensure_utc(item.created_at), item.event_id or 0)):
        created = ensure_utc(event.created_at)
        if event.event_id is not None:
            if event.event_id in seen_ids:
                continue
            seen_ids.add(event.event_id)
            unique.append(event)
            continue
        key = (created, event.node_id)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        unique.append(event)
    return unique


def assess_reopening(
    *,
    events: list[NormalizedTimelineEvent],
    timeline_status: str,
) -> ReopeningAssessment:
    """Assess reopening for one PR from its timeline enrichment status + events."""
    if timeline_status in TIMELINE_FAILED:
        return ReopeningAssessment(
            reopen_count=None,
            reopened_at_least_once=None,
            reopening_data_available=False,
            reason="timeline_failed",
        )
    if timeline_status in TIMELINE_INCOMPLETE:
        return ReopeningAssessment(
            reopen_count=None,
            reopened_at_least_once=None,
            reopening_data_available=False,
            reason="timeline_incomplete",
        )
    if timeline_status not in TIMELINE_COMPLETE:
        return ReopeningAssessment(
            reopen_count=None,
            reopened_at_least_once=None,
            reopening_data_available=False,
            reason="timeline_unavailable",
        )

    unique = _dedupe_reopen_events(events)
    timestamps = tuple(ensure_utc(event.created_at) for event in unique)
    count = len(unique)
    return ReopeningAssessment(
        reopen_count=count,
        reopened_at_least_once=count > 0,
        reopening_data_available=True,
        reopen_at_timestamps=timestamps,
        reason=None,
    )


@dataclass
class ReopenAggregate:
    prs_reopened: int = 0
    total_reopen_events: int = 0
    sample_size: int = 0
    excluded_unavailable: int = 0
    sample_complete: bool = True
    notes: list[str] = field(default_factory=list)


def aggregate_reopenings(
    assessments: list[ReopeningAssessment],
) -> ReopenAggregate:
    """Aggregate confirmed reopening assessments only."""
    result = ReopenAggregate()
    for item in assessments:
        if not item.reopening_data_available:
            result.excluded_unavailable += 1
            result.sample_complete = False
            continue
        result.sample_size += 1
        assert item.reopen_count is not None
        result.total_reopen_events += item.reopen_count
        if item.reopened_at_least_once:
            result.prs_reopened += 1
    if result.excluded_unavailable:
        result.notes.append(
            f"Reopening status unavailable for {result.excluded_unavailable} PR(s) "
            "due to failed or incomplete timeline retrieval."
        )
    return result
