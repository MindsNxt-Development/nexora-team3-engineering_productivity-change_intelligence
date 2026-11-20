"""Module 2 Phase 1 + Phase 2a — single-repository PR workflow analytics.

Live path: calculates metrics on demand from GitHub via GitHubClient.
Phase 7.4: when ``analytics_read_from_sqlite`` is enabled, the eight PR workflow
metrics read persisted SQLite data with no live GitHub fallback for those metrics.
Metric formulas are unchanged.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import (
    GitHubAPIError,
    GitHubAuthError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubTimeoutError,
    GitHubUnavailableError,
    GitHubValidationError,
    NotFoundError,
)
from app.schemas.analytics import (
    AgeBucket,
    AnalyticsRequestLimits,
    CountMetric,
    DurationMetric,
    MetricMeta,
    OpenPrAgeMetric,
    PrWorkflowAnalyticsResponse,
    ReopenSummary,
    ReviewActivityMetric,
    ReviewRequestWaitMetric,
    SizeMetric,
    SupportingPullRequest,
    TimelineEnrichmentStatus,
)
from app.schemas.repository import PullRequestDetail, PullRequestSummary, ReviewSummary
from app.services.analytics_sqlite_pr_adapter import (
    orm_pull_request_to_detail,
    orm_pull_request_to_summary,
    orm_review_to_summary,
    orm_timeline_to_normalized,
    timeline_status_from_pr,
)
from app.services.repository_service import (
    map_pull_request_detail,
    map_pull_request_summary,
    map_review_summary,
)
from app.services.ready_for_review import (
    BASIS_CREATED,
    BASIS_READY,
    ReadyForReviewSelection,
    select_ready_for_review_at,
)
from app.services.reopening import (
    ReopeningAssessment,
    aggregate_reopenings,
    assess_reopening,
)
from app.services.review_request_wait import (
    PrReviewWaitResult,
    match_review_request_waits,
)
from app.services.timeline_events import NormalizedTimelineEvent, map_timeline_events

if TYPE_CHECKING:
    from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider

QUALIFYING_REVIEW_STATES = frozenset({"APPROVED", "CHANGES_REQUESTED", "COMMENTED"})
AGE_BUCKETS: tuple[tuple[str, float | None, float | None], ...] = (
    ("<1d", 0.0, 24.0),
    ("1–3d", 24.0, 72.0),
    ("3–7d", 72.0, 168.0),
    (">7d", 168.0, None),
)


def ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def parse_analytics_datetime(raw: str | None, *, field_name: str) -> datetime | None:
    if raw is None or not str(raw).strip():
        return None
    text = str(raw).strip()
    try:
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            # Date-only → start of day UTC.
            parsed = datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
        else:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            parsed = ensure_utc(parsed)
    except ValueError as exc:
        raise GitHubValidationError(
            f"Invalid '{field_name}' datetime. Use ISO-8601 (UTC) or YYYY-MM-DD."
        ) from exc
    return parsed


def resolve_date_range(
    from_raw: str | None,
    to_raw: str | None,
    *,
    now: datetime | None = None,
) -> tuple[datetime, datetime]:
    as_of = ensure_utc(now or datetime.now(timezone.utc))
    range_to = parse_analytics_datetime(to_raw, field_name="to") or as_of
    range_from = parse_analytics_datetime(from_raw, field_name="from") or (
        range_to - timedelta(days=30)
    )
    range_from = ensure_utc(range_from)
    range_to = ensure_utc(range_to)
    if range_from >= range_to:
        raise GitHubValidationError("'from' must be earlier than 'to'.")
    return range_from, range_to


def hours_between(start: datetime, end: datetime) -> float:
    return (ensure_utc(end) - ensure_utc(start)).total_seconds() / 3600.0


def mean_or_none(values: list[float]) -> float | None:
    if not values:
        return None
    return float(statistics.fmean(values))


def median_or_none(values: list[float]) -> float | None:
    if not values:
        return None
    return float(statistics.median(values))


def unavailable_meta(
    *,
    as_of: datetime,
    basis: str | None,
    unit: str | None,
    reason: str,
) -> MetricMeta:
    return MetricMeta(
        sample_size=0,
        excluded_count=0,
        excluded_missing_data=0,
        basis=basis,
        unit=unit,
        as_of=as_of,
        available=False,
        unavailable_reason=reason,
    )


@dataclass
class _PrBundle:
    summary: PullRequestSummary
    detail: PullRequestDetail | None = None
    reviews: list[ReviewSummary] = field(default_factory=list)
    # Phase 2a — retained for later phases; unused by Phase 1 metric formulas.
    timeline_events: list[NormalizedTimelineEvent] = field(default_factory=list)
    timeline_status: str = "not_attempted"
    # not_attempted | succeeded_empty | succeeded_with_events | failed | pages_capped


class AnalyticsService:
    def __init__(
        self,
        github_client: GitHubClient | None,
        settings: Settings,
        *,
        sqlite_provider: AnalyticsSqliteDataProvider | None = None,
    ) -> None:
        self._github = github_client
        self._settings = settings
        self._sqlite_provider = sqlite_provider
        self._requests_used = 0
        self._timeline_requests_used = 0

    def _sqlite_analytics_enabled(
        self, owner: str | None = None, repo: str | None = None
    ) -> bool:
        from app.services.analytics_sqlite_cutover import uses_sqlite_for_repository

        if owner is None or repo is None:
            return bool(self._settings.analytics_read_from_sqlite)
        return uses_sqlite_for_repository(self._settings, owner, repo)

    def _ensure_sqlite_provider(self) -> AnalyticsSqliteDataProvider:
        if self._sqlite_provider is None:
            from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider

            self._sqlite_provider = AnalyticsSqliteDataProvider(self._settings)
        return self._sqlite_provider

    def _require_github(self) -> GitHubClient:
        if self._github is None:
            raise RuntimeError("GitHubClient is required when analytics_read_from_sqlite is false.")
        return self._github

    async def _list_pulls(
        self,
        owner: str,
        repo: str,
        *,
        state: str,
        page: int,
        per_page: int,
        sort: str = "updated",
        direction: str = "desc",
    ) -> tuple[list[dict[str, Any]], bool]:
        self._requests_used += 1
        return await self._require_github().list_pull_requests(
            owner,
            repo,
            state=state,
            page=page,
            per_page=per_page,
            sort=sort,
            direction=direction,
        )

    async def _get_pull(
        self, owner: str, repo: str, number: int
    ) -> dict[str, Any]:
        self._requests_used += 1
        return await self._require_github().get_pull_request(owner, repo, number)

    async def _list_reviews(
        self, owner: str, repo: str, number: int
    ) -> list[dict[str, Any]]:
        self._requests_used += 1
        payloads, _has_next = await self._require_github().list_pull_request_reviews(
            owner,
            repo,
            number,
            page=1,
            per_page=self._settings.analytics_reviews_per_page,
        )
        # Phase 1: one page only — note truncation via has_next if needed later.
        return payloads

    async def _list_timeline_page(
        self,
        owner: str,
        repo: str,
        issue_number: int,
        *,
        page: int,
    ) -> tuple[list[dict[str, Any]], bool]:
        self._requests_used += 1
        self._timeline_requests_used += 1
        return await self._require_github().list_issue_timeline(
            owner,
            repo,
            issue_number,
            page=page,
            per_page=100,
        )

    async def get_pr_workflow_analytics(
        self,
        owner: str,
        repo: str,
        *,
        from_raw: str | None = None,
        to_raw: str | None = None,
        as_of: datetime | None = None,
    ) -> PrWorkflowAnalyticsResponse:
        self._requests_used = 0
        self._timeline_requests_used = 0
        as_of = ensure_utc(as_of or datetime.now(timezone.utc))
        range_from, range_to = resolve_date_range(from_raw, to_raw, now=as_of)
        if self._sqlite_analytics_enabled(owner, repo):
            return await self._get_pr_workflow_analytics_from_sqlite(
                owner,
                repo,
                range_from=range_from,
                range_to=range_to,
                as_of=as_of,
            )
        return await self._get_pr_workflow_analytics_live(
            owner,
            repo,
            range_from=range_from,
            range_to=range_to,
            as_of=as_of,
        )

    async def _get_pr_workflow_analytics_from_sqlite(
        self,
        owner: str,
        repo: str,
        *,
        range_from: datetime,
        range_to: datetime,
        as_of: datetime,
    ) -> PrWorkflowAnalyticsResponse:
        """Phase 7.4 — eight PR metrics from SQLite; no GitHub calls."""
        warnings: list[str] = [
            "Phase 7.4: PR workflow metrics use SQLite-persisted pull request graph "
            "(analytics_read_from_sqlite=true)."
        ]
        truncation_notes: list[str] = []
        provider = self._ensure_sqlite_provider()
        graph = provider.collect_pr_workflow_graph(
            owner=owner,
            repo=repo,
            range_from=range_from,
            range_to=range_to,
        )
        warnings.extend(graph.notes)

        open_summaries = [orm_pull_request_to_summary(pr) for pr in graph.open_prs]
        merged_in_window = [
            orm_pull_request_to_summary(pr) for pr in graph.merged_in_window
        ]

        # Candidate set: open + merged-in-window (same membership as live path).
        candidates: dict[int, PullRequestSummary] = {}
        orm_by_number: dict[int, Any] = {}
        for pr in graph.open_prs:
            summary = orm_pull_request_to_summary(pr)
            candidates[pr.number] = summary
            orm_by_number[pr.number] = pr
        for pr in graph.merged_in_window:
            summary = orm_pull_request_to_summary(pr)
            candidates[pr.number] = summary
            orm_by_number[pr.number] = pr

        bundles: dict[int, _PrBundle] = {}
        prs_attempted = 0
        prs_succeeded = 0
        prs_failed = 0
        prs_with_events = 0
        prs_without_relevant_events = 0
        pages_capped = 0
        timeline_complete_flag = True

        for number, summary in candidates.items():
            row = orm_by_number[number]
            reviews = [
                orm_review_to_summary(r)
                for r in graph.reviews_by_pr_id.get(row.id, [])
            ]
            # Incomplete review sync or per-PR flag → still use available reviews.
            events = []
            for event_row in graph.timeline_by_pr_id.get(row.id, []):
                mapped = orm_timeline_to_normalized(event_row)
                if mapped is not None:
                    events.append(mapped)
            events.sort(key=lambda e: (e.created_at, e.event_id or 0))

            status = timeline_status_from_pr(row)
            if row.timeline_complete:
                status = "succeeded_with_events" if events else "succeeded_empty"
            elif status == "pages_capped":
                pages_capped += 1
                timeline_complete_flag = False
            elif status == "not_attempted":
                # Entity-level timeline sync incomplete → treat as failed retrieval
                # for attempted candidates (do not invent empty success).
                if graph.timeline_incomplete:
                    status = "failed"
                    prs_failed += 1
                    timeline_complete_flag = False
                else:
                    # Sync claims complete but this PR never got timeline — incomplete.
                    status = "failed"
                    prs_failed += 1
                    timeline_complete_flag = False

            prs_attempted += 1
            if status in {"succeeded_empty", "succeeded_with_events", "pages_capped"}:
                prs_succeeded += 1
                if events:
                    prs_with_events += 1
                else:
                    prs_without_relevant_events += 1
            if not row.timeline_complete:
                timeline_complete_flag = False
            if not row.reviews_complete:
                # Reviews used for first-review / activity; mark later via reviews_incomplete.
                pass

            bundles[number] = _PrBundle(
                summary=summary,
                detail=orm_pull_request_to_detail(row),
                reviews=reviews,
                timeline_events=events,
                timeline_status=status,
            )

        if graph.timeline_incomplete:
            timeline_complete_flag = False
        timeline_enrichment = TimelineEnrichmentStatus(
            enabled=True,
            prs_attempted=prs_attempted,
            prs_succeeded=prs_succeeded,
            prs_failed=prs_failed,
            prs_with_events=prs_with_events,
            prs_without_relevant_events=prs_without_relevant_events,
            pages_fetched=0,
            pages_capped=pages_capped,
            timeline_requests_used=0,
            complete=timeline_complete_flag and not graph.timeline_incomplete,
            notes=list(graph.notes),
        )

        open_age = self._compute_open_pr_age(open_summaries, as_of=as_of)
        throughput = self._compute_throughput(merged_in_window, as_of=as_of)
        cycle_time = self._compute_cycle_time(
            merged_in_window, bundles=bundles, as_of=as_of, warnings=warnings
        )
        size = self._compute_pr_size(bundles, as_of=as_of)
        first_review = self._compute_time_to_first_review(
            bundles, as_of=as_of, warnings=warnings
        )
        review_activity = self._compute_review_activity(bundles, as_of=as_of)
        supporting = self._build_supporting_rows(
            bundles=bundles,
            open_summaries=open_summaries,
            merged_in_window=merged_in_window,
            as_of=as_of,
        )
        reopen_summary = self._compute_reopen_summary(bundles, warnings=warnings)
        review_request_wait = self._compute_review_request_wait(
            bundles, as_of=as_of, warnings=warnings
        )

        # Completeness from sync — never silently treat partial sync as complete.
        if graph.pr_collection_incomplete or graph.data_missing:
            open_age.meta.sample_complete = False
            throughput.meta.sample_complete = False
            cycle_time.meta.sample_complete = False
            size.meta.sample_complete = False
            first_review.meta.sample_complete = False
            review_activity.meta.sample_complete = False
            review_request_wait.meta.sample_complete = False
            reopen_summary.sample_complete = False
            truncation_notes.append(
                "Persisted pull_requests sync is incomplete or missing; "
                "PR workflow samples may omit eligible PRs."
            )
        if graph.reviews_incomplete or any(
            not orm_by_number[n].reviews_complete for n in bundles
        ):
            first_review.meta.sample_complete = False
            review_activity.meta.sample_complete = False
            review_request_wait.meta.sample_complete = False
        if graph.files_incomplete:
            # Size uses detail line counts on the PR row; file-list incompleteness
            # does not alone invalidate size, but mark when detail fields absent
            # for candidates that never received detail sync.
            if any(
                orm_by_number[n].detail_synced_at is None
                and orm_by_number[n].additions is None
                and orm_by_number[n].deletions is None
                and orm_by_number[n].changed_files is None
                for n in bundles
            ):
                size.meta.sample_complete = False
        if not timeline_enrichment.complete:
            cycle_time.meta.sample_complete = False
            first_review.meta.sample_complete = False
            reopen_summary.sample_complete = False
            review_request_wait.meta.sample_complete = False

        truncated = bool(truncation_notes) or graph.pr_collection_incomplete
        warnings.extend(truncation_notes)

        return PrWorkflowAnalyticsResponse(
            owner=owner,
            repo=repo,
            range_from=range_from,
            range_to=range_to,
            as_of=as_of,
            data_freshness="sqlite",
            open_pr_age=open_age,
            pr_size=size,
            throughput=throughput,
            cycle_time=cycle_time,
            time_to_first_review=first_review,
            review_activity=review_activity,
            review_request_wait=review_request_wait,
            reopen_summary=reopen_summary,
            pull_requests=supporting,
            limits=AnalyticsRequestLimits(
                max_open_prs=self._settings.analytics_max_open_prs,
                max_closed_prs=self._settings.analytics_max_closed_prs,
                max_closed_pages=self._settings.analytics_max_closed_pages,
                max_detail_fetches=self._settings.analytics_max_detail_fetches,
                max_review_fetches=self._settings.analytics_max_review_fetches,
                max_timeline_prs=self._settings.analytics_max_timeline_prs,
                max_timeline_pages=self._settings.analytics_max_timeline_pages,
                github_requests_used=0,
                truncated=truncated,
                truncation_notes=truncation_notes,
            ),
            timeline_enrichment=timeline_enrichment,
            warnings=warnings,
        )

    async def _get_pr_workflow_analytics_live(
        self,
        owner: str,
        repo: str,
        *,
        range_from: datetime,
        range_to: datetime,
        as_of: datetime,
    ) -> PrWorkflowAnalyticsResponse:
        warnings: list[str] = []
        truncation_notes: list[str] = []
        truncated = False
        open_truncated = False
        closed_truncated = False

        open_payloads, open_has_next = await self._list_pulls(
            owner,
            repo,
            state="open",
            page=1,
            per_page=self._settings.analytics_max_open_prs,
            sort="updated",
            direction="desc",
        )
        if open_has_next or len(open_payloads) >= self._settings.analytics_max_open_prs:
            truncated = True
            open_truncated = True
            truncation_notes.append(
                "Open PR list was capped; open-age metrics cover the newest open PRs only."
            )

        closed_payloads: list[dict[str, Any]] = []
        for page in range(1, self._settings.analytics_max_closed_pages + 1):
            batch, has_next = await self._list_pulls(
                owner,
                repo,
                state="closed",
                page=page,
                per_page=min(100, self._settings.analytics_max_closed_prs),
                sort="updated",
                direction="desc",
            )
            closed_payloads.extend(batch)
            if len(closed_payloads) >= self._settings.analytics_max_closed_prs:
                closed_payloads = closed_payloads[: self._settings.analytics_max_closed_prs]
                truncated = True
                closed_truncated = True
                truncation_notes.append(
                    "Closed PR list was capped; throughput/cycle-time may be incomplete."
                )
                break
            if not has_next:
                break
            if page == self._settings.analytics_max_closed_pages:
                truncated = True
                closed_truncated = True
                truncation_notes.append(
                    "Closed PR pagination reached the Phase 1 page limit."
                )

        open_summaries = [map_pull_request_summary(item) for item in open_payloads]
        closed_summaries = [map_pull_request_summary(item) for item in closed_payloads]

        merged_in_window = [
            pr
            for pr in closed_summaries
            if pr.merged_at is not None
            and range_from <= ensure_utc(pr.merged_at) < range_to
        ]
        closed_unmerged_in_window = [
            pr
            for pr in closed_summaries
            if pr.merged_at is None
            and pr.closed_at is not None
            and range_from <= ensure_utc(pr.closed_at) < range_to
        ]
        # Closed-unmerged are not throughput; tracked only for exclusion clarity later.
        _ = closed_unmerged_in_window

        # Candidate set for detail + review enrichment (bounded).
        candidates: dict[int, PullRequestSummary] = {}
        for pr in open_summaries:
            candidates[pr.number] = pr
        for pr in merged_in_window:
            candidates[pr.number] = pr

        candidate_numbers = list(candidates.keys())[
            : max(
                self._settings.analytics_max_detail_fetches,
                self._settings.analytics_max_review_fetches,
            )
        ]
        if len(candidates) > len(candidate_numbers):
            truncated = True
            truncation_notes.append(
                "Detail/review enrichment was capped to the Phase 1 fetch budget."
            )

        bundles: dict[int, _PrBundle] = {
            number: _PrBundle(summary=candidates[number]) for number in candidate_numbers
        }

        detail_budget = self._settings.analytics_max_detail_fetches
        for number in candidate_numbers[:detail_budget]:
            payload = await self._get_pull(owner, repo, number)
            bundles[number].detail = map_pull_request_detail(payload)

        review_budget = self._settings.analytics_max_review_fetches
        for number in candidate_numbers[:review_budget]:
            review_payloads = await self._list_reviews(owner, repo, number)
            bundles[number].reviews = [
                map_review_summary(item) for item in review_payloads
            ]

        # Phase 2a/2b: bounded timeline enrichment for ready-for-review metrics.
        timeline_enrichment = await self._enrich_timelines(
            owner,
            repo,
            bundles=bundles,
            merged_in_window=merged_in_window,
            open_summaries=open_summaries,
            warnings=warnings,
        )

        open_age = self._compute_open_pr_age(open_summaries, as_of=as_of)
        throughput = self._compute_throughput(merged_in_window, as_of=as_of)
        cycle_time = self._compute_cycle_time(
            merged_in_window, bundles=bundles, as_of=as_of, warnings=warnings
        )
        size = self._compute_pr_size(bundles, as_of=as_of)
        first_review = self._compute_time_to_first_review(
            bundles, as_of=as_of, warnings=warnings
        )
        review_activity = self._compute_review_activity(bundles, as_of=as_of)
        supporting = self._build_supporting_rows(
            bundles=bundles,
            open_summaries=open_summaries,
            merged_in_window=merged_in_window,
            as_of=as_of,
        )
        reopen_summary = self._compute_reopen_summary(bundles, warnings=warnings)
        review_request_wait = self._compute_review_request_wait(
            bundles, as_of=as_of, warnings=warnings
        )

        if open_truncated:
            open_age.meta.sample_complete = False
        if closed_truncated:
            throughput.meta.sample_complete = False
            cycle_time.meta.sample_complete = False
        if truncated:
            # Detail/review/timeline enrichment is also bounded to the candidate set.
            size.meta.sample_complete = False
            first_review.meta.sample_complete = False
            review_activity.meta.sample_complete = False
            review_request_wait.meta.sample_complete = False
            reopen_summary.sample_complete = False
            warnings.append(
                "Analytics results are bounded for GitHub rate-limit safety and may be incomplete."
            )
        if timeline_enrichment is not None and not timeline_enrichment.complete:
            cycle_time.meta.sample_complete = False
            first_review.meta.sample_complete = False
            reopen_summary.sample_complete = False
            review_request_wait.meta.sample_complete = False
        warnings.extend(truncation_notes)

        return PrWorkflowAnalyticsResponse(
            owner=owner,
            repo=repo,
            range_from=range_from,
            range_to=range_to,
            as_of=as_of,
            data_freshness="live_github",
            open_pr_age=open_age,
            pr_size=size,
            throughput=throughput,
            cycle_time=cycle_time,
            time_to_first_review=first_review,
            review_activity=review_activity,
            review_request_wait=review_request_wait,
            reopen_summary=reopen_summary,
            pull_requests=supporting,
            limits=AnalyticsRequestLimits(
                max_open_prs=self._settings.analytics_max_open_prs,
                max_closed_prs=self._settings.analytics_max_closed_prs,
                max_closed_pages=self._settings.analytics_max_closed_pages,
                max_detail_fetches=self._settings.analytics_max_detail_fetches,
                max_review_fetches=self._settings.analytics_max_review_fetches,
                max_timeline_prs=self._settings.analytics_max_timeline_prs,
                max_timeline_pages=self._settings.analytics_max_timeline_pages,
                github_requests_used=self._requests_used,
                truncated=truncated,
                truncation_notes=truncation_notes,
            ),
            timeline_enrichment=timeline_enrichment,
            warnings=warnings,
        )

    def _reopening_for_bundle(self, bundle: _PrBundle) -> ReopeningAssessment:
        return assess_reopening(
            events=bundle.timeline_events,
            timeline_status=bundle.timeline_status,
        )

    def _review_wait_for_bundle(self, bundle: _PrBundle) -> PrReviewWaitResult:
        qualifying, _, _ = self._qualifying_reviews(bundle)
        return match_review_request_waits(
            events=bundle.timeline_events,
            qualifying_reviews=qualifying,
            timeline_status=bundle.timeline_status,
        )

    def _compute_review_request_wait(
        self,
        bundles: dict[int, _PrBundle],
        *,
        as_of: datetime,
        warnings: list[str],
    ) -> ReviewRequestWaitMetric:
        waits: list[float] = []
        matched = 0
        unmatched = 0
        ambiguous = 0
        cancelled = 0
        unavailable_prs = 0
        considered = 0
        sample_complete = True

        for bundle in bundles.values():
            # Outside the timeline enrichment budget — not a failed retrieval.
            if bundle.timeline_status == "not_attempted":
                continue
            considered += 1
            result = self._review_wait_for_bundle(bundle)
            if not result.data_available:
                unavailable_prs += 1
                sample_complete = False
                unmatched += result.unmatched_review_count
                continue
            waits.extend(result.wait_hours)
            matched += result.matched_request_count
            unmatched += result.unmatched_review_count
            ambiguous += result.ambiguous_match_count
            cancelled += result.cancelled_request_excluded_count

        excluded = unmatched + ambiguous + cancelled + unavailable_prs
        if unavailable_prs:
            warnings.append(
                f"Review-request waiting time unavailable for {unavailable_prs} PR(s) "
                "due to failed or incomplete timeline retrieval."
            )
        if cancelled:
            warnings.append(
                f"Excluded {cancelled} review(s) whose review request was cancelled "
                "before submission."
            )

        if not waits:
            return ReviewRequestWaitMetric(
                median_hours=None,
                mean_hours=None,
                primary_count=0,
                fallback_count=0,
                matched_request_count=matched,
                unmatched_review_count=unmatched,
                ambiguous_match_count=ambiguous,
                cancelled_request_excluded_count=cancelled,
                meta=MetricMeta(
                    sample_size=0,
                    excluded_count=excluded,
                    excluded_missing_data=unmatched,
                    basis="review_requested",
                    unit="hours",
                    as_of=as_of,
                    available=False,
                    unavailable_reason=(
                        "No reliable individual review-request matches were found "
                        "(team-only requests are not mapped to users)."
                        if considered
                        else "No pull requests were available to evaluate review-request waiting."
                    ),
                    sample_complete=sample_complete,
                ),
            )

        return ReviewRequestWaitMetric(
            median_hours=median_or_none(waits),
            mean_hours=mean_or_none(waits),
            primary_count=matched,
            fallback_count=0,
            matched_request_count=matched,
            unmatched_review_count=unmatched,
            ambiguous_match_count=ambiguous,
            cancelled_request_excluded_count=cancelled,
            meta=MetricMeta(
                sample_size=len(waits),
                excluded_count=excluded,
                excluded_missing_data=unmatched,
                basis="review_requested",
                unit="hours",
                as_of=as_of,
                available=True,
                sample_complete=sample_complete,
            ),
        )

    def _compute_reopen_summary(
        self,
        bundles: dict[int, _PrBundle],
        *,
        warnings: list[str],
    ) -> ReopenSummary:
        # Only timeline-attempted PRs contribute. not_attempted is out of budget,
        # not a failed retrieval that should mark the sample incomplete.
        assessments = [
            self._reopening_for_bundle(bundle)
            for bundle in bundles.values()
            if bundle.timeline_status != "not_attempted"
        ]
        aggregate = aggregate_reopenings(assessments)
        for note in aggregate.notes:
            if note not in warnings:
                warnings.append(note)
        if aggregate.sample_size == 0 and aggregate.excluded_unavailable > 0:
            return ReopenSummary(
                prs_reopened=0,
                total_reopen_events=0,
                sample_size=0,
                sample_complete=False,
                excluded_unavailable=aggregate.excluded_unavailable,
                available=False,
                unavailable_reason=(
                    "No complete timeline samples were available to assess PR reopening."
                ),
                notes=aggregate.notes,
            )
        return ReopenSummary(
            prs_reopened=aggregate.prs_reopened,
            total_reopen_events=aggregate.total_reopen_events,
            sample_size=aggregate.sample_size,
            sample_complete=aggregate.sample_complete,
            excluded_unavailable=aggregate.excluded_unavailable,
            available=True,
            notes=aggregate.notes,
        )

    def _select_timeline_pr_numbers(
        self,
        *,
        merged_in_window: list[PullRequestSummary],
        open_summaries: list[PullRequestSummary],
        max_prs: int,
    ) -> list[int]:
        """Prioritize merged-in-window PRs, then currently open PRs."""
        selected: list[int] = []
        seen: set[int] = set()
        for pr in merged_in_window:
            if pr.number in seen:
                continue
            selected.append(pr.number)
            seen.add(pr.number)
            if len(selected) >= max_prs:
                return selected
        for pr in open_summaries:
            if pr.number in seen:
                continue
            selected.append(pr.number)
            seen.add(pr.number)
            if len(selected) >= max_prs:
                return selected
        return selected

    async def _enrich_timelines(
        self,
        owner: str,
        repo: str,
        *,
        bundles: dict[int, _PrBundle],
        merged_in_window: list[PullRequestSummary],
        open_summaries: list[PullRequestSummary],
        warnings: list[str],
    ) -> TimelineEnrichmentStatus:
        max_prs = self._settings.analytics_max_timeline_prs
        max_pages = self._settings.analytics_max_timeline_pages
        notes: list[str] = []

        if max_prs <= 0:
            return TimelineEnrichmentStatus(
                enabled=False,
                complete=True,
                notes=["Timeline enrichment disabled (analytics_max_timeline_prs=0)."],
            )

        targets = self._select_timeline_pr_numbers(
            merged_in_window=merged_in_window,
            open_summaries=open_summaries,
            max_prs=max_prs,
        )
        # Ensure bundles exist for open/merged PRs that may not be in detail set.
        for number in targets:
            if number not in bundles:
                summary = next(
                    (pr for pr in merged_in_window if pr.number == number),
                    None,
                ) or next(
                    (pr for pr in open_summaries if pr.number == number),
                    None,
                )
                if summary is not None:
                    bundles[number] = _PrBundle(summary=summary)

        prs_attempted = 0
        prs_succeeded = 0
        prs_failed = 0
        prs_with_events = 0
        prs_without_relevant_events = 0
        pages_fetched = 0
        pages_capped = 0
        complete = True

        for number in targets:
            prs_attempted += 1
            bundle = bundles[number]
            try:
                events, fetched, capped = await self._fetch_pr_timeline(
                    owner, repo, number, max_pages=max_pages
                )
            except (GitHubAuthError, GitHubRateLimitError):
                # Global failures — preserve existing Module 1/2 error handling.
                raise
            except (
                NotFoundError,
                GitHubPermissionError,
                GitHubAPIError,
                GitHubTimeoutError,
                GitHubUnavailableError,
                GitHubValidationError,
            ) as exc:
                prs_failed += 1
                complete = False
                bundle.timeline_events = []
                bundle.timeline_status = "failed"
                notes.append(
                    f"Timeline unavailable for PR #{number}: {exc.__class__.__name__}."
                )
                continue

            pages_fetched += fetched
            if capped:
                pages_capped += 1
                complete = False
                bundle.timeline_status = "pages_capped"
            elif events:
                bundle.timeline_status = "succeeded_with_events"
            else:
                bundle.timeline_status = "succeeded_empty"

            bundle.timeline_events = events
            prs_succeeded += 1
            if events:
                prs_with_events += 1
            else:
                prs_without_relevant_events += 1

        if prs_failed:
            warnings.append(
                f"Timeline enrichment failed for {prs_failed} PR(s); "
                "failed timelines are not treated as empty."
            )
            complete = False
        if pages_capped:
            warnings.append(
                f"Timeline pagination was capped for {pages_capped} PR(s); "
                "enrichment may be incomplete."
            )
            complete = False
        eligible = len(merged_in_window) + len(
            [pr for pr in open_summaries if pr.number not in {m.number for m in merged_in_window}]
        )
        if eligible > max_prs:
            notes.append(
                f"Timeline enrichment limited to {max_prs} of {eligible} eligible PRs."
            )
            complete = False

        return TimelineEnrichmentStatus(
            enabled=True,
            prs_attempted=prs_attempted,
            prs_succeeded=prs_succeeded,
            prs_failed=prs_failed,
            prs_with_events=prs_with_events,
            prs_without_relevant_events=prs_without_relevant_events,
            pages_fetched=pages_fetched,
            pages_capped=pages_capped,
            timeline_requests_used=self._timeline_requests_used,
            complete=complete,
            notes=notes,
        )

    async def _fetch_pr_timeline(
        self,
        owner: str,
        repo: str,
        issue_number: int,
        *,
        max_pages: int,
    ) -> tuple[list[NormalizedTimelineEvent], int, bool]:
        """Fetch up to max_pages of timeline events for one PR.

        Returns (normalized_events, pages_fetched, pages_capped).
        """
        events: list[NormalizedTimelineEvent] = []
        pages_fetched = 0
        pages_capped = False

        for page in range(1, max_pages + 1):
            payloads, has_next = await self._list_timeline_page(
                owner, repo, issue_number, page=page
            )
            pages_fetched += 1
            events.extend(map_timeline_events(payloads))
            if not has_next:
                break
            if page == max_pages:
                pages_capped = True

        return events, pages_fetched, pages_capped

    def _compute_open_pr_age(
        self, open_prs: list[PullRequestSummary], *, as_of: datetime
    ) -> OpenPrAgeMetric:
        ages: list[float] = []
        excluded_missing = 0
        draft_count = 0
        ready_count = 0
        bucket_counts = {
            label: {"count": 0, "draft": 0, "ready": 0} for label, _, _ in AGE_BUCKETS
        }

        for pr in open_prs:
            if pr.draft:
                draft_count += 1
            else:
                ready_count += 1
            if pr.created_at is None:
                excluded_missing += 1
                continue
            age = hours_between(pr.created_at, as_of)
            if age < 0:
                excluded_missing += 1
                continue
            ages.append(age)
            for label, min_h, max_h in AGE_BUCKETS:
                if min_h is not None and age < min_h:
                    continue
                if max_h is not None and age >= max_h:
                    continue
                bucket_counts[label]["count"] += 1
                if pr.draft:
                    bucket_counts[label]["draft"] += 1
                else:
                    bucket_counts[label]["ready"] += 1
                break

        buckets = [
            AgeBucket(
                label=label,
                min_hours=min_h,
                max_hours=max_h,
                count=bucket_counts[label]["count"],
                draft_count=bucket_counts[label]["draft"],
                ready_count=bucket_counts[label]["ready"],
            )
            for label, min_h, max_h in AGE_BUCKETS
        ]

        available = True
        reason = None
        if not open_prs:
            available = False
            reason = "No open pull requests were returned for this repository."
        elif not ages and excluded_missing:
            available = False
            reason = "Open pull requests were missing created_at timestamps."

        return OpenPrAgeMetric(
            open_count=len(open_prs),
            draft_count=draft_count,
            ready_count=ready_count,
            median_age_hours=median_or_none(ages),
            buckets=buckets,
            meta=MetricMeta(
                sample_size=len(ages),
                excluded_count=excluded_missing,
                excluded_missing_data=excluded_missing,
                basis="created_at",
                unit="hours",
                as_of=as_of,
                available=available if open_prs else False,
                unavailable_reason=reason,
            ),
        )

    def _compute_throughput(
        self, merged_in_window: list[PullRequestSummary], *, as_of: datetime
    ) -> CountMetric:
        return CountMetric(
            count=len(merged_in_window),
            meta=MetricMeta(
                sample_size=len(merged_in_window),
                excluded_count=0,
                excluded_missing_data=0,
                basis="merged_at",
                unit="pull_requests",
                as_of=as_of,
                available=True,
            ),
        )

    def _ready_selection_for_bundle(
        self, bundle: _PrBundle, *, as_of: datetime
    ) -> ReadyForReviewSelection:
        return select_ready_for_review_at(
            events=bundle.timeline_events,
            created_at=bundle.summary.created_at,
            merged_at=bundle.summary.merged_at,
            draft=bundle.summary.draft,
            timeline_status=bundle.timeline_status,
            as_of=as_of,
        )

    @staticmethod
    def _duration_basis_label(*, primary_count: int, fallback_count: int) -> str:
        if primary_count and fallback_count:
            return "mixed"
        if primary_count:
            return BASIS_READY
        return BASIS_CREATED

    def _compute_cycle_time(
        self,
        merged_in_window: list[PullRequestSummary],
        *,
        bundles: dict[int, _PrBundle],
        as_of: datetime,
        warnings: list[str],
    ) -> DurationMetric:
        values: list[float] = []
        excluded_missing = 0
        primary_count = 0
        fallback_count = 0
        timeline_incomplete_fallbacks = 0

        for pr in merged_in_window:
            if pr.merged_at is None:
                excluded_missing += 1
                continue
            bundle = bundles.get(pr.number) or _PrBundle(summary=pr)
            selection = self._ready_selection_for_bundle(bundle, as_of=as_of)
            if selection.ready_at is None or pr.merged_at is None:
                excluded_missing += 1
                continue
            duration = hours_between(selection.ready_at, pr.merged_at)
            if duration < 0:
                excluded_missing += 1
                continue
            values.append(duration)
            if selection.basis == BASIS_READY and not selection.used_fallback:
                primary_count += 1
            else:
                fallback_count += 1
                if not selection.timeline_complete:
                    timeline_incomplete_fallbacks += 1

        if timeline_incomplete_fallbacks:
            warnings.append(
                f"Cycle time used created_at fallback for {timeline_incomplete_fallbacks} "
                "PR(s) due to incomplete or failed timeline enrichment."
            )

        basis = self._duration_basis_label(
            primary_count=primary_count, fallback_count=fallback_count
        )
        sample_complete = timeline_incomplete_fallbacks == 0

        if not merged_in_window:
            return DurationMetric(
                median_hours=None,
                mean_hours=None,
                primary_count=0,
                fallback_count=0,
                meta=unavailable_meta(
                    as_of=as_of,
                    basis=BASIS_CREATED,
                    unit="hours",
                    reason="No merged pull requests found in the requested window.",
                ),
            )
        if not values:
            return DurationMetric(
                median_hours=None,
                mean_hours=None,
                primary_count=0,
                fallback_count=0,
                meta=MetricMeta(
                    sample_size=0,
                    excluded_count=excluded_missing,
                    excluded_missing_data=excluded_missing,
                    basis=basis,
                    unit="hours",
                    as_of=as_of,
                    available=False,
                    unavailable_reason=(
                        "Merged pull requests were missing ready-for-review/created_at "
                        "or merged_at, or had negative durations."
                    ),
                    sample_complete=sample_complete,
                ),
            )

        return DurationMetric(
            median_hours=median_or_none(values),
            mean_hours=mean_or_none(values),
            primary_count=primary_count,
            fallback_count=fallback_count,
            meta=MetricMeta(
                sample_size=len(values),
                excluded_count=excluded_missing,
                excluded_missing_data=excluded_missing,
                basis=basis,
                unit="hours",
                as_of=as_of,
                available=True,
                sample_complete=sample_complete,
            ),
        )

    def _compute_pr_size(
        self, bundles: dict[int, _PrBundle], *, as_of: datetime
    ) -> SizeMetric:
        additions: list[float] = []
        deletions: list[float] = []
        changed_files: list[float] = []
        lines_touched: list[float] = []
        size_unknown = 0
        considered = 0

        for bundle in bundles.values():
            detail = bundle.detail
            if detail is None:
                size_unknown += 1
                continue
            considered += 1
            if detail.additions is None and detail.deletions is None and detail.changed_files is None:
                size_unknown += 1
                continue
            if detail.additions is not None:
                additions.append(float(detail.additions))
            if detail.deletions is not None:
                deletions.append(float(detail.deletions))
            if detail.changed_files is not None:
                changed_files.append(float(detail.changed_files))
            if detail.additions is not None and detail.deletions is not None:
                lines_touched.append(float(detail.additions + detail.deletions))
            elif detail.additions is None or detail.deletions is None:
                # Partial size data — do not invent the other side as zero.
                size_unknown += 1

        if considered == 0:
            return SizeMetric(
                meta=unavailable_meta(
                    as_of=as_of,
                    basis="pull_request_detail",
                    unit="lines_and_files",
                    reason="No pull request detail payloads were available for size metrics.",
                )
            )

        has_any = bool(additions or deletions or changed_files or lines_touched)
        return SizeMetric(
            average_additions=mean_or_none(additions),
            average_deletions=mean_or_none(deletions),
            average_changed_files=mean_or_none(changed_files),
            average_lines_touched=mean_or_none(lines_touched),
            meta=MetricMeta(
                sample_size=max(len(additions), len(deletions), len(changed_files), len(lines_touched)),
                excluded_count=size_unknown,
                excluded_missing_data=size_unknown,
                size_unknown=size_unknown,
                basis="pull_request_detail",
                unit="lines_and_files",
                as_of=as_of,
                available=has_any,
                unavailable_reason=(
                    None
                    if has_any
                    else "Pull request size fields were missing from GitHub detail responses."
                ),
            ),
        )

    def _qualifying_reviews(
        self, bundle: _PrBundle
    ) -> tuple[list[ReviewSummary], int, int]:
        """Return qualifying reviews plus pending/self exclusion counts."""
        author = (bundle.summary.user_login or "").lower() or None
        qualifying: list[ReviewSummary] = []
        excluded_pending = 0
        excluded_self = 0
        for review in bundle.reviews:
            state = (review.state or "").upper()
            if state == "PENDING" or review.submitted_at is None:
                excluded_pending += 1
                continue
            if state not in QUALIFYING_REVIEW_STATES:
                continue
            reviewer = (review.user_login or "").lower() or None
            if author and reviewer and reviewer == author:
                excluded_self += 1
                continue
            qualifying.append(review)
        return qualifying, excluded_pending, excluded_self

    def _first_review_duration(
        self,
        bundle: _PrBundle,
        *,
        as_of: datetime,
    ) -> tuple[float | None, datetime | None, ReadyForReviewSelection, str | None]:
        """Return (duration_hours, first_review_at, selection, exclude_reason)."""
        selection = self._ready_selection_for_bundle(bundle, as_of=as_of)
        qualifying, _, _ = self._qualifying_reviews(bundle)
        if not qualifying:
            return None, None, selection, "no_qualifying_review"

        if selection.basis == BASIS_READY and selection.ready_at is not None:
            ready_at = ensure_utc(selection.ready_at)
            after_ready = [
                review
                for review in qualifying
                if review.submitted_at is not None
                and ensure_utc(review.submitted_at) >= ready_at
            ]
            if not after_ready:
                return None, None, selection, "no_qualifying_review_after_ready"
            first = min(after_ready, key=lambda item: ensure_utc(item.submitted_at))  # type: ignore[arg-type]
            assert first.submitted_at is not None
            duration = hours_between(ready_at, first.submitted_at)
            if duration < 0:
                return None, None, selection, "negative_duration"
            return duration, first.submitted_at, selection, None

        # Phase 1 fallback: earliest qualifying review vs created_at.
        if bundle.summary.created_at is None:
            return None, None, selection, "missing_created_at"
        first = min(qualifying, key=lambda item: ensure_utc(item.submitted_at))  # type: ignore[arg-type]
        assert first.submitted_at is not None
        duration = hours_between(bundle.summary.created_at, first.submitted_at)
        if duration < 0:
            return None, None, selection, "negative_duration"
        # Ensure fallback selection reflects created_at basis even if ready_at was set.
        fallback_selection = ReadyForReviewSelection(
            ready_at=bundle.summary.created_at,
            basis=BASIS_CREATED,
            used_fallback=True,
            reason=selection.reason or "created_at_fallback",
            timeline_complete=selection.timeline_complete,
        )
        return duration, first.submitted_at, fallback_selection, None

    def _compute_time_to_first_review(
        self,
        bundles: dict[int, _PrBundle],
        *,
        as_of: datetime,
        warnings: list[str],
    ) -> DurationMetric:
        values: list[float] = []
        excluded_missing = 0
        excluded_pending = 0
        excluded_self = 0
        considered = 0
        primary_count = 0
        fallback_count = 0
        timeline_incomplete_fallbacks = 0
        excluded_before_ready = 0

        for bundle in bundles.values():
            considered += 1
            qualifying, pending, self_excl = self._qualifying_reviews(bundle)
            excluded_pending += pending
            excluded_self += self_excl
            duration, _first_at, selection, exclude_reason = self._first_review_duration(
                bundle, as_of=as_of
            )
            if exclude_reason == "no_qualifying_review_after_ready":
                excluded_before_ready += 1
                excluded_missing += 1
                continue
            if duration is None:
                excluded_missing += 1
                continue
            values.append(duration)
            if selection.basis == BASIS_READY and not selection.used_fallback:
                primary_count += 1
            else:
                fallback_count += 1
                if not selection.timeline_complete:
                    timeline_incomplete_fallbacks += 1

        if timeline_incomplete_fallbacks:
            warnings.append(
                f"Time to first review used created_at fallback for "
                f"{timeline_incomplete_fallbacks} PR(s) due to incomplete or failed "
                "timeline enrichment."
            )
        if excluded_before_ready:
            warnings.append(
                f"Excluded {excluded_before_ready} PR(s) from first-review timing: "
                "no qualifying review at or after ready-for-review."
            )

        basis = self._duration_basis_label(
            primary_count=primary_count, fallback_count=fallback_count
        )
        sample_complete = timeline_incomplete_fallbacks == 0

        if considered == 0:
            return DurationMetric(
                meta=unavailable_meta(
                    as_of=as_of,
                    basis=BASIS_CREATED,
                    unit="hours",
                    reason="No pull requests were available to evaluate first-review timing.",
                )
            )
        if not values:
            return DurationMetric(
                median_hours=None,
                mean_hours=None,
                primary_count=0,
                fallback_count=0,
                meta=MetricMeta(
                    sample_size=0,
                    excluded_count=excluded_missing + excluded_pending + excluded_self,
                    excluded_missing_data=excluded_missing,
                    excluded_pending_reviews=excluded_pending,
                    excluded_self_reviews=excluded_self,
                    basis=basis,
                    unit="hours",
                    as_of=as_of,
                    available=False,
                    unavailable_reason=(
                        "No qualifying submitted reviews were found "
                        "(PENDING and self-reviews are excluded; reviews before "
                        "ready-for-review are not reused)."
                    ),
                    sample_complete=sample_complete,
                ),
            )

        return DurationMetric(
            median_hours=median_or_none(values),
            mean_hours=mean_or_none(values),
            primary_count=primary_count,
            fallback_count=fallback_count,
            meta=MetricMeta(
                sample_size=len(values),
                excluded_count=excluded_missing + excluded_pending + excluded_self,
                excluded_missing_data=excluded_missing,
                excluded_pending_reviews=excluded_pending,
                excluded_self_reviews=excluded_self,
                basis=basis,
                unit="hours",
                as_of=as_of,
                available=True,
                sample_complete=sample_complete,
            ),
        )

    def _compute_review_activity(
        self, bundles: dict[int, _PrBundle], *, as_of: datetime
    ) -> ReviewActivityMetric:
        submitted = 0
        approved = 0
        changes_requested = 0
        reviewers: set[str] = set()
        excluded_pending = 0
        considered_prs = 0

        for bundle in bundles.values():
            if not bundle.reviews and bundle.detail is None and not bundle.summary:
                continue
            considered_prs += 1
            for review in bundle.reviews:
                state = (review.state or "").upper()
                if state == "PENDING" or review.submitted_at is None:
                    excluded_pending += 1
                    continue
                if state not in QUALIFYING_REVIEW_STATES:
                    continue
                submitted += 1
                if state == "APPROVED":
                    approved += 1
                elif state == "CHANGES_REQUESTED":
                    changes_requested += 1
                if review.user_login:
                    reviewers.add(review.user_login.lower())

        if considered_prs == 0:
            return ReviewActivityMetric(
                meta=unavailable_meta(
                    as_of=as_of,
                    basis="pull_request_reviews",
                    unit="reviews",
                    reason="No review payloads were available.",
                )
            )

        return ReviewActivityMetric(
            submitted_review_count=submitted,
            approved_review_count=approved,
            changes_requested_count=changes_requested,
            unique_reviewer_count=len(reviewers),
            meta=MetricMeta(
                sample_size=submitted,
                excluded_count=excluded_pending,
                excluded_pending_reviews=excluded_pending,
                basis="pull_request_reviews",
                unit="reviews",
                as_of=as_of,
                available=True,
            ),
        )

    def _build_supporting_rows(
        self,
        *,
        bundles: dict[int, _PrBundle],
        open_summaries: list[PullRequestSummary],
        merged_in_window: list[PullRequestSummary],
        as_of: datetime,
    ) -> list[SupportingPullRequest]:
        open_numbers = {pr.number for pr in open_summaries}
        merged_numbers = {pr.number for pr in merged_in_window}
        rows: list[SupportingPullRequest] = []

        for number, bundle in sorted(bundles.items(), key=lambda item: item[0], reverse=True):
            summary = bundle.summary
            detail = bundle.detail
            included: list[str] = []
            open_age = None
            cycle = None
            cycle_basis = None
            cycle_fallback = None
            ttfr = None
            ttfr_basis = None
            ttfr_fallback = None
            first_review_at = None
            submitted_count = None
            ready_selection = self._ready_selection_for_bundle(bundle, as_of=as_of)
            ready_at = ready_selection.ready_at

            if number in open_numbers:
                included.append("open_pr_age")
                if summary.created_at is not None:
                    open_age = hours_between(summary.created_at, as_of)
            if number in merged_numbers:
                included.append("throughput")
                if ready_at is not None and summary.merged_at is not None:
                    duration = hours_between(ready_at, summary.merged_at)
                    if duration >= 0:
                        cycle = duration
                        cycle_basis = ready_selection.basis
                        cycle_fallback = ready_selection.used_fallback
                        included.append("cycle_time")

            additions = detail.additions if detail else None
            deletions = detail.deletions if detail else None
            changed_files = detail.changed_files if detail else None
            lines_touched = (
                additions + deletions
                if additions is not None and deletions is not None
                else None
            )
            if detail is not None and (
                additions is not None or deletions is not None or changed_files is not None
            ):
                included.append("pr_size")

            qualifying, _, _ = self._qualifying_reviews(bundle)
            if bundle.reviews:
                included.append("review_activity")
                submitted_count = len(qualifying)
            duration, review_at, ttfr_selection, exclude_reason = self._first_review_duration(
                bundle, as_of=as_of
            )
            if duration is not None and exclude_reason is None:
                ttfr = duration
                first_review_at = review_at
                ttfr_basis = ttfr_selection.basis
                ttfr_fallback = ttfr_selection.used_fallback
                included.append("time_to_first_review")

            reopening = self._reopening_for_bundle(bundle)
            if reopening.reopening_data_available:
                included.append("reopening")

            review_wait = self._review_wait_for_bundle(bundle)
            wait_median = review_wait.median_hours if review_wait.data_available else None
            matched_count = (
                review_wait.matched_request_count if review_wait.data_available else None
            )
            unmatched_count = (
                review_wait.unmatched_review_count if review_wait.data_available else None
            )
            if review_wait.data_available:
                included.append("review_request_wait")

            rows.append(
                SupportingPullRequest(
                    number=summary.number,
                    title=summary.title,
                    state=summary.state,
                    draft=summary.draft,
                    user_login=summary.user_login,
                    html_url=summary.html_url,
                    created_at=summary.created_at,
                    merged_at=summary.merged_at,
                    closed_at=summary.closed_at,
                    additions=additions,
                    deletions=deletions,
                    changed_files=changed_files,
                    lines_touched=lines_touched,
                    open_age_hours=open_age,
                    cycle_time_hours=cycle,
                    cycle_time_basis=cycle_basis,
                    cycle_time_fallback=cycle_fallback,
                    time_to_first_review_hours=ttfr,
                    time_to_first_review_basis=ttfr_basis,
                    time_to_first_review_fallback=ttfr_fallback,
                    ready_for_review_at=ready_at,
                    submitted_review_count=submitted_count,
                    first_review_at=first_review_at,
                    reopen_count=reopening.reopen_count,
                    reopened_at_least_once=reopening.reopened_at_least_once,
                    reopening_data_available=reopening.reopening_data_available,
                    review_request_wait_median_hours=wait_median,
                    matched_review_request_count=matched_count,
                    unmatched_review_count=unmatched_count,
                    review_request_data_available=review_wait.data_available,
                    included_in=sorted(set(included)),
                )
            )
        return rows
