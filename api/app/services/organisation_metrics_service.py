"""Organisation-level Engineering Metrics aggregation (Module 3 Phase 2).

Reuses repository-level EngineeringMetricsService formulas. Deployment
configuration comes from the verified workflow registry (Phase 4), including
ICP seeds. Live-fetch only — no engineering persistence.
"""

from __future__ import annotations

import asyncio
import logging
import statistics
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.deployment_workflows import (
    DeploymentComponent,
    DeploymentEnvironment,
    is_repository_configured as icp_is_repository_configured,
)
from app.services.dora_workflow_config import (
    is_repository_configured as registry_is_repository_configured,
)
from app.services.workflow_registry_store import WorkflowRegistryStoreProtocol
from app.core.exceptions import AppError, GitHubRateLimitError
from app.schemas.deployments import (
    DeploymentCompleteness,
    DeploymentRequestLimits,
    NormalizedDeploymentEvent,
)

if TYPE_CHECKING:
    from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider
from app.schemas.engineering_metrics import (
    CodeChurnMetric,
    CodeChurnPrSample,
    ComponentDeploymentCounts,
    ComponentFailureRateStats,
    DeploymentFrequencyMetric,
    DeploymentRecoveryTimeMetric,
    EngineeringMetricsLimits,
    EngineeringMetricsResponse,
    FileRevisitRateMetric,
    FileRevisitSample,
    LeadTimeCommitSample,
    LeadTimeForChangesMetric,
    ProductionDeploymentFailureRateMetric,
    RecoveryMatchSample,
)
from app.schemas.organisation_metrics import (
    OrganisationDeploymentHistoryResponse,
    OrganisationDeploymentRepoResult,
    OrganisationEngineeringMetricsResponse,
    OrganisationMetricsScope,
    OrganisationRepositoryMetricResult,
)
from app.schemas.repository import (
    OrganisationRepositoryDiscovery,
    RepositoryExclusionCounts,
    RepositorySummary,
)
from app.services.analytics_service import ensure_utc, resolve_date_range
from app.services.analytics_sqlite_deployment_adapter import (
    sqlite_query_to_deployment_collection,
)
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.deployment_service import DeploymentService, event_sort_key
from app.services.engineering_metrics_service import EngineeringMetricsService
from app.services.repository_service import RepositoryService
from app.utils.pagination import clamp_per_page, normalize_page

logger = logging.getLogger(__name__)

# Bounded fan-out across repositories (shared request-scoped GitHub client).
_ORG_REPO_CONCURRENCY = 3


def _empty_limits(*, truncated: bool = False) -> EngineeringMetricsLimits:
    return EngineeringMetricsLimits(
        baseline_lookback_days=0,
        max_compares_per_request=0,
        max_supporting_commits=0,
        max_commit_pr_lookups=0,
        github_requests_used=0,
        truncated=truncated,
    )


def _unavailable_df(
    *,
    range_from: datetime,
    range_to: datetime,
    reason: str,
    warnings: list[str] | None = None,
) -> DeploymentFrequencyMetric:
    period_days = max(
        (ensure_utc(range_to) - ensure_utc(range_from)).total_seconds() / 86400.0,
        0.0,
    )
    return DeploymentFrequencyMetric(
        available=False,
        value=None,
        period_from=range_from,
        period_to=range_to,
        period_days=period_days,
        frequency_per_day=None,
        sample_complete=False,
        reason=reason,
        warnings=list(warnings or []),
    )


def _unavailable_lt(*, reason: str, warnings: list[str] | None = None) -> LeadTimeForChangesMetric:
    return LeadTimeForChangesMetric(
        available=False,
        value=None,
        median=None,
        mean=None,
        sample_count=0,
        sample_complete=False,
        reason=reason,
        warnings=list(warnings or []),
    )


def _unavailable_fr(
    *, reason: str, warnings: list[str] | None = None
) -> ProductionDeploymentFailureRateMetric:
    return ProductionDeploymentFailureRateMetric(
        available=False,
        value=None,
        sample_complete=False,
        reason=reason,
        warnings=list(warnings or []),
    )


def _unavailable_rt(
    *, reason: str, warnings: list[str] | None = None
) -> DeploymentRecoveryTimeMetric:
    return DeploymentRecoveryTimeMetric(
        available=False,
        value=None,
        median=None,
        mean=None,
        sample_complete=False,
        reason=reason,
        warnings=list(warnings or []),
    )


def _unavailable_churn(
    *, reason: str, warnings: list[str] | None = None
) -> CodeChurnMetric:
    return CodeChurnMetric(
        available=False,
        value=None,
        total_churn=None,
        sample_complete=False,
        reason=reason,
        warnings=list(warnings or []),
    )


def _unavailable_revisit(
    *,
    reason: str,
    warnings: list[str] | None = None,
    revisit_window_days: int = 30,
    unique_files_touched: int = 0,
    unique_files_revisited: int = 0,
    files: list[FileRevisitSample] | None = None,
) -> FileRevisitRateMetric:
    return FileRevisitRateMetric(
        available=False,
        value=None,
        unique_files_touched=unique_files_touched,
        unique_files_revisited=unique_files_revisited,
        revisit_window_days=revisit_window_days,
        sample_complete=False,
        reason=reason,
        warnings=list(warnings or []),
        files=list(files or []),
    )


