"""Phase 7.0–7.4 — read-only SQLite analytics data provider.

Retrieves catalogue, workflow runs, registry-backed eligibility, commit
snapshots / compare-pair outcomes, PR graph rows, and sync freshness.
Does **not** call GitHub.

When ``analytics_read_from_sqlite`` is enabled, callers must use this provider
(or adapters built on it) without silent live fallback.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal

from collections.abc import Callable, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.core.deployment_workflows import DeploymentWorkflowConfig
from app.db.models import Organisation, Repository, RepositoryOrganisation, WorkflowRun
from app.db.models.commit_snapshots import CommitPullRequest, CommitSnapshot
from app.db.models.pull_requests import (
    PullRequest,
    PullRequestFile,
    PullRequestReview,
    PullRequestTimelineEvent,
)
from app.db.models.sync import SyncCheckpoint, SyncEntityStatus
from app.db.models.workflow_registry import WorkflowRegistryEntryRow
from app.db.session import get_session_factory
from app.schemas.deployments import NormalizedDeploymentEvent
from app.services.analytics_sqlite_deployment_adapter import (
    collect_normalized_deployments_from_runs,
    workflow_run_to_github_payload,
)
from app.services.dora_workflow_config import (
    ensure_icp_seeds_in_store,
    entry_to_deployment_config,
    is_dora_eligible_entry,
)
from app.services.lead_time_commit_sync_service import (
    ENTITY_COMMIT_PRS,
    ENTITY_SNAPSHOTS,
    normalize_compare_pair,
    pair_key,
    pair_membership_known,
)
from app.services.pr_graph_sync_service import (
    ENTITY_FILES,
    ENTITY_PRS,
    ENTITY_REVIEWS,
    ENTITY_TIMELINE,
)
from app.services.workflow_registry_store import (
    WorkflowRegistryStoreProtocol,
    create_workflow_registry_store,
)

SessionFactory = Callable[[], Session]

ENTITY_WORKFLOW_RUNS = "workflow_runs"
ENTITY_COMMIT_SNAPSHOTS = ENTITY_SNAPSHOTS
ENTITY_COMMIT_PULL_REQUESTS = ENTITY_COMMIT_PRS
ENTITY_PULL_REQUESTS = ENTITY_PRS
ENTITY_PR_REVIEWS = ENTITY_REVIEWS
ENTITY_PR_FILES = ENTITY_FILES
ENTITY_PR_TIMELINE = ENTITY_TIMELINE

SyncCompletenessLabel = Literal["complete", "partial", "failed", "unknown"]


def _ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


@dataclass(frozen=True, slots=True)
class EntitySyncFreshness:
    """Sync completeness / freshness for one repository entity type."""

    entity_type: str
    completeness: SyncCompletenessLabel
    last_success_at: datetime | None = None
    last_attempt_at: datetime | None = None
    watermark_at: datetime | None = None
    rows_upserted: int = 0
    error_summary: str | None = None
    warnings: list[str] = field(default_factory=list)
    connection_id: str | None = None
    cursor_incomplete: bool = False


@dataclass(frozen=True, slots=True)
class SqliteDeploymentQueryResult:
    """Normalized deployment events loaded from SQLite (no GitHub)."""

    repository: Repository | None
    configured: bool
    configuration_message: str | None
    events: list[NormalizedDeploymentEvent]
    eligible_workflows: list[DeploymentWorkflowConfig]
    workflow_runs_loaded: int
    sync_status: EntitySyncFreshness | None
    notes: list[str] = field(default_factory=list)
    # True when sync metadata says workflow_runs are incomplete/failed/unknown.
    data_incomplete: bool = False
    data_missing: bool = False


@dataclass(frozen=True, slots=True)
class ComparePairOutcome:
    """Durable compare-pair outcome from ``sync_checkpoints.cursor_json`` (v2)."""

    previous_sha: str
    head_sha: str
    component: str
    status: str
    comparison_complete: bool
    commits_returned: int
    commits_total_reported: int | None
    commit_shas: list[str]
    membership_known: bool
    cursor_version: int | None = None

    @property
    def pair_key(self) -> str:
        return pair_key(self.previous_sha, self.head_sha, self.component)


class AnalyticsSqliteDataProvider:
    """Read-only SQLite access for analytics inputs.

    Intentionally has no ``GitHubClient`` dependency and must not import one.
    """

    def __init__(
        self,
        settings: Settings,
        registry_store: WorkflowRegistryStoreProtocol | None = None,
        *,
        session_factory: SessionFactory | None = None,
    ) -> None:
        self._settings = settings
        self._registry_store = registry_store or create_workflow_registry_store(settings)
        self._session_factory = session_factory

    def _session(self) -> Session:
        if self._session_factory is not None:
            return self._session_factory()
        return get_session_factory()()

    # --- Catalogue ----------------------------------------------------------

    def get_repository_by_full_name(self, full_name: str) -> Repository | None:
        key = full_name.strip()
        session = self._session()
        try:
            return session.scalar(
                select(Repository)
                .options(selectinload(Repository.connection_links))
                .where(Repository.full_name == key)
            )
        finally:
            session.close()

    def list_repositories(
        self,
        *,
        organisation: str | None = None,
        repository: str | None = None,
        require_connection: bool = True,
    ) -> list[Repository]:
        session = self._session()
        try:
            stmt = select(Repository).options(
                selectinload(Repository.connection_links),
                selectinload(Repository.organisation_links),
            )
            repos = list(session.scalars(stmt).all())
        finally:
            session.close()

        org = (organisation or "").strip().lower()
        repo_filter = (repository or "").strip().lower()
        selected: list[Repository] = []
        for repo in repos:
            if require_connection and not repo.connection_links:
                continue
            if org and repo.owner_login.lower() != org and org not in repo.full_name.lower():
                # Also allow org via organisation_links.
                linked = any(
                    link.org_login.lower() == org for link in repo.organisation_links
                )
                if not linked:
                    continue
            if (
                repo_filter
                and repo.full_name.lower() != repo_filter
                and repo.name.lower() != repo_filter
            ):
                continue
            selected.append(repo)
        selected.sort(key=lambda item: item.full_name.lower())
        return selected

    def list_organisations(self) -> list[Organisation]:
        session = self._session()
        try:
            return list(session.scalars(select(Organisation)).all())
        finally:
            session.close()

    def list_organisation_repository_links(
        self, org_login: str
    ) -> list[RepositoryOrganisation]:
        key = org_login.strip()
        session = self._session()
        try:
            return list(
                session.scalars(
                    select(RepositoryOrganisation).where(
                        RepositoryOrganisation.org_login == key
                    )
                ).all()
            )
        finally:
            session.close()

    # --- Registry (eligibility via existing helpers; same SoT as live) ------

    def list_dora_eligible_workflows(
        self, repository_full_name: str
    ) -> list[DeploymentWorkflowConfig]:
        """Reuse Phase 4 eligibility — no new interpretation."""
        entries = ensure_icp_seeds_in_store(self._registry_store)
        key = repository_full_name.strip().lower()
        configs: list[DeploymentWorkflowConfig] = []
        for entry in entries:
            if entry.repository_full_name.strip().lower() != key:
                continue
            if not is_dora_eligible_entry(entry):
                continue
            config = entry_to_deployment_config(entry)
            if config is not None:
                configs.append(config)
        configs.sort(
            key=lambda item: (item.environment, item.component, item.workflow_path)
        )
        return configs

    def list_registry_rows_for_repository(
        self, repository_full_name: str
    ) -> list[WorkflowRegistryEntryRow]:
        """Optional SQLite registry mirror rows (may be empty if SoT is encrypted file)."""
        key = repository_full_name.strip()
        session = self._session()
        try:
            return list(
                session.scalars(
                    select(WorkflowRegistryEntryRow).where(
                        WorkflowRegistryEntryRow.repository_full_name == key
                    )
                ).all()
            )
        finally:
            session.close()

    # --- Sync freshness -----------------------------------------------------

    def get_entity_sync_freshness(
        self,
        repository: Repository,
        entity_type: str = ENTITY_WORKFLOW_RUNS,
    ) -> EntitySyncFreshness:
        session = self._session()
        try:
            status = session.scalar(
                select(SyncEntityStatus).where(
                    SyncEntityStatus.repository_id == repository.id,
                    SyncEntityStatus.entity_type == entity_type,
                )
            )
            checkpoint = session.scalar(
                select(SyncCheckpoint).where(
                    SyncCheckpoint.scope_type == "repository",
                    SyncCheckpoint.scope_key == repository.full_name.lower(),
                    SyncCheckpoint.entity_type == entity_type,
                )
            )
        finally:
            session.close()

        completeness_raw = (status.completeness if status else None) or "unknown"
        if completeness_raw not in {"complete", "partial", "failed", "unknown"}:
            completeness_raw = "unknown"
        cursor = checkpoint.cursor_json if checkpoint else None
        incomplete = bool(isinstance(cursor, dict) and cursor.get("incomplete"))
        warnings: list[str] = []
        if status and isinstance(status.warning_codes_json, list):
            warnings = [str(item) for item in status.warning_codes_json]
        return EntitySyncFreshness(
            entity_type=entity_type,
            completeness=completeness_raw,  # type: ignore[arg-type]
            last_success_at=_ensure_utc(status.last_success_at if status else None),
            last_attempt_at=_ensure_utc(status.last_attempt_at if status else None),
            watermark_at=_ensure_utc(checkpoint.watermark_at if checkpoint else None),
            rows_upserted=status.rows_upserted if status else 0,
            error_summary=status.error_summary if status else None,
            warnings=warnings,
            connection_id=status.connection_id if status else None,
            cursor_incomplete=incomplete,
        )

    # --- Workflow runs ------------------------------------------------------

    def list_workflow_runs(
        self,
        repository_id: int,
        *,
        range_from: datetime | None = None,
        range_to: datetime | None = None,
    ) -> list[WorkflowRun]:
        """Load persisted runs. Optional filter uses effective-time semantics.

        Rows with no usable timestamp are retained (matches live deployment
        ``_in_date_range`` behaviour for undated events).
        """
        session = self._session()
        try:
            rows = list(
                session.scalars(
                    select(WorkflowRun).where(WorkflowRun.repository_id == repository_id)
                ).all()
            )
        finally:
            session.close()

        if range_from is None and range_to is None:
            return rows

        from_dt = _ensure_utc(range_from)
        to_dt = _ensure_utc(range_to)
        filtered: list[WorkflowRun] = []
        for row in rows:
            stamp = (
                _ensure_utc(row.completed_at)
                or _ensure_utc(row.updated_at)
                or _ensure_utc(row.run_started_at)
                or _ensure_utc(row.created_at)
            )
            if stamp is None:
                filtered.append(row)
                continue
            if from_dt is not None and stamp < from_dt:
                continue
            if to_dt is not None and stamp >= to_dt:
                continue
            filtered.append(row)
        return filtered

    # --- Normalized deployments (Phase 7.1) ---------------------------------

    def collect_normalized_deployments(
        self,
        *,
        owner: str,
        repo: str,
        range_from: datetime | None = None,
        range_to: datetime | None = None,
        environment: str | None = None,
        component: str | None = None,
        status: str | None = None,
    ) -> SqliteDeploymentQueryResult:
        """Build ``NormalizedDeploymentEvent`` list from SQLite + registry rules.

        Does not call GitHub. Missing/incomplete sync is surfaced explicitly;
        callers must not fall back to live GitHub from this result.
        """
        notes: list[str] = []
        full_name = f"{owner.strip()}/{repo.strip()}"
        repository = self.get_repository_by_full_name(full_name)
        if repository is None:
            return SqliteDeploymentQueryResult(
                repository=None,
                configured=False,
                configuration_message=(
                    f"Repository {full_name} is not present in the SQLite catalogue."
                ),
                events=[],
                eligible_workflows=[],
                workflow_runs_loaded=0,
                sync_status=None,
                notes=[
                    "Catalogue miss — analytics_read_from_sqlite must not fall back to GitHub."
                ],
                data_incomplete=True,
                data_missing=True,
            )

        workflows = self.list_dora_eligible_workflows(repository.full_name)
        if environment:
            workflows = [w for w in workflows if w.environment == environment]
        if component:
            workflows = [w for w in workflows if w.component == component]

        sync_status = self.get_entity_sync_freshness(repository, ENTITY_WORKFLOW_RUNS)
        data_incomplete = (
            sync_status.completeness != "complete" or sync_status.cursor_incomplete
        )
        if sync_status.completeness == "unknown" and sync_status.last_attempt_at is None:
            notes.append(
                "No workflow_runs sync status recorded; persisted history may be empty."
            )
            data_incomplete = True
        elif sync_status.completeness == "partial":
            notes.append("workflow_runs sync is partial; treat samples as incomplete.")
        elif sync_status.completeness == "failed":
            notes.append("workflow_runs sync last completed as failed.")
        if sync_status.cursor_incomplete:
            notes.append("workflow_runs checkpoint cursor marked incomplete.")

        if not workflows:
            return SqliteDeploymentQueryResult(
                repository=repository,
                configured=False,
                configuration_message=(
                    "No DORA-eligible deployment workflows are configured for this "
                    "repository in the workflow registry."
                ),
                events=[],
                eligible_workflows=[],
                workflow_runs_loaded=0,
                sync_status=sync_status,
                notes=notes,
                data_incomplete=data_incomplete,
                data_missing=False,
            )

        runs = self.list_workflow_runs(
            repository.id,
            range_from=range_from,
            range_to=range_to,
        )
        if not runs:
            notes.append("No persisted workflow_runs matched the query filters.")
            data_missing = True
        else:
            data_missing = False

        events = collect_normalized_deployments_from_runs(
            runs,
            workflows=workflows,
            owner=repository.owner_login,
            repo=repository.name,
            range_from=range_from,
            range_to=range_to,
            status=status,
        )
        # Deduplicate by run_id (same as live collection).
        seen: set[int] = set()
        unique: list[NormalizedDeploymentEvent] = []
        for event in events:
            if event.run_id in seen:
                continue
            seen.add(event.run_id)
            unique.append(event)
        unique.sort(
            key=lambda e: (
                e.completed_at or e.updated_at or e.run_started_at or e.created_at or datetime.min.replace(tzinfo=timezone.utc),
                e.run_id,
            )
        )

        return SqliteDeploymentQueryResult(
            repository=repository,
            configured=True,
            configuration_message=None,
            events=unique,
            eligible_workflows=workflows,
            workflow_runs_loaded=len(runs),
            sync_status=sync_status,
            notes=notes,
            data_incomplete=data_incomplete,
            data_missing=data_missing,
        )

    # --- Commit snapshots / compare pairs (Phase 7.3) -----------------------

    def list_commit_snapshots(
        self,
        repository_id: int,
        *,
        shas: Iterable[str] | None = None,
    ) -> list[CommitSnapshot]:
        """Load persisted commit snapshots; optionally filter by SHA set."""
        wanted: set[str] | None = None
        if shas is not None:
            wanted = {str(s).strip() for s in shas if str(s).strip()}
            if not wanted:
                return []
        session = self._session()
        try:
            rows = list(
                session.scalars(
                    select(CommitSnapshot).where(
                        CommitSnapshot.repository_id == repository_id
                    )
                ).all()
            )
        finally:
            session.close()
        if wanted is None:
            return rows
        return [row for row in rows if row.sha in wanted]

    def list_commit_pull_requests(
        self,
        repository_id: int,
        *,
        shas: Iterable[str] | None = None,
    ) -> list[CommitPullRequest]:
        """Load optional commit→PR associations; independent of snapshot sync."""
        wanted: set[str] | None = None
        if shas is not None:
            wanted = {str(s).strip() for s in shas if str(s).strip()}
            if not wanted:
                return []
        session = self._session()
        try:
            rows = list(
                session.scalars(
                    select(CommitPullRequest).where(
                        CommitPullRequest.repository_id == repository_id
                    )
                ).all()
            )
        finally:
            session.close()
        if wanted is None:
            return rows
        return [row for row in rows if row.sha in wanted]

    def list_compare_pair_outcomes(
        self,
        repository: Repository,
    ) -> list[ComparePairOutcome]:
        """Read durable compare-pair outcomes from the commit_snapshots checkpoint.

        v1 pairs without ``commit_shas`` are returned with ``membership_known=False``.
        Missing cursor yields an empty list (unknown — callers must not invent
        membership from flat snapshots).
        """
        session = self._session()
        try:
            checkpoint = session.scalar(
                select(SyncCheckpoint).where(
                    SyncCheckpoint.scope_type == "repository",
                    SyncCheckpoint.scope_key == repository.full_name.lower(),
                    SyncCheckpoint.entity_type == ENTITY_COMMIT_SNAPSHOTS,
                )
            )
        finally:
            session.close()

        if checkpoint is None or not isinstance(checkpoint.cursor_json, dict):
            return []
        cursor = checkpoint.cursor_json
        try:
            version = int(cursor.get("version")) if cursor.get("version") is not None else None
        except (TypeError, ValueError):
            version = None
        raw_pairs = cursor.get("compare_pairs") or []
        if not isinstance(raw_pairs, list):
            return []

        outcomes: list[ComparePairOutcome] = []
        seen: set[str] = set()
        for item in raw_pairs:
            normalised = normalize_compare_pair(item if isinstance(item, dict) else None)
            if normalised is None:
                continue
            key = pair_key(
                normalised["previous_sha"],
                normalised["head_sha"],
                normalised["component"],
            )
            if key in seen:
                continue
            seen.add(key)
            known = pair_membership_known(normalised)
            outcomes.append(
                ComparePairOutcome(
                    previous_sha=normalised["previous_sha"],
                    head_sha=normalised["head_sha"],
                    component=normalised["component"],
                    status=str(normalised.get("status") or "pending"),
                    comparison_complete=bool(normalised.get("comparison_complete")),
                    commits_returned=int(normalised.get("commits_returned") or 0),
                    commits_total_reported=normalised.get("commits_total_reported"),
                    commit_shas=list(normalised.get("commit_shas") or []) if known else [],
                    membership_known=known,
                    cursor_version=version,
                )
            )
        return outcomes

    def get_compare_pair_outcome(
        self,
        repository: Repository,
        *,
        previous_sha: str,
        head_sha: str,
        component: str,
    ) -> ComparePairOutcome | None:
        """Lookup one durable pair; ``None`` means missing/unknown (not empty-complete)."""
        key = pair_key(previous_sha, head_sha, component)
        for outcome in self.list_compare_pair_outcomes(repository):
            if outcome.pair_key == key:
                return outcome
        return None

    def get_commit_snapshots_sync_freshness(
        self,
        repository: Repository,
    ) -> EntitySyncFreshness:
        return self.get_entity_sync_freshness(repository, ENTITY_COMMIT_SNAPSHOTS)

    def get_commit_pull_requests_sync_freshness(
        self,
        repository: Repository,
    ) -> EntitySyncFreshness:
        """PR association freshness — independent of commit snapshot completeness."""
        return self.get_entity_sync_freshness(repository, ENTITY_COMMIT_PULL_REQUESTS)

    # --- Pull request graph (Phase 7.4) --------------------------------------

    def list_repositories_for_organisation(
        self,
        organisation_login: str,
    ) -> list[Repository]:
        """Catalogue repositories linked to an organisation login."""
        login = organisation_login.strip()
        session = self._session()
        try:
            rows = list(
                session.scalars(
                    select(Repository)
                    .join(
                        RepositoryOrganisation,
                        RepositoryOrganisation.repository_id == Repository.id,
                    )
                    .where(RepositoryOrganisation.org_login == login)
                    .options(selectinload(Repository.connection_links))
                ).all()
            )
            if rows:
                return rows
            # Case-insensitive fallback.
            all_links = list(session.scalars(select(RepositoryOrganisation)).all())
            repo_ids = {
                link.repository_id
                for link in all_links
                if link.org_login.lower() == login.lower()
            }
            if not repo_ids:
                return []
            return list(
                session.scalars(
                    select(Repository)
                    .where(Repository.id.in_(repo_ids))
                    .options(selectinload(Repository.connection_links))
                ).all()
            )
        finally:
            session.close()

    def list_pull_requests_for_repository(
        self,
        repository_id: int,
        *,
        state: str | None = None,
    ) -> list[PullRequest]:
        session = self._session()
        try:
            stmt = select(PullRequest).where(PullRequest.repository_id == repository_id)
            if state is not None:
                stmt = stmt.where(PullRequest.state == state)
            return list(session.scalars(stmt).all())
        finally:
            session.close()

    def list_merged_pull_requests_in_range(
        self,
        repository_id: int,
        *,
        range_from: datetime,
        range_to: datetime,
    ) -> list[PullRequest]:
        """PRs with ``merged_at`` in ``[range_from, range_to)`` (UTC-aware compare)."""
        from_dt = _ensure_utc(range_from)
        to_dt = _ensure_utc(range_to)
        assert from_dt is not None and to_dt is not None
        session = self._session()
        try:
            rows = list(
                session.scalars(
                    select(PullRequest).where(
                        PullRequest.repository_id == repository_id,
                        PullRequest.merged_at.is_not(None),
                    )
                ).all()
            )
        finally:
            session.close()
        result: list[PullRequest] = []
        for row in rows:
            merged = _ensure_utc(row.merged_at)
            if merged is None:
                continue
            if from_dt <= merged < to_dt:
                result.append(row)
        result.sort(
            key=lambda r: (_ensure_utc(r.merged_at) or datetime.min.replace(tzinfo=timezone.utc), r.number)
        )
        return result

    def list_reviews_for_pull_requests(
        self,
        pull_request_ids: Iterable[int],
    ) -> list[PullRequestReview]:
        ids = [int(i) for i in pull_request_ids]
        if not ids:
            return []
        session = self._session()
        try:
            return list(
                session.scalars(
                    select(PullRequestReview).where(
                        PullRequestReview.pull_request_id.in_(ids)
                    )
                ).all()
            )
        finally:
            session.close()

    def list_files_for_pull_requests(
        self,
        pull_request_ids: Iterable[int],
    ) -> list[PullRequestFile]:
        ids = [int(i) for i in pull_request_ids]
        if not ids:
            return []
        session = self._session()
        try:
            return list(
                session.scalars(
                    select(PullRequestFile).where(
                        PullRequestFile.pull_request_id.in_(ids)
                    )
                ).all()
            )
        finally:
            session.close()

    def list_timeline_events_for_pull_requests(
        self,
        pull_request_ids: Iterable[int],
    ) -> list[PullRequestTimelineEvent]:
        ids = [int(i) for i in pull_request_ids]
        if not ids:
            return []
        session = self._session()
        try:
            return list(
                session.scalars(
                    select(PullRequestTimelineEvent).where(
                        PullRequestTimelineEvent.pull_request_id.in_(ids)
                    )
                ).all()
            )
        finally:
            session.close()

    def collect_pr_workflow_graph(
        self,
        *,
        owner: str,
        repo: str,
        range_from: datetime,
        range_to: datetime,
    ) -> SqlitePrWorkflowQueryResult:
        """Load open + merged-in-window PRs with reviews/timeline in bulk (no N+1)."""
        notes: list[str] = []
        full_name = f"{owner.strip()}/{repo.strip()}"
        repository = self.get_repository_by_full_name(full_name)
        if repository is None:
            return SqlitePrWorkflowQueryResult(
                repository=None,
                open_prs=[],
                merged_in_window=[],
                reviews_by_pr_id={},
                files_by_pr_id={},
                timeline_by_pr_id={},
                pr_sync=None,
                reviews_sync=None,
                files_sync=None,
                timeline_sync=None,
                notes=[
                    "Catalogue miss — analytics_read_from_sqlite must not fall back to GitHub."
                ],
                data_missing=True,
                pr_collection_incomplete=True,
                reviews_incomplete=True,
                files_incomplete=True,
                timeline_incomplete=True,
            )

        pr_sync = self.get_entity_sync_freshness(repository, ENTITY_PULL_REQUESTS)
        reviews_sync = self.get_entity_sync_freshness(repository, ENTITY_PR_REVIEWS)
        files_sync = self.get_entity_sync_freshness(repository, ENTITY_PR_FILES)
        timeline_sync = self.get_entity_sync_freshness(repository, ENTITY_PR_TIMELINE)

        def _incomplete(status: EntitySyncFreshness) -> bool:
            return (
                status.completeness != "complete"
                or status.cursor_incomplete
                or (status.completeness == "unknown" and status.last_attempt_at is None)
            )

        pr_incomplete = _incomplete(pr_sync)
        reviews_incomplete = _incomplete(reviews_sync)
        files_incomplete = _incomplete(files_sync)
        timeline_incomplete = _incomplete(timeline_sync)

        if pr_sync.completeness == "unknown" and pr_sync.last_attempt_at is None:
            notes.append("No pull_requests sync status recorded; PR history may be empty.")
        elif pr_incomplete:
            notes.append("pull_requests sync is incomplete; PR workflow samples may be partial.")
        if reviews_incomplete:
            notes.append("pull_request_reviews sync is incomplete.")
        if files_incomplete:
            notes.append("pull_request_files sync is incomplete.")
        if timeline_incomplete:
            notes.append("pull_request_timeline_events sync is incomplete.")

        open_prs = self.list_pull_requests_for_repository(repository.id, state="open")
        merged = self.list_merged_pull_requests_in_range(
            repository.id, range_from=range_from, range_to=range_to
        )

        candidate_ids = {pr.id for pr in open_prs} | {pr.id for pr in merged}
        reviews = self.list_reviews_for_pull_requests(candidate_ids)
        files = self.list_files_for_pull_requests(candidate_ids)
        timeline = self.list_timeline_events_for_pull_requests(candidate_ids)

        reviews_by: dict[int, list[PullRequestReview]] = {i: [] for i in candidate_ids}
        for row in reviews:
            reviews_by.setdefault(row.pull_request_id, []).append(row)
        files_by: dict[int, list[PullRequestFile]] = {i: [] for i in candidate_ids}
        for row in files:
            files_by.setdefault(row.pull_request_id, []).append(row)
        timeline_by: dict[int, list[PullRequestTimelineEvent]] = {
            i: [] for i in candidate_ids
        }
        for row in timeline:
            timeline_by.setdefault(row.pull_request_id, []).append(row)

        data_missing = not open_prs and not merged and pr_incomplete

        return SqlitePrWorkflowQueryResult(
            repository=repository,
            open_prs=open_prs,
            merged_in_window=merged,
            reviews_by_pr_id=reviews_by,
            files_by_pr_id=files_by,
            timeline_by_pr_id=timeline_by,
            pr_sync=pr_sync,
            reviews_sync=reviews_sync,
            files_sync=files_sync,
            timeline_sync=timeline_sync,
            notes=notes,
            data_missing=data_missing,
            pr_collection_incomplete=pr_incomplete,
            reviews_incomplete=reviews_incomplete,
            files_incomplete=files_incomplete,
            timeline_incomplete=timeline_incomplete,
        )

    def collect_churn_revisit_graph(
        self,
        *,
        owner: str,
        repo: str,
        lookback_from: datetime,
        range_to: datetime,
    ) -> SqliteChurnRevisitQueryResult:
        """Load merged PRs in ``[lookback_from, range_to)`` with file rows (bulk).

        Code Churn / File Revisit use PR additions/deletions and PR file paths —
        the same sources as the live ``ChurnRevisitService`` (not commit diffs).
        """
        notes: list[str] = []
        full_name = f"{owner.strip()}/{repo.strip()}"
        repository = self.get_repository_by_full_name(full_name)
        if repository is None:
            return SqliteChurnRevisitQueryResult(
                repository=None,
                merged_prs=[],
                files_by_pr_id={},
                pr_sync=None,
                files_sync=None,
                notes=[
                    "Catalogue miss — analytics_read_from_sqlite must not fall back to GitHub."
                ],
                data_missing=True,
                pr_collection_incomplete=True,
                files_incomplete=True,
            )

        pr_sync = self.get_entity_sync_freshness(repository, ENTITY_PULL_REQUESTS)
        files_sync = self.get_entity_sync_freshness(repository, ENTITY_PR_FILES)

        def _incomplete(status: EntitySyncFreshness) -> bool:
            return (
                status.completeness != "complete"
                or status.cursor_incomplete
                or (status.completeness == "unknown" and status.last_attempt_at is None)
            )

        pr_incomplete = _incomplete(pr_sync)
        files_incomplete = _incomplete(files_sync)
        if pr_sync.completeness == "unknown" and pr_sync.last_attempt_at is None:
            notes.append(
                "No pull_requests sync status recorded; churn/revisit history may be empty."
            )
        elif pr_incomplete:
            notes.append(
                "pull_requests sync is incomplete; Code Churn / File Revisit may be partial."
            )
        if files_incomplete:
            notes.append(
                "pull_request_files sync is incomplete; File Revisit may be partial."
            )

        merged = self.list_merged_pull_requests_in_range(
            repository.id,
            range_from=lookback_from,
            range_to=range_to,
        )
        # Exclude drafts (same as live churn/revisit).
        merged = [pr for pr in merged if not bool(pr.draft)]
        ids = [pr.id for pr in merged]
        files = self.list_files_for_pull_requests(ids)
        files_by: dict[int, list[PullRequestFile]] = {i: [] for i in ids}
        for row in files:
            files_by.setdefault(row.pull_request_id, []).append(row)

        return SqliteChurnRevisitQueryResult(
            repository=repository,
            merged_prs=merged,
            files_by_pr_id=files_by,
            pr_sync=pr_sync,
            files_sync=files_sync,
            notes=notes,
            data_missing=not merged and pr_incomplete,
            pr_collection_incomplete=pr_incomplete,
            files_incomplete=files_incomplete,
        )


@dataclass(frozen=True, slots=True)
class SqlitePrWorkflowQueryResult:
    """PR workflow inputs loaded from SQLite for the eight migrated metrics."""

    repository: Repository | None
    open_prs: list[PullRequest]
    merged_in_window: list[PullRequest]
    reviews_by_pr_id: dict[int, list[PullRequestReview]]
    files_by_pr_id: dict[int, list[PullRequestFile]]
    timeline_by_pr_id: dict[int, list[PullRequestTimelineEvent]]
    pr_sync: EntitySyncFreshness | None
    reviews_sync: EntitySyncFreshness | None
    files_sync: EntitySyncFreshness | None
    timeline_sync: EntitySyncFreshness | None
    notes: list[str] = field(default_factory=list)
    data_missing: bool = False
    pr_collection_incomplete: bool = False
    reviews_incomplete: bool = False
    files_incomplete: bool = False
    timeline_incomplete: bool = False


@dataclass(frozen=True, slots=True)
class SqliteChurnRevisitQueryResult:
    """Merged PRs + file lists for Code Churn / File Revisit (Phase 7.5).

    Matches the live calculation's PR-level sources (not commit-level diffs).
    """

    repository: Repository | None
    merged_prs: list[PullRequest]
    files_by_pr_id: dict[int, list[PullRequestFile]]
    pr_sync: EntitySyncFreshness | None
    files_sync: EntitySyncFreshness | None
    notes: list[str] = field(default_factory=list)
    data_missing: bool = False
    pr_collection_incomplete: bool = False
    files_incomplete: bool = False


__all__ = [
    "AnalyticsSqliteDataProvider",
    "ComparePairOutcome",
    "ENTITY_COMMIT_PULL_REQUESTS",
    "ENTITY_COMMIT_SNAPSHOTS",
    "ENTITY_PR_FILES",
    "ENTITY_PR_REVIEWS",
    "ENTITY_PR_TIMELINE",
    "ENTITY_PULL_REQUESTS",
    "ENTITY_WORKFLOW_RUNS",
    "EntitySyncFreshness",
    "SessionFactory",
    "SqliteChurnRevisitQueryResult",
    "SqliteDeploymentQueryResult",
    "SqlitePrWorkflowQueryResult",
    "workflow_run_to_github_payload",
]
