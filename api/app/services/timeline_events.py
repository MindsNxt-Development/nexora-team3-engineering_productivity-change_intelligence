"""Module 2 Phase 2a — normalize GitHub issue/PR timeline events.

Independently testable mapper. Does not fabricate timestamps or assume
optional team fields beyond what GitHub documents for review_requested.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

SUPPORTED_TIMELINE_EVENTS = frozenset(
    {
        "ready_for_review",
        "convert_to_draft",
        "reopened",
        "review_requested",
        "review_request_removed",
    }
)


@dataclass(frozen=True, slots=True)
class NormalizedTimelineEvent:
    event_type: str
    created_at: datetime
    actor_login: str | None = None
    requested_reviewer_login: str | None = None
    requested_team_slug: str | None = None
    requested_team_name: str | None = None
    event_id: int | None = None
    node_id: str | None = None
    source: str = "github_timeline"


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def parse_timeline_created_at(raw: Any) -> datetime | None:
    """Parse created_at to timezone-aware UTC. Returns None if missing/invalid."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return _ensure_utc(parsed)


def _login_from_user(value: Any) -> str | None:
    if not isinstance(value, dict):
        return None
    login = value.get("login")
    if login is None:
        return None
    text = str(login).strip()
    return text or None


def _team_fields(value: Any) -> tuple[str | None, str | None]:
    """Extract slug/name only when requested_team is a mapping (GitHub Team shape)."""
    if not isinstance(value, dict):
        return None, None
    slug_raw = value.get("slug")
    name_raw = value.get("name")
    slug = str(slug_raw).strip() if slug_raw is not None and str(slug_raw).strip() else None
    name = str(name_raw).strip() if name_raw is not None and str(name_raw).strip() else None
    return slug, name


def _event_id(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def map_timeline_event(payload: Any) -> NormalizedTimelineEvent | None:
    """Map one GitHub timeline payload to a normalized event, or None if ignored."""
    if not isinstance(payload, dict):
        return None
    event_type = payload.get("event")
    if not isinstance(event_type, str) or event_type not in SUPPORTED_TIMELINE_EVENTS:
        return None
    created_at = parse_timeline_created_at(payload.get("created_at"))
    if created_at is None:
        # Never fabricate timestamps for events missing created_at.
        return None

    actor_login = _login_from_user(payload.get("actor"))
    requested_reviewer_login = _login_from_user(payload.get("requested_reviewer"))
    team_slug, team_name = _team_fields(payload.get("requested_team"))
    node_id_raw = payload.get("node_id")
    node_id = (
        str(node_id_raw).strip()
        if node_id_raw is not None and str(node_id_raw).strip()
        else None
    )

    return NormalizedTimelineEvent(
        event_type=event_type,
        created_at=created_at,
        actor_login=actor_login,
        requested_reviewer_login=requested_reviewer_login,
        requested_team_slug=team_slug,
        requested_team_name=team_name,
        event_id=_event_id(payload.get("id")),
        node_id=node_id,
    )


def map_timeline_events(payloads: list[Any]) -> list[NormalizedTimelineEvent]:
    """Map a page of timeline payloads, dropping unknown/invalid events."""
    events: list[NormalizedTimelineEvent] = []
    for item in payloads:
        mapped = map_timeline_event(item)
        if mapped is not None:
            events.append(mapped)
    return events
