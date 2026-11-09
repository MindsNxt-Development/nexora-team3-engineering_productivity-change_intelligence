"""Module 2 Phase 2b — ready-for-review selection unit tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services.ready_for_review import (
    BASIS_CREATED,
    BASIS_READY,
    select_ready_for_review_at,
)
from app.services.timeline_events import NormalizedTimelineEvent


def _dt(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


def _event(event_type: str, created_at: str, event_id: int = 1) -> NormalizedTimelineEvent:
    return NormalizedTimelineEvent(
        event_type=event_type,
        created_at=_dt(created_at),
        event_id=event_id,
    )


def test_draft_ready_merge_selects_ready() -> None:
    selection = select_ready_for_review_at(
        events=[
            _event("ready_for_review", "2024-06-02T10:00:00Z"),
        ],
        created_at=_dt("2024-06-01T00:00:00Z"),
        merged_at=_dt("2024-06-05T00:00:00Z"),
        draft=False,
        timeline_status="succeeded_with_events",
        as_of=_dt("2024-06-08T00:00:00Z"),
    )
    assert selection.basis == BASIS_READY
    assert selection.used_fallback is False
    assert selection.ready_at == _dt("2024-06-02T10:00:00Z")
    assert selection.timeline_complete is True


def test_non_draft_without_ready_uses_created_at() -> None:
    selection = select_ready_for_review_at(
        events=[],
        created_at=_dt("2024-06-01T00:00:00Z"),
        merged_at=_dt("2024-06-03T00:00:00Z"),
        draft=False,
        timeline_status="succeeded_empty",
        as_of=_dt("2024-06-08T00:00:00Z"),
    )
    assert selection.basis == BASIS_CREATED
    assert selection.used_fallback is True
    assert selection.reason == "no_ready_event_non_draft"
    assert selection.ready_at == _dt("2024-06-01T00:00:00Z")
    assert selection.timeline_complete is True


def test_draft_without_ready_falls_back_created_at() -> None:
    selection = select_ready_for_review_at(
        events=[],
        created_at=_dt("2024-06-01T00:00:00Z"),
        merged_at=_dt("2024-06-03T00:00:00Z"),
        draft=True,
        timeline_status="succeeded_empty",
        as_of=_dt("2024-06-08T00:00:00Z"),
    )
    assert selection.basis == BASIS_CREATED
    assert selection.reason == "no_ready_event"
    assert selection.timeline_complete is True


def test_multiple_ready_draft_cycles_picks_final_uninterrupted() -> None:
    selection = select_ready_for_review_at(
        events=[
            _event("ready_for_review", "2024-06-01T12:00:00Z", 1),
            _event("convert_to_draft", "2024-06-02T12:00:00Z", 2),
            _event("ready_for_review", "2024-06-03T12:00:00Z", 3),
            _event("convert_to_draft", "2024-06-04T12:00:00Z", 4),
            _event("ready_for_review", "2024-06-05T08:00:00Z", 5),
        ],
        created_at=_dt("2024-06-01T00:00:00Z"),
        merged_at=_dt("2024-06-06T00:00:00Z"),
        draft=False,
        timeline_status="succeeded_with_events",
        as_of=_dt("2024-06-08T00:00:00Z"),
    )
    assert selection.ready_at == _dt("2024-06-05T08:00:00Z")
    assert selection.basis == BASIS_READY


def test_ready_followed_by_draft_before_merge_clears_ready() -> None:
    selection = select_ready_for_review_at(
        events=[
            _event("ready_for_review", "2024-06-02T00:00:00Z"),
            _event("convert_to_draft", "2024-06-03T00:00:00Z"),
        ],
        created_at=_dt("2024-06-01T00:00:00Z"),
        merged_at=_dt("2024-06-04T00:00:00Z"),
        draft=True,
        timeline_status="succeeded_with_events",
        as_of=_dt("2024-06-08T00:00:00Z"),
    )
    assert selection.basis == BASIS_CREATED
    assert selection.ready_at == _dt("2024-06-01T00:00:00Z")
    assert selection.reason == "no_ready_event"


def test_ready_event_after_merge_ignored() -> None:
    selection = select_ready_for_review_at(
        events=[
            _event("ready_for_review", "2024-06-10T00:00:00Z"),
        ],
        created_at=_dt("2024-06-01T00:00:00Z"),
        merged_at=_dt("2024-06-05T00:00:00Z"),
        draft=False,
        timeline_status="succeeded_with_events",
        as_of=_dt("2024-06-12T00:00:00Z"),
    )
    assert selection.basis == BASIS_CREATED
    assert selection.reason == "no_ready_event_non_draft"
    assert selection.ready_at == _dt("2024-06-01T00:00:00Z")


def test_open_pr_latest_ready_period() -> None:
    selection = select_ready_for_review_at(
        events=[
            _event("ready_for_review", "2024-06-01T00:00:00Z", 1),
            _event("convert_to_draft", "2024-06-02T00:00:00Z", 2),
            _event("ready_for_review", "2024-06-04T00:00:00Z", 3),
        ],
        created_at=_dt("2024-06-01T00:00:00Z"),
        merged_at=None,
        draft=False,
        timeline_status="succeeded_with_events",
        as_of=_dt("2024-06-08T00:00:00Z"),
    )
    assert selection.ready_at == _dt("2024-06-04T00:00:00Z")
    assert selection.basis == BASIS_READY


def test_timeline_failure_fallback() -> None:
    selection = select_ready_for_review_at(
        events=[_event("ready_for_review", "2024-06-02T00:00:00Z")],
        created_at=_dt("2024-06-01T00:00:00Z"),
        merged_at=_dt("2024-06-05T00:00:00Z"),
        draft=False,
        timeline_status="failed",
        as_of=_dt("2024-06-08T00:00:00Z"),
    )
    assert selection.basis == BASIS_CREATED
    assert selection.used_fallback is True
    assert selection.reason == "timeline_failed"
    assert selection.timeline_complete is False
    assert selection.ready_at == _dt("2024-06-01T00:00:00Z")


def test_timeline_truncation_fallback_incomplete() -> None:
    selection = select_ready_for_review_at(
        events=[_event("ready_for_review", "2024-06-02T00:00:00Z")],
        created_at=_dt("2024-06-01T00:00:00Z"),
        merged_at=_dt("2024-06-05T00:00:00Z"),
        draft=False,
        timeline_status="pages_capped",
        as_of=_dt("2024-06-08T00:00:00Z"),
    )
    assert selection.basis == BASIS_CREATED
    assert selection.reason == "timeline_incomplete"
    assert selection.timeline_complete is False


def test_utc_offset_normalization() -> None:
    eastern = timezone(timedelta(hours=-4))
    selection = select_ready_for_review_at(
        events=[
            NormalizedTimelineEvent(
                event_type="ready_for_review",
                created_at=datetime(2024, 6, 2, 8, 0, tzinfo=eastern),
            )
        ],
        created_at=_dt("2024-06-01T00:00:00Z"),
        merged_at=_dt("2024-06-05T00:00:00Z"),
        draft=False,
        timeline_status="succeeded_with_events",
        as_of=_dt("2024-06-08T00:00:00Z"),
    )
    # 08:00-04:00 == 12:00Z
    assert selection.ready_at == _dt("2024-06-02T12:00:00Z")