class OrganisationMetricsService:
    def __init__(
        self,
        github_client: GitHubClient,
        settings: Settings,
        *,
        repository_service: RepositoryService | None = None,
        engineering_metrics_service: EngineeringMetricsService | None = None,
        deployment_service: DeploymentService | None = None,
        registry_store: WorkflowRegistryStoreProtocol | None = None,
        sqlite_provider: AnalyticsSqliteDataProvider | None = None,
        max_concurrency: int = _ORG_REPO_CONCURRENCY,
    ) -> None:
        self._github = github_client
        self._settings = settings
        self._registry_store = registry_store
        self._repositories = repository_service or RepositoryService(github_client)
        self._deployments = deployment_service or DeploymentService(
            github_client, settings, registry_store=registry_store
        )
        self._sqlite_provider = sqlite_provider
        self._catalogue_persistence = CataloguePersistenceService()
        if engineering_metrics_service is not None:
            self._metrics = engineering_metrics_service
        else:
            from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider

            provider = sqlite_provider or AnalyticsSqliteDataProvider(
                settings, self._registry_store
            )
            self._sqlite_provider = provider
            self._metrics = EngineeringMetricsService(
                github_client,
                settings,
                self._deployments,
                sqlite_provider=provider,
            )
        self._max_concurrency = max(1, min(int(max_concurrency), 3))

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

            self._sqlite_provider = AnalyticsSqliteDataProvider(
                self._settings, self._registry_store
            )
        return self._sqlite_provider

    def _is_repository_configured(self, owner: str, repo: str) -> bool:
        if self._registry_store is not None:
            try:
                return registry_is_repository_configured(self._registry_store, owner, repo)
            except Exception:  # noqa: BLE001
                logger.exception(
                    "Registry configuration check failed; falling back to ICP allowlist"
                )
        return icp_is_repository_configured(owner, repo)

    def _discover_organisation_repositories_from_sqlite(
        self,
        *,
        exclude_archived: bool = True,
        exclude_forks: bool = True,
        exclude_disabled: bool = True,
    ) -> OrganisationRepositoryDiscovery:
        """Scope organisation repos from the persisted SQLite catalogue (no GitHub).

        Inclusion mirrors live defaults (exclude archived/fork/disabled) and
        organisation membership via ``owner_login`` or catalogue organisation links.
        Empty successful loads are complete; database failures are incomplete.
        """
        organisation = (self._github.organisation or "").strip()
        if not organisation:
            return OrganisationRepositoryDiscovery(
                organisation="",
                discovery_complete=False,
                truncated=True,
                truncation_notes=[
                    "No connected organisation is available for repository discovery."
                ],
                warnings=[
                    "Organisation repository discovery could not start because no "
                    "organisation is bound to the GitHub client."
                ],
            )

        try:
            from app.db.session import get_session_factory

            session_factory = get_session_factory()
        except RuntimeError:
            return OrganisationRepositoryDiscovery(
                organisation=organisation,
                discovery_complete=False,
                truncated=True,
                truncation_notes=[
                    "SQLite catalogue unavailable for organisation discovery."
                ],
                warnings=[
                    "SQLite catalogue unavailable; analytics_read_from_sqlite must "
                    "not fall back to live GitHub organisation discovery."
                ],
            )

        session = session_factory()
        try:
            catalogue_repos = self._catalogue_persistence.load_catalogue_repositories(
                session
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception(
                "Failed to load SQLite catalogue for organisation discovery"
            )
            return OrganisationRepositoryDiscovery(
                organisation=organisation,
                discovery_complete=False,
                truncated=True,
                truncation_notes=[
                    "SQLite catalogue load failed for organisation discovery."
                ],
                warnings=[
                    "Failed to load SQLite catalogue for organisation analytics; "
                    "analytics_read_from_sqlite must not fall back to live GitHub "
                    f"discovery ({exc.__class__.__name__})."
                ],
            )
        finally:
            session.close()

        org_l = organisation.lower()
        discovered: list[RepositorySummary] = []
        seen: set[str] = set()
        for item in catalogue_repos:
            key = item.full_name.strip().lower()
            if key in seen:
                continue
            in_org = item.owner_login.lower() == org_l or any(
                value.lower() == org_l for value in item.organisations
            )
            if not in_org:
                continue
            seen.add(key)
            discovered.append(RepositorySummary.model_validate(item.model_dump()))

        excluded = RepositoryExclusionCounts()
        for repo in discovered:
            if exclude_archived and repo.archived:
                excluded.archived += 1
            if exclude_forks and repo.fork:
                excluded.fork += 1
            if exclude_disabled and repo.disabled:
                excluded.disabled += 1

        eligible: list[RepositorySummary] = []
        for repo in discovered:
            if exclude_archived and repo.archived:
                continue
            if exclude_forks and repo.fork:
                continue
            if exclude_disabled and repo.disabled:
                continue
            eligible.append(repo)
        eligible.sort(key=lambda item: item.full_name.lower())

        return OrganisationRepositoryDiscovery(
            organisation=organisation,
            repositories=eligible,
            total_discovered=len(discovered),
            eligible_count=len(eligible),
            excluded=excluded,
            discovery_complete=True,
            pages_fetched=0,
            truncated=False,
            truncation_notes=[],
            warnings=[
                "Organisation repository scope loaded from SQLite catalogue "
                "(analytics_read_from_sqlite=true)."
            ],
        )

    async def _discover_organisation_repositories(self) -> OrganisationRepositoryDiscovery:
        from app.services.analytics_sqlite_cutover import uses_sqlite_org_discovery

        organisation = (self._github.organisation or "").strip()
        if uses_sqlite_org_discovery(self._settings, organisation):
            return self._discover_organisation_repositories_from_sqlite()
        return await self._repositories.discover_organisation_repositories()

    async def get_organisation_engineering_metrics(
        self,
        *,
        from_raw: str | None = None,
        to_raw: str | None = None,
    ) -> OrganisationEngineeringMetricsResponse:
        total_started = time.perf_counter()
        as_of = datetime.now(timezone.utc)
        range_from, range_to = resolve_date_range(from_raw, to_raw, now=as_of)
        warnings: list[str] = []
        rate_limited = False

        discovery = await self._discover_organisation_repositories()
        organisation = discovery.organisation or (self._github.organisation or "").strip()
        warnings.extend(discovery.warnings)
        warnings.extend(discovery.truncation_notes)

        eligible = list(discovery.repositories)
        configured = [
            repo
            for repo in eligible
            if self._is_repository_configured(repo.owner_login, repo.name)
        ]
        unconfigured = [
            repo
            for repo in eligible
            if not self._is_repository_configured(repo.owner_login, repo.name)
        ]

        scope = OrganisationMetricsScope(
            organisation=organisation,
            total_discovered=discovery.total_discovered,
            eligible_count=discovery.eligible_count,
            deployment_configured_count=len(configured),
            repos_considered=len(eligible),
            repos_unconfigured=len(unconfigured),
            repo_list_complete=discovery.discovery_complete and not discovery.truncated,
            discovery=discovery,
        )

        if not discovery.discovery_complete or discovery.truncated:
            warnings.append(
                "Organisation repository discovery is incomplete; organisation "
                "metrics cannot be marked complete."
            )

        repo_results: list[OrganisationRepositoryMetricResult] = []
        if eligible:
            repo_results, rate_limited = await self._process_repositories(
                eligible,
                from_raw=from_raw,
                to_raw=to_raw,
            )
            if rate_limited:
                warnings.append(
                    "Organisation metrics fan-out stopped or reduced because a "
                    "GitHub rate limit was encountered."
                )

        for item in repo_results:
            if item.status == "success":
                scope.repos_succeeded += 1
            elif item.status == "partial":
                scope.repos_partial += 1
            elif item.status == "failed":
                scope.repos_failed += 1
            elif item.status == "unconfigured":
                # Unconfigured still counted above; successful churn runs use success/partial.
                pass

        # Recount unconfigured from results (includes configured=false successes).
        scope.repos_unconfigured = sum(
            1 for item in repo_results if not item.configured
        )

        successful_metrics = [
            item.metrics
            for item in repo_results
            if item.metrics is not None and item.status in ("success", "partial")
        ]
        configured_metrics = [
            item.metrics
            for item in repo_results
            if item.configured
            and item.metrics is not None
            and item.status in ("success", "partial")
        ]
        configured_failed = any(
            item.configured and item.status == "failed" for item in repo_results
        )
        any_failed = any(item.status == "failed" for item in repo_results)
        discovery_ok = scope.repo_list_complete and not rate_limited

        df = self._aggregate_deployment_frequency(
            configured_metrics,
            range_from=range_from,
            range_to=range_to,
            discovery_ok=discovery_ok,
            configured_failed=configured_failed,
        )
        lt = self._aggregate_lead_time(
            configured_metrics,
            discovery_ok=discovery_ok,
            configured_failed=configured_failed,
        )
        fr = self._aggregate_failure_rate(
            configured_metrics,
            discovery_ok=discovery_ok,
            configured_failed=configured_failed,
        )
        rt = self._aggregate_recovery_time(
            configured_metrics,
            discovery_ok=discovery_ok,
            configured_failed=configured_failed,
        )
        churn = self._aggregate_code_churn(
            [
                (item.full_name, item.metrics)
                for item in repo_results
                if item.metrics is not None and item.status in ("success", "partial")
            ],
            discovery_ok=discovery_ok,
            any_failed=any_failed,
        )
        revisit = self._aggregate_file_revisit(
            [
                (item.full_name, item.metrics)
                for item in repo_results
                if item.metrics is not None and item.status in ("success", "partial")
            ],
            discovery_ok=discovery_ok,
            any_failed=any_failed,
        )

        limits = self._aggregate_limits(
            successful_metrics,
            truncated=not discovery_ok
            or any((m.limits.truncated if m.limits else False) for m in successful_metrics),
        )
        duration_ms = (time.perf_counter() - total_started) * 1000.0
        limits.total_duration_ms = duration_ms

        from app.services.analytics_sqlite_cutover import (
            MIXED_SOURCE_WARNING,
            uses_sqlite_for_repository,
            uses_sqlite_org_discovery,
        )

        sqlite_repos = [
            item
            for item in repo_results
            if uses_sqlite_for_repository(
                self._settings, item.owner_login, item.name
            )
        ]
        live_repos = [
            item
            for item in repo_results
            if not uses_sqlite_for_repository(
                self._settings, item.owner_login, item.name
            )
        ]
        org_sqlite = uses_sqlite_org_discovery(self._settings, organisation)
        if sqlite_repos and live_repos:
            warnings.append(MIXED_SOURCE_WARNING)
            freshness = "mixed"
        elif sqlite_repos or (org_sqlite and not live_repos):
            freshness = "sqlite"
        else:
            freshness = "live_github_actions"

        return OrganisationEngineeringMetricsResponse(
            organisation=organisation,
            range_from=range_from,
            range_to=range_to,
            as_of=as_of,
            data_freshness=freshness,
            scope=scope,
            deployment_frequency=df,
            lead_time_for_changes=lt,
            production_deployment_failure_rate=fr,
            deployment_recovery_time=rt,
            code_churn=churn,
            file_revisit_rate=revisit,
            repositories=repo_results,
            eligible_repositories=eligible,
            limits=limits,
            warnings=warnings,
            rate_limited=rate_limited,
            total_duration_ms=duration_ms,
        )

    async def get_organisation_deployment_history(
        self,
        *,
        from_raw: str | None = None,
        to_raw: str | None = None,
        environment: DeploymentEnvironment | None = None,
        component: DeploymentComponent | None = None,
        page: int = 1,
        per_page: int = 30,
    ) -> OrganisationDeploymentHistoryResponse:
        """Merge deployment events across configured organisation repositories.

        Unconfigured repositories are listed with status ``unconfigured`` and do
        not contribute fabricated events. Recoverable per-repository failures
        return HTTP 200 with explicit statuses; discovery/global failures raise.
        """
        as_of = datetime.now(timezone.utc)
        range_from, range_to = resolve_date_range(from_raw, to_raw, now=as_of)
        page_n = normalize_page(page)
        per_page_n = clamp_per_page(per_page)
        warnings: list[str] = []
        rate_limited = False
        from app.services.analytics_sqlite_cutover import (
            MIXED_SOURCE_WARNING,
            global_sqlite_flag_enabled,
            uses_sqlite_for_repository,
        )

        discovery = await self._discover_organisation_repositories()
        organisation = discovery.organisation or (self._github.organisation or "").strip()
        warnings.extend(discovery.warnings)
        warnings.extend(discovery.truncation_notes)
        if global_sqlite_flag_enabled(self._settings):
            warnings.append(
                "Organisation deployment history may use SQLite-persisted workflow "
                "runs for cutover-selected repositories "
                "(analytics_read_from_sqlite=true)."
            )

        eligible = list(discovery.repositories)
        configured = [
            repo
            for repo in eligible
            if self._is_repository_configured(repo.owner_login, repo.name)
        ]
        unconfigured = [
            repo
            for repo in eligible
            if not self._is_repository_configured(repo.owner_login, repo.name)
        ]

        scope = OrganisationMetricsScope(
            organisation=organisation,
            total_discovered=discovery.total_discovered,
            eligible_count=discovery.eligible_count,
            deployment_configured_count=len(configured),
            repos_considered=len(eligible),
            repos_unconfigured=len(unconfigured),
            repo_list_complete=discovery.discovery_complete and not discovery.truncated,
            discovery=discovery,
        )

        if not discovery.discovery_complete or discovery.truncated:
            warnings.append(
                "Organisation repository discovery is incomplete; organisation "
                "deployment history cannot be marked complete."
            )

        max_pages = self._settings.deployments_max_pages_per_workflow
        github_per_page = self._settings.deployments_github_per_page
        all_events: list[NormalizedDeploymentEvent] = []
        seen_keys: set[tuple[str, int]] = set()
        repo_results: list[OrganisationDeploymentRepoResult] = []
        merged_completeness = DeploymentCompleteness()
        truncation_notes: list[str] = []
        truncated = False
        requests_used = 0
        stop_remaining = False
        sqlite_selected_names: set[str] = set()
        live_selected_names: set[str] = set()

        # Unconfigured repos first — recorded, never queried for deployments.
        for repo in unconfigured:
            repo_results.append(
                OrganisationDeploymentRepoResult(
                    full_name=repo.full_name,
                    configured=False,
                    status="unconfigured",
                    event_count=0,
                )
            )

        for repo in configured:
            if stop_remaining:
                repo_results.append(
                    OrganisationDeploymentRepoResult(
                        full_name=repo.full_name,
                        configured=True,
                        status="skipped",
                        event_count=0,
                        error_code="github_rate_limit",
                        error_message=(
                            "Skipped because organisation deployment fan-out stopped "
                            "after a GitHub rate limit."
                        ),
                    )
                )
                continue

            repo_uses_sqlite = uses_sqlite_for_repository(
                self._settings, repo.owner_login, repo.name
            )
            if repo_uses_sqlite:
                sqlite_selected_names.add(repo.full_name)
            else:
                live_selected_names.add(repo.full_name)
            try:
                if repo_uses_sqlite:
                    query = self._ensure_sqlite_provider().collect_normalized_deployments(
                        owner=repo.owner_login,
                        repo=repo.name,
                        range_from=range_from,
                        range_to=range_to,
                        environment=environment,
                        component=component,
                        status=None,
                    )
                    if query.data_missing and query.repository is None:
                        repo_results.append(
                            OrganisationDeploymentRepoResult(
                                full_name=repo.full_name,
                                configured=True,
                                status="failed",
                                event_count=0,
                                error_code="sqlite_catalogue_miss",
                                error_message=(
                                    f"Repository {repo.full_name} is not present in "
                                    "the SQLite catalogue."
                                ),
                            )
                        )
                        scope.repos_failed += 1
                        warnings.append(
                            f"Deployment history failed for {repo.full_name}: "
                            "sqlite_catalogue_miss."
                        )
                        continue
                    collection = sqlite_query_to_deployment_collection(
                        query,
                        environment=environment or "production",
                    )
                else:
                    collection = await self._deployments.collect_deployment_events(
                        repo.owner_login,
                        repo.name,
                        fetch_from=range_from,
                        fetch_to=range_to,
                        environment=environment,
                        component=component,
                        verify_repository=True,
                        reset_request_counter=True,
                    )
            except GitHubRateLimitError as exc:
                if repo_uses_sqlite:
                    # SQLite mode must not surface live GitHub rate limits.
                    repo_results.append(
                        OrganisationDeploymentRepoResult(
                            full_name=repo.full_name,
                            configured=True,
                            status="failed",
                            event_count=0,
                            error_code="deployment_retrieval_failed",
                            error_message=exc.__class__.__name__,
                        )
                    )
                    scope.repos_failed += 1
                    warnings.append(
                        f"Deployment history failed for {repo.full_name}: "
                        f"{exc.__class__.__name__}."
                    )
                    continue
                rate_limited = True
                stop_remaining = True
                repo_results.append(
                    OrganisationDeploymentRepoResult(
                        full_name=repo.full_name,
                        configured=True,
                        status="failed",
                        event_count=0,
                        error_code=exc.code,
                        error_message=str(exc.message),
                    )
                )
                scope.repos_failed += 1
                warnings.append(
                    "Organisation deployment fan-out stopped because a GitHub rate "
                    "limit was encountered."
                )
                continue
            except AppError as exc:
                repo_results.append(
                    OrganisationDeploymentRepoResult(
                        full_name=repo.full_name,
                        configured=True,
                        status="failed",
                        event_count=0,
                        error_code=exc.code,
                        error_message=str(exc.message),
                    )
                )
                scope.repos_failed += 1
                warnings.append(
                    f"Deployment history failed for {repo.full_name}: {exc.code}."
                )
                continue
            except Exception as exc:  # noqa: BLE001 — isolate repo failures
                logger.info(
                    "Organisation deployment retrieval failed repo=%s error=%s",
                    repo.full_name,
                    exc.__class__.__name__,
                )
                repo_results.append(
                    OrganisationDeploymentRepoResult(
                        full_name=repo.full_name,
                        configured=True,
                        status="failed",
                        event_count=0,
                        error_code="deployment_retrieval_failed",
                        error_message=exc.__class__.__name__,
                    )
                )
                scope.repos_failed += 1
                warnings.append(
                    f"Deployment history failed for {repo.full_name}: "
                    f"{exc.__class__.__name__}."
                )
                continue

            requests_used += collection.requests_used
            if collection.truncated:
                truncated = True
            truncation_notes.extend(collection.truncation_notes)
            warnings.extend(collection.warnings)
            self._merge_deployment_completeness(
                merged_completeness, collection.completeness
            )

            if (
                not repo_uses_sqlite
                and collection.permission_error is not None
                and collection.completeness.workflows_succeeded == 0
            ):
                repo_results.append(
                    OrganisationDeploymentRepoResult(
                        full_name=repo.full_name,
                        configured=True,
                        status="failed",
                        event_count=0,
                        error_code=collection.permission_error.code,
                        error_message=str(collection.permission_error.message),
                    )
                )
                scope.repos_failed += 1
                warnings.append(
                    f"Actions permission denied for {repo.full_name}."
                )
                continue

            added = 0
            for event in collection.events:
                key = (event.repository_full_name, event.run_id)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                all_events.append(event)
                added += 1

            repo_results.append(
                OrganisationDeploymentRepoResult(
                    full_name=repo.full_name,
                    configured=True,
                    status="success",
                    event_count=added,
                )
            )
            scope.repos_succeeded += 1

        all_events.sort(key=event_sort_key)
        total_matched = len(all_events)
        start = (page_n - 1) * per_page_n
        end = start + per_page_n
        page_items = all_events[start:end]
        has_next = end < total_matched

        discovery_ok = scope.repo_list_complete and not rate_limited
        sample_complete = (
            discovery_ok
            and not truncated
            and scope.repos_failed == 0
            and merged_completeness.workflows_failed == 0
            and merged_completeness.workflows_not_found == 0
            and merged_completeness.sample_complete
        )
        merged_completeness.sample_complete = sample_complete
        if not discovery_ok:
            merged_completeness.sample_complete = False
            merged_completeness.production_sample_complete = False
            merged_completeness.development_sample_complete = False
            merged_completeness.notes.append(
                "Organisation discovery incomplete or rate-limited; deployment "
                "history cannot be marked complete."
            )

        limits = DeploymentRequestLimits(
            max_pages_per_workflow=max_pages,
            max_runs_per_workflow=max_pages * github_per_page,
            github_per_page=github_per_page,
            github_requests_used=requests_used,
            truncated=truncated or not discovery_ok,
            truncation_notes=truncation_notes,
        )

        if sqlite_selected_names and live_selected_names:
            warnings.append(MIXED_SOURCE_WARNING)
            freshness = "mixed"
        elif sqlite_selected_names:
            freshness = "sqlite"
        else:
            freshness = "live_github_actions"

        return OrganisationDeploymentHistoryResponse(
            organisation=organisation,
            range_from=range_from,
            range_to=range_to,
            as_of=as_of,
            data_freshness=freshness,
            items=page_items,
            page=page_n,
            per_page=per_page_n,
            has_next=has_next,
            total_matched=total_matched,
            limits=limits,
            completeness=merged_completeness,
            repositories=repo_results,
            scope=scope,
            warnings=warnings,
            rate_limited=rate_limited,
            discovery_complete=discovery.discovery_complete and not discovery.truncated,
        )

    @staticmethod
    def _merge_deployment_completeness(
        target: DeploymentCompleteness,
        source: DeploymentCompleteness,
    ) -> None:
        target.workflows_attempted += source.workflows_attempted
        target.workflows_succeeded += source.workflows_succeeded
        target.workflows_failed += source.workflows_failed
        target.workflows_not_found += source.workflows_not_found
        target.production_workflows_attempted += source.production_workflows_attempted
        target.production_workflows_succeeded += source.production_workflows_succeeded
        target.production_workflows_failed += source.production_workflows_failed
        target.production_workflows_not_found += source.production_workflows_not_found
        target.development_workflows_attempted += source.development_workflows_attempted
        target.development_workflows_succeeded += source.development_workflows_succeeded
        target.development_workflows_failed += source.development_workflows_failed
        target.development_workflows_not_found += source.development_workflows_not_found
        target.unclassifiable_production_events += source.unclassifiable_production_events
        target.notes.extend(source.notes)
        # AND across repositories — any incomplete child keeps org incomplete.
        target.sample_complete = target.sample_complete and source.sample_complete
        target.production_sample_complete = (
            target.production_sample_complete and source.production_sample_complete
        )
        target.development_sample_complete = (
            target.development_sample_complete and source.development_sample_complete
        )
        target.timestamp_classification_complete = (
            target.timestamp_classification_complete
            and source.timestamp_classification_complete
        )

    async def _process_repositories(
        self,
        repositories: list[RepositorySummary],
        *,
        from_raw: str | None,
        to_raw: str | None,
    ) -> tuple[list[OrganisationRepositoryMetricResult], bool]:
        semaphore = asyncio.Semaphore(self._max_concurrency)
        stop_event = asyncio.Event()
        rate_limited = False
        results: list[OrganisationRepositoryMetricResult | None] = [None] * len(
            repositories
        )
        peak_concurrency = 0
        active = 0
        lock = asyncio.Lock()

        async def _run(index: int, repo: RepositorySummary) -> None:
            nonlocal rate_limited, peak_concurrency, active
            if stop_event.is_set():
                results[index] = OrganisationRepositoryMetricResult(
                    full_name=repo.full_name,
                    owner_login=repo.owner_login,
                    name=repo.name,
                    configured=self._is_repository_configured(repo.owner_login, repo.name),
                    status="failed",
                    error_code="github_rate_limit",
                    error_message=(
                        "Skipped because organisation metrics fan-out stopped after "
                        "a GitHub rate limit."
                    ),
                )
                return

            async with semaphore:
                async with lock:
                    active += 1
                    peak_concurrency = max(peak_concurrency, active)
                try:
                    metrics = await self._metrics.get_engineering_metrics(
                        repo.owner_login,
                        repo.name,
                        from_raw=from_raw,
                        to_raw=to_raw,
                    )
                    configured = bool(metrics.configured)
                    status = self._classify_repo_status(metrics, configured=configured)
                    results[index] = OrganisationRepositoryMetricResult(
                        full_name=repo.full_name,
                        owner_login=repo.owner_login,
                        name=repo.name,
                        configured=configured,
                        status=status,
                        metrics=metrics,
                    )
                except GitHubRateLimitError as exc:
                    rate_limited = True
                    stop_event.set()
                    results[index] = OrganisationRepositoryMetricResult(
                        full_name=repo.full_name,
                        owner_login=repo.owner_login,
                        name=repo.name,
                        configured=self._is_repository_configured(
                            repo.owner_login, repo.name
                        ),
                        status="failed",
                        error_code=exc.code,
                        error_message=exc.message,
                    )
                except AppError as exc:
                    results[index] = OrganisationRepositoryMetricResult(
                        full_name=repo.full_name,
                        owner_login=repo.owner_login,
                        name=repo.name,
                        configured=self._is_repository_configured(
                            repo.owner_login, repo.name
                        ),
                        status="failed",
                        error_code=exc.code,
                        error_message=exc.message,
                    )
                except Exception as exc:  # noqa: BLE001 — isolate unexpected repo failures
                    logger.exception(
                        "Organisation metrics failed for %s", repo.full_name
                    )
                    results[index] = OrganisationRepositoryMetricResult(
                        full_name=repo.full_name,
                        owner_login=repo.owner_login,
                        name=repo.name,
                        configured=self._is_repository_configured(
                            repo.owner_login, repo.name
                        ),
                        status="failed",
                        error_code="org_metrics_repo_error",
                        error_message=str(exc) or exc.__class__.__name__,
                    )
                finally:
                    async with lock:
                        active -= 1

        await asyncio.gather(
            *(_run(index, repo) for index, repo in enumerate(repositories))
        )
        # Attach concurrency diagnostic onto first successful metrics limits when present.
        for item in results:
            if item and item.metrics and item.metrics.limits:
                item.metrics.limits.max_observed_detail_concurrency = max(
                    item.metrics.limits.max_observed_detail_concurrency,
                    peak_concurrency,
                )
                break

        finalized = [
            item
            if item is not None
            else OrganisationRepositoryMetricResult(
                full_name="unknown",
                owner_login="",
                name="",
                status="failed",
                error_code="org_metrics_internal",
                error_message="Repository result missing after fan-out.",
            )
            for item in results
        ]
        return finalized, rate_limited

    @staticmethod
    def _classify_repo_status(
        metrics: EngineeringMetricsResponse, *, configured: bool
    ) -> str:
        incomplete = False
        if configured:
            incomplete = not (
                metrics.deployment_frequency.sample_complete
                and metrics.lead_time_for_changes.sample_complete
                and metrics.production_deployment_failure_rate.sample_complete
                and metrics.deployment_recovery_time.sample_complete
            )
        incomplete = incomplete or not (
            metrics.code_churn.sample_complete and metrics.file_revisit_rate.sample_complete
        )
        if metrics.limits.truncated:
            incomplete = True
        if incomplete:
            return "partial"
        return "success"

    def _aggregate_deployment_frequency(
        self,
        configured_metrics: list[EngineeringMetricsResponse],
        *,
        range_from: datetime,
        range_to: datetime,
        discovery_ok: bool,
        configured_failed: bool,
    ) -> DeploymentFrequencyMetric:
        period_days = max(
            (ensure_utc(range_to) - ensure_utc(range_from)).total_seconds() / 86400.0,
            0.0,
        )
        if not configured_metrics and not configured_failed:
            return _unavailable_df(
                range_from=range_from,
                range_to=range_to,
                reason=(
                    "No deployment-configured repositories were available for "
                    "organisation Deployment Frequency."
                ),
            )

        warnings: list[str] = []
        frontend = 0
        backend = 0
        deployment_ids: list[str] = []
        any_unavailable = False
        any_incomplete = False

        for metrics in configured_metrics:
            df = metrics.deployment_frequency
            warnings.extend(df.warnings)
            if not df.available:
                any_unavailable = True
            if not df.sample_complete:
                any_incomplete = True
            frontend += df.by_component.frontend
            backend += df.by_component.backend
            deployment_ids.extend(df.deployment_ids)

        total = frontend + backend
        by_component = ComponentDeploymentCounts(
            frontend=frontend, backend=backend, total=total
        )

        if not discovery_ok or configured_failed or any_unavailable:
            reason = (
                "Organisation Deployment Frequency is unavailable because repository "
                "discovery is incomplete, a configured repository failed, or a "
                "configured repository could not report a complete production sample."
            )
            return DeploymentFrequencyMetric(
                available=False,
                value=None,
                period_from=range_from,
                period_to=range_to,
                period_days=period_days,
                frequency_per_day=None,
                by_component=by_component,
                deployment_ids=deployment_ids,
                warnings=warnings,
                sample_complete=False,
                reason=reason,
            )

        frequency_per_day = (total / period_days) if period_days > 0 else None
        return DeploymentFrequencyMetric(
            available=True,
            value=float(total),
            period_from=range_from,
            period_to=range_to,
            period_days=period_days,
            frequency_per_day=frequency_per_day,
            by_component=by_component,
            deployment_ids=deployment_ids,
            warnings=warnings,
            sample_complete=not any_incomplete,
            reason=(
                None
                if not any_incomplete
                else (
                    "One or more configured repositories reported an incomplete "
                    "production deployment classification sample."
                )
            ),
        )

    def _aggregate_lead_time(
        self,
        configured_metrics: list[EngineeringMetricsResponse],
        *,
        discovery_ok: bool,
        configured_failed: bool,
    ) -> LeadTimeForChangesMetric:
        if not configured_metrics and not configured_failed:
            return _unavailable_lt(
                reason=(
                    "No deployment-configured repositories were available for "
                    "organisation Lead Time."
                )
            )

        warnings: list[str] = []
        pooled_hours: list[float] = []
        supporting_commits: list[LeadTimeCommitSample] = []
        deployments_evaluated = 0
        deployments_with_baseline = 0
        deployments_without_baseline = 0
        any_unavailable = False
        any_incomplete = False
        max_supporting = self._settings.metrics_max_supporting_commits

        for metrics in configured_metrics:
            lt = metrics.lead_time_for_changes
            warnings.extend(lt.warnings)
            if not lt.available:
                any_unavailable = True
            if not lt.sample_complete:
                any_incomplete = True
            deployments_evaluated += lt.deployments_evaluated
            deployments_with_baseline += lt.deployments_with_baseline
            deployments_without_baseline += lt.deployments_without_baseline
            # Statistical population comes from the full qualifying hours retained
            # by repository computation — never from the capped supporting_commits.
            pooled_hours.extend(float(hours) for hours in lt.qualifying_lead_hours)
            for commit in lt.supporting_commits:
                if commit.excluded or commit.lead_time_hours is None:
                    continue
                if len(supporting_commits) < max_supporting:
                    supporting_commits.append(commit)

        if not discovery_ok or configured_failed or any_unavailable or not pooled_hours:
            return LeadTimeForChangesMetric(
                available=False,
                value=None,
                median=None,
                mean=None,
                sample_count=len(pooled_hours),
                deployments_evaluated=deployments_evaluated,
                deployments_with_baseline=deployments_with_baseline,
                deployments_without_baseline=deployments_without_baseline,
                supporting_commits=supporting_commits,
                warnings=warnings,
                sample_complete=False,
                reason=(
                    "Organisation Lead Time is unavailable because discovery is "
                    "incomplete, a configured repository failed, an included sample "
                    "was unavailable, or no qualifying commit lead-time hours were pooled."
                ),
            )

        median = float(statistics.median(pooled_hours))
        mean = float(statistics.fmean(pooled_hours))
        return LeadTimeForChangesMetric(
            available=True,
            value=median,
            median=median,
            mean=mean,
            sample_count=len(pooled_hours),
            deployments_evaluated=deployments_evaluated,
            deployments_with_baseline=deployments_with_baseline,
            deployments_without_baseline=deployments_without_baseline,
            supporting_commits=supporting_commits,
            warnings=warnings,
            sample_complete=not any_incomplete,
            reason=(
                None
                if not any_incomplete
                else "One or more configured repositories reported an incomplete lead-time sample."
            ),
        )

    def _aggregate_failure_rate(
        self,
        configured_metrics: list[EngineeringMetricsResponse],
        *,
        discovery_ok: bool,
        configured_failed: bool,
    ) -> ProductionDeploymentFailureRateMetric:
        if not configured_metrics and not configured_failed:
            return _unavailable_fr(
                reason=(
                    "No deployment-configured repositories were available for "
                    "organisation Production Deployment Failure Rate."
                )
            )

        warnings: list[str] = []
        failed = 0
        successful = 0
        failed_ids: list[str] = []
        successful_ids: list[str] = []
        frontend_failed = 0
        frontend_success = 0
        backend_failed = 0
        backend_success = 0
        any_unavailable = False
        any_incomplete = False

        for metrics in configured_metrics:
            fr = metrics.production_deployment_failure_rate
            warnings.extend(fr.warnings)
            if not fr.available:
                any_unavailable = True
            if not fr.sample_complete:
                any_incomplete = True
            failed += fr.failed_deployments
            successful += fr.successful_deployments
            failed_ids.extend(fr.failed_deployment_ids)
            successful_ids.extend(fr.successful_deployment_ids)
            fe = fr.by_component.get("frontend")
            be = fr.by_component.get("backend")
            if fe:
                frontend_failed += fe.failed_deployments
                frontend_success += fe.successful_deployments
            if be:
                backend_failed += be.failed_deployments
                backend_success += be.successful_deployments

        completed = failed + successful

        def _component_stats(
            fails: int, successes: int
        ) -> ComponentFailureRateStats:
            total = fails + successes
            if total <= 0:
                return ComponentFailureRateStats(
                    available=False,
                    value=None,
                    failed_deployments=fails,
                    successful_deployments=successes,
                    completed_deployments=0,
                    sample_complete=False,
                    reason="No completed production deployments for this component.",
                )
            return ComponentFailureRateStats(
                available=True,
                value=round((fails / total) * 100.0, 1),
                failed_deployments=fails,
                successful_deployments=successes,
                completed_deployments=total,
                sample_complete=True,
            )

        by_component = {
            "frontend": _component_stats(frontend_failed, frontend_success),
            "backend": _component_stats(backend_failed, backend_success),
        }

        if not discovery_ok or configured_failed or any_unavailable or completed <= 0:
            return ProductionDeploymentFailureRateMetric(
                available=False,
                value=None,
                failed_deployments=failed,
                successful_deployments=successful,
                completed_deployments=completed,
                by_component=by_component,
                failed_deployment_ids=failed_ids,
                successful_deployment_ids=successful_ids,
                warnings=warnings,
                sample_complete=False,
                reason=(
                    "Organisation Production Deployment Failure Rate is unavailable "
                    "because discovery is incomplete, a configured repository failed, "
                    "an included sample was unavailable, or no completed production "
                    "deployments were pooled."
                ),
            )

        rate = round((failed / completed) * 100.0, 1)
        return ProductionDeploymentFailureRateMetric(
            available=True,
            value=rate,
            failed_deployments=failed,
            successful_deployments=successful,
            completed_deployments=completed,
            by_component=by_component,
            failed_deployment_ids=failed_ids,
            successful_deployment_ids=successful_ids,
            warnings=warnings,
            sample_complete=not any_incomplete,
            reason=(
                None
                if not any_incomplete
                else "One or more configured repositories reported an incomplete failure-rate sample."
            ),
        )

    def _aggregate_recovery_time(
        self,
        configured_metrics: list[EngineeringMetricsResponse],
        *,
        discovery_ok: bool,
        configured_failed: bool,
    ) -> DeploymentRecoveryTimeMetric:
        if not configured_metrics and not configured_failed:
            return _unavailable_rt(
                reason=(
                    "No deployment-configured repositories were available for "
                    "organisation Deployment Recovery Time."
                )
            )

        warnings: list[str] = []
        matches: list[RecoveryMatchSample] = []
        pooled_hours: list[float] = []
        matched_failures = 0
        unmatched_failures = 0
        any_unavailable = False
        any_incomplete = False
        by_component: dict[str, dict[str, int]] = {
            "frontend": {"matched": 0, "unmatched": 0},
            "backend": {"matched": 0, "unmatched": 0},
        }

        for metrics in configured_metrics:
            rt = metrics.deployment_recovery_time
            warnings.extend(rt.warnings)
            # Repo-level matching already isolates by repository + component.
            if not rt.available and rt.matched_failures == 0 and rt.unmatched_failures == 0:
                # Genuinely no failures — do not treat as blocking unavailable.
                pass
            elif not rt.available and (rt.unmatched_failures > 0 or not rt.sample_complete):
                any_unavailable = True
            if not rt.sample_complete:
                any_incomplete = True
            for match in rt.matches:
                matches.append(match)
                component = match.component
                if component not in by_component:
                    by_component[component] = {"matched": 0, "unmatched": 0}
                if match.matched and match.recovery_hours is not None:
                    pooled_hours.append(float(match.recovery_hours))
                    matched_failures += 1
                    by_component[component]["matched"] += 1
                else:
                    unmatched_failures += 1
                    by_component[component]["unmatched"] += 1

        # Recovery with zero failures across org is available complete with null median
        # only when every configured repo was available/complete and reported no failures.
        no_failures = matched_failures == 0 and unmatched_failures == 0
        if no_failures and discovery_ok and not configured_failed and not any_unavailable:
            all_available = all(
                m.deployment_recovery_time.available
                or (
                    m.deployment_recovery_time.matched_failures == 0
                    and m.deployment_recovery_time.unmatched_failures == 0
                )
                for m in configured_metrics
            )
            if all_available:
                return DeploymentRecoveryTimeMetric(
                    available=False,
                    value=None,
                    median=None,
                    mean=None,
                    sample_count=0,
                    matched_failures=0,
                    unmatched_failures=0,
                    by_component=by_component,
                    matches=matches,
                    warnings=warnings,
                    sample_complete=not any_incomplete,
                    reason="No failed production deployments in the reporting period.",
                )

        if (
            not discovery_ok
            or configured_failed
            or any_unavailable
            or unmatched_failures > 0
            or not pooled_hours
        ):
            return DeploymentRecoveryTimeMetric(
                available=False,
                value=None,
                median=None,
                mean=None,
                sample_count=len(pooled_hours),
                matched_failures=matched_failures,
                unmatched_failures=unmatched_failures,
                by_component=by_component,
                matches=matches,
                warnings=warnings,
                sample_complete=False,
                reason=(
                    "Organisation Deployment Recovery Time is unavailable because "
                    "discovery is incomplete, a configured repository failed, unmatched "
                    "failures remain, or no matched recovery-hour samples were pooled."
                ),
            )

        median = float(statistics.median(pooled_hours))
        mean = float(statistics.fmean(pooled_hours))
        return DeploymentRecoveryTimeMetric(
            available=True,
            value=median,
            median=median,
            mean=mean,
            sample_count=len(pooled_hours),
            matched_failures=matched_failures,
            unmatched_failures=unmatched_failures,
            by_component=by_component,
            matches=matches,
            warnings=warnings,
            sample_complete=not any_incomplete,
            reason=(
                None
                if not any_incomplete
                else "One or more configured repositories reported an incomplete recovery sample."
            ),
        )

    def _aggregate_code_churn(
        self,
        repo_metrics: list[tuple[str, EngineeringMetricsResponse]],
        *,
        discovery_ok: bool,
        any_failed: bool,
    ) -> CodeChurnMetric:
        if not repo_metrics and not any_failed:
            return _unavailable_churn(
                reason="No eligible repositories were available for organisation Code Churn."
            )

        warnings: list[str] = []
        pull_requests: list[CodeChurnPrSample] = []
        churn_values: list[float] = []
        total_additions = 0.0
        total_deletions = 0.0
        eligible = 0
        measured = 0
        missing = 0
        any_unavailable = False
        any_incomplete = False
        measured_repos = 0

        for _full_name, metrics in repo_metrics:
            churn = metrics.code_churn
            warnings.extend(f"{_full_name}: {w}" for w in churn.warnings)
            if not churn.available:
                any_unavailable = True
            if not churn.sample_complete:
                any_incomplete = True
            eligible += churn.eligible_pr_count
            measured += churn.measured_pr_count
            missing += churn.missing_size_pr_count
            if churn.total_additions is not None:
                total_additions += float(churn.total_additions)
                measured_repos += 1
            if churn.total_deletions is not None:
                total_deletions += float(churn.total_deletions)
            for pr in churn.pull_requests:
                pull_requests.append(pr)
                if pr.size_available and pr.churn is not None:
                    churn_values.append(float(pr.churn))

        partial_total = (
            total_additions + total_deletions if measured_repos > 0 or measured > 0 else None
        )

        if not discovery_ok or any_failed or any_unavailable or missing > 0:
            return CodeChurnMetric(
                available=False,
                value=None,
                total_churn=partial_total,
                total_additions=total_additions if measured > 0 else None,
                total_deletions=total_deletions if measured > 0 else None,
                average_churn_per_pr=(
                    float(statistics.fmean(churn_values)) if churn_values else None
                ),
                median_churn_per_pr=(
                    float(statistics.median(churn_values)) if churn_values else None
                ),
                eligible_pr_count=eligible,
                measured_pr_count=measured,
                missing_size_pr_count=missing,
                warnings=warnings,
                sample_complete=False,
                reason=(
                    "Organisation Code Churn is unavailable because discovery is "
                    "incomplete, a repository failed, an included sample was unavailable, "
                    "or one or more eligible PRs lack size data."
                ),
                pull_requests=pull_requests,
            )

        if eligible == 0:
            return CodeChurnMetric(
                available=True,
                value=0.0,
                total_churn=0.0,
                total_additions=0.0,
                total_deletions=0.0,
                eligible_pr_count=0,
                measured_pr_count=0,
                missing_size_pr_count=0,
                warnings=warnings,
                sample_complete=True,
                pull_requests=[],
            )

        total_churn = total_additions + total_deletions
        return CodeChurnMetric(
            available=True,
            value=total_churn,
            total_churn=total_churn,
            total_additions=total_additions,
            total_deletions=total_deletions,
            average_churn_per_pr=(
                float(statistics.fmean(churn_values)) if churn_values else None
            ),
            median_churn_per_pr=(
                float(statistics.median(churn_values)) if churn_values else None
            ),
            eligible_pr_count=eligible,
            measured_pr_count=measured,
            missing_size_pr_count=0,
            warnings=warnings,
            sample_complete=not any_incomplete,
            reason=(
                None
                if not any_incomplete
                else "One or more repositories reported an incomplete Code Churn sample."
            ),
            pull_requests=pull_requests,
        )

    def _aggregate_file_revisit(
        self,
        repo_metrics: list[tuple[str, EngineeringMetricsResponse]],
        *,
        discovery_ok: bool,
        any_failed: bool,
    ) -> FileRevisitRateMetric:
        revisit_window = self._settings.metrics_revisit_window_days
        if not repo_metrics and not any_failed:
            return _unavailable_revisit(
                reason=(
                    "No eligible repositories were available for organisation "
                    "File Revisit Rate."
                ),
                revisit_window_days=revisit_window,
            )

        warnings: list[str] = []
        # Drilldown only: each repository's ``files`` list is display-capped, so it
        # must never feed the aggregate counts below.
        qualified_files: list[FileRevisitSample] = []
        # Aggregate population: repository-level unique-file counters are complete
        # and identities are repository-scoped, so summing them is exact.
        touched = 0
        revisited = 0
        eligible_prs = 0
        lookback_prs = 0
        any_unavailable = False
        any_incomplete = False

        for full_name, metrics in repo_metrics:
            fr = metrics.file_revisit_rate
            warnings.extend(f"{full_name}: {w}" for w in fr.warnings)
            if not fr.available:
                any_unavailable = True
            if not fr.sample_complete:
                any_incomplete = True
            eligible_prs += fr.eligible_pr_count
            lookback_prs += fr.lookback_pr_count
            touched += fr.unique_files_touched
            revisited += fr.unique_files_revisited
            revisit_window = fr.revisit_window_days or revisit_window
            for sample in fr.files:
                key = f"{full_name}::{sample.canonical_path}"
                qualified = FileRevisitSample(
                    path=sample.path,
                    canonical_path=key,
                    revisited=sample.revisited,
                    touch_count=sample.touch_count,
                    pr_numbers=list(sample.pr_numbers),
                    first_merged_at=sample.first_merged_at,
                    revisit_merged_at=sample.revisit_merged_at,
                    days_between=sample.days_between,
                    rename_aliases=list(sample.rename_aliases),
                )
                qualified_files.append(qualified)

        if not discovery_ok or any_failed or any_unavailable or any_incomplete:
            return FileRevisitRateMetric(
                available=False,
                value=None,
                unique_files_touched=touched,
                unique_files_revisited=revisited,
                revisit_window_days=revisit_window,
                eligible_pr_count=eligible_prs,
                lookback_pr_count=lookback_prs,
                warnings=warnings
                + [
                    "Organisation File Revisit Rate requires complete lookback and "
                    "changed-file retrieval for every included repository; incomplete "
                    "repository samples are not treated as non-revisits."
                ],
                sample_complete=False,
                reason=(
                    "Organisation File Revisit Rate is unavailable because discovery "
                    "is incomplete, a repository failed, or an included repository "
                    "has incomplete historical lookback / changed-file retrieval."
                ),
                files=qualified_files[:100],
            )

        if touched == 0:
            return FileRevisitRateMetric(
                available=True,
                value=0.0,
                unique_files_touched=0,
                unique_files_revisited=0,
                revisit_window_days=revisit_window,
                eligible_pr_count=eligible_prs,
                lookback_pr_count=lookback_prs,
                warnings=warnings,
                sample_complete=True,
                files=[],
            )

        rate = (revisited / touched) * 100.0
        return FileRevisitRateMetric(
            available=True,
            value=rate,
            unique_files_touched=touched,
            unique_files_revisited=revisited,
            revisit_window_days=revisit_window,
            eligible_pr_count=eligible_prs,
            lookback_pr_count=lookback_prs,
            warnings=warnings,
            sample_complete=True,
            files=qualified_files[:100],
        )

    def _aggregate_limits(
        self,
        metrics_list: list[EngineeringMetricsResponse],
        *,
        truncated: bool,
    ) -> EngineeringMetricsLimits:
        notes: list[str] = []
        github_requests = 0
        compares = 0
        churn_requests = 0
        deployment_requests = 0
        closed_pr_list_requests = 0
        pr_detail_requests = 0
        pr_file_requests = 0
        compare_requests = 0
        commit_pr_lookup_requests = 0
        transient_retries = 0
        max_file_conc = 0
        max_detail_conc = 0

        for metrics in metrics_list:
            limits = metrics.limits
            github_requests += limits.github_requests_used
            compares += limits.compares_used
            churn_requests += limits.churn_requests_used
            deployment_requests += limits.deployment_requests
            closed_pr_list_requests += limits.closed_pr_list_requests
            pr_detail_requests += limits.pr_detail_requests
            pr_file_requests += limits.pr_file_requests
            compare_requests += limits.compare_requests
            commit_pr_lookup_requests += limits.commit_pr_lookup_requests
            transient_retries += limits.transient_retries
            max_file_conc = max(max_file_conc, limits.max_observed_file_concurrency)
            max_detail_conc = max(max_detail_conc, limits.max_observed_detail_concurrency)
            if limits.truncated:
                truncated = True
            notes.extend(limits.truncation_notes)

        return EngineeringMetricsLimits(
            baseline_lookback_days=self._settings.metrics_baseline_lookback_days,
            max_compares_per_request=self._settings.metrics_max_compares_per_request,
            max_supporting_commits=self._settings.metrics_max_supporting_commits,
            max_commit_pr_lookups=self._settings.metrics_max_commit_pr_lookups,
            recovery_lookahead_days=self._settings.metrics_recovery_lookahead_days,
            revisit_window_days=self._settings.metrics_revisit_window_days,
            churn_max_prs=self._settings.metrics_churn_max_prs,
            revisit_max_file_prs=self._settings.metrics_revisit_max_file_prs,
            github_requests_used=github_requests,
            compares_used=compares,
            churn_requests_used=churn_requests,
            truncated=truncated,
            truncation_notes=notes,
            deployment_requests=deployment_requests,
            closed_pr_list_requests=closed_pr_list_requests,
            pr_detail_requests=pr_detail_requests,
            pr_file_requests=pr_file_requests,
            compare_requests=compare_requests,
            commit_pr_lookup_requests=commit_pr_lookup_requests,
            transient_retries=transient_retries,
            max_observed_file_concurrency=max_file_conc,
            max_observed_detail_concurrency=max_detail_conc,
        )
