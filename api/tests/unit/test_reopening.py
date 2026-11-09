"""Module 2 Phase 2c — reopening assessment unit tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services.reopening import (
    aggregate_reopenings,
    assess_reopening,
)
from app.services.timeline_events import NormalizedTimelineEvent


def _dt(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


def _reopen(created_at: str, event_id: int | None = 1, node_id: str | None = None) -> NormalizedTimelineEvent:
    return NormalizedTimelineEvent(
        event_type="reopened",
        created_at=_dt(created_at),
        event_id=event_id,
        node_id=node_id,
    )


def test_complete_timeline_no_reopen() -> None:
    result = assess_reopening(events=[], timeline_status="succeeded_empty")
    assert result.reopening_data_available is True
    assert result.reopen_count == 0
    assert result.reopened_at_least_once is False


def test_one_reopen_event() -> None:
    result = assess_reopening(
        events=[_reopen("2024-06-02T12:00:00Z")],
        timeline_status="succeeded_with_events",
    )
    assert result.reopen_count == 1
    assert result.reopened_at_least_once is True
    assert result.reopen_at_timestamps == (_dt("2024-06-02T12:00:00Z"),)


def test_multiple_reopen_events() -> None:
    result = assess_reopening(
        events=[
            _reopen("2024-06-02T12:00:00Z", 1),
            NormalizedTimelineEvent(
                event_type="ready_for_review",
                created_at=_dt("2024-06-03T00:00:00Z"),
            ),
            _reopen("2024-06-04T12:00:00Z", 2),
        ],
        timeline_status="succeeded_with_events",
    )
    assert result.reopen_count == 2
    assert result.reopened_at_least_once is True


def test_duplicate_event_id_deduped() -> None:
    result = assess_reopening(
        events=[
            _reopen("2024-06-02T12:00:00Z", 99),
            _reopen("2024-06-02T12:00:00Z", 99),
        ],
        timeline_status="succeeded_with_events",
    )
    assert result.reopen_count == 1


def test_timeline_failure_unavailable_not_zero() -> None:
    result = assess_reopening(
        events=[_reopen("2024-06-02T12:00:00Z")],
        timeline_status="failed",
    )
    assert result.reopening_data_available is False
    assert result.reopen_count is None
    assert result.reopened_at_least_once is None
    assert result.reason == "timeline_failed"


def test_timeline_truncation_unavailable() -> None:
    result = assess_reopening(
        events=[_reopen("2024-06-02T12:00:00Z")],
        timeline_status="pages_capped",
    )
    assert result.reopening_data_available is False
    assert result.reopen_count is None
    assert result.reason == "timeline_incomplete"


def test_utc_offset_normalization() -> None:
    eastern = timezone(timedelta(hours=-4))
    result = assess_reopening(
        events=[
            NormalizedTimelineEvent(
                event_type="reopened",
                created_at=datetime(2024, 6, 2, 8, 0, tzinfo=eastern),
                event_id=1,
            )
        ],
        timeline_status="succeeded_with_events",
    )
    assert result.reopen_at_timestamps == (_dt("2024-06-02T12:00:00Z"),)


def test_aggregate_mixed_success_and_failure() -> None:
    assessments = [
        assess_reopening(events=[], timeline_status="succeeded_empty"),
        assess_reopening(
            events=[_reopen("2024-06-01T00:00:00Z", 1), _reopen("2024-06-02T00:00:00Z", 2)],
            timeline_status="succeeded_with_events",
        ),
        assess_reopening(events=[], timeline_status="failed"),
        assess_reopening(
            events=[_reopen("2024-06-03T00:00:00Z", 3)],
            timeline_status="succeeded_with_events",
        ),
    ]
    aggregate = aggregate_reopenings(assessments)
    assert aggregate.sample_size == 3
    assert aggregate.prs_reopened == 2
    assert aggregate.total_reopen_events == 3
    assert aggregate.excluded_unavailable == 1
    assert aggregate.sample_complete is False
