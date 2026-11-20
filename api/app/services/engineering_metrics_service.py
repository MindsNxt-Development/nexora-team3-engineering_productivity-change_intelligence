"""Module 3 Phase 3b/3c — Production DF, Lead Time, Failure Rate, Recovery Time.

Uses Phase 3a deployment events + GitHub compare API for Lead Time (flag off).
Phase 7.2–7.3: when ``analytics_read_from_sqlite`` is enabled (default false),
DF / failure rate / recovery / Lead Time read SQLite with no live GitHub fallback
for those metrics.
Failure/recovery metrics are operational proxies — not incident-based DORA CFR/MTTR.
"""

from __future__ import annotations

import logging
import statistics
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import GitHubPermissionError, NotFoundError
from app.db.models.commit_snapshots import CommitSnapshot
from app.schemas.deployments import DeploymentRequestLimits, NormalizedDeploymentEvent
from app.schemas.engineering_metrics import (
    CodeChurnMetric,
    ComponentDeploymentCounts,
    ComponentFailureRateStats,
    DeploymentFrequencyMetric,
    DeploymentRecoveryTimeMetric,
    EngineeringMetricsLimits,
    EngineeringMetricsResponse,
    FileRevisitRateMetric,
    LeadTimeCommitSample,
    LeadTimeDeploymentSample,
    LeadTimeForChangesMetric,
    ProductionDeploymentFailureRateMetric,
    RecoveryMatchSample,
)
from app.services.analytics_service import ensure_utc, hours_between, resolve_date_range
from app.services.analytics_sqlite_deployment_adapter import (
    sqlite_query_to_deployment_collection,
)
from app.services.churn_revisit_service import ChurnRevisitService
from app.services.deployment_service import (
    DeploymentCollectionResult,
    DeploymentService,
    deployment_effective_at,
    deployment_timestamp_info,
    event_sort_key,
    parse_github_datetime,
)

if TYPE_CHECKING:
    from app.db.models import Repository
    from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class LeadTimeCompareResult:
    """Internal compare-result abstraction for live or SQLite-backed Lead Time.

    Consumed by ``_compute_lead_time`` without changing duration eligibility math.
    """

    commits: list[dict[str, Any]] = field(default_factory=list)
    total_commits: int | None = None
    ahead_by: int | None = None
    not_found: bool = False
    failed: bool = False
    failure_name: str | None = None
    membership_unknown: bool = False
    source: str = "github"


def snapshot_to_compare_commit_payload(row: CommitSnapshot) -> dict[str, Any]:
    """Project a persisted snapshot into the compare-commit shape LT helpers expect."""
    parent_count = row.parent_count
    if parent_count is None:
        parent_count = 2 if row.is_merge_commit else 1
    parents = [{"sha": f"parent-{index}"} for index in range(max(parent_count, 0))]
    author_iso = (
        ensure_utc(row.author_date).isoformat().replace("+00:00", "Z")
        if row.author_date is not None
        else None
    )
    committer_iso = (
        ensure_utc(row.committer_date).isoformat().replace("+00:00", "Z")
        if row.committer_date is not None
        else None
    )
    return {
        "sha": row.sha,
        "commit": {
            "message": row.message_subject,
            "author": {"date": author_iso} if author_iso else {},
            "committer": {"date": committer_iso} if committer_iso else {},
        },
        "parents": parents,
    }


def _is_merge_commit(raw: dict[str, Any]) -> bool:
    parents = raw.get("parents")
    return isinstance(parents, list) and len(parents) > 1


def _commit_timestamp(raw: dict[str, Any]) -> datetime | None:
    # Prefer author date (when the change was authored), then committer date.
    commit = raw.get("commit") if isinstance(raw.get("commit"), dict) else {}
    author = commit.get("author") if isinstance(commit.get("author"), dict) else {}
    committer = commit.get("committer") if isinstance(commit.get("committer"), dict) else {}
    return (
        parse_github_datetime(author.get("date"))
        or parse_github_datetime(committer.get("date"))
        or parse_github_datetime(raw.get("author", {}).get("date") if isinstance(raw.get("author"), dict) else None)
    )


def _commit_message(raw: dict[str, Any]) -> str | None:
    commit = raw.get("commit") if isinstance(raw.get("commit"), dict) else {}
    message = commit.get("message")
    if message is None:
        return None
    text = str(message).strip()
    return text or None


def _short_sha(sha: str | None) -> str:
    if not sha:
        return ""
    return sha[:7]


def _in_reporting_window(
    event: NormalizedDeploymentEvent,
    range_from: datetime,
    range_to: datetime,
) -> bool:
    stamp = deployment_effective_at(event)
    if stamp is None:
        return False
    return range_from <= stamp < range_to


def _is_unclassifiable_production_event(event: NormalizedDeploymentEvent) -> bool:
    """True when a production success/failure has no usable effective timestamp.

    Does not invent reporting-window membership. Fallback timestamps
    (updated_at / run_started_at / created_at) are classifiable.
    """
    if event.environment != "production":
        return False
    if event.status not in ("success", "failure"):
        return False
    return deployment_timestamp_info(event).source == "missing"


def _timestamp_fallback_warnings(
    events: list[NormalizedDeploymentEvent],
) -> list[str]:
    warnings: list[str] = []
    for event in events:
        info = deployment_timestamp_info(event)
        if info.is_fallback and info.source != "missing":
            warnings.append(
                f"Deployment {event.deployment_id} uses fallback timestamp "
                f"source={info.source} (not exact completed_at)."
            )
    return warnings


def _unclassifiable_warning(count: int) -> str:
    return (
        f"{count} production success/failure deployment(s) lack a usable effective "
        "timestamp after completed_at/updated_at/run_started_at/created_at and cannot "
        "be assigned to the reporting window; deployment metric samples are incomplete."
    )


def _previous_success(
    current: NormalizedDeploymentEvent,
    history_oldest_first: list[NormalizedDeploymentEvent],
) -> NormalizedDeploymentEvent | None:
    """Find the prior successful production deploy for the same component."""
    current_at = deployment_effective_at(current)
    best: NormalizedDeploymentEvent | None = None
    best_at: datetime | None = None
    for candidate in history_oldest_first:
        if candidate.run_id == current.run_id:
            continue
        if candidate.component != current.component:
            continue
        if candidate.environment != "production" or candidate.status != "success":
            continue
        candidate_at = deployment_effective_at(candidate)
        if candidate_at is None:
            continue
        if current_at is not None and candidate_at >= current_at:
            continue
        if best_at is None or candidate_at > best_at:
            best = candidate
            best_at = candidate_at
    return best


