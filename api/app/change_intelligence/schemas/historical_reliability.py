"""Phase 5.5.4 — normalized historical reliability evidence contracts.

No live monitoring, deployment, or incident-management integration.
Missing evidence is never invented. Historical failures do not imply the
current change will fail and never claim production failure probability.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field

from app.change_intelligence.schemas.context import CanonicalContext


class HistoricalEventType(StrEnum):
    HISTORICAL_CI_FAILURE = "historical_ci_failure"
    DEPLOYMENT_FAILURE = "deployment_failure"
    ROLLBACK = "rollback"
    PRODUCTION_INCIDENT = "production_incident"


class HistoricalEventStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"
    MITIGATED = "mitigated"
    UNKNOWN = "unknown"


class HistoricalEventOutcome(StrEnum):
    FAILURE = "failure"
    ROLLBACK = "rollback"
    INCIDENT = "incident"
    RECOVERED = "recovered"
    UNKNOWN = "unknown"


class HistoricalAssociationKind(StrEnum):
    """How an event is linked to a component — never inferred from names alone."""

    EXACT_PATH = "exact_path"
    MODULE_ID = "module_id"
    EXPLICIT_PREFIX = "explicit_prefix"
    REPOSITORY_ONLY = "repository_only"
    UNASSOCIATED = "unassociated"


class HistoricalEvidenceProvenance(StrEnum):
    FIXTURE = "fixture"
    EXPLICIT_RECORD = "explicit_record"
    IMPORTED_FEED = "imported_feed"
    UNKNOWN = "unknown"


class HistoricalReliabilityAvailability(StrEnum):
    AVAILABLE = "available"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"


class HistoricalReliabilityEvent(CanonicalContext):
    """One normalized historical engineering event."""

    event_id: str = Field(min_length=1)
    event_type: HistoricalEventType
    status: HistoricalEventStatus = HistoricalEventStatus.UNKNOWN
    outcome: HistoricalEventOutcome = HistoricalEventOutcome.UNKNOWN
    repository_id: str = Field(min_length=1)
    # Explicit component identifiers only (paths / module ids). Empty = not component-linked.
    component_identifiers: list[str] = Field(default_factory=list)
    association_kind: HistoricalAssociationKind = (
        HistoricalAssociationKind.UNASSOCIATED
    )
    # When association_kind is EXPLICIT_PREFIX, prefixes must be listed here explicitly.
    explicit_path_prefixes: list[str] = Field(default_factory=list)
    commit_sha: str | None = None
    pull_request_number: int | None = Field(default=None, ge=1)
    deployment_id: str | None = None
    occurred_at: datetime | None = None
    source_id: str | None = None
    url: str | None = None
    provenance: HistoricalEvidenceProvenance = HistoricalEvidenceProvenance.UNKNOWN
    explanation: str | None = None
    limitations: list[str] = Field(default_factory=list)


class HistoricalReliabilityResult(CanonicalContext):
    """Historical reliability snapshot for one repository observation window."""

    schema_version: Literal["5.5.4"] = "5.5.4"
    repository_id: str = Field(min_length=1)
    availability: HistoricalReliabilityAvailability
    events: list[HistoricalReliabilityEvent] = Field(default_factory=list)
    window_start: datetime | None = None
    window_end: datetime | None = None
    window_description: str | None = None
    # Provider-reported sample metadata (not invented by the evaluator).
    examined_event_count: int = Field(default=0, ge=0)
    duplicate_events_collapsed: int = Field(default=0, ge=0)
    sample_sufficient: bool = False
    incomplete: bool = False
    stale: bool = False
    analyzed_at: datetime | None = None
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


@runtime_checkable
class HistoricalReliabilityProvider(Protocol):
    """Historical reliability evidence source (mock or future feed adapter)."""

    async def get_reliability_for_repository(
        self,
        repository_id: str,
        *,
        as_of: datetime | None = None,
    ) -> HistoricalReliabilityResult: ...
