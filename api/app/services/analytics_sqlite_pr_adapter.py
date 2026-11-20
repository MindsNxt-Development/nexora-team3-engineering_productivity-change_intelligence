"""Phase 7.4 — adapt persisted PR graph rows to analytics schemas.

Maps SQLAlchemy PR models into the same ``PullRequestSummary`` /
``PullRequestDetail`` / ``ReviewSummary`` / ``NormalizedTimelineEvent`` shapes
consumed by existing ``AnalyticsService`` calculation methods.

Does not invent timestamps or timeline events.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.db.models.pull_requests import (
    PullRequest,
    PullRequestReview,
    PullRequestTimelineEvent,
)
from app.schemas.repository import PullRequestDetail, PullRequestSummary, ReviewSummary
from app.services.timeline_events import (
    SUPPORTED_TIMELINE_EVENTS,
    NormalizedTimelineEvent,
)


def _ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def orm_pull_request_to_summary(row: PullRequest) -> PullRequestSummary:
    return PullRequestSummary(
        number=int(row.number),
        title=str(row.title or "").strip() or f"PR {row.number}",
        body=row.body,
        state=str(row.state or "").strip() or "open",
        draft=bool(row.draft),
        user_login=row.user_login,
        user_avatar_url=row.user_avatar_url,
        created_at=_ensure_utc(row.created_at),
        updated_at=_ensure_utc(row.updated_at),
        closed_at=_ensure_utc(row.closed_at),
        merged_at=_ensure_utc(row.merged_at),
        html_url=row.html_url,
        base_ref=row.base_ref,
        head_ref=row.head_ref,
        head_sha=row.head_sha,
        base_sha=row.base_sha,
    )


def orm_pull_request_to_detail(row: PullRequest) -> PullRequestDetail:
    summary = orm_pull_request_to_summary(row)
    return PullRequestDetail(
        **summary.model_dump(),
        merged=row.merged,
        mergeable=row.mergeable,
        comments=row.comments,
        review_comments=row.review_comments,
        commits=row.commits_count,
        additions=row.additions,
        deletions=row.deletions,
        changed_files=row.changed_files,
    )


def orm_review_to_summary(row: PullRequestReview) -> ReviewSummary:
    return ReviewSummary(
        id=int(row.github_review_id),
        user_login=row.user_login,
        user_avatar_url=row.user_avatar_url,
        state=str(row.state or "").strip() or "PENDING",
        body=row.body,
        submitted_at=_ensure_utc(row.submitted_at),
        commit_id=row.commit_id,
        html_url=row.html_url,
    )


def orm_timeline_to_normalized(
    row: PullRequestTimelineEvent,
) -> NormalizedTimelineEvent | None:
    """Map a persisted timeline row; drop unsupported / undated events."""
    event_type = str(row.event or "").strip()
    if event_type not in SUPPORTED_TIMELINE_EVENTS:
        return None
    created = _ensure_utc(row.created_at)
    if created is None:
        return None
    return NormalizedTimelineEvent(
        event_type=event_type,
        created_at=created,
        actor_login=row.actor_login,
        requested_reviewer_login=row.requested_reviewer_login,
        requested_team_slug=row.requested_team_slug,
        requested_team_name=row.requested_team_name,
        event_id=row.github_event_id,
        node_id=row.node_id,
        source="sqlite_timeline",
    )


def timeline_status_from_pr(row: PullRequest) -> str:
    """Map per-PR timeline flags to AnalyticsService timeline_status values.

    Missing events are never treated as "never occurred" unless
    ``timeline_complete`` is true.
    """
    if row.timeline_complete:
        # Caller supplies whether events were loaded; status refined there.
        return "succeeded_empty"
    if row.timeline_synced_at is not None:
        return "pages_capped"
    return "not_attempted"


__all__ = [
    "orm_pull_request_to_detail",
    "orm_pull_request_to_summary",
    "orm_review_to_summary",
    "orm_timeline_to_normalized",
    "timeline_status_from_pr",
]