class EngineeringMetricsService:
    def __init__(
        self,
        github_client: GitHubClient,
        settings: Settings,
        deployment_service: DeploymentService | None = None,
        sqlite_provider: AnalyticsSqliteDataProvider | None = None,
    ) -> None:
        self._github = github_client
        self._settings = settings
        self._deployments = deployment_service or DeploymentService(github_client, settings)
        self._sqlite_provider = sqlite_provider
        self._churn_revisit = ChurnRevisitService(
            github_client,
            settings,
            sqlite_provider=sqlite_provider,
        )
        self._requests_used = 0
        self._compares_used = 0
        self._pr_lookups_used = 0
        self._churn_requests_used = 0

    def _sqlite_analytics_enabled(
        self, owner: str | None = None, repo: str | None = None
    ) -> bool:
        """Phase 7.2–7.8 — SQLite when flag on and repository is in cutover scope."""
        from app.services.analytics_sqlite_cutover import uses_sqlite_for_repository

        if owner is None or repo is None:
            return bool(self._settings.analytics_read_from_sqlite)
        return uses_sqlite_for_repository(self._settings, owner, repo)

    def _sqlite_dora_ops_enabled(
        self, owner: str | None = None, repo: str | None = None
    ) -> bool:
        """Backward-compatible alias for SQLite analytics mode."""
        return self._sqlite_analytics_enabled(owner, repo)

    def _ensure_sqlite_provider(self) -> AnalyticsSqliteDataProvider:
        if self._sqlite_provider is None:
            from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider

            self._sqlite_provider = AnalyticsSqliteDataProvider(self._settings)
        return self._sqlite_provider

    def _collect_sqlite_dora_ops_deployments(
        self,
        owner: str,
        repo: str,
        *,
        fetch_from: datetime,
        fetch_to: datetime,
    ) -> DeploymentCollectionResult:
        """Load production deployment events from SQLite only (no GitHub fallback)."""
        query = self._ensure_sqlite_provider().collect_normalized_deployments(
            owner=owner,
            repo=repo,
            range_from=fetch_from,
            range_to=fetch_to,
            environment="production",
            component=None,
            status=None,
        )
        return sqlite_query_to_deployment_collection(query, environment="production")

    async def get_engineering_metrics(
        self,
        owner: str,
        repo: str,
        *,
        from_raw: str | None = None,
        to_raw: str | None = None,
    ) -> EngineeringMetricsResponse:
        self._requests_used = 0
        self._compares_used = 0
        self._pr_lookups_used = 0
        self._churn_requests_used = 0
        self._compare_ms = 0.0
        self._commit_pr_lookup_ms = 0.0

        total_started = time.perf_counter()
        as_of = datetime.now(timezone.utc)
        range_from, range_to = resolve_date_range(from_raw, to_raw, now=as_of)
        owner_clean = owner.strip()
        repo_clean = repo.strip()
        full_name = f"{owner_clean}/{repo_clean}"
        lookback_days = self._settings.metrics_baseline_lookback_days
        lookahead_days = self._settings.metrics_recovery_lookahead_days
        fetch_from = range_from - timedelta(days=lookback_days)
        fetch_to = range_to + timedelta(days=lookahead_days)

        warnings: list[str] = []
        use_sqlite = self._sqlite_analytics_enabled(owner_clean, repo_clean)

        # P1: fetch production workflows only for DORA/proxies, with explicit lookback
        # (LT baselines) and lookahead (recovery). Development history remains on
        # GET .../deployments and must not consume this request budget.
        #
        # Phase 7.3/7.8: when this repository is selected for SQLite analytics,
        # DF / failure rate / recovery / Lead Time share one SQLite deployment
        # collection. No live GitHub fallback for those metrics.
        deploy_started = time.perf_counter()
        if use_sqlite:
            dora_ops_collection = self._collect_sqlite_dora_ops_deployments(
                owner_clean,
                repo_clean,
                fetch_from=fetch_from,
                fetch_to=fetch_to,
            )
            lt_collection = dora_ops_collection
            collection = dora_ops_collection
            warnings.append(
                "Phase 7.3: Deployment Frequency, Failure Rate, Recovery, and Lead "
                "Time use SQLite-persisted data (analytics_read_from_sqlite=true)."
            )
            self._requests_used = 0
        else:
            collection = await self._deployments.collect_deployment_events(
                owner_clean,
                repo_clean,
                fetch_from=fetch_from,
                fetch_to=fetch_to,
                environment="production",
                component=None,
                status=None,
                verify_repository=True,
                reset_request_counter=True,
            )
            dora_ops_collection = collection
            lt_collection = collection
            self._requests_used = collection.requests_used

        deployment_collection_ms = (time.perf_counter() - deploy_started) * 1000.0
        warnings.append(
            f"Production deployment fetch window: lookback={lookback_days}d, "
            f"lookahead={lookahead_days}d (development workflows excluded from this request)."
        )

        # Truncation / request accounting: SQLite path contributes 0 GitHub deploy requests.
        ops_truncated = dora_ops_collection.truncated
        limits = EngineeringMetricsLimits(
            baseline_lookback_days=lookback_days,
            max_compares_per_request=self._settings.metrics_max_compares_per_request,
            max_supporting_commits=self._settings.metrics_max_supporting_commits,
            max_commit_pr_lookups=self._settings.metrics_max_commit_pr_lookups,
            recovery_lookahead_days=lookahead_days,
            revisit_window_days=self._settings.metrics_revisit_window_days,
            churn_max_prs=self._settings.metrics_churn_max_prs,
            revisit_max_file_prs=self._settings.metrics_revisit_max_file_prs,
            github_requests_used=self._requests_used,
            compares_used=0,
            churn_requests_used=0,
            truncated=ops_truncated,
            truncation_notes=list(dora_ops_collection.truncation_notes),
            deployment_collection_ms=deployment_collection_ms,
            deployment_requests=self._requests_used,
        )
        deploy_limits = DeploymentRequestLimits(
            max_pages_per_workflow=self._settings.deployments_max_pages_per_workflow,
            max_runs_per_workflow=(
                self._settings.deployments_max_pages_per_workflow
                * self._settings.deployments_github_per_page
            ),
            github_per_page=self._settings.deployments_github_per_page,
            github_requests_used=self._requests_used,
            truncated=ops_truncated,
            truncation_notes=list(limits.truncation_notes),
        )

        # Permission errors only arise on the live GitHub path.
        if (
            not use_sqlite
            and collection.configured
            and collection.permission_error is not None
            and collection.completeness.workflows_succeeded == 0
        ):
            raise collection.permission_error

        # Churn/revisit apply to any accessible repo (not only ICP deploy-configured).
        churn_result = await self._churn_revisit.compute(
            owner_clean,
            repo_clean,
            range_from=range_from,
            range_to=range_to,
        )
        self._churn_requests_used = churn_result.requests_used
        self._requests_used += churn_result.requests_used
        limits.churn_requests_used = self._churn_requests_used
        limits.github_requests_used = self._requests_used
        limits.churn_discovery_ms = churn_result.discovery_ms
        limits.pr_detail_ms = churn_result.pr_detail_ms
        limits.pr_files_ms = churn_result.pr_files_ms
        limits.closed_pr_list_requests = churn_result.closed_pr_list_requests
        limits.pr_detail_requests = churn_result.pr_detail_requests
        limits.pr_file_requests = churn_result.pr_file_requests
        limits.max_observed_file_concurrency = (
            churn_result.max_observed_file_concurrency
        )
        limits.max_observed_detail_concurrency = (
            churn_result.max_observed_detail_concurrency
        )
        if churn_result.truncated:
            limits.truncated = True
            limits.truncation_notes.extend(churn_result.truncation_notes)

        # Churn/revisit apply to any accessible repo (not only deploy-configured).
        dora_ops_configured = dora_ops_collection.configured
        lt_configured = lt_collection.configured
        response_configured = dora_ops_configured or lt_configured

        if not dora_ops_configured and not lt_configured:
            unavailable_failure = ProductionDeploymentFailureRateMetric(
                available=False,
                value=None,
                reason=dora_ops_collection.configuration_message,
                sample_complete=False,
                warnings=list(dora_ops_collection.warnings),
            )
            unavailable_recovery = DeploymentRecoveryTimeMetric(
                available=False,
                value=None,
                median=None,
                mean=None,
                reason=dora_ops_collection.configuration_message,
                sample_complete=False,
                warnings=list(dora_ops_collection.warnings),
            )
            self._finalize_limits_diagnostics(limits, total_started=total_started)
            return EngineeringMetricsResponse(
                owner=owner_clean,
                repo=repo_clean,
                repository_full_name=full_name,
                configured=False,
                configuration_message=dora_ops_collection.configuration_message,
                range_from=range_from,
                range_to=range_to,
                as_of=as_of,
                data_freshness=(
                    "sqlite" if use_sqlite else "live_github_actions"
                ),
                deployment_frequency=DeploymentFrequencyMetric(
                    available=False,
                    value=None,
                    period_from=range_from,
                    period_to=range_to,
                    reason=dora_ops_collection.configuration_message,
                    sample_complete=False,
                    warnings=list(dora_ops_collection.warnings),
                ),
                lead_time_for_changes=LeadTimeForChangesMetric(
                    available=False,
                    value=None,
                    median=None,
                    mean=None,
                    reason=dora_ops_collection.configuration_message,
                    sample_complete=False,
                    warnings=list(dora_ops_collection.warnings),
                ),
                production_deployment_failure_rate=unavailable_failure,
                deployment_recovery_time=unavailable_recovery,
                change_failure_rate=unavailable_failure,
                failed_deployment_recovery_time=unavailable_recovery,
                code_churn=churn_result.code_churn,
                file_revisit_rate=churn_result.file_revisit_rate,
                production_deployments=[],
                deployment_limits=deploy_limits,
                deployment_completeness=dora_ops_collection.completeness,
                limits=limits,
                warnings=list(dora_ops_collection.warnings) + list(churn_result.warnings),
            )

        # Repository-level warnings only (metric-specific warnings stay on each metric).
        for note in dora_ops_collection.warnings:
            if note not in warnings:
                warnings.append(note)
        for note in churn_result.truncation_notes:
            lowered = note.lower()
            if "file" in lowered or "revisit" in lowered or "lookback" in lowered:
                continue
            if "churn" in lowered or "size" in lowered or "additions" in lowered:
                continue
            if note not in warnings:
                warnings.append(note)

        def _split_prod_events(
            source: DeploymentCollectionResult,
        ) -> tuple[
            list[NormalizedDeploymentEvent],
            list[NormalizedDeploymentEvent],
            list[NormalizedDeploymentEvent],
            list[NormalizedDeploymentEvent],
            list[NormalizedDeploymentEvent],
            bool,
            bool,
            int,
        ]:
            successes = [
                e
                for e in source.events
                if e.environment == "production" and e.status == "success"
            ]
            successes.sort(
                key=lambda e: (
                    deployment_effective_at(e)
                    or datetime.min.replace(tzinfo=timezone.utc),
                    e.run_id,
                )
            )
            failures = [
                e
                for e in source.events
                if e.environment == "production" and e.status == "failure"
            ]
            failures.sort(
                key=lambda e: (
                    deployment_effective_at(e)
                    or datetime.min.replace(tzinfo=timezone.utc),
                    e.run_id,
                )
            )
            in_window = [
                e for e in successes if _in_reporting_window(e, range_from, range_to)
            ]
            failures_window = [
                e for e in failures if _in_reporting_window(e, range_from, range_to)
            ]
            retrieval_ok = (
                source.completeness.production_sample_complete
                and source.retrieval_succeeded
            )
            unclassifiable = [
                e for e in source.events if _is_unclassifiable_production_event(e)
            ]
            unclassifiable_n = len(unclassifiable)
            class_ok = unclassifiable_n == 0
            source.completeness.unclassifiable_production_events = unclassifiable_n
            source.completeness.timestamp_classification_complete = class_ok
            return (
                successes,
                failures,
                in_window,
                failures_window,
                unclassifiable,
                retrieval_ok,
                class_ok,
                unclassifiable_n,
            )

        (
            ops_success_all,
            _ops_failure_all,
            ops_in_window,
            ops_failures_in_window,
            ops_unclassifiable,
            ops_retrieval_complete,
            ops_classification_complete,
            ops_unclassifiable_count,
        ) = _split_prod_events(dora_ops_collection)

        (
            lt_success_all,
            _lt_failure_all,
            lt_in_window,
            _lt_failures_in_window,
            _lt_unclassifiable,
            lt_retrieval_complete,
            lt_classification_complete,
            lt_unclassifiable_count,
        ) = _split_prod_events(lt_collection)

        prod_in_window_display = sorted(ops_in_window, key=event_sort_key)

        if not ops_retrieval_complete:
            warnings.append(
                "Production deployment history used for metrics may be incomplete "
                "(production pagination, missing workflows, retrieval errors, or "
                "incomplete SQLite sync)."
            )

        if dora_ops_configured:
            df = self._compute_deployment_frequency(
                prod_in_window=ops_in_window,
                range_from=range_from,
                range_to=range_to,
                retrieval_complete=ops_retrieval_complete,
                classification_complete=ops_classification_complete,
                unclassifiable_count=ops_unclassifiable_count,
            )
            failure_rate = self._compute_failure_rate(
                successes_in_window=ops_in_window,
                failures_in_window=ops_failures_in_window,
                retrieval_complete=ops_retrieval_complete,
                classification_complete=ops_classification_complete,
                unclassifiable_count=ops_unclassifiable_count,
            )
            recovery = self._compute_recovery_time(
                failures_in_window=ops_failures_in_window,
                prod_success_all=ops_success_all,
                unclassifiable_events=ops_unclassifiable,
                retrieval_complete=ops_retrieval_complete,
                classification_complete=ops_classification_complete,
                unclassifiable_count=ops_unclassifiable_count,
            )
        else:
            reason = dora_ops_collection.configuration_message
            df = DeploymentFrequencyMetric(
                available=False,
                value=None,
                period_from=range_from,
                period_to=range_to,
                reason=reason,
                sample_complete=False,
                warnings=list(dora_ops_collection.warnings),
            )
            failure_rate = ProductionDeploymentFailureRateMetric(
                available=False,
                value=None,
                reason=reason,
                sample_complete=False,
                warnings=list(dora_ops_collection.warnings),
            )
            recovery = DeploymentRecoveryTimeMetric(
                available=False,
                value=None,
                median=None,
                mean=None,
                reason=reason,
                sample_complete=False,
                warnings=list(dora_ops_collection.warnings),
            )

        # Lead Time: SQLite compare + deployments when flag on; live otherwise.
        if lt_configured:
            lt = await self._compute_lead_time(
                owner=owner_clean,
                repo=repo_clean,
                prod_in_window=lt_in_window,
                prod_success_all=lt_success_all,
                retrieval_complete=lt_retrieval_complete,
                classification_complete=lt_classification_complete,
                unclassifiable_count=lt_unclassifiable_count,
                use_sqlite=use_sqlite,
            )
        else:
            lt = LeadTimeForChangesMetric(
                available=False,
                value=None,
                median=None,
                mean=None,
                reason=lt_collection.configuration_message,
                sample_complete=False,
                warnings=list(lt_collection.warnings),
            )

        limits.github_requests_used = self._requests_used
        limits.compares_used = self._compares_used
        limits.compare_ms = self._compare_ms
        limits.commit_pr_lookup_ms = self._commit_pr_lookup_ms
        limits.compare_requests = self._compares_used
        limits.commit_pr_lookup_requests = self._pr_lookups_used
        if lt.sample_complete is False and any(
            "truncated" in w.lower() or "incomplete" in w.lower() for w in lt.warnings
        ):
            limits.truncated = True

        limits.churn_requests_used = self._churn_requests_used
        self._finalize_limits_diagnostics(limits, total_started=total_started)
        return EngineeringMetricsResponse(
            owner=owner_clean,
            repo=repo_clean,
            repository_full_name=full_name,
            configured=response_configured,
            configuration_message=(
                None
                if response_configured
                else dora_ops_collection.configuration_message
            ),
            range_from=range_from,
            range_to=range_to,
            as_of=as_of,
            data_freshness=("sqlite" if use_sqlite else "live_github_actions"),
            deployment_frequency=df,
            lead_time_for_changes=lt,
            production_deployment_failure_rate=failure_rate,
            deployment_recovery_time=recovery,
            change_failure_rate=failure_rate,
            failed_deployment_recovery_time=recovery,
            code_churn=churn_result.code_churn,
            file_revisit_rate=churn_result.file_revisit_rate,
            production_deployments=prod_in_window_display,
            deployment_limits=deploy_limits,
            deployment_completeness=dora_ops_collection.completeness,
            limits=limits,
            warnings=warnings,
        )

    def _finalize_limits_diagnostics(
        self,
        limits: EngineeringMetricsLimits,
        *,
        total_started: float,
    ) -> None:
        limits.total_duration_ms = (time.perf_counter() - total_started) * 1000.0
        limits.transient_retries = int(
            getattr(self._github, "transient_retries", 0) or 0
        )
        # Single aggregate log line — no tokens, headers, or payloads.
        logger.info(
            "engineering_metrics_timing total_ms=%.1f deploy_ms=%.1f "
            "churn_discovery_ms=%.1f pr_detail_ms=%.1f pr_files_ms=%.1f "
            "compare_ms=%.1f lookup_ms=%.1f github_requests=%s "
            "deploy_reqs=%s detail_reqs=%s file_reqs=%s compares=%s "
            "lookups=%s retries=%s max_detail_concurrency=%s "
            "max_file_concurrency=%s",
            limits.total_duration_ms or 0.0,
            limits.deployment_collection_ms or 0.0,
            limits.churn_discovery_ms or 0.0,
            limits.pr_detail_ms or 0.0,
            limits.pr_files_ms or 0.0,
            limits.compare_ms or 0.0,
            limits.commit_pr_lookup_ms or 0.0,
            limits.github_requests_used,
            limits.deployment_requests,
            limits.pr_detail_requests,
            limits.pr_file_requests,
            limits.compare_requests,
            limits.commit_pr_lookup_requests,
            limits.transient_retries,
            limits.max_observed_detail_concurrency,
            limits.max_observed_file_concurrency,
        )

    def _compute_deployment_frequency(
        self,
        *,
        prod_in_window: list[NormalizedDeploymentEvent],
        range_from: datetime,
        range_to: datetime,
        retrieval_complete: bool,
        classification_complete: bool,
        unclassifiable_count: int,
    ) -> DeploymentFrequencyMetric:
        period_days = max(
            (ensure_utc(range_to) - ensure_utc(range_from)).total_seconds() / 86400.0,
            0.0,
        )
        frontend = sum(1 for e in prod_in_window if e.component == "frontend")
        backend = sum(1 for e in prod_in_window if e.component == "backend")
        total = frontend + backend
        by_component = ComponentDeploymentCounts(
            frontend=frontend,
            backend=backend,
            total=total,
        )
        deployment_ids = [e.deployment_id for e in prod_in_window]
        df_warnings: list[str] = _timestamp_fallback_warnings(prod_in_window)
        if unclassifiable_count > 0:
            df_warnings.append(_unclassifiable_warning(unclassifiable_count))

        if not retrieval_complete:
            df_warnings.append(
                "Deployment Frequency is unavailable because production deployment "
                "history retrieval was incomplete."
            )
            return DeploymentFrequencyMetric(
                available=False,
                value=None,
                unit="deployments",
                basis="github_actions_production_success_runs",
                period_from=range_from,
                period_to=range_to,
                period_days=period_days,
                frequency_per_day=None,
                by_component=by_component,
                deployment_ids=deployment_ids,
                warnings=df_warnings,
                sample_complete=False,
                reason=(
                    "Cannot report a complete Deployment Frequency while production "
                    "Actions deployment history is incomplete."
                ),
            )

        frequency_per_day = (total / period_days) if period_days > 0 else None
        return DeploymentFrequencyMetric(
            available=True,
            value=float(total),
            unit="deployments",
            basis="github_actions_production_success_runs",
            period_from=range_from,
            period_to=range_to,
            period_days=period_days,
            frequency_per_day=frequency_per_day,
            by_component=by_component,
            deployment_ids=deployment_ids,
            warnings=df_warnings,
            sample_complete=classification_complete,
            reason=(
                None
                if classification_complete
                else (
                    "One or more retrieved production deployments lack a usable "
                    "effective timestamp and cannot be classified into the reporting window."
                )
            ),
        )

    def _resolve_sqlite_compare(
        self,
        *,
        repository: Repository,
        previous_sha: str,
        head_sha: str,
        component: str,
    ) -> LeadTimeCompareResult:
        """Build a compare result from durable cursor membership + commit snapshots."""
        provider = self._ensure_sqlite_provider()
        outcome = provider.get_compare_pair_outcome(
            repository,
            previous_sha=previous_sha,
            head_sha=head_sha,
            component=component,
        )
        if outcome is None:
            return LeadTimeCompareResult(
                membership_unknown=True,
                failed=True,
                failure_name="MissingComparePair",
                source="sqlite",
            )
        if not outcome.membership_known:
            return LeadTimeCompareResult(
                membership_unknown=True,
                failed=True,
                failure_name="UnknownCompareMembership",
                source="sqlite",
            )
        if outcome.status == "identical_sha":
            return LeadTimeCompareResult(
                commits=[],
                total_commits=0,
                ahead_by=0,
                source="sqlite",
            )
        if outcome.status in {"pending", "failed"}:
            return LeadTimeCompareResult(
                failed=True,
                failure_name=f"CompareStatus:{outcome.status}",
                source="sqlite",
            )

        snapshots = provider.list_commit_snapshots(
            repository.id,
            shas=outcome.commit_shas,
        )
        by_sha = {row.sha: row for row in snapshots}
        missing = [sha for sha in outcome.commit_shas if sha not in by_sha]
        commits = [
            snapshot_to_compare_commit_payload(by_sha[sha])
            for sha in outcome.commit_shas
            if sha in by_sha
        ]
        reported = outcome.commits_total_reported
        if missing:
            # Declared membership without rows → incomplete (never empty-complete).
            reported = max(reported or 0, len(outcome.commit_shas), len(commits) + 1)
        elif outcome.status == "truncated" and reported is None:
            reported = max(len(commits) + 1, outcome.commits_returned or 0)
        return LeadTimeCompareResult(
            commits=commits,
            total_commits=reported,
            ahead_by=reported,
            source="sqlite",
        )

    async def _fetch_lead_time_compare(
        self,
        *,
        owner: str,
        repo: str,
        previous_sha: str,
        head_sha: str,
        component: str,
        use_sqlite: bool,
        sqlite_repository: Repository | None,
    ) -> LeadTimeCompareResult:
        if use_sqlite:
            if sqlite_repository is None:
                return LeadTimeCompareResult(
                    membership_unknown=True,
                    failed=True,
                    failure_name="MissingRepository",
                    source="sqlite",
                )
            return self._resolve_sqlite_compare(
                repository=sqlite_repository,
                previous_sha=previous_sha,
                head_sha=head_sha,
                component=component,
            )
        try:
            comparison = await self._github.compare_commits(
                owner,
                repo,
                previous_sha,
                head_sha,
            )
        except NotFoundError:
            return LeadTimeCompareResult(not_found=True, source="github")
        except GitHubPermissionError:
            raise
        except Exception as exc:  # noqa: BLE001
            return LeadTimeCompareResult(
                failed=True,
                failure_name=exc.__class__.__name__,
                source="github",
            )
        commits_raw = comparison.get("commits")
        if not isinstance(commits_raw, list):
            commits_raw = []
        total_reported = comparison.get("total_commits")
        ahead_by = comparison.get("ahead_by")
        try:
            total_int = int(total_reported) if total_reported is not None else None
        except (TypeError, ValueError):
            total_int = None
        try:
            ahead_int = int(ahead_by) if ahead_by is not None else None
        except (TypeError, ValueError):
            ahead_int = None
        return LeadTimeCompareResult(
            commits=[c for c in commits_raw if isinstance(c, dict)],
            total_commits=total_int,
            ahead_by=ahead_int,
            source="github",
        )

    async def _compute_lead_time(
        self,
        *,
        owner: str,
        repo: str,
        prod_in_window: list[NormalizedDeploymentEvent],
        prod_success_all: list[NormalizedDeploymentEvent],
        retrieval_complete: bool,
        classification_complete: bool,
        unclassifiable_count: int,
        use_sqlite: bool = False,
    ) -> LeadTimeForChangesMetric:
        warnings: list[str] = _timestamp_fallback_warnings(prod_in_window)
        if unclassifiable_count > 0:
            warnings.append(_unclassifiable_warning(unclassifiable_count))
        lead_hours: list[float] = []
        supporting_commits: list[LeadTimeCommitSample] = []
        supporting_deployments: list[LeadTimeDeploymentSample] = []
        deployments_with_baseline = 0
        deployments_without_baseline = 0
        comparison_incomplete = False
        compares_budget = self._settings.metrics_max_compares_per_request
        max_supporting = self._settings.metrics_max_supporting_commits

        sqlite_repository: Repository | None = None
        pr_by_sha: dict[str, list[int]] | None = None
        if use_sqlite:
            provider = self._ensure_sqlite_provider()
            sqlite_repository = provider.get_repository_by_full_name(f"{owner}/{repo}")
            if sqlite_repository is not None:
                pr_by_sha = defaultdict(list)
                for link in provider.list_commit_pull_requests(sqlite_repository.id):
                    pr_by_sha[link.sha].append(int(link.pr_number))

        # Evaluate oldest→newest so baselines are stable within the window.
        ordered = sorted(
            prod_in_window,
            key=lambda e: (
                deployment_effective_at(e) or datetime.min.replace(tzinfo=timezone.utc),
                e.run_id,
            ),
        )

        if not retrieval_complete:
            return LeadTimeForChangesMetric(
                available=False,
                value=None,
                median=None,
                mean=None,
                unit="hours",
                basis="commit_authored_at_to_production_deploy",
                sample_count=0,
                warnings=warnings
                + [
                    "Lead Time is unavailable because production deployment history "
                    "retrieval was incomplete."
                ],
                sample_complete=False,
                reason=(
                    "Lead Time is unavailable because production deployment history "
                    "retrieval was incomplete."
                ),
                deployments_evaluated=len(ordered),
                deployments_with_baseline=0,
                deployments_without_baseline=0,
                supporting_commits=[],
                supporting_deployments=[],
                qualifying_lead_hours=[],
            )

        for deploy in ordered:
            deployed_at = deployment_effective_at(deploy)
            previous = _previous_success(deploy, prod_success_all)
            sample = LeadTimeDeploymentSample(
                deployment_id=deploy.deployment_id,
                component=deploy.component,
                head_sha=deploy.head_sha,
                previous_sha=previous.head_sha if previous else None,
                deployed_at=deployed_at,
                baseline_available=previous is not None and bool(previous.head_sha),
                comparison_complete=False,
            )

            if previous is None or not previous.head_sha or not deploy.head_sha:
                deployments_without_baseline += 1
                sample.warnings.append(
                    "No previous successful production deployment baseline available "
                    "for this component within the lookback window."
                )
                warnings.append(
                    f"Lead time skipped for {deploy.deployment_id}: no prior production baseline."
                )
                supporting_deployments.append(sample)
                continue

            deployments_with_baseline += 1

            if previous.head_sha == deploy.head_sha:
                sample.comparison_complete = True
                sample.commits_returned = 0
                sample.commits_total_reported = 0
                sample.warnings.append(
                    "Identical SHA redeployed; no newly introduced commits."
                )
                supporting_deployments.append(sample)
                continue

            if self._compares_used >= compares_budget:
                comparison_incomplete = True
                sample.warnings.append(
                    "Commit comparison skipped due to per-request compare budget."
                )
                warnings.append(
                    "Lead time sample incomplete: compare budget exhausted."
                )
                supporting_deployments.append(sample)
                continue

            self._compares_used += 1
            if not use_sqlite:
                self._requests_used += 1
            compare_started = time.perf_counter()
            try:
                compare = await self._fetch_lead_time_compare(
                    owner=owner,
                    repo=repo,
                    previous_sha=previous.head_sha,
                    head_sha=deploy.head_sha,
                    component=deploy.component,
                    use_sqlite=use_sqlite,
                    sqlite_repository=sqlite_repository,
                )
            finally:
                self._compare_ms += (time.perf_counter() - compare_started) * 1000.0

            if compare.not_found:
                comparison_incomplete = True
                sample.warnings.append("Commit comparison unavailable (not found).")
                warnings.append(
                    f"Compare unavailable for {deploy.deployment_id}."
                )
                supporting_deployments.append(sample)
                continue
            if compare.membership_unknown:
                comparison_incomplete = True
                sample.warnings.append(
                    "Persisted compare-pair membership is missing or unknown; "
                    "re-sync lead-time commits before treating this sample as complete."
                )
                warnings.append(
                    f"Compare membership unknown for {deploy.deployment_id}."
                )
                supporting_deployments.append(sample)
                continue
            if compare.failed:
                comparison_incomplete = True
                sample.warnings.append(
                    f"Commit comparison failed ({compare.failure_name or 'error'})."
                )
                warnings.append(
                    f"Compare failed for {deploy.deployment_id}."
                )
                logger.info(
                    "Commit compare failed deployment_id=%s error=%s source=%s",
                    deploy.deployment_id,
                    compare.failure_name,
                    compare.source,
                )
                supporting_deployments.append(sample)
                continue

            commits_raw = compare.commits
            reported_total = (
                compare.total_commits
                if compare.total_commits is not None
                else compare.ahead_by
            )
            truncated = (
                reported_total is not None and reported_total > len(commits_raw)
            ) or len(commits_raw) >= 250
            sample.commits_returned = len(commits_raw)
            sample.commits_total_reported = reported_total
            sample.comparison_complete = not truncated
            if truncated:
                comparison_incomplete = True
                sample.warnings.append(
                    "GitHub compare result was truncated; lead-time sample is incomplete."
                    if not use_sqlite
                    else "Persisted compare result was truncated or incomplete; "
                    "lead-time sample is incomplete."
                )
                warnings.append(
                    f"Truncated commit comparison for {deploy.deployment_id}."
                )

            seen_shas: set[str] = set()
            eligible = 0
            excluded = 0

            for raw in commits_raw:
                sha = str(raw.get("sha") or "").strip()
                if not sha or sha in seen_shas:
                    continue
                seen_shas.add(sha)

                is_merge = _is_merge_commit(raw)
                committed_at = _commit_timestamp(raw)
                message = _commit_message(raw)
                pr_numbers: list[int] = []

                commit_sample = LeadTimeCommitSample(
                    sha=sha,
                    short_sha=_short_sha(sha),
                    committed_at=committed_at,
                    message=message.splitlines()[0] if message else None,
                    is_merge_commit=is_merge,
                    deployment_id=deploy.deployment_id,
                    associated_pr_numbers=pr_numbers,
                )

                if committed_at is None:
                    excluded += 1
                    commit_sample.excluded = True
                    commit_sample.exclusion_reason = "Missing commit timestamp."
                    warnings.append(
                        f"Commit {sha[:7]} excluded: missing timestamp."
                    )
                elif deployed_at is None:
                    excluded += 1
                    commit_sample.excluded = True
                    commit_sample.exclusion_reason = "Missing deployment completion timestamp."
                else:
                    hours = hours_between(committed_at, deployed_at)
                    if hours < 0:
                        excluded += 1
                        commit_sample.excluded = True
                        commit_sample.exclusion_reason = (
                            "Negative lead time (commit after deployment); excluded."
                        )
                        warnings.append(
                            f"Negative lead time for commit {sha[:7]} on "
                            f"{deploy.deployment_id}; excluded."
                        )
                    else:
                        commit_sample.lead_time_hours = hours
                        lead_hours.append(hours)
                        eligible += 1
                        # Bounded PR association for supporting context only.
                        if (
                            self._pr_lookups_used
                            < self._settings.metrics_max_commit_pr_lookups
                        ):
                            self._pr_lookups_used += 1
                            if use_sqlite:
                                commit_sample.associated_pr_numbers = list(
                                    (pr_by_sha or {}).get(sha, [])
                                )[:5]
                            else:
                                try:
                                    self._requests_used += 1
                                    lookup_started = time.perf_counter()
                                    pulls, _ = await self._github.list_commit_pull_requests(
                                        owner,
                                        repo,
                                        sha,
                                        page=1,
                                        per_page=5,
                                    )
                                    self._commit_pr_lookup_ms += (
                                        time.perf_counter() - lookup_started
                                    ) * 1000.0
                                    for pull in pulls:
                                        try:
                                            number = int(pull.get("number"))
                                        except (TypeError, ValueError):
                                            continue
                                        pr_numbers.append(number)
                                    commit_sample.associated_pr_numbers = pr_numbers
                                except Exception:  # noqa: BLE001 — PR context is optional
                                    pass

                if len(supporting_commits) < max_supporting:
                    supporting_commits.append(commit_sample)

            sample.eligible_commit_count = eligible
            sample.excluded_commit_count = excluded
            supporting_deployments.append(sample)

        sample_complete = (
            retrieval_complete
            and classification_complete
            and not comparison_incomplete
            and deployments_without_baseline == 0
        ) or (
            retrieval_complete
            and classification_complete
            and not comparison_incomplete
            and len(ordered) == 0
        )

        if deployments_without_baseline > 0:
            warnings.append(
                "One or more production deployments lacked a prior successful baseline; "
                "those deployments contributed no lead-time samples."
            )
            sample_complete = False

        if not classification_complete:
            sample_complete = False

        if not lead_hours:
            reason = (
                "No eligible commit-to-production lead times in the reporting period."
            )
            if deployments_without_baseline and not prod_in_window:
                reason = "No successful production deployments in the reporting period."
            elif deployments_without_baseline:
                reason = (
                    "No eligible lead times: baselines missing or no newly introduced "
                    "commits with valid timestamps."
                )
            return LeadTimeForChangesMetric(
                available=False,
                value=None,
                median=None,
                mean=None,
                unit="hours",
                basis="commit_authored_at_to_production_deploy",
                sample_count=0,
                warnings=warnings,
                sample_complete=sample_complete and not comparison_incomplete,
                reason=reason,
                deployments_evaluated=len(ordered),
                deployments_with_baseline=deployments_with_baseline,
                deployments_without_baseline=deployments_without_baseline,
                supporting_commits=supporting_commits,
                supporting_deployments=supporting_deployments,
                qualifying_lead_hours=[],
            )

        median = float(statistics.median(lead_hours))
        mean = float(statistics.fmean(lead_hours))
        available = True
        reason = None
        if comparison_incomplete or not sample_complete:
            # Still report measured values but mark incomplete.
            warnings.append(
                "Lead Time values are based on a partial sample; treat as incomplete."
            )
            sample_complete = False

        return LeadTimeForChangesMetric(
            available=available,
            value=median,
            median=median,
            mean=mean,
            unit="hours",
            basis="commit_authored_at_to_production_deploy",
            sample_count=len(lead_hours),
            warnings=warnings,
            sample_complete=sample_complete,
            reason=reason,
            deployments_evaluated=len(ordered),
            deployments_with_baseline=deployments_with_baseline,
            deployments_without_baseline=deployments_without_baseline,
            supporting_commits=supporting_commits,
            supporting_deployments=supporting_deployments,
            qualifying_lead_hours=list(lead_hours),
        )

    def _component_failure_stats(
        self,
        *,
        successes: list[NormalizedDeploymentEvent],
        failures: list[NormalizedDeploymentEvent],
        retrieval_complete: bool,
        classification_complete: bool,
    ) -> ComponentFailureRateStats:
        success_n = len(successes)
        failed_n = len(failures)
        completed = success_n + failed_n
        if not retrieval_complete:
            return ComponentFailureRateStats(
                available=False,
                value=None,
                failed_deployments=failed_n,
                successful_deployments=success_n,
                completed_deployments=completed,
                sample_complete=False,
                reason="Incomplete deployment history.",
            )
        if completed == 0:
            return ComponentFailureRateStats(
                available=False,
                value=None,
                failed_deployments=0,
                successful_deployments=0,
                completed_deployments=0,
                sample_complete=classification_complete,
                reason=(
                    "No completed production success/failure deployments in the "
                    "reporting period for this component."
                ),
            )
        rate = (failed_n / completed) * 100.0
        return ComponentFailureRateStats(
            available=True,
            value=rate,
            failed_deployments=failed_n,
            successful_deployments=success_n,
            completed_deployments=completed,
            sample_complete=classification_complete,
            reason=None,
        )

    def _compute_failure_rate(
        self,
        *,
        successes_in_window: list[NormalizedDeploymentEvent],
        failures_in_window: list[NormalizedDeploymentEvent],
        retrieval_complete: bool,
        classification_complete: bool,
        unclassifiable_count: int,
    ) -> ProductionDeploymentFailureRateMetric:
        warnings: list[str] = [
            "Operational proxy only — not incident-based DORA Change Failure Rate."
        ]
        warnings.extend(
            _timestamp_fallback_warnings([*successes_in_window, *failures_in_window])
        )
        if unclassifiable_count > 0:
            warnings.append(_unclassifiable_warning(unclassifiable_count))

        by_component: dict[str, ComponentFailureRateStats] = {}
        for component in ("frontend", "backend"):
            by_component[component] = self._component_failure_stats(
                successes=[e for e in successes_in_window if e.component == component],
                failures=[e for e in failures_in_window if e.component == component],
                retrieval_complete=retrieval_complete,
                classification_complete=classification_complete,
            )

        success_n = len(successes_in_window)
        failed_n = len(failures_in_window)
        completed = success_n + failed_n
        failed_ids = [e.deployment_id for e in failures_in_window]
        success_ids = [e.deployment_id for e in successes_in_window]

        if not retrieval_complete:
            return ProductionDeploymentFailureRateMetric(
                available=False,
                value=None,
                failed_deployments=failed_n,
                successful_deployments=success_n,
                completed_deployments=completed,
                by_component=by_component,
                failed_deployment_ids=failed_ids,
                successful_deployment_ids=success_ids,
                warnings=warnings
                + [
                    "Failure rate unavailable because production deployment history "
                    "is incomplete."
                ],
                sample_complete=False,
                reason=(
                    "Cannot report Production Deployment Failure Rate while production "
                    "Actions deployment history is incomplete."
                ),
            )

        if completed == 0:
            return ProductionDeploymentFailureRateMetric(
                available=False,
                value=None,
                failed_deployments=0,
                successful_deployments=0,
                completed_deployments=0,
                by_component=by_component,
                failed_deployment_ids=[],
                successful_deployment_ids=[],
                warnings=warnings,
                sample_complete=classification_complete,
                reason=(
                    "No completed production success/failure deployment runs in the "
                    "reporting period."
                    if classification_complete
                    else (
                        "No classifiable production success/failure deployments in the "
                        "reporting window; unclassifiable retrieved events prevent a "
                        "complete sample."
                    )
                ),
            )

        rate = (failed_n / completed) * 100.0
        return ProductionDeploymentFailureRateMetric(
            available=True,
            value=rate,
            failed_deployments=failed_n,
            successful_deployments=success_n,
            completed_deployments=completed,
            by_component=by_component,
            failed_deployment_ids=failed_ids,
            successful_deployment_ids=success_ids,
            warnings=warnings,
            sample_complete=classification_complete,
            reason=(
                None
                if classification_complete
                else (
                    "One or more retrieved production deployments lack a usable "
                    "effective timestamp and cannot be classified into the reporting window."
                )
            ),
        )

    def _next_success_after(
        self,
        failure: NormalizedDeploymentEvent,
        successes_oldest_first: list[NormalizedDeploymentEvent],
    ) -> NormalizedDeploymentEvent | None:
        failure_info = deployment_timestamp_info(failure)
        failure_at = failure_info.value
        if failure_at is None:
            return None
        for candidate in successes_oldest_first:
            if candidate.component != failure.component:
                continue
            if candidate.environment != "production" or candidate.status != "success":
                continue
            if candidate.run_id == failure.run_id:
                continue
            candidate_info = deployment_timestamp_info(candidate)
            candidate_at = candidate_info.value
            if candidate_at is None:
                continue
            # Strictly after the failure (same timestamp: use run_id as tie-break).
            if candidate_at > failure_at or (
                candidate_at == failure_at and candidate.run_id > failure.run_id
            ):
                return candidate
        return None

    def _compute_recovery_time(
        self,
        *,
        failures_in_window: list[NormalizedDeploymentEvent],
        prod_success_all: list[NormalizedDeploymentEvent],
        unclassifiable_events: list[NormalizedDeploymentEvent],
        retrieval_complete: bool,
        classification_complete: bool,
        unclassifiable_count: int,
    ) -> DeploymentRecoveryTimeMetric:
        warnings: list[str] = [
            "Operational proxy only — a later successful deploy does not prove incident recovery."
        ]
        matches: list[RecoveryMatchSample] = []
        recovery_hours: list[float] = []
        matched_n = 0
        unmatched_n = 0
        by_component: dict[str, dict[str, int]] = {
            "frontend": {"matched": 0, "unmatched": 0, "failures": 0},
            "backend": {"matched": 0, "unmatched": 0, "failures": 0},
        }
        success_usage: dict[str, int] = defaultdict(int)

        if unclassifiable_count > 0:
            warnings.append(_unclassifiable_warning(unclassifiable_count))

        if not retrieval_complete:
            return DeploymentRecoveryTimeMetric(
                available=False,
                value=None,
                median=None,
                mean=None,
                sample_count=0,
                matched_failures=0,
                unmatched_failures=len(failures_in_window),
                by_component=by_component,
                matches=[],
                warnings=warnings
                + [
                    "Recovery time unavailable because production deployment history "
                    "is incomplete."
                ],
                sample_complete=False,
                reason=(
                    "Cannot report Deployment Recovery Time while production Actions "
                    "deployment history is incomplete."
                ),
            )

        # Surface unclassifiable production failures as unmatched (not window-assigned).
        # They are not given fabricated recovery durations.
        for event in unclassifiable_events:
            if event.status != "failure":
                continue
            unmatched_n += 1
            by_component[event.component]["failures"] += 1
            by_component[event.component]["unmatched"] += 1
            matches.append(
                RecoveryMatchSample(
                    failure_deployment_id=event.deployment_id,
                    component=event.component,
                    failed_at=None,
                    failure_timestamp_source="missing",
                    matched=False,
                    unmatched_reason=(
                        "Failure lacks a usable effective timestamp and cannot be "
                        "classified into the reporting window or matched for recovery."
                    ),
                    warnings=["Failure excluded: missing timestamp."],
                )
            )
            warnings.append(
                f"Failure {event.deployment_id} unmatched: missing timestamp."
            )

        ordered_failures = sorted(
            failures_in_window,
            key=lambda e: (
                deployment_effective_at(e) or datetime.min.replace(tzinfo=timezone.utc),
                e.run_id,
            ),
        )

        for failure in ordered_failures:
            by_component[failure.component]["failures"] += 1
            failure_info = deployment_timestamp_info(failure)
            sample_warnings: list[str] = []
            if failure_info.source == "missing":
                unmatched_n += 1
                by_component[failure.component]["unmatched"] += 1
                matches.append(
                    RecoveryMatchSample(
                        failure_deployment_id=failure.deployment_id,
                        component=failure.component,
                        failed_at=None,
                        failure_timestamp_source="missing",
                        matched=False,
                        unmatched_reason="Missing failure completion timestamp.",
                        warnings=["Failure excluded: missing timestamp."],
                    )
                )
                warnings.append(
                    f"Failure {failure.deployment_id} unmatched: missing timestamp."
                )
                continue

            if failure_info.is_fallback:
                sample_warnings.append(
                    f"Failure timestamp uses fallback source={failure_info.source} "
                    "(not exact completed_at)."
                )
                warnings.append(
                    f"Deployment {failure.deployment_id} uses fallback timestamp "
                    f"source={failure_info.source} (not exact completed_at)."
                )

            recovery = self._next_success_after(failure, prod_success_all)
            if recovery is None:
                unmatched_n += 1
                by_component[failure.component]["unmatched"] += 1
                matches.append(
                    RecoveryMatchSample(
                        failure_deployment_id=failure.deployment_id,
                        component=failure.component,
                        failed_at=failure_info.value,
                        failure_timestamp_source=failure_info.source,
                        matched=False,
                        unmatched_reason=(
                            "No subsequent successful production deployment found "
                            "for this component within the lookback/lookahead window."
                        ),
                        warnings=sample_warnings,
                    )
                )
                continue

            recovery_info = deployment_timestamp_info(recovery)
            if recovery_info.value is None or failure_info.value is None:
                unmatched_n += 1
                by_component[failure.component]["unmatched"] += 1
                matches.append(
                    RecoveryMatchSample(
                        failure_deployment_id=failure.deployment_id,
                        recovery_deployment_id=recovery.deployment_id,
                        component=failure.component,
                        failed_at=failure_info.value,
                        failure_timestamp_source=failure_info.source,
                        recovery_timestamp_source=recovery_info.source,
                        matched=False,
                        unmatched_reason="Missing recovery or failure timestamp.",
                        warnings=sample_warnings,
                    )
                )
                continue

            if recovery_info.is_fallback:
                sample_warnings.append(
                    f"Recovery timestamp uses fallback source={recovery_info.source} "
                    "(not exact completed_at)."
                )
                warnings.append(
                    f"Deployment {recovery.deployment_id} uses fallback timestamp "
                    f"source={recovery_info.source} (not exact completed_at)."
                )

            hours = hours_between(failure_info.value, recovery_info.value)
            if hours < 0:
                unmatched_n += 1
                by_component[failure.component]["unmatched"] += 1
                sample_warnings.append(
                    "Negative recovery duration; pair excluded."
                )
                warnings.append(
                    f"Negative recovery duration for failure {failure.deployment_id}; excluded."
                )
                matches.append(
                    RecoveryMatchSample(
                        failure_deployment_id=failure.deployment_id,
                        recovery_deployment_id=recovery.deployment_id,
                        component=failure.component,
                        failed_at=failure_info.value,
                        recovered_at=recovery_info.value,
                        failure_timestamp_source=failure_info.source,
                        recovery_timestamp_source=recovery_info.source,
                        recovery_hours=None,
                        matched=False,
                        unmatched_reason="Negative recovery duration.",
                        warnings=sample_warnings,
                    )
                )
                continue

            success_usage[recovery.deployment_id] += 1
            shared = success_usage[recovery.deployment_id] > 1
            if shared:
                sample_warnings.append(
                    "Multiple failures share this recovery success; not independent "
                    "incident proof."
                )
                warnings.append(
                    f"Recovery success {recovery.deployment_id} is shared by multiple "
                    "failures (next-success forward match)."
                )

            matched_n += 1
            by_component[failure.component]["matched"] += 1
            recovery_hours.append(hours)
            matches.append(
                RecoveryMatchSample(
                    failure_deployment_id=failure.deployment_id,
                    recovery_deployment_id=recovery.deployment_id,
                    component=failure.component,
                    failed_at=failure_info.value,
                    recovered_at=recovery_info.value,
                    failure_timestamp_source=failure_info.source,
                    recovery_timestamp_source=recovery_info.source,
                    recovery_hours=hours,
                    matched=True,
                    shared_recovery_success=shared or success_usage[recovery.deployment_id] > 1,
                    warnings=sample_warnings,
                )
            )

        # Mark all matches that share a recovery success (including the first once count>1).
        shared_ids = {sid for sid, count in success_usage.items() if count > 1}
        if shared_ids:
            for sample in matches:
                if (
                    sample.matched
                    and sample.recovery_deployment_id in shared_ids
                    and not sample.shared_recovery_success
                ):
                    sample.shared_recovery_success = True
                    sample.warnings.append(
                        "Multiple failures share this recovery success; not independent "
                        "incident proof."
                    )

        # Complete only when retrieval+classification are complete and every known
        # failure (window + unclassifiable) was matched.
        sample_complete = (
            unmatched_n == 0
            and retrieval_complete
            and classification_complete
        )

        if not recovery_hours:
            reason = (
                "No matched failure→success recovery pairs in the reporting period."
                if failures_in_window or any(
                    e.status == "failure" for e in unclassifiable_events
                )
                else "No failed production deployments in the reporting period."
            )
            return DeploymentRecoveryTimeMetric(
                available=False,
                value=None,
                median=None,
                mean=None,
                sample_count=0,
                matched_failures=matched_n,
                unmatched_failures=unmatched_n,
                by_component=by_component,
                matches=matches,
                warnings=warnings,
                sample_complete=sample_complete,
                reason=reason,
            )

        median = float(statistics.median(recovery_hours))
        mean = float(statistics.fmean(recovery_hours))
        return DeploymentRecoveryTimeMetric(
            available=True,
            value=median,
            median=median,
            mean=mean,
            sample_count=len(recovery_hours),
            matched_failures=matched_n,
            unmatched_failures=unmatched_n,
            by_component=by_component,
            matches=matches,
            warnings=warnings,
            sample_complete=sample_complete,
            reason=(
                None
                if sample_complete
                else (
                    "Recovery sample is incomplete due to unmatched and/or "
                    "unclassifiable production deployment events."
                )
            ),
        )
