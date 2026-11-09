"""Module 2 Phase 2d — review-request waiting-time matching.

Independently testable. Matches individual reviewer logins between
timeline `review_requested` / `review_request_removed` events and
qualifying submitted PR reviews. Does not invent timestamps or map teams.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Protocol

from app.services.timeline_events import NormalizedTimelineEvent

REQUEST_EVENT = "review_requested"
REMOVE_EVENT = "review_request_removed"
TIMELINE_COMPLETE = frozenset({"succeeded_empty", "succeeded_with_events"})
TIMELINE_INCOMPLETE = frozenset({"pages_capped"})
TIMELINE_FAILED = frozenset({"failed", "not_attempted"})


class ReviewLike(Protocol):
    user_login: str | None
    submitted_at: datetime | None


def ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def hours_between(start: datetime, end: datetime) -> float:
    return (ensure_utc(end) - ensure_utc(start)).total_seconds() / 3600.0


@dataclass(frozen=True, slots=True)
class ReviewWaitOutcome:
    wait_hours: float | None
    status: str
    # matched | unmatched | cancelled | team_only_context | missing_login
    # | missing_submitted_at | negative | ambiguous | timeline_unavailable


@dataclass
class PrReviewWaitResult:
    wait_hours: list[float] = field(default_factory=list)
    matched_request_count: int = 0
    unmatched_review_count: int = 0
    ambiguous_match_count: int = 0
    cancelled_request_excluded_count: int = 0
    team_only_request_count: int = 0
    data_available: bool = False
    reason: str | None = None

    @property
    def median_hours(self) -> float | None:
        if not self.wait_hours:
            return None
        return float(statistics.median(self.wait_hours))

    @property
    def mean_hours(self) -> float | None:
        if not self.wait_hours:
            return None
        return float(statistics.fmean(self.wait_hours))


def _login(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    return text or None


def _team_only_request(event: NormalizedTimelineEvent) -> bool:
    return (
        event.event_type == REQUEST_EVENT
        and _login(event.requested_reviewer_login) is None
        and bool(event.requested_team_slug or event.requested_team_name)
    )


def _active_request_before(
    *,
    events: list[NormalizedTimelineEvent],
    reviewer_login: str,
    before: datetime,
) -> tuple[NormalizedTimelineEvent | None, int, bool]:
    """Return (active request, cancelled_intervals_seen, ambiguous).

    Walks request/remove events for one reviewer strictly before `before`.
    """
    relevant = [
        event
        for event in events
        if event.event_type in {REQUEST_EVENT, REMOVE_EVENT}
        and _login(event.requested_reviewer_login) == reviewer_login
        and ensure_utc(event.created_at) < before
    ]
    relevant.sort(
        key=lambda item: (
            ensure_utc(item.created_at),
            0 if item.event_type == REQUEST_EVENT else 1,
            item.event_id or 0,
        )
    )

    active: NormalizedTimelineEvent | None = None
    cancelled = 0
    ambiguous = False
    # Detect identical-timestamp duplicate requests as ambiguous.
    last_request_at: datetime | None = None

    for event in relevant:
        created = ensure_utc(event.created_at)
        if event.event_type == REQUEST_EVENT:
            if (
                last_request_at is not None
                and created == last_request_at
                and active is not None
            ):
                ambiguous = True
            active = event
            last_request_at = created
        elif event.event_type == REMOVE_EVENT:
            if active is not None:
                cancelled += 1
            active = None

    return active, cancelled, ambiguous


def match_review_request_waits(
    *,
    events: list[NormalizedTimelineEvent],
    qualifying_reviews: list[ReviewLike],
    timeline_status: str,
) -> PrReviewWaitResult:
    """Match qualifying reviews to individual review_requested events."""
    team_only = sum(1 for event in events if _team_only_request(event))

    if timeline_status in TIMELINE_FAILED:
        return PrReviewWaitResult(
            data_available=False,
            reason="timeline_failed",
            team_only_request_count=team_only,
            unmatched_review_count=len(qualifying_reviews),
        )
    if timeline_status in TIMELINE_INCOMPLETE:
        return PrReviewWaitResult(
            data_available=False,
            reason="timeline_incomplete",
            team_only_request_count=team_only,
            unmatched_review_count=len(qualifying_reviews),
        )
    if timeline_status not in TIMELINE_COMPLETE:
        return PrReviewWaitResult(
            data_available=False,
            reason="timeline_unavailable",
            team_only_request_count=team_only,
            unmatched_review_count=len(qualifying_reviews),
        )

    result = PrReviewWaitResult(data_available=True, team_only_request_count=team_only)
    ordered = sorted(
        qualifying_reviews,
        key=lambda item: ensure_utc(item.submitted_at)
        if item.submitted_at is not None
        else datetime.max.replace(tzinfo=timezone.utc),
    )

    for review in ordered:
        if review.submitted_at is None:
            result.unmatched_review_count += 1
            continue
        reviewer = _login(review.user_login)
        if reviewer is None:
            result.unmatched_review_count += 1
            continue

        submitted = ensure_utc(review.submitted_at)
        active, cancelled_seen, ambiguous = _active_request_before(
            events=events,
            reviewer_login=reviewer,
            before=submitted,
        )
        if ambiguous:
            result.ambiguous_match_count += 1
            result.unmatched_review_count += 1
            continue
        if active is None:
            if cancelled_seen:
                result.cancelled_request_excluded_count += 1
            result.unmatched_review_count += 1
            continue

        wait = hours_between(active.created_at, submitted)
        if wait < 0:
            result.unmatched_review_count += 1
            continue
        result.wait_hours.append(wait)
        result.matched_request_count += 1

    return result
