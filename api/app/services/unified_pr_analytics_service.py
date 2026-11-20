"""Phase 3 — unified PR workflow analytics across catalogue repositories.

Fetches per-repository Module 2 analytics with connection-aware PAT selection,
then pools underlying observations before recomputing combined metrics.
Does not persist engineering records.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from app.core.config import Settings
from app.core.exceptions import (
    AppError,
    GitHubAuthError,
    GitHubPermissionError,
    GitHubRateLimitError,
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
    UnifiedAnalyticsScope,
    UnifiedPrWorkflowAnalyticsResponse,
    UnifiedRepositoryAnalyticsResult,
)
from app.schemas.repository import CatalogueRepository
from app.services.analytics_service import (
    AGE_BUCKETS,
    AnalyticsService,
    ensure_utc,
    mean_or_none,
    median_or_none,
    resolve_date_range,
    unavailable_meta,
)
from app.services.github_integration_service import GitHubIntegrationService
from app.services.unified_catalogue_service import UnifiedCatalogueService

logger = logging.getLogger(__name__)

_UNIFIED_REPO_CONCURRENCY = 3


def _empty_repository_filter_warning(
    *,
    organisation: str | None,
    repository: str | None,
    catalogue_discovery_complete: bool,
    catalogue_truncated: bool,
    scope_label: str,
) -> str:
    """Explain an empty filter match without treating incomplete discovery as authoritative."""
    org = (organisation or "").strip()
    repo = (repository or "").strip()
    incomplete = catalogue_truncated or not catalogue_discovery_complete
    if org and repo:
        if incomplete:
            return (
                "No repositories matched the organisation and repository filters; "
                "catalogue discovery is incomplete or truncated, so this empty result "
                "is not authoritative — the repository may still exist."
            )
        return (
            "No catalogue repositories match the organisation and repository filters."
        )
    if incomplete:
        return (
            f"No repositories matched the selected {scope_label} scope; "
            "catalogue discovery is incomplete or truncated, so results may omit "
            "repositories."
        )
    return f"No repositories matched the selected {scope_label} scope."


# Re-export bucket defs locally if AGE_BUCKETS_LABELS missing — use AGE_BUCKETS from analytics.
def _age_buckets() -> tuple[tuple[str, float | None, float | None], ...]:
    return AGE_BUCKETS


class UnifiedPrAnalyticsService:
    def __init__(
        self,
        settings: Settings,
        integration: GitHubIntegrationService,
        catalogue: UnifiedCatalogueService,
        *,
        max_concurrency: int = _UNIFIED_REPO_CONCURRENCY,
    ) -> None:
        self._settings = settings
        self._integration = integration
        self._catalogue = catalogue
        self._max_concurrency = max(1, min(int(max_concurrency), 3))

    @staticmethod
    def _filter_repositories(
        repositories: list[CatalogueRepository],
        *,
        organisation: str | None,
        repository: str | None,
    ) -> list[CatalogueRepository]:
        selected = list(repositories)
        org = (organisation or "").strip()
        repo_filter = (repository or "").strip()

        if org:
            org_l = org.lower()
            selected = [
                item
                for item in selected
                if item.owner_login.lower() == org_l
                or any(value.lower() == org_l for value in item.organisations)
            ]

        if repo_filter:
            repo_l = repo_filter.lower()
            selected = [
                item
                for item in selected
                if item.full_name.lower() == repo_l or item.name.lower() == repo_l
            ]

        # Stable order for deterministic concurrency scheduling.
        selected.sort(key=lambda item: item.full_name.lower())
        return selected

    def _tag_pr_response(
        self,
        repo: CatalogueRepository,
        response: PrWorkflowAnalyticsResponse,
    ) -> tuple[UnifiedRepositoryAnalyticsResult, PrWorkflowAnalyticsResponse]:
        tagged = [
            pr.model_copy(
                update={
                    "owner": repo.owner_login,
                    "repo": repo.name,
                    "full_name": repo.full_name,
                }
            )
            for pr in response.pull_requests
        ]
        response = response.model_copy(update={"pull_requests": tagged})
        sample_complete = all(
            (
                response.open_pr_age.meta.sample_complete,
                response.throughput.meta.sample_complete,
                response.cycle_time.meta.sample_complete,
                response.pr_size.meta.sample_complete,
                response.time_to_first_review.meta.sample_complete,
                response.review_activity.meta.sample_complete,
                (
                    response.review_request_wait.meta.sample_complete
                    if response.review_request_wait
                    else True
                ),
                (
                    response.reopen_summary.sample_complete
                    if response.reopen_summary
                    else True
                ),
            )
        )
        result = UnifiedRepositoryAnalyticsResult(
            full_name=repo.full_name,
            owner_login=repo.owner_login,
            name=repo.name,
            status="success" if sample_complete else "partial",
            connection_id=None,
            sample_complete=sample_complete,
            truncated=response.limits.truncated,
            warnings=list(response.warnings),
        )
        return result, response

    async def _analyse_repository_with_failover(
        self,
        repo: CatalogueRepository,
        *,
        from_raw: str | None,
        to_raw: str | None,
        as_of: datetime,
        permanently_failed_connections: set[str],
        rate_limited_connections: set[str],
    ) -> tuple[UnifiedRepositoryAnalyticsResult, PrWorkflowAnalyticsResponse | None]:
        # Phase 7.4/7.8: SQLite path for cutover-selected repositories only.
        from app.services.analytics_sqlite_cutover import uses_sqlite_for_repository

        if uses_sqlite_for_repository(self._settings, repo.owner_login, repo.name):
            analytics = AnalyticsService(None, self._settings)
            response = await analytics.get_pr_workflow_analytics(
                repo.owner_login,
                repo.name,
                from_raw=from_raw,
                to_raw=to_raw,
                as_of=as_of,
            )
            return self._tag_pr_response(repo, response)

        attempts = 0
        last_error: AppError | None = None
        tried: set[str] = set()

        for connection_id in repo.accessible_via:
            if not connection_id or connection_id in tried:
                continue
            if connection_id in permanently_failed_connections:
                continue
            if connection_id in rate_limited_connections:
                continue

            tried.add(connection_id)
            attempts += 1
            # Bound failover: never exceed accessible_via length.
            if attempts > len(repo.accessible_via):
                break

            client = None
            try:
                client = self._integration.build_client_for(connection_id)
                analytics = AnalyticsService(client, self._settings)
                response = await analytics.get_pr_workflow_analytics(
                    repo.owner_login,
                    repo.name,
                    from_raw=from_raw,
                    to_raw=to_raw,
                    as_of=as_of,
                )
                result, response = self._tag_pr_response(repo, response)
                result = result.model_copy(update={"connection_id": connection_id})
                return result, response
            except GitHubAuthError as exc:
                permanently_failed_connections.add(connection_id)
                last_error = exc
                logger.info(
                    "Unified analytics auth failure for %s via %s",
                    repo.full_name,
                    connection_id,
                )
            except GitHubPermissionError as exc:
                # Permission may be repo-specific; try another eligible PAT.
                last_error = exc
                logger.info(
                    "Unified analytics permission failure for %s via %s",
                    repo.full_name,
                    connection_id,
                )
            except GitHubRateLimitError as exc:
                rate_limited_connections.add(connection_id)
                last_error = exc
                logger.info(
                    "Unified analytics rate limit for %s via %s",
                    repo.full_name,
                    connection_id,
                )
            except AppError as exc:
                last_error = exc
                logger.info(
                    "Unified analytics failed for %s via %s: %s",
                    repo.full_name,
                    connection_id,
                    exc.message,
                )
            except Exception as exc:  # noqa: BLE001 — isolate unexpected failures
                last_error = AppError(str(exc) or exc.__class__.__name__)
                logger.exception(
                    "Unexpected unified analytics failure for %s", repo.full_name
                )
            finally:
                if client is not None:
                    await client.aclose()

        # Retry rate-limited connections only if no other option remained and they
        # were skipped earlier — already tried above when not in the set. Done.
        error = last_error
        return (
            UnifiedRepositoryAnalyticsResult(
                full_name=repo.full_name,
                owner_login=repo.owner_login,
                name=repo.name,
                status="failed",
                sample_complete=False,
                truncated=False,
                error_code=error.code if error else "unified_analytics_unavailable",
                error_message=(
                    error.message
                    if error
                    else "No eligible GitHub connection could analyse this repository."
                ),
            ),
            None,
        )

    def _aggregate(
        self,
        *,
        successful: list[PrWorkflowAnalyticsResponse],
        as_of: datetime,
        range_from: datetime,
        range_to: datetime,
        warnings: list[str],
    ) -> tuple[
        OpenPrAgeMetric,
        SizeMetric,
        CountMetric,
        DurationMetric,
        DurationMetric,
        ReviewActivityMetric,
        ReviewRequestWaitMetric | None,
        ReopenSummary | None,
        list[SupportingPullRequest],
        AnalyticsRequestLimits,
        TimelineEnrichmentStatus | None,
        bool,
    ]:
        responses = successful
        as_of = ensure_utc(as_of)

        # Deduplicate supporting PRs by (full_name, number).
        pr_by_key: dict[tuple[str, int], SupportingPullRequest] = {}
        for response in responses:
            for pr in response.pull_requests:
                full_name = pr.full_name or f"{response.owner}/{response.repo}"
                key = (full_name.lower(), pr.number)
                if key not in pr_by_key:
                    pr_by_key[key] = pr

        pull_requests = sorted(
            pr_by_key.values(),
            key=lambda item: (
                (item.full_name or "").lower(),
                item.number,
            ),
        )

        # Throughput — unique merged PRs in window from supporting rows + count fallback.
        throughput_keys: set[tuple[str, int]] = set()
        for pr in pull_requests:
            if pr.merged_at is None:
                continue
            merged_at = ensure_utc(pr.merged_at)
            if range_from <= merged_at < range_to:
                full_name = (pr.full_name or "").lower()
                throughput_keys.add((full_name, pr.number))
        # Also honour repos that reported throughput without supporting row coverage.
        throughput_count = len(throughput_keys)
        if throughput_count == 0:
            throughput_count = sum(
                int(item.throughput.count or 0)
                for item in responses
                if item.throughput.meta.available and item.throughput.count is not None
            )

        throughput_complete = all(
            item.throughput.meta.sample_complete for item in responses
        ) if responses else True
        throughput = CountMetric(
            count=throughput_count,
            meta=MetricMeta(
                sample_size=throughput_count,
                excluded_count=0,
                excluded_missing_data=0,
                basis="merged_at",
                unit="pull_requests",
                as_of=as_of,
                available=True,
                sample_complete=throughput_complete,
            ),
        )
        if not responses:
            throughput = CountMetric(
                count=0,
                meta=unavailable_meta(
                    as_of=as_of,
                    basis="merged_at",
                    unit="pull_requests",
                    reason="No repositories contributed analytics results.",
                ),
            )

        # Cycle time — pool qualifying observations (never average medians).
        cycle_values: list[float] = []
        cycle_primary = 0
        cycle_fallback = 0
        for pr in pull_requests:
            if pr.cycle_time_hours is None:
                continue
            if pr.merged_at is None:
                continue
            merged_at = ensure_utc(pr.merged_at)
            if not (range_from <= merged_at < range_to):
                continue
            cycle_values.append(float(pr.cycle_time_hours))
            if pr.cycle_time_fallback:
                cycle_fallback += 1
            else:
                cycle_primary += 1
        cycle_complete = all(
            item.cycle_time.meta.sample_complete for item in responses
        ) if responses else True
        if cycle_values:
            cycle_time = DurationMetric(
                median_hours=median_or_none(cycle_values),
                mean_hours=mean_or_none(cycle_values),
                primary_count=cycle_primary,
                fallback_count=cycle_fallback,
                meta=MetricMeta(
                    sample_size=len(cycle_values),
                    excluded_count=0,
                    excluded_missing_data=0,
                    basis="pooled_ready_for_review",
                    unit="hours",
                    as_of=as_of,
                    available=True,
                    sample_complete=cycle_complete,
                ),
            )
        else:
            cycle_time = DurationMetric(
                meta=unavailable_meta(
                    as_of=as_of,
                    basis="pooled_ready_for_review",
                    unit="hours",
                    reason="No qualifying cycle-time observations across selected repositories.",
                )
            )

        # Time to first review — pool observations.
        ttfr_values: list[float] = []
        ttfr_primary = 0
        ttfr_fallback = 0
        for pr in pull_requests:
            if pr.time_to_first_review_hours is None:
                continue
            ttfr_values.append(float(pr.time_to_first_review_hours))
            if pr.time_to_first_review_fallback:
                ttfr_fallback += 1
            else:
                ttfr_primary += 1
        ttfr_complete = all(
            item.time_to_first_review.meta.sample_complete for item in responses
        ) if responses else True
        if ttfr_values:
            time_to_first_review = DurationMetric(
                median_hours=median_or_none(ttfr_values),
                mean_hours=mean_or_none(ttfr_values),
                primary_count=ttfr_primary,
                fallback_count=ttfr_fallback,
                meta=MetricMeta(
                    sample_size=len(ttfr_values),
                    excluded_count=0,
                    excluded_missing_data=0,
                    basis="pooled_first_review",
                    unit="hours",
                    as_of=as_of,
                    available=True,
                    sample_complete=ttfr_complete,
                ),
            )
        else:
            time_to_first_review = DurationMetric(
                meta=unavailable_meta(
                    as_of=as_of,
                    basis="pooled_first_review",
                    unit="hours",
                    reason="No qualifying first-review observations across selected repositories.",
                )
            )

        # Open PR age — current snapshot from open supporting rows.
        open_ages: list[float] = []
        draft_count = 0
        ready_count = 0
        bucket_counts = {
            label: {"count": 0, "draft": 0, "ready": 0} for label, _, _ in _age_buckets()
        }
        for pr in pull_requests:
            if (pr.state or "").lower() != "open":
                continue
            if pr.open_age_hours is None:
                continue
            age = float(pr.open_age_hours)
            open_ages.append(age)
            is_draft = bool(pr.draft)
            if is_draft:
                draft_count += 1
            else:
                ready_count += 1
            for label, min_h, max_h in _age_buckets():
                if min_h is not None and age < min_h:
                    continue
                if max_h is not None and age >= max_h:
                    continue
                bucket_counts[label]["count"] += 1
                if is_draft:
                    bucket_counts[label]["draft"] += 1
                else:
                    bucket_counts[label]["ready"] += 1
                break
        open_complete = all(
            item.open_pr_age.meta.sample_complete for item in responses
        ) if responses else True
        buckets = [
            AgeBucket(
                label=label,
                min_hours=min_h,
                max_hours=max_h,
                count=bucket_counts[label]["count"],
                draft_count=bucket_counts[label]["draft"],
                ready_count=bucket_counts[label]["ready"],
            )
            for label, min_h, max_h in _age_buckets()
        ]
        open_pr_age = OpenPrAgeMetric(
            open_count=len(open_ages),
            draft_count=draft_count,
            ready_count=ready_count,
            median_age_hours=median_or_none(open_ages),
            buckets=buckets,
            meta=MetricMeta(
                sample_size=len(open_ages),
                excluded_count=0,
                excluded_missing_data=0,
                basis="open_at_as_of",
                unit="hours",
                as_of=as_of,
                available=True,
                sample_complete=open_complete,
                unavailable_reason=(
                    None
                    if open_ages or responses
                    else "No open pull requests were available."
                ),
            ),
        )
        # Attach mean via warnings note only — schema uses median_age_hours; mean
        # is communicated through sample when needed. Keep existing OpenPrAgeMetric.

        # PR size — pool detail observations.
        additions: list[float] = []
        deletions: list[float] = []
        changed_files: list[float] = []
        lines_touched: list[float] = []
        for pr in pull_requests:
            if pr.additions is not None:
                additions.append(float(pr.additions))
            if pr.deletions is not None:
                deletions.append(float(pr.deletions))
            if pr.changed_files is not None:
                changed_files.append(float(pr.changed_files))
            if pr.lines_touched is not None:
                lines_touched.append(float(pr.lines_touched))
            elif pr.additions is not None and pr.deletions is not None:
                lines_touched.append(float(pr.additions + pr.deletions))
        size_complete = all(
            item.pr_size.meta.sample_complete for item in responses
        ) if responses else True
        has_size = bool(additions or deletions or changed_files or lines_touched)
        pr_size = SizeMetric(
            average_additions=mean_or_none(additions),
            average_deletions=mean_or_none(deletions),
            average_changed_files=mean_or_none(changed_files),
            average_lines_touched=mean_or_none(lines_touched),
            meta=MetricMeta(
                sample_size=max(
                    len(additions),
                    len(deletions),
                    len(changed_files),
                    len(lines_touched),
                    0,
                ),
                excluded_count=0,
                excluded_missing_data=0,
                basis="pull_request_detail",
                unit="lines_and_files",
                as_of=as_of,
                available=has_size,
                sample_complete=size_complete,
                unavailable_reason=(
                    None
                    if has_size
                    else "No pull request size observations across selected repositories."
                ),
            ),
        )

        # Review activity — sum counts (repos are unique). Unique reviewers cannot
        # be summed safely across orgs; leave unavailable when multiple repos.
        submitted = sum(
            int(item.review_activity.submitted_review_count or 0)
            for item in responses
            if item.review_activity.meta.available
        )
        approved = sum(
            int(item.review_activity.approved_review_count or 0)
            for item in responses
            if item.review_activity.meta.available
        )
        changes = sum(
            int(item.review_activity.changes_requested_count or 0)
            for item in responses
            if item.review_activity.meta.available
        )
        review_complete = all(
            item.review_activity.meta.sample_complete for item in responses
        ) if responses else True
        if len(responses) <= 1:
            unique_reviewers = (
                responses[0].review_activity.unique_reviewer_count if responses else None
            )
        else:
            unique_reviewers = None
            warnings.append(
                "Unique reviewer counts are not combined across repositories to "
                "avoid incorrect totals when the same login appears in multiple "
                "organisations."
            )
        review_activity = ReviewActivityMetric(
            submitted_review_count=submitted if responses else None,
            approved_review_count=approved if responses else None,
            changes_requested_count=changes if responses else None,
            unique_reviewer_count=unique_reviewers,
            meta=MetricMeta(
                sample_size=submitted,
                excluded_count=0,
                excluded_missing_data=0,
                basis="submitted_reviews",
                unit="reviews",
                as_of=as_of,
                available=bool(responses),
                sample_complete=review_complete,
                unavailable_reason=(
                    None
                    if responses
                    else "No review activity across selected repositories."
                ),
            ),
        )

        # Review-request wait — pool per-PR wait medians as PR-level observations.
        wait_values: list[float] = []
        matched = 0
        unmatched = 0
        ambiguous = 0
        cancelled = 0
        wait_primary = 0
        wait_fallback = 0
        for pr in pull_requests:
            if pr.review_request_wait_median_hours is not None:
                wait_values.append(float(pr.review_request_wait_median_hours))
            if pr.matched_review_request_count:
                matched += int(pr.matched_review_request_count)
            if pr.unmatched_review_count:
                unmatched += int(pr.unmatched_review_count)
        for item in responses:
            if item.review_request_wait and item.review_request_wait.meta.available:
                wait_primary += item.review_request_wait.primary_count
                wait_fallback += item.review_request_wait.fallback_count
                ambiguous += item.review_request_wait.ambiguous_match_count
                cancelled += item.review_request_wait.cancelled_request_excluded_count
        wait_complete = all(
            (
                item.review_request_wait.meta.sample_complete
                if item.review_request_wait
                else True
            )
            for item in responses
        ) if responses else True
        if wait_values:
            review_request_wait = ReviewRequestWaitMetric(
                median_hours=median_or_none(wait_values),
                mean_hours=mean_or_none(wait_values),
                primary_count=wait_primary,
                fallback_count=wait_fallback,
                matched_request_count=matched,
                unmatched_review_count=unmatched,
                ambiguous_match_count=ambiguous,
                cancelled_request_excluded_count=cancelled,
                meta=MetricMeta(
                    sample_size=len(wait_values),
                    excluded_count=0,
                    excluded_missing_data=0,
                    basis="pooled_review_request_wait",
                    unit="hours",
                    as_of=as_of,
                    available=True,
                    sample_complete=wait_complete,
                ),
            )
        else:
            review_request_wait = ReviewRequestWaitMetric(
                meta=unavailable_meta(
                    as_of=as_of,
                    basis="pooled_review_request_wait",
                    unit="hours",
                    reason="No qualifying review-request wait observations across selected repositories.",
                )
            )

        # Reopen summary — sum aggregates (each PR belongs to one repo).
        prs_reopened = 0
        total_reopen_events = 0
        reopen_sample = 0
        reopen_excluded = 0
        reopen_notes: list[str] = []
        reopen_complete = True
        for item in responses:
            if not item.reopen_summary:
                continue
            summary = item.reopen_summary
            if not summary.available:
                reopen_excluded += summary.excluded_unavailable
                continue
            prs_reopened += summary.prs_reopened
            total_reopen_events += summary.total_reopen_events
            reopen_sample += summary.sample_size
            reopen_excluded += summary.excluded_unavailable
            reopen_complete = reopen_complete and summary.sample_complete
            reopen_notes.extend(summary.notes)
        reopen_summary = ReopenSummary(
            prs_reopened=prs_reopened,
            total_reopen_events=total_reopen_events,
            sample_size=reopen_sample,
            sample_complete=reopen_complete,
            excluded_unavailable=reopen_excluded,
            available=bool(responses),
            unavailable_reason=(
                None
                if responses
                else "No repositories contributed reopening analytics."
            ),
            notes=list(dict.fromkeys(reopen_notes)),
        )

        github_requests = sum(item.limits.github_requests_used for item in responses)
        truncated = any(item.limits.truncated for item in responses)
        truncation_notes: list[str] = []
        for item in responses:
            truncation_notes.extend(item.limits.truncation_notes)
        limits = AnalyticsRequestLimits(
            max_open_prs=self._settings.analytics_max_open_prs,
            max_closed_prs=self._settings.analytics_max_closed_prs,
            max_closed_pages=self._settings.analytics_max_closed_pages,
            max_detail_fetches=self._settings.analytics_max_detail_fetches,
            max_review_fetches=self._settings.analytics_max_review_fetches,
            max_timeline_prs=self._settings.analytics_max_timeline_prs,
            max_timeline_pages=self._settings.analytics_max_timeline_pages,
            github_requests_used=github_requests,
            truncated=truncated,
            truncation_notes=list(dict.fromkeys(truncation_notes)),
        )

        timeline = TimelineEnrichmentStatus(
            enabled=True,
            prs_attempted=sum(
                (item.timeline_enrichment.prs_attempted if item.timeline_enrichment else 0)
                for item in responses
            ),
            prs_succeeded=sum(
                (item.timeline_enrichment.prs_succeeded if item.timeline_enrichment else 0)
                for item in responses
            ),
            prs_failed=sum(
                (item.timeline_enrichment.prs_failed if item.timeline_enrichment else 0)
                for item in responses
            ),
            prs_with_events=sum(
                (
                    item.timeline_enrichment.prs_with_events
                    if item.timeline_enrichment
                    else 0
                )
                for item in responses
            ),
            prs_without_relevant_events=sum(
                (
                    item.timeline_enrichment.prs_without_relevant_events
                    if item.timeline_enrichment
                    else 0
                )
                for item in responses
            ),
            pages_fetched=sum(
                (item.timeline_enrichment.pages_fetched if item.timeline_enrichment else 0)
                for item in responses
            ),
            pages_capped=sum(
                (item.timeline_enrichment.pages_capped if item.timeline_enrichment else 0)
                for item in responses
            ),
            timeline_requests_used=sum(
                (
                    item.timeline_enrichment.timeline_requests_used
                    if item.timeline_enrichment
                    else 0
                )
                for item in responses
            ),
            complete=all(
                (item.timeline_enrichment.complete if item.timeline_enrichment else True)
                for item in responses
            )
            if responses
            else True,
            notes=list(
                dict.fromkeys(
                    note
                    for item in responses
                    if item.timeline_enrichment
                    for note in item.timeline_enrichment.notes
                )
            ),
        )

        sample_complete = all(
            (
                throughput.meta.sample_complete,
                cycle_time.meta.sample_complete,
                time_to_first_review.meta.sample_complete,
                open_pr_age.meta.sample_complete,
                pr_size.meta.sample_complete,
                review_activity.meta.sample_complete,
                review_request_wait.meta.sample_complete,
                reopen_summary.sample_complete,
                timeline.complete,
            )
        )

        return (
            open_pr_age,
            pr_size,
            throughput,
            cycle_time,
            time_to_first_review,
            review_activity,
            review_request_wait,
            reopen_summary,
            pull_requests,
            limits,
            timeline,
            sample_complete,
        )

    async def get_unified_pr_workflow_analytics(
        self,
        *,
        from_raw: str | None = None,
        to_raw: str | None = None,
        organisation: str | None = None,
        repository: str | None = None,
    ) -> UnifiedPrWorkflowAnalyticsResponse:
        as_of = datetime.now(timezone.utc)
        range_from, range_to = resolve_date_range(from_raw, to_raw, now=as_of)
        warnings: list[str] = []

        catalogue = await self._catalogue.resolve_catalogue_for_analytics()
        warnings.extend(catalogue.warnings)
        if catalogue.truncated or not catalogue.discovery_complete:
            warnings.append(
                "Repository catalogue discovery is incomplete; unified analytics "
                "may omit repositories."
            )

        selected = self._filter_repositories(
            catalogue.repositories,
            organisation=organisation,
            repository=repository,
        )
        # Empty filter matches return a successful empty payload (never HTTP 422).

        permanently_failed: set[str] = set()
        rate_limited: set[str] = set()
        stop_event = asyncio.Event()
        semaphore = asyncio.Semaphore(self._max_concurrency)
        repo_results: list[UnifiedRepositoryAnalyticsResult | None] = [None] * len(
            selected
        )
        analytics_by_index: list[PrWorkflowAnalyticsResponse | None] = [None] * len(
            selected
        )
        peak_concurrency = 0
        active = 0
        lock = asyncio.Lock()

        async def _run(index: int, repo: CatalogueRepository) -> None:
            nonlocal peak_concurrency, active
            if stop_event.is_set():
                repo_results[index] = UnifiedRepositoryAnalyticsResult(
                    full_name=repo.full_name,
                    owner_login=repo.owner_login,
                    name=repo.name,
                    status="failed",
                    sample_complete=False,
                    error_code="github_rate_limit",
                    error_message=(
                        "Skipped because unified analytics fan-out stopped after "
                        "GitHub rate limits exhausted eligible connections."
                    ),
                )
                return

            async with semaphore:
                async with lock:
                    active += 1
                    peak_concurrency = max(peak_concurrency, active)
                try:
                    result, response = await self._analyse_repository_with_failover(
                        repo,
                        from_raw=from_raw,
                        to_raw=to_raw,
                        as_of=as_of,
                        permanently_failed_connections=permanently_failed,
                        rate_limited_connections=rate_limited,
                    )
                    repo_results[index] = result
                    analytics_by_index[index] = response
                    # Stop remaining work only when every known connection is rate-limited
                    # and this repo could not succeed.
                    if (
                        result.status == "failed"
                        and result.error_code == "github_rate_limit"
                        and rate_limited
                    ):
                        connections = {
                            connection_id
                            for item in selected
                            for connection_id in item.accessible_via
                        }
                        if connections and connections.issubset(rate_limited):
                            stop_event.set()
                finally:
                    async with lock:
                        active -= 1

        if selected:
            await asyncio.gather(
                *(_run(index, repo) for index, repo in enumerate(selected))
            )
        else:
            warnings.append(
                _empty_repository_filter_warning(
                    organisation=organisation,
                    repository=repository,
                    catalogue_discovery_complete=catalogue.discovery_complete,
                    catalogue_truncated=catalogue.truncated,
                    scope_label="analytics",
                )
            )

        finalized_results = [
            item
            if item is not None
            else UnifiedRepositoryAnalyticsResult(
                full_name="unknown",
                owner_login="",
                name="",
                status="failed",
                sample_complete=False,
                error_code="unified_analytics_internal_error",
                error_message="Repository analytics task did not produce a result.",
            )
            for item in repo_results
        ]

        successful_responses = [
            response
            for response in analytics_by_index
            if response is not None
        ]
        successful_count = sum(
            1 for item in finalized_results if item.status in {"success", "partial"}
        )
        failed_count = sum(1 for item in finalized_results if item.status == "failed")

        (
            open_pr_age,
            pr_size,
            throughput,
            cycle_time,
            time_to_first_review,
            review_activity,
            review_request_wait,
            reopen_summary,
            pull_requests,
            limits,
            timeline,
            sample_complete,
        ) = self._aggregate(
            successful=successful_responses,
            as_of=as_of,
            range_from=range_from,
            range_to=range_to,
            warnings=warnings,
        )

        for item in finalized_results:
            warnings.extend(item.warnings)
            if item.status == "failed" and item.error_message:
                warnings.append(f"{item.full_name}: {item.error_message}")

        partial = failed_count > 0 or not sample_complete or any(
            item.status == "partial" for item in finalized_results
        )
        if partial:
            warnings.append(
                "Unified analytics results are partial; not all selected repositories "
                "contributed complete data."
            )
        if peak_concurrency:
            warnings.append(
                f"Repository fan-out used up to {peak_concurrency} concurrent "
                f"operation(s) (cap {self._max_concurrency})."
            )

        from app.services.analytics_sqlite_cutover import (
            MIXED_SOURCE_WARNING,
            uses_sqlite_for_repository,
        )

        any_sqlite = any(
            uses_sqlite_for_repository(self._settings, item.owner_login, item.name)
            for item in finalized_results
            if item.owner_login and item.name
        )
        any_live = any(
            not uses_sqlite_for_repository(self._settings, item.owner_login, item.name)
            for item in finalized_results
            if item.owner_login and item.name
        )
        if any_sqlite and any_live:
            warnings.append(MIXED_SOURCE_WARNING)
            freshness = "mixed"
        elif any_sqlite:
            freshness = "sqlite"
        else:
            freshness = "live_github"

        # Deduplicate warnings while preserving order.
        warnings = list(dict.fromkeys(warning for warning in warnings if warning))

        if not selected and not successful_responses:
            # Empty scope — still return a coherent unavailable payload.
            pass

        return UnifiedPrWorkflowAnalyticsResponse(
            scope=UnifiedAnalyticsScope(
                organisation=(organisation or "").strip() or None,
                repository=(repository or "").strip() or None,
                selected_repository_count=len(selected),
                successful_repository_count=successful_count,
                failed_repository_count=failed_count,
                catalogue_repository_count=catalogue.total_repositories,
                catalogue_discovery_complete=catalogue.discovery_complete,
                catalogue_truncated=catalogue.truncated,
            ),
            range_from=range_from,
            range_to=range_to,
            as_of=as_of,
            data_freshness=freshness,
            open_pr_age=open_pr_age,
            pr_size=pr_size,
            throughput=throughput,
            cycle_time=cycle_time,
            time_to_first_review=time_to_first_review,
            review_activity=review_activity,
            review_request_wait=review_request_wait,
            reopen_summary=reopen_summary,
            pull_requests=pull_requests,
            repository_results=finalized_results,
            limits=limits,
            timeline_enrichment=timeline,
            partial=partial,
            sample_complete=sample_complete and failed_count == 0,
            warnings=warnings,
        )
