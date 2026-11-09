"""Module 2 Phase 2d — review-request waiting-time matcher unit tests."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.services.review_request_wait import match_review_request_waits
from app.services.timeline_events import NormalizedTimelineEvent


def _dt(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


@dataclass
class _Review:
    user_login: str | None
    submitted_at: datetime | None


def _req(
    reviewer: str | None,
    created_at: str,
    *,
    event_id: int = 1,
    team_slug: str | None = None,
) -> NormalizedTimelineEvent:
    return NormalizedTimelineEvent(
        event_type="review_requested",
        created_at=_dt(created_at),
        requested_reviewer_login=reviewer,
        requested_team_slug=team_slug,
        event_id=event_id,
    )


def _rm(reviewer: str, created_at: str, event_id: int = 2) -> NormalizedTimelineEvent:
    return NormalizedTimelineEvent(
        event_type="review_request_removed",
        created_at=_dt(created_at),
        requested_reviewer_login=reviewer,
        event_id=event_id,
    )


def test_single_request_then_matching_review() -> None:
    result = match_review_request_waits(
        events=[_req("alice", "2024-06-01T10:00:00Z")],
        qualifying_reviews=[_Review("alice", _dt("2024-06-01T12:00:00Z"))],
        timeline_status="succeeded_with_events",
    )
    assert result.data_available is True
    assert result.matched_request_count == 1
    assert result.wait_hours == [2.0]
    assert result.median_hours == 2.0


def test_request_a_review_b_unmatched() -> None:
    result = match_review_request_waits(
        events=[_req("alice", "2024-06-01T10:00:00Z")],
        qualifying_reviews=[_Review("bob", _dt("2024-06-01T12:00:00Z"))],
        timeline_status="succeeded_with_events",
    )
    assert result.matched_request_count == 0
    assert result.unmatched_review_count == 1


def test_multiple_reviewers() -> None:
    result = match_review_request_waits(
        events=[
            _req("alice", "2024-06-01T10:00:00Z", event_id=1),
            _req("bob", "2024-06-01T11:00:00Z", event_id=2),
        ],
        qualifying_reviews=[
            _Review("alice", _dt("2024-06-01T12:00:00Z")),
            _Review("bob", _dt("2024-06-01T14:00:00Z")),
        ],
        timeline_status="succeeded_with_events",
    )
    assert result.matched_request_count == 2
    assert sorted(result.wait_hours) == [2.0, 3.0]


def test_request_remove_then_new_request() -> None:
    result = match_review_request_waits(
        events=[
            _req("alice", "2024-06-01T10:00:00Z", event_id=1),
            _rm("alice", "2024-06-01T11:00:00Z", event_id=2),
            _req("alice", "2024-06-01T12:00:00Z", event_id=3),
        ],
        qualifying_reviews=[_Review("alice", _dt("2024-06-01T14:00:00Z"))],
        timeline_status="succeeded_with_events",
    )
    assert result.wait_hours == [2.0]  # from second request
    assert result.cancelled_request_excluded_count == 0


def test_review_after_cancelled_request_unmatched() -> None:
    result = match_review_request_waits(
        events=[
            _req("alice", "2024-06-01T10:00:00Z", event_id=1),
            _rm("alice", "2024-06-01T11:00:00Z", event_id=2),
        ],
        qualifying_reviews=[_Review("alice", _dt("2024-06-01T12:00:00Z"))],
        timeline_status="succeeded_with_events",
    )
    assert result.matched_request_count == 0
    assert result.cancelled_request_excluded_count == 1
    assert result.unmatched_review_count == 1


def test_review_before_request_unmatched() -> None:
    result = match_review_request_waits(
        events=[_req("alice", "2024-06-01T14:00:00Z")],
        qualifying_reviews=[_Review("alice", _dt("2024-06-01T12:00:00Z"))],
        timeline_status="succeeded_with_events",
    )
    assert result.matched_request_count == 0
    assert result.unmatched_review_count == 1


def test_missing_reviewer_login() -> None:
    result = match_review_request_waits(
        events=[_req("alice", "2024-06-01T10:00:00Z")],
        qualifying_reviews=[_Review(None, _dt("2024-06-01T12:00:00Z"))],
        timeline_status="succeeded_with_events",
    )
    assert result.unmatched_review_count == 1


def test_team_only_request_not_matched_to_individual() -> None:
    result = match_review_request_waits(
        events=[_req(None, "2024-06-01T10:00:00Z", team_slug="platform")],
        qualifying_reviews=[_Review("alice", _dt("2024-06-01T12:00:00Z"))],
        timeline_status="succeeded_with_events",
    )
    assert result.matched_request_count == 0
    assert result.team_only_request_count == 1
    assert result.unmatched_review_count == 1


def test_missing_submitted_at() -> None:
    result = match_review_request_waits(
        events=[_req("alice", "2024-06-01T10:00:00Z")],
        qualifying_reviews=[_Review("alice", None)],
        timeline_status="succeeded_with_events",
    )
    assert result.unmatched_review_count == 1


def test_missing_request_event() -> None:
    result = match_review_request_waits(
        events=[],
        qualifying_reviews=[_Review("alice", _dt("2024-06-01T12:00:00Z"))],
        timeline_status="succeeded_empty",
    )
    assert result.matched_request_count == 0
    assert result.unmatched_review_count == 1


def test_multiple_reviews_same_reviewer() -> None:
    result = match_review_request_waits(
        events=[_req("alice", "2024-06-01T10:00:00Z")],
        qualifying_reviews=[
            _Review("alice", _dt("2024-06-01T11:00:00Z")),
            _Review("alice", _dt("2024-06-01T13:00:00Z")),
        ],
        timeline_status="succeeded_with_events",
    )
    assert result.matched_request_count == 2
    assert result.wait_hours == [1.0, 3.0]


def test_ambiguous_duplicate_same_timestamp_requests() -> None:
    result = match_review_request_waits(
        events=[
            _req("alice", "2024-06-01T10:00:00Z", event_id=1),
            _req("alice", "2024-06-01T10:00:00Z", event_id=2),
        ],
        qualifying_reviews=[_Review("alice", _dt("2024-06-01T12:00:00Z"))],
        timeline_status="succeeded_with_events",
    )
    assert result.ambiguous_match_count == 1
    assert result.matched_request_count == 0


def test_timezone_offset_normalization() -> None:
    eastern = timezone(timedelta(hours=-4))
    result = match_review_request_waits(
        events=[
            NormalizedTimelineEvent(
                event_type="review_requested",
                created_at=datetime(2024, 6, 1, 8, 0, tzinfo=eastern),
                requested_reviewer_login="alice",
                event_id=1,
            )
        ],
        qualifying_reviews=[_Review("alice", _dt("2024-06-01T14:00:00Z"))],
        timeline_status="succeeded_with_events",
    )
    # 08:00-04:00 = 12:00Z → wait 2h
    assert result.wait_hours == [2.0]


def test_timeline_failure_unavailable() -> None:
    result = match_review_request_waits(
        events=[_req("alice", "2024-06-01T10:00:00Z")],
        qualifying_reviews=[_Review("alice", _dt("2024-06-01T12:00:00Z"))],
        timeline_status="failed",
    )
    assert result.data_available is False
    assert result.wait_hours == []
    assert result.reason == "timeline_failed"


def test_timeline_truncation_unavailable() -> None:
    result = match_review_request_waits(
        events=[_req("alice", "2024-06-01T10:00:00Z")],
        qualifying_reviews=[_Review("alice", _dt("2024-06-01T12:00:00Z"))],
        timeline_status="pages_capped",
    )
    assert result.data_available is False
    assert result.reason == "timeline_incomplete"


def test_repeated_request_uses_latest() -> None:
    result = match_review_request_waits(
        events=[
            _req("alice", "2024-06-01T08:00:00Z", event_id=1),
            _req("alice", "2024-06-01T10:00:00Z", event_id=2),
        ],
        qualifying_reviews=[_Review("alice", _dt("2024-06-01T12:00:00Z"))],
        timeline_status="succeeded_with_events",
    )
    assert result.wait_hours == [2.0]
