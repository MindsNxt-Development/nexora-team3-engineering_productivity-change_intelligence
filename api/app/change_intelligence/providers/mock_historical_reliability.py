"""Deterministic mock HistoricalReliabilityProvider for Phase 5.5.4 tests.

Does not call live monitoring, deployment, or incident systems.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.change_intelligence.schemas.historical_reliability import (
    HistoricalAssociationKind,
    HistoricalEventOutcome,
    HistoricalEventStatus,
    HistoricalEventType,
    HistoricalEvidenceProvenance,
    HistoricalReliabilityAvailability,
    HistoricalReliabilityEvent,
    HistoricalReliabilityResult,
)

FIXTURE_AS_OF = datetime(2026, 3, 5, 12, 0, tzinfo=UTC)

# Dedicated historical fixture repositories (do not collide with PR/snapshot IDs).
HR_RICH_REPOSITORY_ID = "github:repository:ci-fixture-historical-rich"
HR_UNRELATED_REPOSITORY_ID = "github:repository:ci-fixture-historical-unrelated"
HR_INSUFFICIENT_REPOSITORY_ID = "github:repository:ci-fixture-historical-insufficient"
HR_DUPLICATE_REPOSITORY_ID = "github:repository:ci-fixture-historical-duplicates"
HR_EMPTY_CLEAN_REPOSITORY_ID = "github:repository:ci-fixture-historical-clean"
HR_STALE_REPOSITORY_ID = "github:repository:ci-fixture-historical-stale"
HR_PARTIAL_REPOSITORY_ID = "github:repository:ci-fixture-historical-partial"
HR_MISSING_REPOSITORY_ID = "github:repository:ci-fixture-historical-missing"

# Explicit component identifiers used by fixtures (paths / module ids only).
HR_COMPONENT_AUTH = "services/auth.py"
HR_COMPONENT_BILLING = "services/billing.py"
HR_COMPONENT_PAYMENTS = "services/payments.py"
HR_COMPONENT_UNRELATED = "docs/readme.md"
HR_MODULE_AUTH = "services.auth"


def _event(
    *,
    event_id: str,
    event_type: HistoricalEventType,
    repository_id: str,
    occurred_at: datetime,
    component_identifiers: list[str],
    association_kind: HistoricalAssociationKind,
    outcome: HistoricalEventOutcome,
    status: HistoricalEventStatus = HistoricalEventStatus.RESOLVED,
    explicit_path_prefixes: list[str] | None = None,
    commit_sha: str | None = None,
    pull_request_number: int | None = None,
    deployment_id: str | None = None,
    source_id: str | None = None,
    url: str | None = None,
) -> HistoricalReliabilityEvent:
    return HistoricalReliabilityEvent(
        event_id=event_id,
        event_type=event_type,
        status=status,
        outcome=outcome,
        repository_id=repository_id,
        component_identifiers=list(component_identifiers),
        association_kind=association_kind,
        explicit_path_prefixes=list(explicit_path_prefixes or []),
        commit_sha=commit_sha,
        pull_request_number=pull_request_number,
        deployment_id=deployment_id,
        occurred_at=occurred_at,
        source_id=source_id or event_id,
        url=url or f"https://example.invalid/history/{event_id}",
        provenance=HistoricalEvidenceProvenance.FIXTURE,
        explanation=f"{event_type.value} at {occurred_at.isoformat()}",
    )


def normalize_events(
    events: list[HistoricalReliabilityEvent],
) -> tuple[list[HistoricalReliabilityEvent], int]:
    """Collapse duplicates deterministically (same source_id + type + occurred_at)."""
    by_key: dict[tuple[str, str, str | None], HistoricalReliabilityEvent] = {}
    collapsed = 0
    ordered = sorted(
        enumerate(events),
        key=lambda pair: (
            pair[1].event_type.value,
            pair[1].source_id or pair[1].event_id,
            pair[1].occurred_at or datetime.min.replace(tzinfo=UTC),
            pair[0],
        ),
    )
    for _, item in ordered:
        key = (
            item.event_type.value,
            item.source_id or item.event_id,
            item.occurred_at.isoformat() if item.occurred_at else None,
        )
        if key in by_key:
            collapsed += 1
        by_key[key] = item
    normalized = sorted(
        by_key.values(),
        key=lambda item: (
            item.occurred_at or datetime.min.replace(tzinfo=UTC),
            item.event_id,
        ),
        reverse=True,
    )
    return normalized, collapsed


class MockHistoricalReliabilityProvider:
    """Local fixture historical reliability provider."""

    # Risk excludes historical reliability unless a real provider is configured.
    is_mock_provider = True

    def __init__(self) -> None:
        self._by_repo: dict[str, HistoricalReliabilityResult] = {}
        self._seed()

    def _seed(self) -> None:
        as_of = FIXTURE_AS_OF
        recent = as_of - timedelta(days=7)
        medium = as_of - timedelta(days=45)
        older = as_of - timedelta(days=120)

        # Rich mix: all event types, recent + older, associated + unrelated.
        rich_events = [
            _event(
                event_id="hr-ci-auth-recent",
                event_type=HistoricalEventType.HISTORICAL_CI_FAILURE,
                repository_id=HR_RICH_REPOSITORY_ID,
                occurred_at=recent,
                component_identifiers=[HR_COMPONENT_AUTH],
                association_kind=HistoricalAssociationKind.EXACT_PATH,
                outcome=HistoricalEventOutcome.FAILURE,
                pull_request_number=42,
                commit_sha="cccccccccccccccccccccccccccccccccccccccc",
            ),
            _event(
                event_id="hr-deploy-billing-medium",
                event_type=HistoricalEventType.DEPLOYMENT_FAILURE,
                repository_id=HR_RICH_REPOSITORY_ID,
                occurred_at=medium,
                component_identifiers=[HR_COMPONENT_BILLING],
                association_kind=HistoricalAssociationKind.EXACT_PATH,
                outcome=HistoricalEventOutcome.FAILURE,
                deployment_id="deploy:billing:9",
            ),
            _event(
                event_id="hr-rollback-payments-older",
                event_type=HistoricalEventType.ROLLBACK,
                repository_id=HR_RICH_REPOSITORY_ID,
                occurred_at=older,
                component_identifiers=[HR_COMPONENT_PAYMENTS],
                association_kind=HistoricalAssociationKind.EXACT_PATH,
                outcome=HistoricalEventOutcome.ROLLBACK,
                deployment_id="deploy:payments:3",
            ),
            _event(
                event_id="hr-incident-auth-module",
                event_type=HistoricalEventType.PRODUCTION_INCIDENT,
                repository_id=HR_RICH_REPOSITORY_ID,
                occurred_at=recent - timedelta(days=2),
                component_identifiers=[HR_MODULE_AUTH],
                association_kind=HistoricalAssociationKind.MODULE_ID,
                outcome=HistoricalEventOutcome.INCIDENT,
                status=HistoricalEventStatus.MITIGATED,
            ),
            _event(
                event_id="hr-ci-unrelated",
                event_type=HistoricalEventType.HISTORICAL_CI_FAILURE,
                repository_id=HR_RICH_REPOSITORY_ID,
                occurred_at=recent,
                component_identifiers=[HR_COMPONENT_UNRELATED],
                association_kind=HistoricalAssociationKind.EXACT_PATH,
                outcome=HistoricalEventOutcome.FAILURE,
            ),
            _event(
                event_id="hr-prefix-services",
                event_type=HistoricalEventType.DEPLOYMENT_FAILURE,
                repository_id=HR_RICH_REPOSITORY_ID,
                occurred_at=medium,
                component_identifiers=[],
                association_kind=HistoricalAssociationKind.EXPLICIT_PREFIX,
                explicit_path_prefixes=["services/"],
                outcome=HistoricalEventOutcome.FAILURE,
                deployment_id="deploy:services:1",
            ),
            _event(
                event_id="hr-repo-only",
                event_type=HistoricalEventType.PRODUCTION_INCIDENT,
                repository_id=HR_RICH_REPOSITORY_ID,
                occurred_at=older,
                component_identifiers=[],
                association_kind=HistoricalAssociationKind.REPOSITORY_ONLY,
                outcome=HistoricalEventOutcome.INCIDENT,
            ),
        ]
        self._put(
            HR_RICH_REPOSITORY_ID,
            rich_events,
            availability=HistoricalReliabilityAvailability.AVAILABLE,
            sample_sufficient=True,
            window_description="90-day mock window with multi-type events",
            window_start=as_of - timedelta(days=90),
            window_end=as_of,
        )

        # Only unrelated components — associated set empty for typical auth/billing changes.
        self._put(
            HR_UNRELATED_REPOSITORY_ID,
            [
                _event(
                    event_id="hr-unrel-1",
                    event_type=HistoricalEventType.HISTORICAL_CI_FAILURE,
                    repository_id=HR_UNRELATED_REPOSITORY_ID,
                    occurred_at=recent,
                    component_identifiers=[HR_COMPONENT_UNRELATED],
                    association_kind=HistoricalAssociationKind.EXACT_PATH,
                    outcome=HistoricalEventOutcome.FAILURE,
                )
            ],
            availability=HistoricalReliabilityAvailability.AVAILABLE,
            sample_sufficient=True,
            examined_override=10,
            window_description="events exist but none linked to change components",
            window_start=as_of - timedelta(days=90),
            window_end=as_of,
        )

        # Insufficient sample — provider flags sample_sufficient=False.
        self._put(
            HR_INSUFFICIENT_REPOSITORY_ID,
            [
                _event(
                    event_id="hr-insuf-1",
                    event_type=HistoricalEventType.ROLLBACK,
                    repository_id=HR_INSUFFICIENT_REPOSITORY_ID,
                    occurred_at=recent,
                    component_identifiers=[HR_COMPONENT_AUTH],
                    association_kind=HistoricalAssociationKind.EXACT_PATH,
                    outcome=HistoricalEventOutcome.ROLLBACK,
                )
            ],
            availability=HistoricalReliabilityAvailability.PARTIAL,
            sample_sufficient=False,
            incomplete=True,
            window_description="observation window too short for reliable sample",
            window_start=as_of - timedelta(days=7),
            window_end=as_of,
            extra_limitations=["Historical sample size below configured reliability threshold"],
        )

        # Duplicates
        dup_base = _event(
            event_id="hr-dup-a",
            event_type=HistoricalEventType.PRODUCTION_INCIDENT,
            repository_id=HR_DUPLICATE_REPOSITORY_ID,
            occurred_at=recent,
            component_identifiers=[HR_COMPONENT_AUTH],
            association_kind=HistoricalAssociationKind.EXACT_PATH,
            outcome=HistoricalEventOutcome.INCIDENT,
            source_id="src-incident-1",
        )
        dup_copy = dup_base.model_copy(
            update={"event_id": "hr-dup-b", "explanation": "duplicate record"}
        )
        self._put(
            HR_DUPLICATE_REPOSITORY_ID,
            [dup_base, dup_copy],
            availability=HistoricalReliabilityAvailability.AVAILABLE,
            sample_sufficient=True,
            window_description="duplicate incident records",
            window_start=as_of - timedelta(days=90),
            window_end=as_of,
        )

        # Clean history — examined events, none adverse for components (empty adverse list).
        self._put(
            HR_EMPTY_CLEAN_REPOSITORY_ID,
            [],
            availability=HistoricalReliabilityAvailability.AVAILABLE,
            sample_sufficient=True,
            examined_override=12,
            window_description="sufficient window with zero adverse historical events",
            window_start=as_of - timedelta(days=90),
            window_end=as_of,
        )

        # Stale feed
        self._put(
            HR_STALE_REPOSITORY_ID,
            [
                _event(
                    event_id="hr-stale-1",
                    event_type=HistoricalEventType.DEPLOYMENT_FAILURE,
                    repository_id=HR_STALE_REPOSITORY_ID,
                    occurred_at=older,
                    component_identifiers=[HR_COMPONENT_BILLING],
                    association_kind=HistoricalAssociationKind.EXACT_PATH,
                    outcome=HistoricalEventOutcome.FAILURE,
                )
            ],
            availability=HistoricalReliabilityAvailability.PARTIAL,
            sample_sufficient=True,
            stale=True,
            window_description="stale historical feed",
            window_start=as_of - timedelta(days=180),
            window_end=as_of - timedelta(days=100),
            extra_limitations=["Historical feed last refreshed more than 30 days ago"],
        )

        # Partial / incomplete
        self._put(
            HR_PARTIAL_REPOSITORY_ID,
            [
                _event(
                    event_id="hr-partial-ci",
                    event_type=HistoricalEventType.HISTORICAL_CI_FAILURE,
                    repository_id=HR_PARTIAL_REPOSITORY_ID,
                    occurred_at=recent,
                    component_identifiers=[HR_COMPONENT_AUTH],
                    association_kind=HistoricalAssociationKind.EXACT_PATH,
                    outcome=HistoricalEventOutcome.FAILURE,
                    status=HistoricalEventStatus.UNKNOWN,
                )
            ],
            availability=HistoricalReliabilityAvailability.PARTIAL,
            sample_sufficient=True,
            incomplete=True,
            window_description="partial historical coverage",
            window_start=as_of - timedelta(days=30),
            window_end=as_of,
            extra_limitations=["Incident and deployment feeds unavailable"],
        )

        # Explicit unavailable
        self._by_repo[HR_MISSING_REPOSITORY_ID] = HistoricalReliabilityResult(
            repository_id=HR_MISSING_REPOSITORY_ID,
            availability=HistoricalReliabilityAvailability.UNAVAILABLE,
            events=[],
            examined_event_count=0,
            sample_sufficient=False,
            analyzed_at=FIXTURE_AS_OF,
            limitations=["No historical reliability fixture for this repository"],
            explanation="Historical reliability evidence unavailable",
        )

        # Phase 5.5.6 — impact snapshot repo defaults to clean history so
        # structural-only assessments are not forced into high historical risk.
        # High-risk E2E runs use HR_RICH_REPOSITORY_ID (also snapshot-aliased).
        clean = self._by_repo[HR_EMPTY_CLEAN_REPOSITORY_ID]
        self._by_repo["github:repository:ci-fixture-impact"] = clean.model_copy(
            update={"repository_id": "github:repository:ci-fixture-impact"},
            deep=True,
        )
        self._by_repo["github:repository:ci-fixture"] = clean.model_copy(
            update={"repository_id": "github:repository:ci-fixture"},
            deep=True,
        )

    def _put(
        self,
        repository_id: str,
        events: list[HistoricalReliabilityEvent],
        *,
        availability: HistoricalReliabilityAvailability,
        sample_sufficient: bool,
        window_description: str,
        window_start: datetime | None,
        window_end: datetime | None,
        incomplete: bool = False,
        stale: bool = False,
        examined_override: int | None = None,
        extra_limitations: list[str] | None = None,
    ) -> None:
        normalized, collapsed = normalize_events(events)
        limitations = list(extra_limitations or [])
        if collapsed:
            limitations.append(
                f"Collapsed {collapsed} duplicate historical event record(s)"
            )
        self._by_repo[repository_id] = HistoricalReliabilityResult(
            repository_id=repository_id,
            availability=availability,
            events=normalized,
            window_start=window_start,
            window_end=window_end,
            window_description=window_description,
            examined_event_count=(
                examined_override
                if examined_override is not None
                else len(normalized)
            ),
            duplicate_events_collapsed=collapsed,
            sample_sufficient=sample_sufficient,
            incomplete=incomplete,
            stale=stale,
            analyzed_at=FIXTURE_AS_OF,
            limitations=limitations,
            explanation=(
                f"Mock historical reliability for {repository_id}: "
                f"{len(normalized)} event(s)"
            ),
        )

    async def get_reliability_for_repository(
        self,
        repository_id: str,
        *,
        as_of: datetime | None = None,
    ) -> HistoricalReliabilityResult:
        result = self._by_repo.get(repository_id)
        if result is None:
            return HistoricalReliabilityResult(
                repository_id=repository_id,
                availability=HistoricalReliabilityAvailability.UNAVAILABLE,
                events=[],
                examined_event_count=0,
                sample_sufficient=False,
                analyzed_at=as_of or FIXTURE_AS_OF,
                limitations=[
                    "No mock historical reliability fixture for this repository"
                ],
                explanation="Historical provider has no evidence for the requested repository",
            )
        return result.model_copy(deep=True)
