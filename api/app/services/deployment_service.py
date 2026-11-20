"""Module 3 Phase 3a — GitHub Actions deployment event retrieval and normalization.

Live-fetch only. Does not persist engineering events or compute DORA aggregates.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.deployment_workflows import (
    DeploymentComponent,
    DeploymentEnvironment,
    DeploymentWorkflowConfig,
    filter_workflows,
    get_deployment_workflows_for_repository,
)
from app.services.dora_workflow_config import (
    workflows_for_repository as registry_workflows_for_repository,
)
from app.services.workflow_registry_store import WorkflowRegistryStoreProtocol
from app.core.exceptions import GitHubPermissionError, GitHubRateLimitError, NotFoundError
from app.schemas.deployments import (
    DeploymentCompleteness,
    DeploymentHistoryResponse,
    DeploymentRequestLimits,
    EngineeringMetricsAvailability,
    EngineeringMetricStatus,
    NormalizedDeploymentEvent,
    NormalizedDeploymentStatus,
)
from app.services.analytics_service import ensure_utc, resolve_date_range
from app.utils.pagination import clamp_per_page, normalize_page

logger = logging.getLogger(__name__)

_QUEUED_STATUSES = frozenset({"queued", "waiting", "requested", "pending"})


@dataclass
class DeploymentCollectionResult:
    """Normalized deployment events plus retrieval completeness metadata."""

    configured: bool
    configuration_message: str | None
    events: list[NormalizedDeploymentEvent] = field(default_factory=list)
    completeness: DeploymentCompleteness = field(default_factory=DeploymentCompleteness)
    truncated: bool = False
    truncation_notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    requests_used: int = 0
    retrieval_succeeded: bool = False
    permission_error: GitHubPermissionError | None = None


TimestampSource = Literal[
    "completed_at",
    "updated_at",
    "run_started_at",
    "created_at",
    "missing",
]


@dataclass(frozen=True, slots=True)
class DeploymentTimestampInfo:
    """Effective deployment time with explicit source (never wall-clock / API time)."""

    value: datetime | None
    source: TimestampSource
    is_fallback: bool

    @property
    def uses_exact_completed_at(self) -> bool:
        return self.source == "completed_at"


def deployment_timestamp_info(event: NormalizedDeploymentEvent) -> DeploymentTimestampInfo:
    """Resolve effective timestamp while distinguishing completed_at from fallbacks."""
    if event.completed_at is not None:
        return DeploymentTimestampInfo(
            value=ensure_utc(event.completed_at),
            source="completed_at",
            is_fallback=False,
        )
    if event.updated_at is not None:
        return DeploymentTimestampInfo(
            value=ensure_utc(event.updated_at),
            source="updated_at",
            is_fallback=True,
        )
    if event.run_started_at is not None:
        return DeploymentTimestampInfo(
            value=ensure_utc(event.run_started_at),
            source="run_started_at",
            is_fallback=True,
        )
    if event.created_at is not None:
        return DeploymentTimestampInfo(
            value=ensure_utc(event.created_at),
            source="created_at",
            is_fallback=True,
        )
    return DeploymentTimestampInfo(value=None, source="missing", is_fallback=True)


def deployment_effective_at(event: NormalizedDeploymentEvent) -> datetime | None:
    """Best-effort deployment completion timestamp (never wall-clock / API time)."""
    return deployment_timestamp_info(event).value



def normalize_deployment_status(
    *,
    status: str | None,
    conclusion: str | None,
) -> NormalizedDeploymentStatus:
    """Map GitHub Actions run status/conclusion to a normalized deployment status."""
    run_status = (status or "").strip().lower()
    run_conclusion = (conclusion or "").strip().lower() or None

    if run_status == "completed":
        if run_conclusion == "success":
            return "success"
        if run_conclusion == "failure":
            return "failure"
        if run_conclusion == "cancelled":
            return "cancelled"
        if run_conclusion == "timed_out":
            return "timed_out"
        if run_conclusion == "neutral":
            return "neutral"
        return "unknown"

    if run_status == "in_progress":
        return "in_progress"
    if run_status in _QUEUED_STATUSES:
        return "queued"
    if not run_status and not run_conclusion:
        return "unknown"
    return "unknown"


def parse_github_datetime(raw: Any) -> datetime | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return ensure_utc(datetime.fromisoformat(text.replace("Z", "+00:00")))
    except ValueError:
        return None


def format_created_range(range_from: datetime, range_to: datetime) -> str:
    """GitHub Actions ``created`` filter (inclusive date bounds, UTC calendar days)."""
    start_dt = ensure_utc(range_from)
    end_dt = ensure_utc(range_to)
    start = start_dt.date().isoformat()
    # GitHub's created range is inclusive on both ends. For an exclusive ``to``
    # at midnight UTC, the last included calendar day is the previous day.
    if end_dt.hour == 0 and end_dt.minute == 0 and end_dt.second == 0 and end_dt.microsecond == 0:
        end_day = (end_dt - timedelta(microseconds=1)).date()
    else:
        end_day = end_dt.date()
    end = end_day.isoformat()
    if end < start:
        end = start
    return f"{start}..{end}"


def event_sort_key(event: NormalizedDeploymentEvent) -> tuple:
    # Newest first — same fallback order as deployment_timestamp_info.
    stamp = deployment_effective_at(event)
    epoch = stamp.timestamp() if stamp is not None else 0.0
    return (-epoch, -(event.run_id or 0))


def build_metrics_availability(
    *,
    configured: bool,
    sample_complete: bool,
    retrieval_succeeded: bool,
    has_production_success_signal: bool,
) -> EngineeringMetricsAvailability:
    """Phase 3a availability only — values remain null until later phases."""

    if not configured:
        unconfigured = EngineeringMetricStatus(
            available=False,
            value=None,
            unit=None,
            basis=None,
            reason=(
                "Deployment workflows are not configured for this repository. "
                "Module 3 only recognises verified ICP deployment workflows."
            ),
            warnings=[],
            sample_complete=False,
        )
        return EngineeringMetricsAvailability(
            deployment_frequency=unconfigured,
            lead_time_for_changes=unconfigured.model_copy(),
            change_failure_rate=unconfigured.model_copy(),
            failed_deployment_recovery_time=unconfigured.model_copy(),
        )

    if not retrieval_succeeded:
        failed = EngineeringMetricStatus(
            available=False,
            value=None,
            unit=None,
            basis="github_actions_production_runs",
            reason="Deployment workflow-run data could not be retrieved successfully.",
            warnings=[],
            sample_complete=False,
        )
        return EngineeringMetricsAvailability(
            deployment_frequency=failed,
            lead_time_for_changes=EngineeringMetricStatus(
                available=False,
                value=None,
                unit="hours",
                basis="deploy_sha_to_originating_change",
                reason="Pending Phase 3b. Requires successful deployment history linkage.",
                warnings=[],
                sample_complete=False,
            ),
            change_failure_rate=EngineeringMetricStatus(
                available=False,
                value=None,
                unit="ratio",
                basis="failed_production_deployments_incomplete",
                reason=(
                    "Unavailable. Failed deployment runs are not treated as authoritative "
                    "production change failures."
                ),
                warnings=[],
                sample_complete=False,
            ),
            failed_deployment_recovery_time=EngineeringMetricStatus(
                available=False,
                value=None,
                unit="hours",
                basis="next_successful_deploy_incomplete",
                reason=(
                    "Unavailable. The next successful deployment does not prove incident recovery."
                ),
                warnings=[],
                sample_complete=False,
            ),
        )

    df_warnings: list[str] = []
    if not sample_complete:
        df_warnings.append(
            "Deployment history may be incomplete due to GitHub Actions pagination bounds."
        )
    if not has_production_success_signal:
        df_warnings.append(
            "No successful production deployment runs were observed in the retrieved sample."
        )

    return EngineeringMetricsAvailability(
        deployment_frequency=EngineeringMetricStatus(
            available=True,
            value=None,
            unit="deployments",
            basis="github_actions_production_runs",
            reason=(
                "Deployment Frequency aggregation is deferred to Phase 3b. "
                "Production workflow-run data was retrieved; value remains null until calculated."
            ),
            warnings=df_warnings,
            sample_complete=sample_complete,
        ),
        lead_time_for_changes=EngineeringMetricStatus(
            available=False,
            value=None,
            unit="hours",
            basis="deploy_sha_to_originating_change",
            reason=(
                "Pending Phase 3b. Schema supports future linkage between deployment SHA "
                "and originating PR/commit timestamps."
            ),
            warnings=[],
            sample_complete=False,
        ),
        change_failure_rate=EngineeringMetricStatus(
            available=False,
            value=None,
            unit="ratio",
            basis="failed_production_deployments_incomplete",
            reason=(
                "Partial/unavailable. Failed deployment runs are preserved for later analysis "
                "but are not authoritative production change failures."
            ),
            warnings=[
                "Do not treat failed Actions deploy runs as confirmed production incidents."
            ],
            sample_complete=False,
        ),
        failed_deployment_recovery_time=EngineeringMetricStatus(
            available=False,
            value=None,
            unit="hours",
            basis="next_successful_deploy_incomplete",
            reason=(
                "Partial/unavailable. Next successful deployment is not recorded as "
                "incident recovery in Phase 3a."
            ),
            warnings=[
                "ICP workflows do not emit formal rollback or recovery deployment events."
            ],
            sample_complete=False,
        ),
    )


class DeploymentService:
    def __init__(
        self,
        github_client: GitHubClient,
        settings: Settings,
        registry_store: WorkflowRegistryStoreProtocol | None = None,
    ) -> None:
        self._github = github_client
        self._settings = settings
        self._registry_store = registry_store
        self._requests_used = 0

    def _workflows_for_repository(
        self, owner: str, repo: str
    ) -> tuple[DeploymentWorkflowConfig, ...]:
        """Resolve verified registry configs (Phase 4), with ICP hardcoded fallback."""
        if self._registry_store is not None:
            try:
                return registry_workflows_for_repository(self._registry_store, owner, repo)
            except Exception:  # noqa: BLE001
                logger.exception(
                    "Workflow registry resolution failed; falling back to ICP allowlist"
                )
        return get_deployment_workflows_for_repository(owner, repo)

    async def collect_deployment_events(
        self,
        owner: str,
        repo: str,
        *,
        fetch_from: datetime,
        fetch_to: datetime,
        environment: DeploymentEnvironment | None = None,
        component: DeploymentComponent | None = None,
        status: NormalizedDeploymentStatus | None = None,
        verify_repository: bool = True,
        reset_request_counter: bool = True,
    ) -> DeploymentCollectionResult:
        """Fetch and normalize configured deployment workflow runs in a created window.

        Date filtering uses GitHub ``created`` plus local effective-at checks against
        ``[fetch_from, fetch_to)``. Callers may pass an extended lookback window and
        re-filter for reporting.

        Only verified, non-stale registry workflows with reliable environment,
        component, and branch mappings are collected (ICP seeds included).
        """
        if reset_request_counter:
            self._requests_used = 0

        owner_clean = owner.strip()
        repo_clean = repo.strip()
        workflows = self._workflows_for_repository(owner_clean, repo_clean)
        if not workflows:
            return DeploymentCollectionResult(
                configured=False,
                configuration_message=(
                    "Deployment workflows are not configured for this repository. "
                    "Only verified registry workflows (including ICP seeds) with "
                    "reliable environment, component, and branch mappings are collected."
                ),
                completeness=DeploymentCompleteness(
                    sample_complete=False,
                    notes=["Repository has no configured deployment workflows."],
                ),
                warnings=[
                    "Unsupported repository for deployment metrics. No verified "
                    "workflow configuration found."
                ],
                requests_used=self._requests_used,
                retrieval_succeeded=False,
            )

        if verify_repository:
            self._requests_used += 1
            await self._github.get_repository(owner_clean, repo_clean)

        selected = filter_workflows(
            workflows,
            environment=environment,
            component=component,
        )
        warnings: list[str] = []
        if environment is not None and not selected:
            warnings.append(
                f"No configured deployment workflows match environment={environment}."
            )
        if component is not None and not filter_workflows(workflows, component=component):
            warnings.append(
                f"No configured deployment workflows match component={component}."
            )

        events: list[NormalizedDeploymentEvent] = []
        seen_run_ids: set[int] = set()
        completeness = DeploymentCompleteness()
        truncated = False
        truncation_notes: list[str] = []
        permission_error: GitHubPermissionError | None = None
        retrieval_failed = False
        production_truncated = False
        development_truncated = False
        production_retrieval_failed = False
        development_retrieval_failed = False

        created_filter = format_created_range(fetch_from, fetch_to)
        max_pages = self._settings.deployments_max_pages_per_workflow
        github_per_page = self._settings.deployments_github_per_page

        for workflow in selected:
            completeness.workflows_attempted += 1
            if workflow.environment == "production":
                completeness.production_workflows_attempted += 1
            else:
                completeness.development_workflows_attempted += 1
            try:
                runs, workflow_truncated = await self._fetch_workflow_runs(
                    owner_clean,
                    repo_clean,
                    workflow,
                    created=created_filter,
                    max_pages=max_pages,
                    per_page=github_per_page,
                )
            except GitHubPermissionError as exc:
                permission_error = exc
                retrieval_failed = True
                completeness.workflows_failed += 1
                if workflow.environment == "production":
                    production_retrieval_failed = True
                    completeness.production_workflows_failed += 1
                else:
                    development_retrieval_failed = True
                    completeness.development_workflows_failed += 1
                completeness.notes.append(
                    f"Actions permission denied for workflow {workflow.workflow_filename}."
                )
                break
            except GitHubRateLimitError:
                # Propagate — do not convert rate limits into empty/incomplete success.
                raise
            except NotFoundError:
                completeness.workflows_not_found += 1
                if workflow.environment == "production":
                    completeness.production_workflows_not_found += 1
                else:
                    completeness.development_workflows_not_found += 1
                completeness.notes.append(
                    f"Workflow not found: {workflow.workflow_path}."
                )
                warnings.append(
                    f"Configured workflow was not found: {workflow.workflow_filename}."
                )
                continue
            except Exception as exc:  # noqa: BLE001 — surface as incomplete sample
                retrieval_failed = True
                completeness.workflows_failed += 1
                if workflow.environment == "production":
                    production_retrieval_failed = True
                    completeness.production_workflows_failed += 1
                else:
                    development_retrieval_failed = True
                    completeness.development_workflows_failed += 1
                completeness.notes.append(
                    f"Failed to retrieve runs for {workflow.workflow_filename}: {exc.__class__.__name__}."
                )
                warnings.append(
                    f"Unable to retrieve runs for {workflow.workflow_filename}."
                )
                logger.info(
                    "Deployment workflow retrieval failed path=%s error=%s",
                    workflow.workflow_path,
                    exc.__class__.__name__,
                )
                continue

            completeness.workflows_succeeded += 1
            if workflow.environment == "production":
                completeness.production_workflows_succeeded += 1
            else:
                completeness.development_workflows_succeeded += 1
            if workflow_truncated:
                truncated = True
                note = (
                    f"Pagination capped for {workflow.workflow_filename} "
                    f"({workflow.environment}) after {max_pages} page(s)."
                )
                truncation_notes.append(note)
                if workflow.environment == "production":
                    production_truncated = True
                else:
                    development_truncated = True

            for raw in runs:
                event = self._normalize_run(raw, workflow, owner_clean, repo_clean)
                if event is None:
                    continue
                if event.run_id in seen_run_ids:
                    # Same workflow run_id (including reruns) counts once.
                    continue
                if not self._in_date_range(event, fetch_from, fetch_to):
                    continue
                if status is not None and event.status != status:
                    continue
                seen_run_ids.add(event.run_id)
                events.append(event)

        events.sort(key=event_sort_key)

        production_attempted = completeness.production_workflows_attempted > 0
        development_attempted = completeness.development_workflows_attempted > 0
        production_complete = (not production_attempted) or (
            not production_truncated
            and completeness.production_workflows_failed == 0
            and completeness.production_workflows_not_found == 0
            and not production_retrieval_failed
        )
        development_complete = (not development_attempted) or (
            not development_truncated
            and completeness.development_workflows_failed == 0
            and completeness.development_workflows_not_found == 0
            and not development_retrieval_failed
        )
        # Overall completeness: every selected environment that was attempted must be complete.
        sample_complete = (
            not truncated
            and completeness.workflows_failed == 0
            and completeness.workflows_not_found == 0
            and not retrieval_failed
        )
        completeness.sample_complete = sample_complete
        completeness.production_sample_complete = production_complete
        completeness.development_sample_complete = development_complete
        if truncated:
            completeness.notes.extend(truncation_notes)
            if production_truncated:
                warnings.append(
                    "Production deployment history may be incomplete because GitHub Actions "
                    "pagination bounds were reached for production workflow(s)."
                )
            if development_truncated:
                warnings.append(
                    "Development deployment history may be incomplete because GitHub Actions "
                    "pagination bounds were reached for development workflow(s)."
                )

        retrieval_succeeded = (
            completeness.workflows_attempted == 0
            or completeness.workflows_succeeded > 0
        ) and not (
            permission_error is not None and completeness.workflows_succeeded == 0
        )

        return DeploymentCollectionResult(
            configured=True,
            configuration_message=None,
            events=events,
            completeness=completeness,
            truncated=truncated,
            truncation_notes=truncation_notes,
            warnings=warnings,
            requests_used=self._requests_used,
            retrieval_succeeded=retrieval_succeeded,
            permission_error=permission_error,
        )

    async def get_deployment_history(
        self,
        owner: str,
        repo: str,
        *,
        from_raw: str | None = None,
        to_raw: str | None = None,
        environment: DeploymentEnvironment | None = None,
        component: DeploymentComponent | None = None,
        status: NormalizedDeploymentStatus | None = None,
        page: int = 1,
        per_page: int = 30,
    ) -> DeploymentHistoryResponse:
        as_of = datetime.now(timezone.utc)
        range_from, range_to = resolve_date_range(from_raw, to_raw, now=as_of)
        page_n = normalize_page(page)
        per_page_n = clamp_per_page(per_page)

        owner_clean = owner.strip()
        repo_clean = repo.strip()
        full_name = f"{owner_clean}/{repo_clean}"

        collection = await self.collect_deployment_events(
            owner_clean,
            repo_clean,
            fetch_from=range_from,
            fetch_to=range_to,
            environment=environment,
            component=component,
            status=status,
        )

        max_pages = self._settings.deployments_max_pages_per_workflow
        github_per_page = self._settings.deployments_github_per_page
        empty_limits = DeploymentRequestLimits(
            max_pages_per_workflow=max_pages,
            max_runs_per_workflow=max_pages * github_per_page,
            github_per_page=github_per_page,
            github_requests_used=collection.requests_used,
            truncated=collection.truncated,
            truncation_notes=list(collection.truncation_notes),
        )

        if not collection.configured:
            return DeploymentHistoryResponse(
                owner=owner_clean,
                repo=repo_clean,
                repository_full_name=full_name,
                configured=False,
                configuration_message=collection.configuration_message,
                range_from=range_from,
                range_to=range_to,
                as_of=as_of,
                items=[],
                page=page_n,
                per_page=per_page_n,
                has_next=False,
                total_matched=0,
                limits=empty_limits,
                completeness=collection.completeness,
                metrics=build_metrics_availability(
                    configured=False,
                    sample_complete=False,
                    retrieval_succeeded=False,
                    has_production_success_signal=False,
                ),
                warnings=list(collection.warnings),
            )

        if (
            collection.permission_error is not None
            and collection.completeness.workflows_succeeded == 0
        ):
            raise collection.permission_error

        events = collection.events
        total_matched = len(events)
        start = (page_n - 1) * per_page_n
        end = start + per_page_n
        page_items = events[start:end]
        has_next = end < total_matched

        has_production_success = any(
            e.environment == "production" and e.status == "success" for e in events
        )

        return DeploymentHistoryResponse(
            owner=owner_clean,
            repo=repo_clean,
            repository_full_name=full_name,
            configured=True,
            configuration_message=None,
            range_from=range_from,
            range_to=range_to,
            as_of=as_of,
            items=page_items,
            page=page_n,
            per_page=per_page_n,
            has_next=has_next,
            total_matched=total_matched,
            limits=empty_limits,
            completeness=collection.completeness,
            metrics=build_metrics_availability(
                configured=True,
                sample_complete=collection.completeness.sample_complete,
                retrieval_succeeded=collection.retrieval_succeeded,
                has_production_success_signal=has_production_success,
            ),
            warnings=list(collection.warnings),
        )

    async def _fetch_workflow_runs(
        self,
        owner: str,
        repo: str,
        workflow: DeploymentWorkflowConfig,
        *,
        created: str,
        max_pages: int,
        per_page: int,
    ) -> tuple[list[dict[str, Any]], bool]:
        collected: list[dict[str, Any]] = []
        truncated = False
        for page in range(1, max_pages + 1):
            self._requests_used += 1
            runs, has_next = await self._github.list_workflow_runs(
                owner,
                repo,
                workflow.workflow_filename,
                page=page,
                per_page=per_page,
                branch=workflow.expected_branch,
                created=created,
                exclude_pull_requests=True,
            )
            collected.extend(runs)
            if not has_next:
                break
            if page == max_pages:
                truncated = True
        return collected, truncated

    @staticmethod
    def _normalize_run(
        raw: dict[str, Any],
        workflow: DeploymentWorkflowConfig,
        owner: str,
        repo: str,
    ) -> NormalizedDeploymentEvent | None:
        """Normalize one Actions run payload into a deployment event.

        Static so SQLite analytics adapters can reuse the exact live rules without
        constructing a GitHub-backed DeploymentService.
        """
        run_id_raw = raw.get("id")
        try:
            run_id = int(run_id_raw)
        except (TypeError, ValueError):
            return None

        head_branch = str(raw.get("head_branch") or "") or None
        # Preserve repository-specific branch casing; reject mismatches.
        if head_branch != workflow.expected_branch:
            return None

        conclusion_value = raw.get("conclusion")
        conclusion_str = (
            str(conclusion_value) if conclusion_value is not None else None
        )
        status = normalize_deployment_status(
            status=str(raw.get("status") or "") or None,
            conclusion=conclusion_str,
        )

        workflow_id = raw.get("workflow_id")
        try:
            workflow_id_int = int(workflow_id) if workflow_id is not None else None
        except (TypeError, ValueError):
            workflow_id_int = None

        run_number = raw.get("run_number")
        try:
            run_number_int = int(run_number) if run_number is not None else None
        except (TypeError, ValueError):
            run_number_int = None

        run_attempt = raw.get("run_attempt")
        try:
            run_attempt_int = int(run_attempt) if run_attempt is not None else None
        except (TypeError, ValueError):
            run_attempt_int = None

        head_sha = str(raw.get("head_sha") or "") or None
        html_url = str(raw.get("html_url") or "") or None

        return NormalizedDeploymentEvent(
            deployment_id=f"{owner}/{repo}/actions/{run_id}",
            repository_full_name=f"{owner}/{repo}",
            repository_owner=owner,
            repository_name=repo,
            workflow_id=workflow_id_int,
            workflow_name=str(raw.get("name") or workflow.workflow_name),
            workflow_path=str(raw.get("path") or workflow.workflow_path),
            run_id=run_id,
            run_number=run_number_int,
            run_attempt=run_attempt_int,
            head_sha=head_sha,
            head_branch=head_branch,
            environment=workflow.environment,
            component=workflow.component,
            status=status,
            conclusion=conclusion_str,
            created_at=parse_github_datetime(raw.get("created_at")),
            run_started_at=parse_github_datetime(raw.get("run_started_at")),
            updated_at=parse_github_datetime(raw.get("updated_at")),
            completed_at=parse_github_datetime(
                # Prefer explicit completion when present; GitHub often uses updated_at.
                raw.get("completed_at")
            ),
            html_url=html_url,
            event_source="github_actions",
        )

    @staticmethod
    def _in_date_range(
        event: NormalizedDeploymentEvent,
        range_from: datetime,
        range_to: datetime,
    ) -> bool:
        """Inclusive start, exclusive end — uses deployment_effective_at fallback order."""
        stamp = deployment_effective_at(event)
        if stamp is None:
            # Keep events with missing timestamps so they remain visible with a warning path.
            return True
        stamp = ensure_utc(stamp)
        return range_from <= stamp < range_to
