"""Module 3 Phase 4 — unified Engineering Metrics across catalogue repositories.

Fetches per-repository Module 3 metrics with connection-aware PAT selection and
failover, then reuses OrganisationMetricsService aggregators to pool observations.
Does not persist engineering records. DORA Discovery Phase 4 uses the verified
workflow registry (including ICP seeds) for deployment configuration.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.deployment_workflows import (
    is_repository_configured as icp_is_repository_configured,
)
from app.core.exceptions import (
    AppError,
    GitHubAuthError,
    GitHubPermissionError,
    GitHubRateLimitError,
)
from app.schemas.deployments import DeploymentCompleteness, DeploymentRequestLimits
from app.schemas.engineering_metrics import (
    CodeChurnMetric,
    DeploymentFrequencyMetric,
    DeploymentRecoveryTimeMetric,
    EngineeringMetricsLimits,
    EngineeringMetricsResponse,
    FileRevisitRateMetric,
    LeadTimeForChangesMetric,
    ProductionDeploymentFailureRateMetric,
)
from app.schemas.repository import CatalogueRepository
from app.schemas.unified_engineering_metrics import (
    UnifiedEngineeringMetricsResponse,
    UnifiedEngineeringMetricsScope,
    UnifiedRepositoryMetricResult,
)
from app.services.analytics_service import resolve_date_range
from app.services.churn_revisit_service import ChurnRevisitService
from app.services.deployment_service import DeploymentService
from app.services.dora_workflow_config import (
    is_repository_configured as registry_is_repository_configured,
)
from app.services.engineering_metrics_service import EngineeringMetricsService
from app.services.github_integration_service import GitHubIntegrationService
from app.services.organisation_metrics_service import OrganisationMetricsService
from app.services.unified_catalogue_service import UnifiedCatalogueService
from app.services.workflow_registry_store import (
    WorkflowRegistryStoreProtocol,
    create_workflow_registry_store,
)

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


class UnifiedEngineeringMetricsService:
    def __init__(
        self,
        settings: Settings,
        integration: GitHubIntegrationService,
        catalogue: UnifiedCatalogueService,
        *,
        registry_store: WorkflowRegistryStoreProtocol | None = None,
        max_concurrency: int = _UNIFIED_REPO_CONCURRENCY,
    ) -> None:
        self._settings = settings
        self._integration = integration
        self._catalogue = catalogue
        self._registry_store = registry_store or create_workflow_registry_store(settings)
        self._max_concurrency = max(1, min(int(max_concurrency), 3))
        from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider

        self._sqlite_provider = AnalyticsSqliteDataProvider(
            settings, self._registry_store
        )
        # Aggregation-only host — never used for live GitHub calls from this service.
        self._aggregator = OrganisationMetricsService(
            GitHubClient(settings, token="unified-engineering-aggregator"),
            settings,
            registry_store=self._registry_store,
        )

    def _is_repository_configured(self, owner: str, repo: str) -> bool:
        try:
            return registry_is_repository_configured(self._registry_store, owner, repo)
        except Exception:  # noqa: BLE001
            logger.exception(
                "Registry configuration check failed; falling back to ICP allowlist"
            )
            return icp_is_repository_configured(owner, repo)

    def _data_freshness_for(
        self, results: list[UnifiedRepositoryMetricResult]
    ) -> str:
        from app.services.analytics_sqlite_cutover import uses_sqlite_for_repository

        any_sqlite = False
        any_live = False
        for item in results:
            if not item.owner_login or not item.name:
                continue
            if uses_sqlite_for_repository(
                self._settings, item.owner_login, item.name
            ):
                any_sqlite = True
            else:
                any_live = True
        if any_sqlite and any_live:
            return "mixed"
        if any_sqlite:
            return "sqlite"
        return "live_github_actions"

    def _build_metrics_service(self, client: GitHubClient) -> EngineeringMetricsService:
        deployments = DeploymentService(
            client, self._settings, registry_store=self._registry_store
        )
        return EngineeringMetricsService(
            client,
            self._settings,
            deployments,
            sqlite_provider=self._sqlite_provider,
        )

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

        selected.sort(key=lambda item: item.full_name.lower())
        return selected

    async def _churn_only_response(
        self,
        client: GitHubClient,
        repo: CatalogueRepository,
        *,
        from_raw: str | None,
        to_raw: str | None,
        permission_message: str,
    ) -> EngineeringMetricsResponse:
        """DORA unavailable due to Actions permission; still compute churn/revisit."""
        as_of = datetime.now(timezone.utc)
        range_from, range_to = resolve_date_range(from_raw, to_raw, now=as_of)
        configured = self._is_repository_configured(repo.owner_login, repo.name)
        reason = (
            "GitHub Actions permission is unavailable for this repository; "
            "Deployment Frequency, Lead Time, Failure Rate, and Recovery cannot be "
            f"measured. {permission_message}"
        ).strip()

        churn_service = ChurnRevisitService(client, self._settings)
        churn_result = await churn_service.compute(
            repo.owner_login,
            repo.name,
            range_from=range_from,
            range_to=range_to,
        )

        unavailable_df = DeploymentFrequencyMetric(
            available=False,
            value=None,
            period_from=range_from,
            period_to=range_to,
            sample_complete=False,
            reason=reason,
            warnings=[reason],
        )
        unavailable_lt = LeadTimeForChangesMetric(
            available=False,
            value=None,
            median=None,
            mean=None,
            sample_complete=False,
            reason=reason,
            warnings=[reason],
        )
        unavailable_fr = ProductionDeploymentFailureRateMetric(
            available=False,
            value=None,
            sample_complete=False,
            reason=reason,
            warnings=[reason],
        )
        unavailable_rt = DeploymentRecoveryTimeMetric(
            available=False,
            value=None,
            median=None,
            mean=None,
            sample_complete=False,
            reason=reason,
            warnings=[reason],
        )
        limits = EngineeringMetricsLimits(
            baseline_lookback_days=self._settings.metrics_baseline_lookback_days,
            max_compares_per_request=self._settings.metrics_max_compares_per_request,
            max_supporting_commits=self._settings.metrics_max_supporting_commits,
            max_commit_pr_lookups=self._settings.metrics_max_commit_pr_lookups,
            recovery_lookahead_days=self._settings.metrics_recovery_lookahead_days,
            revisit_window_days=self._settings.metrics_revisit_window_days,
            churn_max_prs=self._settings.metrics_churn_max_prs,
            revisit_max_file_prs=self._settings.metrics_revisit_max_file_prs,
            github_requests_used=churn_result.requests_used,
            compares_used=0,
            churn_requests_used=churn_result.requests_used,
            truncated=churn_result.truncated,
            truncation_notes=list(churn_result.truncation_notes),
            closed_pr_list_requests=churn_result.closed_pr_list_requests,
            pr_detail_requests=churn_result.pr_detail_requests,
            pr_file_requests=churn_result.pr_file_requests,
            max_observed_file_concurrency=churn_result.max_observed_file_concurrency,
            max_observed_detail_concurrency=churn_result.max_observed_detail_concurrency,
        )
        deploy_limits = DeploymentRequestLimits(
            max_pages_per_workflow=self._settings.deployments_max_pages_per_workflow,
            max_runs_per_workflow=(
                self._settings.deployments_max_pages_per_workflow
                * self._settings.deployments_github_per_page
            ),
            github_per_page=self._settings.deployments_github_per_page,
            github_requests_used=0,
            truncated=False,
            truncation_notes=[],
        )
        return EngineeringMetricsResponse(
            owner=repo.owner_login,
            repo=repo.name,
            repository_full_name=repo.full_name,
            configured=configured,
            configuration_message=reason if configured else (
                "Repository is outside the deployment workflow allowlist."
            ),
            range_from=range_from,
            range_to=range_to,
            as_of=as_of,
            deployment_frequency=unavailable_df,
            lead_time_for_changes=unavailable_lt,
            production_deployment_failure_rate=unavailable_fr,
            deployment_recovery_time=unavailable_rt,
            change_failure_rate=unavailable_fr,
            failed_deployment_recovery_time=unavailable_rt,
            code_churn=churn_result.code_churn,
            file_revisit_rate=churn_result.file_revisit_rate,
            production_deployments=[],
            deployment_limits=deploy_limits,
            deployment_completeness=DeploymentCompleteness(sample_complete=False),
            limits=limits,
            warnings=[reason, *list(churn_result.warnings)],
        )

    async def _analyse_repository_from_sqlite(
        self,
        repo: CatalogueRepository,
        *,
        from_raw: str | None,
        to_raw: str | None,
    ) -> UnifiedRepositoryMetricResult:
        """Phase 7.6: compute repo metrics from SQLite without PAT fan-out."""
        # Placeholder client — SQLite DORA/LT/churn paths must not call GitHub.
        client = GitHubClient(self._settings, token="sqlite-analytics-unused")
        try:
            metrics_service = self._build_metrics_service(client)
            metrics = await metrics_service.get_engineering_metrics(
                repo.owner_login,
                repo.name,
                from_raw=from_raw,
                to_raw=to_raw,
            )
            configured = bool(metrics.configured)
            status = OrganisationMetricsService._classify_repo_status(
                metrics, configured=configured
            )
            dora_reason = None
            if not configured:
                dora_reason = metrics.configuration_message
            elif not metrics.deployment_frequency.available:
                dora_reason = metrics.deployment_frequency.reason
            return UnifiedRepositoryMetricResult(
                full_name=repo.full_name,
                owner_login=repo.owner_login,
                name=repo.name,
                configured=configured,
                status=status,
                connection_id=None,
                metrics=metrics,
                warnings=list(metrics.warnings),
                dora_unavailable_reason=dora_reason,
            )
        except AppError as exc:
            return UnifiedRepositoryMetricResult(
                full_name=repo.full_name,
                owner_login=repo.owner_login,
                name=repo.name,
                configured=self._is_repository_configured(repo.owner_login, repo.name),
                status="failed",
                error_code=exc.code,
                error_message=exc.message,
            )
        except Exception as exc:  # noqa: BLE001 — isolate unexpected failures
            logger.exception(
                "Unexpected SQLite unified engineering metrics failure for %s",
                repo.full_name,
            )
            return UnifiedRepositoryMetricResult(
                full_name=repo.full_name,
                owner_login=repo.owner_login,
                name=repo.name,
                configured=self._is_repository_configured(repo.owner_login, repo.name),
                status="failed",
                error_code="unified_engineering_metrics_sqlite_error",
                error_message=str(exc) or exc.__class__.__name__,
            )
        finally:
            try:
                await client.aclose()
            except Exception:  # noqa: BLE001
                logger.debug(
                    "Failed to close placeholder GitHub client after SQLite metrics",
                    exc_info=True,
                )

    async def _analyse_repository_with_failover(
        self,
        repo: CatalogueRepository,
        *,
        from_raw: str | None,
        to_raw: str | None,
        permanently_failed_connections: set[str],
        rate_limited_connections: set[str],
    ) -> UnifiedRepositoryMetricResult:
        # Phase 7.6/7.8: SQLite path does not use GitHub PATs for selected repos.
        from app.services.analytics_sqlite_cutover import uses_sqlite_for_repository

        if uses_sqlite_for_repository(
            self._settings, repo.owner_login, repo.name
        ):
            return await self._analyse_repository_from_sqlite(
                repo,
                from_raw=from_raw,
                to_raw=to_raw,
            )

        attempts = 0
        last_error: AppError | None = None
        tried: set[str] = set()
        actions_permission_clients: list[tuple[str, GitHubClient]] = []
        owned_clients: list[GitHubClient] = []

        try:
            for connection_id in repo.accessible_via:
                if not connection_id or connection_id in tried:
                    continue
                if connection_id in permanently_failed_connections:
                    continue
                if connection_id in rate_limited_connections:
                    continue

                tried.add(connection_id)
                attempts += 1
                if attempts > len(repo.accessible_via):
                    break

                client: GitHubClient | None = None
                try:
                    client = self._integration.build_client_for(connection_id)
                    owned_clients.append(client)
                    metrics_service = self._build_metrics_service(client)
                    metrics = await metrics_service.get_engineering_metrics(
                        repo.owner_login,
                        repo.name,
                        from_raw=from_raw,
                        to_raw=to_raw,
                    )
                    configured = bool(metrics.configured)
                    status = OrganisationMetricsService._classify_repo_status(
                        metrics, configured=configured
                    )
                    dora_reason = None
                    if not configured:
                        dora_reason = metrics.configuration_message
                    elif not metrics.deployment_frequency.available:
                        dora_reason = metrics.deployment_frequency.reason
                    return UnifiedRepositoryMetricResult(
                        full_name=repo.full_name,
                        owner_login=repo.owner_login,
                        name=repo.name,
                        configured=configured,
                        status=status,
                        connection_id=connection_id,
                        metrics=metrics,
                        warnings=list(metrics.warnings),
                        dora_unavailable_reason=dora_reason,
                    )
                except GitHubAuthError as exc:
                    permanently_failed_connections.add(connection_id)
                    last_error = exc
                    logger.info(
                        "Unified engineering metrics auth failure for %s via %s",
                        repo.full_name,
                        connection_id,
                    )
                except GitHubPermissionError as exc:
                    last_error = exc
                    logger.info(
                        "Unified engineering metrics permission failure for %s via %s",
                        repo.full_name,
                        connection_id,
                    )
                    # Retain client for optional churn-only fallback after all PATs fail.
                    if client is not None:
                        actions_permission_clients.append((connection_id, client))
                except GitHubRateLimitError as exc:
                    rate_limited_connections.add(connection_id)
                    last_error = exc
                    logger.info(
                        "Unified engineering metrics rate limit for %s via %s",
                        repo.full_name,
                        connection_id,
                    )
                except AppError as exc:
                    last_error = exc
                    logger.info(
                        "Unified engineering metrics failed for %s via %s: %s",
                        repo.full_name,
                        connection_id,
                        exc.message,
                    )
                except Exception as exc:  # noqa: BLE001 — isolate unexpected failures
                    last_error = AppError(str(exc) or exc.__class__.__name__)
                    logger.exception(
                        "Unexpected unified engineering metrics failure for %s",
                        repo.full_name,
                    )

            # Actions/permission path: still attempt Code Churn / File Revisit.
            if actions_permission_clients:
                connection_id, client = actions_permission_clients[0]
                permission_message = (
                    last_error.message
                    if isinstance(last_error, GitHubPermissionError)
                    else (
                        "The GitHub token lacks Actions read permission required "
                        "for deployment metrics."
                    )
                )
                try:
                    metrics = await self._churn_only_response(
                        client,
                        repo,
                        from_raw=from_raw,
                        to_raw=to_raw,
                        permission_message=permission_message,
                    )
                    configured = bool(metrics.configured)
                    return UnifiedRepositoryMetricResult(
                        full_name=repo.full_name,
                        owner_login=repo.owner_login,
                        name=repo.name,
                        configured=configured,
                        status="partial",
                        connection_id=connection_id,
                        metrics=metrics,
                        warnings=list(metrics.warnings),
                        dora_unavailable_reason=metrics.deployment_frequency.reason,
                    )
                except AppError as exc:
                    last_error = exc
                    logger.info(
                        "Churn-only fallback failed for %s via %s: %s",
                        repo.full_name,
                        connection_id,
                        exc.message,
                    )
                except Exception as exc:  # noqa: BLE001
                    last_error = AppError(str(exc) or exc.__class__.__name__)
                    logger.exception(
                        "Unexpected churn-only fallback failure for %s", repo.full_name
                    )

            error = last_error
            return UnifiedRepositoryMetricResult(
                full_name=repo.full_name,
                owner_login=repo.owner_login,
                name=repo.name,
                configured=self._is_repository_configured(repo.owner_login, repo.name),
                status="failed",
                error_code=error.code if error else "unified_engineering_metrics_unavailable",
                error_message=(
                    error.message
                    if error
                    else "No eligible GitHub connection could analyse this repository."
                ),
            )
        finally:
            for client in owned_clients:
                try:
                    await client.aclose()
                except Exception:  # noqa: BLE001 — cleanup must not mask results
                    logger.debug(
                        "Failed to close GitHub client after unified engineering metrics",
                        exc_info=True,
                    )

    @staticmethod
    def _dedupe_deployment_ids(metrics: EngineeringMetricsResponse) -> None:
        """In-place safety dedupe of deployment identity lists (full_name + run_id)."""
        df = metrics.deployment_frequency
        if df.deployment_ids:
            df.deployment_ids = list(dict.fromkeys(df.deployment_ids))
        fr = metrics.production_deployment_failure_rate
        if fr.failed_deployment_ids:
            fr.failed_deployment_ids = list(dict.fromkeys(fr.failed_deployment_ids))
        if fr.successful_deployment_ids:
            fr.successful_deployment_ids = list(
                dict.fromkeys(fr.successful_deployment_ids)
            )

    async def get_unified_engineering_metrics(
        self,
        *,
        from_raw: str | None = None,
        to_raw: str | None = None,
        organisation: str | None = None,
        repository: str | None = None,
    ) -> UnifiedEngineeringMetricsResponse:
        total_started = time.perf_counter()
        as_of = datetime.now(timezone.utc)
        range_from, range_to = resolve_date_range(from_raw, to_raw, now=as_of)
        warnings: list[str] = []

        catalogue = await self._catalogue.resolve_catalogue_for_analytics()
        warnings.extend(catalogue.warnings)
        if catalogue.truncated or not catalogue.discovery_complete:
            warnings.append(
                "Repository catalogue discovery is incomplete; unified engineering "
                "metrics may omit repositories."
            )

        selected = self._filter_repositories(
            catalogue.repositories,
            organisation=organisation,
            repository=repository,
        )
        # Empty filter matches return a successful empty payload (never HTTP 422).
        # Incomplete/truncated catalogues are already flagged above and via
        # catalogue_discovery_complete / catalogue_truncated on the response scope.

        permanently_failed: set[str] = set()
        rate_limited: set[str] = set()
        stop_event = asyncio.Event()
        semaphore = asyncio.Semaphore(self._max_concurrency)
        repo_results: list[UnifiedRepositoryMetricResult | None] = [None] * len(selected)
        peak_concurrency = 0
        active = 0
        lock = asyncio.Lock()
        rate_limited_flag = False

        async def _run(index: int, repo: CatalogueRepository) -> None:
            nonlocal peak_concurrency, active, rate_limited_flag
            if stop_event.is_set():
                repo_results[index] = UnifiedRepositoryMetricResult(
                    full_name=repo.full_name,
                    owner_login=repo.owner_login,
                    name=repo.name,
                    configured=self._is_repository_configured(repo.owner_login, repo.name),
                    status="failed",
                    error_code="github_rate_limit",
                    error_message=(
                        "Skipped because unified engineering metrics fan-out stopped "
                        "after GitHub rate limits exhausted eligible connections."
                    ),
                )
                return

            async with semaphore:
                async with lock:
                    active += 1
                    peak_concurrency = max(peak_concurrency, active)
                try:
                    result = await self._analyse_repository_with_failover(
                        repo,
                        from_raw=from_raw,
                        to_raw=to_raw,
                        permanently_failed_connections=permanently_failed,
                        rate_limited_connections=rate_limited,
                    )
                    if result.metrics is not None:
                        self._dedupe_deployment_ids(result.metrics)
                    repo_results[index] = result
                    if (
                        result.status == "failed"
                        and result.error_code == "github_rate_limit"
                        and rate_limited
                    ):
                        rate_limited_flag = True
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
                    scope_label="engineering metrics",
                )
            )

        finalized: list[UnifiedRepositoryMetricResult] = [
            item
            if item is not None
            else UnifiedRepositoryMetricResult(
                full_name="unknown",
                owner_login="",
                name="",
                status="failed",
                error_code="unified_engineering_metrics_internal_error",
                error_message="Repository metrics task did not produce a result.",
            )
            for item in repo_results
        ]

        successful_count = sum(
            1
            for item in finalized
            if item.metrics is not None and item.status in {"success", "partial"}
        )
        partial_count = sum(1 for item in finalized if item.status == "partial")
        failed_count = sum(1 for item in finalized if item.status == "failed")
        unconfigured_count = sum(
            1 for item in finalized if not item.configured and item.metrics is not None
        )
        configured_count = sum(1 for item in finalized if item.configured)

        successful_metrics = [
            item.metrics
            for item in finalized
            if item.metrics is not None and item.status in {"success", "partial"}
        ]
        configured_metrics = [
            item.metrics
            for item in finalized
            if item.configured
            and item.metrics is not None
            and item.status in {"success", "partial"}
        ]
        # Cross-repo deployment identity safety net (owner/repo/actions/run_id).
        # Phase 4: dedupe IDs only — component counts / numeric value are not rewritten.
        seen_deploy_ids: set[str] = set()
        for metrics in configured_metrics:
            df = metrics.deployment_frequency
            unique_ids: list[str] = []
            for deployment_id in df.deployment_ids:
                if deployment_id in seen_deploy_ids:
                    continue
                seen_deploy_ids.add(deployment_id)
                unique_ids.append(deployment_id)
            if len(unique_ids) != len(df.deployment_ids):
                dropped = len(df.deployment_ids) - len(unique_ids)
                warnings.append(
                    f"Dropped {dropped} duplicate deployment event id(s) while "
                    "aggregating unified Deployment Frequency."
                )
                df.deployment_ids = unique_ids
            fr = metrics.production_deployment_failure_rate
            fr.failed_deployment_ids = list(dict.fromkeys(fr.failed_deployment_ids))
            fr.successful_deployment_ids = list(
                dict.fromkeys(fr.successful_deployment_ids)
            )

        configured_failed = any(
            item.configured and item.status == "failed" for item in finalized
        )
        any_failed = any(item.status == "failed" for item in finalized)
        discovery_ok = (
            catalogue.discovery_complete
            and not catalogue.truncated
            and not rate_limited_flag
        )

        df = self._aggregator._aggregate_deployment_frequency(
            configured_metrics,
            range_from=range_from,
            range_to=range_to,
            discovery_ok=discovery_ok,
            configured_failed=configured_failed,
        )
        lt = self._aggregator._aggregate_lead_time(
            configured_metrics,
            discovery_ok=discovery_ok,
            configured_failed=configured_failed,
        )
        fr = self._aggregator._aggregate_failure_rate(
            configured_metrics,
            discovery_ok=discovery_ok,
            configured_failed=configured_failed,
        )
        rt = self._aggregator._aggregate_recovery_time(
            configured_metrics,
            discovery_ok=discovery_ok,
            configured_failed=configured_failed,
        )
        churn = self._aggregator._aggregate_code_churn(
            [
                (item.full_name, item.metrics)
                for item in finalized
                if item.metrics is not None and item.status in {"success", "partial"}
            ],
            discovery_ok=discovery_ok,
            any_failed=any_failed,
        )
        revisit = self._aggregator._aggregate_file_revisit(
            [
                (item.full_name, item.metrics)
                for item in finalized
                if item.metrics is not None and item.status in {"success", "partial"}
            ],
            discovery_ok=discovery_ok,
            any_failed=any_failed,
        )
        limits = self._aggregator._aggregate_limits(
            successful_metrics,
            truncated=not discovery_ok
            or any((m.limits.truncated if m.limits else False) for m in successful_metrics),
        )

        for item in finalized:
            warnings.extend(item.warnings)
            if item.status == "failed" and item.error_message:
                warnings.append(f"{item.full_name}: {item.error_message}")
            if item.dora_unavailable_reason and item.configured:
                warnings.append(
                    f"{item.full_name}: DORA unavailable — {item.dora_unavailable_reason}"
                )

        sample_complete = all(
            (
                df.sample_complete if configured_count else True,
                lt.sample_complete if configured_count else True,
                fr.sample_complete if configured_count else True,
                rt.sample_complete if configured_count else True,
                churn.sample_complete,
                revisit.sample_complete,
            )
        ) and failed_count == 0 and discovery_ok

        partial = (
            failed_count > 0
            or partial_count > 0
            or not sample_complete
            or any(not m.available for m in (df, lt, fr, rt, churn, revisit))
        )
        if partial:
            warnings.append(
                "Unified engineering metrics results are partial; not all selected "
                "repositories contributed complete data."
            )
        if peak_concurrency:
            warnings.append(
                f"Repository fan-out used up to {peak_concurrency} concurrent "
                f"operation(s) (cap {self._max_concurrency})."
            )

        freshness = self._data_freshness_for(finalized)
        if freshness == "mixed":
            from app.services.analytics_sqlite_cutover import MIXED_SOURCE_WARNING

            warnings.append(MIXED_SOURCE_WARNING)

        warnings = list(dict.fromkeys(warning for warning in warnings if warning))
        duration_ms = (time.perf_counter() - total_started) * 1000.0
        limits.total_duration_ms = duration_ms

        return UnifiedEngineeringMetricsResponse(
            scope=UnifiedEngineeringMetricsScope(
                organisation=(organisation or "").strip() or None,
                repository=(repository or "").strip() or None,
                selected_repository_count=len(selected),
                successful_repository_count=successful_count,
                partial_repository_count=partial_count,
                failed_repository_count=failed_count,
                unconfigured_repository_count=unconfigured_count,
                deployment_configured_count=configured_count,
                catalogue_repository_count=catalogue.total_repositories,
                catalogue_discovery_complete=catalogue.discovery_complete,
                catalogue_truncated=catalogue.truncated,
            ),
            range_from=range_from,
            range_to=range_to,
            as_of=as_of,
            data_freshness=freshness,
            deployment_frequency=df,
            lead_time_for_changes=lt,
            production_deployment_failure_rate=fr,
            deployment_recovery_time=rt,
            code_churn=churn,
            file_revisit_rate=revisit,
            repositories=finalized,
            eligible_repositories=selected,
            limits=limits,
            partial=partial,
            sample_complete=sample_complete,
            warnings=warnings,
            rate_limited=rate_limited_flag,
            total_duration_ms=duration_ms,
        )
