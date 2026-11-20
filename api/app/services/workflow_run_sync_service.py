"""Phase 4 — synchronise GitHub Actions workflow runs into SQLite.

Collection scope defaults to DORA-eligible registry workflows (verified,
non-stale, reliable mapping). Storage itself accepts any workflow-run payload.

Does not switch deployment analytics to SQLite — live GitHub remains SoT for
dashboard metrics in this phase.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.deployment_workflows import DeploymentWorkflowConfig
from app.core.exceptions import (
    AppError,
    GitHubAuthError,
    GitHubNotConnectedError,
    GitHubPermissionError,
    GitHubRateLimitError,
    NotFoundError,
)
from app.db.models import Repository, RepositoryConnection
from app.db.models.sync import SyncCheckpoint, SyncEntityStatus, SyncJob
from app.db.models.workflow_runs import WorkflowRun
from app.db.session import get_session_factory
from app.schemas.sync import (
    RepositorySyncResult,
    SyncCompleteness,
    SyncJobStatus,
    SyncMode,
    WorkflowRunSyncResponse,
)
from app.services.deployment_service import format_created_range, parse_github_datetime
from app.services.dora_workflow_config import (
    ensure_icp_seeds_in_store,
    entry_to_deployment_config,
    is_dora_eligible_entry,
)
from app.services.github_integration_service import GitHubIntegrationService
from app.services.workflow_registry_store import (
    WorkflowRegistryStoreProtocol,
    create_workflow_registry_store,
)

logger = logging.getLogger(__name__)

ENTITY_TYPE = "workflow_runs"
JOB_TYPE = "workflow_runs_sync"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _sanitize_error(exc: BaseException) -> str:
    message = getattr(exc, "message", None) or str(exc) or exc.__class__.__name__
    text = str(message)
    # Never echo credential-looking substrings.
    lowered = text.lower()
    if "token" in lowered or "bearer" in lowered or "pat" in lowered:
        return exc.__class__.__name__
    return text[:500]


@dataclass
class _RepoSyncTotals:
    fetched: int = 0
    inserted: int = 0
    updated: int = 0
    workflows_attempted: int = 0
    workflows_succeeded: int = 0
    workflows_failed: int = 0
    truncated: bool = False
    warnings: list[str] = field(default_factory=list)
    error_summary: str | None = None
    connection_id: str | None = None
    range_from: datetime | None = None
    range_to: datetime | None = None
    watermark_advanced: bool = False
    status: SyncJobStatus = "succeeded"
    completeness: SyncCompleteness = "complete"


class WorkflowRunSyncService:
    def __init__(
        self,
        settings: Settings,
        integration: GitHubIntegrationService,
        registry_store: WorkflowRegistryStoreProtocol | None = None,
    ) -> None:
        self._settings = settings
        self._integration = integration
        self._registry_store = registry_store or create_workflow_registry_store(settings)

    def _session(self) -> Session:
        return get_session_factory()()

    def _eligible_workflows_for_repo(
        self, full_name: str
    ) -> list[DeploymentWorkflowConfig]:
        """Collection scope: DORA-eligible registry workflows only."""
        entries = ensure_icp_seeds_in_store(self._registry_store)
        key = full_name.strip().lower()
        configs: list[DeploymentWorkflowConfig] = []
        for entry in entries:
            if entry.repository_full_name.strip().lower() != key:
                continue
            if not is_dora_eligible_entry(entry):
                continue
            config = entry_to_deployment_config(entry)
            if config is not None:
                configs.append(config)
        configs.sort(key=lambda item: (item.environment, item.component, item.workflow_path))
        return configs

    def _list_target_repositories(
        self,
        session: Session,
        *,
        organisation: str | None,
        repository: str | None,
    ) -> list[Repository]:
        stmt = select(Repository).options(selectinload(Repository.connection_links))
        repos = list(session.scalars(stmt).all())
        org = (organisation or "").strip().lower()
        repo_filter = (repository or "").strip().lower()
        selected: list[Repository] = []
        for repo in repos:
            if not repo.connection_links:
                continue
            if org and repo.owner_login.lower() != org and org not in repo.full_name.lower():
                continue
            if repo_filter and repo.full_name.lower() != repo_filter and repo.name.lower() != repo_filter:
                continue
            # Only sync repos that have at least one DORA-eligible workflow.
            if not self._eligible_workflows_for_repo(repo.full_name):
                continue
            selected.append(repo)
        selected.sort(key=lambda item: item.full_name.lower())
        return selected

    def _resolve_window(
        self,
        session: Session,
        repo: Repository,
        mode: SyncMode,
    ) -> tuple[datetime, datetime, str, bool]:
        """Return (from, to, effective_mode, is_initial)."""
        now = _utc_now()
        to_dt = now
        checkpoint = session.scalar(
            select(SyncCheckpoint).where(
                SyncCheckpoint.scope_type == "repository",
                SyncCheckpoint.scope_key == repo.full_name.lower(),
                SyncCheckpoint.entity_type == ENTITY_TYPE,
            )
        )
        has_watermark = checkpoint is not None and checkpoint.watermark_at is not None
        if mode == "initial" or (mode == "auto" and not has_watermark):
            days = self._settings.sync_workflow_runs_initial_days
            from_dt = now - timedelta(days=days)
            return from_dt, to_dt, "initial", True

        overlap = timedelta(days=self._settings.sync_workflow_runs_overlap_days)
        assert checkpoint is not None and checkpoint.watermark_at is not None
        from_dt = checkpoint.watermark_at - overlap
        return from_dt, to_dt, "incremental", False

    def _get_or_create_checkpoint(
        self, session: Session, repo: Repository
    ) -> SyncCheckpoint:
        row = session.scalar(
            select(SyncCheckpoint).where(
                SyncCheckpoint.scope_type == "repository",
                SyncCheckpoint.scope_key == repo.full_name.lower(),
                SyncCheckpoint.entity_type == ENTITY_TYPE,
            )
        )
        if row is None:
            row = SyncCheckpoint(
                scope_type="repository",
                scope_key=repo.full_name.lower(),
                entity_type=ENTITY_TYPE,
            )
            session.add(row)
            session.flush()
        return row

    def _upsert_run(
        self,
        session: Session,
        *,
        repository_id: int,
        raw: dict[str, Any],
        connection_id: str,
        synced_at: datetime,
    ) -> tuple[bool, bool]:
        """Return (inserted, updated)."""
        run_id_raw = raw.get("id")
        try:
            github_run_id = int(run_id_raw)
        except (TypeError, ValueError):
            return False, False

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

        row = session.scalar(
            select(WorkflowRun).where(WorkflowRun.github_run_id == github_run_id)
        )
        if row is None:
            for pending in session.new:
                if isinstance(pending, WorkflowRun) and pending.github_run_id == github_run_id:
                    row = pending
                    break

        inserted = row is None
        if row is None:
            row = WorkflowRun(github_run_id=github_run_id, repository_id=repository_id)
            session.add(row)

        row.repository_id = repository_id
        row.github_workflow_id = workflow_id_int
        row.run_number = run_number_int
        row.run_attempt = run_attempt_int
        row.head_sha = str(raw.get("head_sha") or "") or None
        row.head_branch = str(raw.get("head_branch") or "") or None
        row.status = str(raw.get("status") or "") or None
        conclusion = raw.get("conclusion")
        row.conclusion = str(conclusion) if conclusion is not None else None
        row.name = str(raw.get("name") or "") or None
        row.path = str(raw.get("path") or "") or None
        row.html_url = str(raw.get("html_url") or "") or None
        row.created_at = parse_github_datetime(raw.get("created_at"))
        row.run_started_at = parse_github_datetime(raw.get("run_started_at"))
        row.updated_at = parse_github_datetime(raw.get("updated_at"))
        row.completed_at = parse_github_datetime(raw.get("completed_at"))
        row.synced_at = synced_at
        row.source_connection_id = connection_id
        session.flush()
        return inserted, not inserted

    async def _fetch_runs_for_workflow(
        self,
        client: GitHubClient,
        *,
        owner: str,
        repo: str,
        workflow: DeploymentWorkflowConfig,
        created: str,
    ) -> tuple[list[dict[str, Any]], bool]:
        max_pages = self._settings.sync_workflow_runs_max_pages_per_workflow
        per_page = self._settings.sync_workflow_runs_per_page
        collected: list[dict[str, Any]] = []
        truncated = False
        for page in range(1, max_pages + 1):
            runs, has_next = await client.list_workflow_runs(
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

    async def _sync_repository_with_connection(
        self,
        session: Session,
        repo: Repository,
        connection_id: str,
        *,
        range_from: datetime,
        range_to: datetime,
    ) -> _RepoSyncTotals:
        totals = _RepoSyncTotals(
            connection_id=connection_id,
            range_from=range_from,
            range_to=range_to,
        )
        workflows = self._eligible_workflows_for_repo(repo.full_name)
        if not workflows:
            totals.status = "succeeded"
            totals.completeness = "complete"
            totals.warnings.append("No DORA-eligible workflows configured for repository.")
            return totals

        client = self._integration.build_client_for(connection_id)
        created = format_created_range(range_from, range_to)
        synced_at = _utc_now()
        try:
            for workflow in workflows:
                totals.workflows_attempted += 1
                try:
                    runs, truncated = await self._fetch_runs_for_workflow(
                        client,
                        owner=repo.owner_login,
                        repo=repo.name,
                        workflow=workflow,
                        created=created,
                    )
                except GitHubRateLimitError:
                    raise
                except (GitHubAuthError, GitHubPermissionError):
                    raise
                except NotFoundError:
                    totals.workflows_failed += 1
                    totals.warnings.append(
                        f"Workflow not found: {workflow.workflow_filename}."
                    )
                    continue
                except Exception as exc:  # noqa: BLE001
                    totals.workflows_failed += 1
                    totals.warnings.append(
                        f"Failed retrieving {workflow.workflow_filename}: "
                        f"{exc.__class__.__name__}."
                    )
                    logger.info(
                        "Workflow run sync failed repo=%s workflow=%s error=%s",
                        repo.full_name,
                        workflow.workflow_filename,
                        exc.__class__.__name__,
                    )
                    continue

                totals.workflows_succeeded += 1
                if truncated:
                    totals.truncated = True
                    totals.warnings.append(
                        f"Pagination capped for {workflow.workflow_filename}."
                    )
                for raw in runs:
                    totals.fetched += 1
                    inserted, updated = self._upsert_run(
                        session,
                        repository_id=repo.id,
                        raw=raw,
                        connection_id=connection_id,
                        synced_at=synced_at,
                    )
                    if inserted:
                        totals.inserted += 1
                    elif updated:
                        totals.updated += 1
        finally:
            await client.aclose()

        if totals.workflows_failed and totals.workflows_succeeded == 0:
            totals.status = "failed"
            totals.completeness = "failed"
            totals.error_summary = "All eligible workflow retrievals failed."
        elif totals.workflows_failed or totals.truncated:
            totals.status = "partial"
            totals.completeness = "partial"
        else:
            totals.status = "succeeded"
            totals.completeness = "complete"
        return totals

    async def _sync_repository(
        self,
        session: Session,
        repo: Repository,
        mode: SyncMode,
    ) -> RepositorySyncResult:
        range_from, range_to, effective_mode, _is_initial = self._resolve_window(
            session, repo, mode
        )
        connection_ids = [link.connection_id for link in repo.connection_links]
        if not connection_ids:
            return RepositorySyncResult(
                repository_full_name=repo.full_name,
                status="failed",
                completeness="failed",
                error_summary="No PAT access mappings for repository.",
                range_from=range_from,
                range_to=range_to,
            )

        last_error: str | None = None
        rate_limit_reset: datetime | None = None
        totals: _RepoSyncTotals | None = None

        for connection_id in connection_ids:
            try:
                totals = await self._sync_repository_with_connection(
                    session,
                    repo,
                    connection_id,
                    range_from=range_from,
                    range_to=range_to,
                )
                # Auth failure on one PAT → try next; rate limit recorded then try next.
                if totals.status == "failed" and totals.workflows_attempted == 0:
                    continue
                break
            except GitHubRateLimitError as exc:
                last_error = _sanitize_error(exc)
                rate_limit_reset = None
                if getattr(exc, "reset_at", None) is not None:
                    try:
                        rate_limit_reset = datetime.fromtimestamp(
                            int(exc.reset_at),
                            tz=timezone.utc,
                        )
                    except (TypeError, ValueError, OSError):
                        rate_limit_reset = None
                if rate_limit_reset is None and getattr(exc, "retry_after", None) is not None:
                    try:
                        rate_limit_reset = _utc_now() + timedelta(seconds=int(exc.retry_after))
                    except (TypeError, ValueError):
                        rate_limit_reset = None
                totals = _RepoSyncTotals(
                    connection_id=connection_id,
                    range_from=range_from,
                    range_to=range_to,
                    status="failed",
                    completeness="failed",
                    error_summary=last_error,
                    warnings=[f"Rate limited on connection {connection_id}."],
                )
                # Try another PAT if available.
                continue
            except (GitHubAuthError, GitHubPermissionError) as exc:
                last_error = _sanitize_error(exc)
                totals = _RepoSyncTotals(
                    connection_id=connection_id,
                    range_from=range_from,
                    range_to=range_to,
                    status="failed",
                    completeness="failed",
                    error_summary=last_error,
                )
                continue
            except AppError as exc:
                last_error = _sanitize_error(exc)
                totals = _RepoSyncTotals(
                    connection_id=connection_id,
                    range_from=range_from,
                    range_to=range_to,
                    status="failed",
                    completeness="failed",
                    error_summary=last_error,
                )
                break

        if totals is None:
            totals = _RepoSyncTotals(
                range_from=range_from,
                range_to=range_to,
                status="failed",
                completeness="failed",
                error_summary=last_error or "No usable PAT connection.",
            )

        # Checkpoint: advance only on complete success (no truncation / failures).
        checkpoint = self._get_or_create_checkpoint(session, repo)
        now = _utc_now()
        entity_status = session.scalar(
            select(SyncEntityStatus).where(
                SyncEntityStatus.repository_id == repo.id,
                SyncEntityStatus.entity_type == ENTITY_TYPE,
            )
        )
        if entity_status is None:
            entity_status = SyncEntityStatus(
                repository_id=repo.id,
                entity_type=ENTITY_TYPE,
            )
            session.add(entity_status)

        entity_status.connection_id = totals.connection_id
        entity_status.last_attempt_at = now
        entity_status.completeness = totals.completeness
        entity_status.rows_upserted = totals.inserted + totals.updated
        entity_status.warning_codes_json = list(totals.warnings) or None
        entity_status.error_summary = totals.error_summary

        if totals.completeness == "complete" and totals.status == "succeeded":
            checkpoint.watermark_at = range_to
            checkpoint.cursor_json = {
                "mode": effective_mode,
                "created": format_created_range(range_from, range_to),
                "connection_id": totals.connection_id,
            }
            checkpoint.updated_at = now
            entity_status.last_success_at = now
            totals.watermark_advanced = True
        else:
            # Preserve previous watermark; record incomplete cursor without advancing.
            checkpoint.cursor_json = {
                "mode": effective_mode,
                "created": format_created_range(range_from, range_to),
                "connection_id": totals.connection_id,
                "incomplete": True,
                "rate_limit_reset_at": rate_limit_reset.isoformat() if rate_limit_reset else None,
            }
            checkpoint.updated_at = now
            totals.watermark_advanced = False

        return RepositorySyncResult(
            repository_full_name=repo.full_name,
            connection_id=totals.connection_id,
            status=totals.status,
            completeness=totals.completeness,
            workflows_attempted=totals.workflows_attempted,
            workflows_succeeded=totals.workflows_succeeded,
            workflows_failed=totals.workflows_failed,
            records_fetched=totals.fetched,
            records_inserted=totals.inserted,
            records_updated=totals.updated,
            truncated=totals.truncated,
            range_from=range_from,
            range_to=range_to,
            watermark_advanced=totals.watermark_advanced,
            warnings=totals.warnings,
            error_summary=totals.error_summary,
        )

    async def sync_workflow_runs(
        self,
        *,
        mode: SyncMode = "auto",
        organisation: str | None = None,
        repository: str | None = None,
    ) -> WorkflowRunSyncResponse:
        started = _utc_now()
        session = self._session()
        job = SyncJob(
            job_type=JOB_TYPE,
            entity_type=ENTITY_TYPE,
            scope_type="filtered" if (organisation or repository) else "all",
            scope_key=(repository or organisation),
            status="running",
            started_at=started,
            completeness="unknown",
            details_json={"mode": mode},
        )
        session.add(job)
        session.commit()
        session.refresh(job)

        notes: list[str] = [
            "Collection scope: DORA-eligible registry workflows only.",
            "Storage can retain any workflow run; analytics remain on live GitHub.",
            "Encrypted workflow registry remains the default source of truth.",
        ]
        repository_results: list[RepositorySyncResult] = []
        rate_limit_reset_at: datetime | None = None

        try:
            connections = self._integration._load_connections()
            if not connections:
                raise GitHubNotConnectedError(
                    "No stored GitHub connections available for workflow-run sync."
                )

            repos = self._list_target_repositories(
                session,
                organisation=organisation,
                repository=repository,
            )
            for repo in repos:
                result = await self._sync_repository(session, repo, mode)
                repository_results.append(result)
                session.commit()

            fetched = sum(item.records_fetched for item in repository_results)
            inserted = sum(item.records_inserted for item in repository_results)
            updated = sum(item.records_updated for item in repository_results)
            succeeded = sum(1 for item in repository_results if item.status == "succeeded")
            failed = sum(1 for item in repository_results if item.status == "failed")
            partial = sum(1 for item in repository_results if item.status == "partial")

            if not repository_results:
                status: SyncJobStatus = "succeeded"
                completeness: SyncCompleteness = "complete"
                message = "No DORA-configured catalogue repositories matched the sync scope."
            elif failed and succeeded == 0 and partial == 0:
                status = "failed"
                completeness = "failed"
                message = "Workflow-run synchronisation failed for all selected repositories."
            elif failed or partial:
                status = "partial"
                completeness = "partial"
                message = "Workflow-run synchronisation completed with partial results."
            else:
                status = "succeeded"
                completeness = "complete"
                message = "Workflow-run synchronisation completed successfully."

            finished = _utc_now()
            job.status = status
            job.finished_at = finished
            job.records_fetched = fetched
            job.records_inserted = inserted
            job.records_updated = updated
            job.completeness = completeness
            job.rate_limit_reset_at = rate_limit_reset_at
            job.details_json = {
                "mode": mode,
                "repositories_selected": len(repository_results),
                "repositories_succeeded": succeeded,
                "repositories_failed": failed,
                "notes": notes,
            }
            if status == "failed":
                job.error_summary = message
            session.commit()

            return WorkflowRunSyncResponse(
                job_id=job.id,
                job_type=JOB_TYPE,
                mode=mode,
                status=status,
                completeness=completeness,
                started_at=started,
                finished_at=finished,
                repositories_selected=len(repository_results),
                repositories_succeeded=succeeded,
                repositories_failed=failed,
                records_fetched=fetched,
                records_inserted=inserted,
                records_updated=updated,
                rate_limit_reset_at=rate_limit_reset_at,
                notes=notes,
                repository_results=repository_results,
                message=message,
            )
        except Exception as exc:
            session.rollback()
            # Reload job in a fresh transaction.
            session2 = self._session()
            try:
                job_row = session2.get(SyncJob, job.id)
                if job_row is not None:
                    job_row.status = "failed"
                    job_row.finished_at = _utc_now()
                    job_row.completeness = "failed"
                    job_row.error_summary = _sanitize_error(exc)
                    session2.commit()
                    job_id = job_row.id
                else:
                    job_id = job.id
            finally:
                session2.close()
            if isinstance(exc, GitHubNotConnectedError):
                raise
            logger.exception("Workflow-run sync job failed")
            return WorkflowRunSyncResponse(
                job_id=job_id,
                job_type=JOB_TYPE,
                mode=mode,
                status="failed",
                completeness="failed",
                started_at=started,
                finished_at=_utc_now(),
                notes=notes,
                message=_sanitize_error(exc),
            )
        finally:
            session.close()
