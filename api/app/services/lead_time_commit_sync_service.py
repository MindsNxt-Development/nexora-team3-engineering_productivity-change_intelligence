"""Phase 6 / 7.3 — synchronise lead-time commit snapshots into SQLite.

Collection scope: DORA-eligible catalogue repositories (same registry helpers
as Phase 4). Persists compare-derived commit facts and optional commit→PR
links.

Compare-pair completeness is tracked in versioned ``sync_checkpoints.cursor_json``
(no ``commit_compare_results`` table). Schema version ``CURSOR_SCHEMA_VERSION``.

Phase 7.3 cursor v2: cumulative pair outcomes with ``commit_shas`` membership.
Analytics date ranges are unbounded (``resolve_date_range`` has no max), so
pair records are **not** pruned.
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
from app.db.models import Repository, WorkflowRun
from app.db.models.commit_snapshots import CommitPullRequest, CommitSnapshot
from app.db.models.sync import SyncCheckpoint, SyncEntityStatus, SyncJob
from app.db.session import get_session_factory
from app.schemas.sync import (
    LeadTimeCommitSyncResponse,
    RepositorySyncResult,
    SyncCompleteness,
    SyncJobStatus,
    SyncMode,
)
from app.services.deployment_service import (
    format_created_range,
    normalize_deployment_status,
    parse_github_datetime,
)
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

ENTITY_SNAPSHOTS = "commit_snapshots"
ENTITY_COMMIT_PRS = "commit_pull_requests"
JOB_TYPE = "lead_time_commits_sync"

# Versioned cursor_json schema for compare-pair / PR-lookup resume.
# Fields (commit_snapshots checkpoint) — schema version 2:
#   version (int), mode, connection_id, incomplete (bool),
#   compare_pairs: list[{
#     previous_sha, head_sha, component,
#     commit_shas: list[str],  # durable membership (empty for identical_sha)
#     commits_returned, commits_total_reported, comparison_complete, status
#     # status: complete|truncated|failed|identical_sha|pending
#   }],
#   incomplete_pairs: same shape subset still needing resume,
#   rate_limit_reset_at: iso str | null
# v1 cursors (no commit_shas) are accepted; such pairs are treated as
# unknown/incomplete until re-synced.
# Fields (commit_pull_requests checkpoint):
#   version, mode, connection_id, incomplete,
#   pending_shas: list[str], lookups_attempted/succeeded/failed,
#   rate_limit_reset_at
#
# Retention: analytics ``from``/``to`` is unbounded and baseline lookback may be
# up to 365 days; safe permanent pruning cannot be established → no pruning.
CURSOR_SCHEMA_VERSION = 2


def pair_key(previous_sha: str, head_sha: str, component: str) -> str:
    """Stable compare-pair identity used for cursor merge and lookups."""
    return f"{component}:{previous_sha}...{head_sha}"


def pair_membership_known(pair: dict[str, Any]) -> bool:
    """True when durable SHA membership is present (v2) or identical-SHA.

    v1 pairs without ``commit_shas`` are unknown — never treat as empty-complete.
    """
    status = str(pair.get("status") or "")
    if status == "identical_sha":
        return True
    if "commit_shas" not in pair:
        return False
    return isinstance(pair.get("commit_shas"), list)


def normalize_compare_pair(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    """Normalise one pair dict; return None if required identity fields are missing."""
    if not isinstance(raw, dict):
        return None
    prev = str(raw.get("previous_sha") or "").strip()
    head = str(raw.get("head_sha") or "").strip()
    component = str(raw.get("component") or "").strip() or "unknown"
    if not prev or not head:
        return None
    status = str(raw.get("status") or "pending").strip() or "pending"
    commit_shas_raw = raw.get("commit_shas")
    commit_shas: list[str] | None
    if isinstance(commit_shas_raw, list):
        seen: set[str] = set()
        commit_shas = []
        for item in commit_shas_raw:
            sha = str(item or "").strip()
            if sha and sha not in seen:
                seen.add(sha)
                commit_shas.append(sha)
    else:
        commit_shas = None  # v1 / unknown membership

    try:
        commits_returned = int(raw.get("commits_returned") or 0)
    except (TypeError, ValueError):
        commits_returned = 0
    total_reported = raw.get("commits_total_reported")
    try:
        total_reported_int = int(total_reported) if total_reported is not None else None
    except (TypeError, ValueError):
        total_reported_int = None

    comparison_complete = bool(raw.get("comparison_complete"))
    if status == "identical_sha":
        comparison_complete = True
        if commit_shas is None:
            commit_shas = []
        commits_returned = 0
        total_reported_int = 0

    pair: dict[str, Any] = {
        "previous_sha": prev,
        "head_sha": head,
        "component": component,
        "commits_returned": commits_returned,
        "commits_total_reported": total_reported_int,
        "comparison_complete": comparison_complete,
        "status": status,
    }
    if commit_shas is not None:
        pair["commit_shas"] = commit_shas
    return pair


def pair_needs_resume(pair: dict[str, Any]) -> bool:
    """Whether a stored pair still needs compare work (including v1 unknown membership)."""
    status = str(pair.get("status") or "pending")
    if status == "identical_sha":
        return False
    if status in {"pending", "failed", "truncated"}:
        return True
    if status == "complete" and not pair_membership_known(pair):
        # v1 "complete" without commit_shas — re-sync required for analytics durability.
        return True
    if status == "complete" and not bool(pair.get("comparison_complete")):
        return True
    return False


def _pair_is_durable_success(pair: dict[str, Any]) -> bool:
    status = str(pair.get("status") or "")
    if status == "identical_sha":
        return True
    if status in {"complete", "truncated"} and pair_membership_known(pair):
        return True
    return False


def merge_compare_pair_outcomes(
    prior_pairs: list[dict[str, Any]],
    new_pairs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge by stable pair key. Newer outcomes overwrite; prior-only pairs retained.

    Weak pending/failed records without usable membership must not erase a durable
    complete/truncated/identical outcome (e.g. rate-limit mid-attempt).

    No pruning: analytics windows are unbounded, so all durable pairs are kept.
    """
    merged: dict[str, dict[str, Any]] = {}
    for raw in prior_pairs:
        pair = normalize_compare_pair(raw)
        if pair is None:
            continue
        merged[pair_key(pair["previous_sha"], pair["head_sha"], pair["component"])] = pair
    for raw in new_pairs:
        pair = normalize_compare_pair(raw)
        if pair is None:
            continue
        key = pair_key(pair["previous_sha"], pair["head_sha"], pair["component"])
        prior = merged.get(key)
        if prior is not None and _pair_is_durable_success(prior):
            new_status = str(pair.get("status") or "")
            if new_status in {"pending", "failed"} and not (
                pair_membership_known(pair) and pair.get("commit_shas")
            ):
                # Keep prior durable membership/status; resume uses incomplete_pairs.
                continue
            if new_status == "pending" and prior.get("status") == "complete":
                continue
        merged[key] = pair
    return list(merged.values())


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _sanitize_error(exc: BaseException) -> str:
    message = getattr(exc, "message", None) or str(exc) or exc.__class__.__name__
    text = str(message)
    lowered = text.lower()
    if "token" in lowered or "bearer" in lowered or "pat" in lowered:
        return exc.__class__.__name__
    return text[:500]


def _run_effective_at(row: WorkflowRun | dict[str, Any]) -> datetime | None:
    if isinstance(row, WorkflowRun):
        return (
            _ensure_aware(row.completed_at)
            or _ensure_aware(row.updated_at)
            or _ensure_aware(row.run_started_at)
            or _ensure_aware(row.created_at)
        )
    return (
        parse_github_datetime(row.get("completed_at"))
        or parse_github_datetime(row.get("updated_at"))
        or parse_github_datetime(row.get("run_started_at"))
        or parse_github_datetime(row.get("created_at"))
    )


def _author_and_committer_dates(
    raw: dict[str, Any],
) -> tuple[datetime | None, datetime | None]:
    commit = raw.get("commit") if isinstance(raw.get("commit"), dict) else {}
    author = commit.get("author") if isinstance(commit.get("author"), dict) else {}
    committer = commit.get("committer") if isinstance(commit.get("committer"), dict) else {}
    author_date = parse_github_datetime(author.get("date"))
    committer_date = parse_github_datetime(committer.get("date"))
    if author_date is None and isinstance(raw.get("author"), dict):
        author_date = parse_github_datetime(raw["author"].get("date"))
    return author_date, committer_date


def _message_subject(raw: dict[str, Any]) -> str | None:
    commit = raw.get("commit") if isinstance(raw.get("commit"), dict) else {}
    message = commit.get("message")
    if message is None:
        return None
    text = str(message).strip()
    if not text:
        return None
    return text.splitlines()[0][:1024]


def _parent_count(raw: dict[str, Any]) -> int:
    parents = raw.get("parents")
    if not isinstance(parents, list):
        return 0
    return len(parents)


@dataclass
class _ProdSuccess:
    component: str
    head_sha: str
    effective_at: datetime
    run_id: int
    path: str | None = None


@dataclass
class _RepoSyncTotals:
    fetched: int = 0
    inserted: int = 0
    updated: int = 0
    compares_attempted: int = 0
    compares_succeeded: int = 0
    compares_failed: int = 0
    compares_truncated: int = 0
    commit_pr_lookups_attempted: int = 0
    commit_pr_links_fetched: int = 0
    snapshots_complete: bool = True
    pr_associations_complete: bool = True
    truncated: bool = False
    warnings: list[str] = field(default_factory=list)
    error_summary: str | None = None
    connection_id: str | None = None
    range_from: datetime | None = None
    range_to: datetime | None = None
    watermark_advanced: bool = False
    status: SyncJobStatus = "succeeded"
    completeness: SyncCompleteness = "complete"
    compare_pairs: list[dict[str, Any]] = field(default_factory=list)
    incomplete_pairs: list[dict[str, Any]] = field(default_factory=list)
    pending_pr_shas: list[str] = field(default_factory=list)
    snapshot_shas: list[str] = field(default_factory=list)
    max_deploy_at: datetime | None = None


class LeadTimeCommitSyncService:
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
        """Reuse Phase 4 DORA-eligibility helpers exactly."""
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
        now = _utc_now()
        to_dt = now
        checkpoint = session.scalar(
            select(SyncCheckpoint).where(
                SyncCheckpoint.scope_type == "repository",
                SyncCheckpoint.scope_key == repo.full_name.lower(),
                SyncCheckpoint.entity_type == ENTITY_SNAPSHOTS,
            )
        )
        has_watermark = checkpoint is not None and checkpoint.watermark_at is not None
        if mode == "initial" or not has_watermark:
            days = self._settings.sync_lead_time_commits_initial_days
            from_dt = now - timedelta(days=days)
            return from_dt, to_dt, "initial", True

        overlap = timedelta(days=self._settings.sync_lead_time_commits_overlap_days)
        watermark = _ensure_aware(checkpoint.watermark_at)
        assert watermark is not None
        from_dt = watermark - overlap
        return from_dt, to_dt, "incremental", False

    def _get_or_create_checkpoint(
        self,
        session: Session,
        repo: Repository,
        entity_type: str,
    ) -> SyncCheckpoint:
        row = session.scalar(
            select(SyncCheckpoint).where(
                SyncCheckpoint.scope_type == "repository",
                SyncCheckpoint.scope_key == repo.full_name.lower(),
                SyncCheckpoint.entity_type == entity_type,
            )
        )
        if row is None:
            row = SyncCheckpoint(
                scope_type="repository",
                scope_key=repo.full_name.lower(),
                entity_type=entity_type,
            )
            session.add(row)
            session.flush()
        return row

    def _get_or_create_entity_status(
        self,
        session: Session,
        repo: Repository,
        entity_type: str,
    ) -> SyncEntityStatus:
        row = session.scalar(
            select(SyncEntityStatus).where(
                SyncEntityStatus.repository_id == repo.id,
                SyncEntityStatus.entity_type == entity_type,
            )
        )
        if row is None:
            row = SyncEntityStatus(
                repository_id=repo.id,
                entity_type=entity_type,
            )
            session.add(row)
            session.flush()
        return row

    def _production_successes_from_db(
        self,
        session: Session,
        repo: Repository,
        workflows: list[DeploymentWorkflowConfig],
        *,
        fetch_from: datetime,
        fetch_to: datetime,
    ) -> list[_ProdSuccess]:
        path_to_workflow = {
            wf.workflow_path: wf for wf in workflows if wf.environment == "production"
        }
        filenames = {wf.workflow_filename for wf in path_to_workflow.values()}
        if not path_to_workflow:
            return []

        rows = session.scalars(
            select(WorkflowRun).where(WorkflowRun.repository_id == repo.id)
        ).all()
        successes: list[_ProdSuccess] = []
        for row in rows:
            path = row.path or ""
            workflow = path_to_workflow.get(path)
            if workflow is None:
                # Match by filename suffix when full path differs slightly.
                matched = None
                for wf in path_to_workflow.values():
                    if path.endswith(wf.workflow_filename) or path == wf.workflow_filename:
                        matched = wf
                        break
                if matched is None and row.name:
                    continue
                workflow = matched
            if workflow is None:
                continue
            if workflow.workflow_filename not in filenames:
                continue
            if (row.head_branch or "") != workflow.expected_branch:
                continue
            status = normalize_deployment_status(
                status=row.status,
                conclusion=row.conclusion,
            )
            if status != "success":
                continue
            effective = _run_effective_at(row)
            if effective is None:
                continue
            if effective < fetch_from or effective >= fetch_to:
                continue
            sha = (row.head_sha or "").strip()
            if not sha:
                continue
            successes.append(
                _ProdSuccess(
                    component=workflow.component,
                    head_sha=sha,
                    effective_at=effective,
                    run_id=row.github_run_id,
                    path=path,
                )
            )
        return successes

    async def _production_successes_live(
        self,
        client: GitHubClient,
        repo: Repository,
        workflows: list[DeploymentWorkflowConfig],
        *,
        fetch_from: datetime,
        fetch_to: datetime,
    ) -> tuple[list[_ProdSuccess], bool]:
        """Live-fetch Actions runs for this sync job only. Does not write workflow_runs."""
        created = format_created_range(fetch_from, fetch_to)
        max_pages = self._settings.sync_lead_time_workflow_runs_max_pages
        per_page = self._settings.sync_lead_time_workflow_runs_per_page
        successes: list[_ProdSuccess] = []
        truncated = False
        seen: set[int] = set()

        for workflow in workflows:
            if workflow.environment != "production":
                continue
            for page in range(1, max_pages + 1):
                try:
                    runs, has_next = await client.list_workflow_runs(
                        repo.owner_login,
                        repo.name,
                        workflow.workflow_filename,
                        page=page,
                        per_page=per_page,
                        branch=workflow.expected_branch,
                        created=created,
                        exclude_pull_requests=True,
                    )
                except NotFoundError:
                    break
                for raw in runs:
                    if not isinstance(raw, dict):
                        continue
                    try:
                        run_id = int(raw.get("id"))
                    except (TypeError, ValueError):
                        continue
                    if run_id in seen:
                        continue
                    if (str(raw.get("head_branch") or "")) != workflow.expected_branch:
                        continue
                    conclusion = raw.get("conclusion")
                    status = normalize_deployment_status(
                        status=str(raw.get("status") or "") or None,
                        conclusion=str(conclusion) if conclusion is not None else None,
                    )
                    if status != "success":
                        continue
                    effective = _run_effective_at(raw)
                    if effective is None or effective < fetch_from or effective >= fetch_to:
                        continue
                    sha = str(raw.get("head_sha") or "").strip()
                    if not sha:
                        continue
                    seen.add(run_id)
                    successes.append(
                        _ProdSuccess(
                            component=workflow.component,
                            head_sha=sha,
                            effective_at=effective,
                            run_id=run_id,
                            path=workflow.workflow_path,
                        )
                    )
                if not has_next:
                    break
                if page == max_pages:
                    truncated = True
        return successes, truncated

    def _build_compare_pairs(
        self,
        successes: list[_ProdSuccess],
        *,
        range_from: datetime,
        range_to: datetime,
        pending_from_cursor: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Consecutive same-component pairs; current deploy in sync window."""
        by_component: dict[str, list[_ProdSuccess]] = {}
        for item in successes:
            by_component.setdefault(item.component, []).append(item)
        for items in by_component.values():
            items.sort(key=lambda s: (s.effective_at, s.run_id))

        pairs: list[dict[str, Any]] = []
        seen_keys: set[str] = set()

        for component, items in by_component.items():
            for index in range(1, len(items)):
                previous = items[index - 1]
                current = items[index]
                # Current deploy must fall in the reporting/sync window.
                if current.effective_at < range_from or current.effective_at >= range_to:
                    continue
                key = pair_key(previous.head_sha, current.head_sha, component)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                if previous.head_sha == current.head_sha:
                    pairs.append(
                        {
                            "previous_sha": previous.head_sha,
                            "head_sha": current.head_sha,
                            "component": component,
                            "commit_shas": [],
                            "commits_returned": 0,
                            "commits_total_reported": 0,
                            "comparison_complete": True,
                            "status": "identical_sha",
                        }
                    )
                    continue
                pairs.append(
                    {
                        "previous_sha": previous.head_sha,
                        "head_sha": current.head_sha,
                        "component": component,
                        "commit_shas": [],
                        "commits_returned": 0,
                        "commits_total_reported": None,
                        "comparison_complete": False,
                        "status": "pending",
                    }
                )

        # Resume incomplete / unknown-membership pairs from prior cursor.
        for pending in pending_from_cursor:
            normalised = normalize_compare_pair(pending)
            if normalised is None:
                continue
            prev = normalised["previous_sha"]
            head = normalised["head_sha"]
            component = normalised["component"]
            if prev == head:
                continue
            key = pair_key(prev, head, component)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            pairs.append(
                {
                    "previous_sha": prev,
                    "head_sha": head,
                    "component": component,
                    "commit_shas": list(normalised.get("commit_shas") or []),
                    "commits_returned": int(normalised.get("commits_returned") or 0),
                    "commits_total_reported": normalised.get("commits_total_reported"),
                    "comparison_complete": False,
                    "status": "pending",
                }
            )
        return pairs

    def _upsert_snapshot(
        self,
        session: Session,
        *,
        repository_id: int,
        raw: dict[str, Any],
        connection_id: str,
        seen_at: datetime,
    ) -> tuple[bool, bool]:
        sha = str(raw.get("sha") or "").strip()
        if not sha:
            return False, False
        author_date, committer_date = _author_and_committer_dates(raw)
        parent_count = _parent_count(raw)
        row = session.scalar(
            select(CommitSnapshot).where(
                CommitSnapshot.repository_id == repository_id,
                CommitSnapshot.sha == sha,
            )
        )
        if row is None:
            for pending in session.new:
                if (
                    isinstance(pending, CommitSnapshot)
                    and pending.repository_id == repository_id
                    and pending.sha == sha
                ):
                    row = pending
                    break
        inserted = row is None
        if row is None:
            row = CommitSnapshot(
                repository_id=repository_id,
                sha=sha,
                first_seen_at=seen_at,
            )
            session.add(row)
        row.author_date = author_date
        row.committer_date = committer_date
        row.message_subject = _message_subject(raw)
        row.is_merge_commit = parent_count > 1
        row.parent_count = parent_count
        if row.first_seen_at is None:
            row.first_seen_at = seen_at
        row.last_seen_at = seen_at
        row.synced_at = seen_at
        row.source_connection_id = connection_id
        session.flush()
        return inserted, not inserted

    def _upsert_commit_pr(
        self,
        session: Session,
        *,
        repository_id: int,
        sha: str,
        pr_number: int,
        connection_id: str,
        synced_at: datetime,
    ) -> bool:
        row = session.scalar(
            select(CommitPullRequest).where(
                CommitPullRequest.repository_id == repository_id,
                CommitPullRequest.sha == sha,
                CommitPullRequest.pr_number == pr_number,
            )
        )
        if row is None:
            for pending in session.new:
                if (
                    isinstance(pending, CommitPullRequest)
                    and pending.repository_id == repository_id
                    and pending.sha == sha
                    and pending.pr_number == pr_number
                ):
                    row = pending
                    break
        inserted = row is None
        if row is None:
            row = CommitPullRequest(
                repository_id=repository_id,
                sha=sha,
                pr_number=pr_number,
            )
            session.add(row)
        row.synced_at = synced_at
        row.source_connection_id = connection_id
        session.flush()
        return inserted

    async def _sync_repository_with_connection(
        self,
        session: Session,
        repo: Repository,
        connection_id: str,
        *,
        range_from: datetime,
        range_to: datetime,
        pending_pairs: list[dict[str, Any]],
        pending_pr_shas: list[str],
    ) -> _RepoSyncTotals:
        totals = _RepoSyncTotals(
            connection_id=connection_id,
            range_from=range_from,
            range_to=range_to,
        )
        workflows = self._eligible_workflows_for_repo(repo.full_name)
        if not workflows:
            totals.warnings.append("No DORA-eligible workflows for repository.")
            return totals

        lookback = timedelta(days=self._settings.metrics_baseline_lookback_days)
        fetch_from = range_from - lookback
        fetch_to = range_to

        # Prefer Phase 4 persisted runs; live-fetch when empty for this window.
        successes = self._production_successes_from_db(
            session,
            repo,
            workflows,
            fetch_from=fetch_from,
            fetch_to=fetch_to,
        )
        client = self._integration.build_client_for(connection_id)
        live_truncated = False
        try:
            if not successes:
                successes, live_truncated = await self._production_successes_live(
                    client,
                    repo,
                    workflows,
                    fetch_from=fetch_from,
                    fetch_to=fetch_to,
                )
                if live_truncated:
                    totals.truncated = True
                    totals.snapshots_complete = False
                    totals.warnings.append(
                        "Live workflow-run retrieval truncated while collecting baselines."
                    )

            pairs = self._build_compare_pairs(
                successes,
                range_from=range_from,
                range_to=range_to,
                pending_from_cursor=pending_pairs,
            )
            max_compares = self._settings.sync_lead_time_max_compares_per_repo
            seen_at = _utc_now()
            compares_used = 0

            remaining_pairs = list(pairs)
            while remaining_pairs:
                pair = remaining_pairs.pop(0)
                if pair.get("status") == "identical_sha":
                    pair["comparison_complete"] = True
                    pair["commit_shas"] = []
                    pair["commits_returned"] = 0
                    pair["commits_total_reported"] = 0
                    totals.compare_pairs.append(pair)
                    continue

                if compares_used >= max_compares:
                    totals.snapshots_complete = False
                    totals.truncated = True
                    pair["status"] = "pending"
                    pair["comparison_complete"] = False
                    pair.setdefault("commit_shas", [])
                    totals.incomplete_pairs.append(pair)
                    totals.compare_pairs.append(pair)
                    for leftover in remaining_pairs:
                        leftover["status"] = "pending"
                        leftover["comparison_complete"] = False
                        leftover.setdefault("commit_shas", [])
                        totals.incomplete_pairs.append(leftover)
                        totals.compare_pairs.append(leftover)
                    totals.warnings.append("Compare pair budget exhausted for repository.")
                    break

                previous_sha = str(pair["previous_sha"])
                head_sha = str(pair["head_sha"])
                totals.compares_attempted += 1
                compares_used += 1
                try:
                    comparison = await client.compare_commits(
                        repo.owner_login,
                        repo.name,
                        previous_sha,
                        head_sha,
                    )
                except NotFoundError:
                    totals.compares_failed += 1
                    totals.snapshots_complete = False
                    pair["status"] = "failed"
                    pair["comparison_complete"] = False
                    pair["commit_shas"] = list(pair.get("commit_shas") or [])
                    totals.incomplete_pairs.append(pair)
                    totals.compare_pairs.append(pair)
                    totals.warnings.append(
                        f"Compare not found for {previous_sha[:7]}...{head_sha[:7]}."
                    )
                    continue
                except GitHubRateLimitError as exc:
                    # Preserve completed work from this attempt; mark remainder pending.
                    # Return totals (do not raise) so _record_entity_outcomes can merge
                    # durable pair outcomes transactionally with the prior cursor.
                    totals.snapshots_complete = False
                    pair["status"] = "pending"
                    pair["comparison_complete"] = False
                    pair.setdefault("commit_shas", [])
                    totals.incomplete_pairs.append(pair)
                    totals.compare_pairs.append(pair)
                    for leftover in remaining_pairs:
                        leftover["status"] = "pending"
                        leftover["comparison_complete"] = False
                        leftover.setdefault("commit_shas", [])
                        totals.incomplete_pairs.append(leftover)
                        totals.compare_pairs.append(leftover)
                    totals.warnings.append(
                        f"Rate limited while comparing {previous_sha[:7]}...{head_sha[:7]}; "
                        "completed pairs from this attempt are retained."
                    )
                    totals.status = "partial"
                    totals.completeness = "partial"
                    totals.error_summary = _sanitize_error(exc)
                    return totals
                except (GitHubAuthError, GitHubPermissionError):
                    raise
                except Exception as exc:  # noqa: BLE001
                    totals.compares_failed += 1
                    totals.snapshots_complete = False
                    pair["status"] = "failed"
                    pair["comparison_complete"] = False
                    pair["commit_shas"] = list(pair.get("commit_shas") or [])
                    totals.incomplete_pairs.append(pair)
                    totals.compare_pairs.append(pair)
                    totals.warnings.append(
                        f"Compare failed ({exc.__class__.__name__}) for "
                        f"{previous_sha[:7]}...{head_sha[:7]}."
                    )
                    continue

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
                reported_total = total_int if total_int is not None else ahead_int
                truncated = (
                    reported_total is not None and reported_total > len(commits_raw)
                ) or len(commits_raw) >= 250

                seen_shas: set[str] = set()
                ordered_shas: list[str] = []
                for raw in commits_raw:
                    if not isinstance(raw, dict):
                        continue
                    sha = str(raw.get("sha") or "").strip()
                    if not sha or sha in seen_shas:
                        continue
                    seen_shas.add(sha)
                    ordered_shas.append(sha)
                    totals.fetched += 1
                    inserted, updated = self._upsert_snapshot(
                        session,
                        repository_id=repo.id,
                        raw=raw,
                        connection_id=connection_id,
                        seen_at=seen_at,
                    )
                    if inserted:
                        totals.inserted += 1
                    elif updated:
                        totals.updated += 1
                    totals.snapshot_shas.append(sha)

                pair["commit_shas"] = ordered_shas
                pair["commits_returned"] = len(ordered_shas)
                pair["commits_total_reported"] = reported_total
                pair["comparison_complete"] = not truncated
                pair["status"] = "truncated" if truncated else "complete"
                if truncated:
                    totals.compares_truncated += 1
                    totals.snapshots_complete = False
                    totals.truncated = True
                    totals.incomplete_pairs.append(pair)
                    totals.warnings.append(
                        f"Compare truncated for {previous_sha[:7]}...{head_sha[:7]}."
                    )
                else:
                    totals.compares_succeeded += 1

                totals.compare_pairs.append(pair)

            # Track max deploy time in window for watermark.
            for success in successes:
                if range_from <= success.effective_at < range_to:
                    if (
                        totals.max_deploy_at is None
                        or success.effective_at > totals.max_deploy_at
                    ):
                        totals.max_deploy_at = success.effective_at

            # Independent optional PR association lookups (snapshot-first).
            max_lookups = self._settings.sync_lead_time_max_commit_pr_lookups
            per_page = self._settings.sync_lead_time_commit_pr_per_page
            # Prefer pending resume SHAs, then newly seen snapshot SHAs.
            candidate_shas: list[str] = []
            for sha in pending_pr_shas + totals.snapshot_shas:
                if sha and sha not in candidate_shas:
                    candidate_shas.append(sha)

            remaining_pending: list[str] = []
            for sha in candidate_shas:
                if totals.commit_pr_lookups_attempted >= max_lookups:
                    remaining_pending.append(sha)
                    continue
                # Ensure snapshot exists before association (snapshot-first).
                snapshot = session.scalar(
                    select(CommitSnapshot).where(
                        CommitSnapshot.repository_id == repo.id,
                        CommitSnapshot.sha == sha,
                    )
                )
                if snapshot is None:
                    remaining_pending.append(sha)
                    continue

                totals.commit_pr_lookups_attempted += 1
                try:
                    pulls, _has_next = await client.list_commit_pull_requests(
                        repo.owner_login,
                        repo.name,
                        sha,
                        page=1,
                        per_page=per_page,
                    )
                except NotFoundError:
                    # Optional — do not mark snapshots incomplete.
                    totals.warnings.append(
                        f"Commit PR lookup unavailable for {sha[:7]}."
                    )
                    continue
                except (GitHubRateLimitError, GitHubAuthError, GitHubPermissionError):
                    # Preserve pending for resume; PR failure is independent.
                    remaining_pending.extend(
                        [sha] + candidate_shas[candidate_shas.index(sha) + 1 :]
                    )
                    totals.pr_associations_complete = False
                    raise
                except Exception as exc:  # noqa: BLE001
                    totals.pr_associations_complete = False
                    remaining_pending.append(sha)
                    totals.warnings.append(
                        f"Commit PR lookup failed for {sha[:7]}: {exc.__class__.__name__}."
                    )
                    continue

                for pull in pulls:
                    if not isinstance(pull, dict):
                        continue
                    try:
                        number = int(pull.get("number"))
                    except (TypeError, ValueError):
                        continue
                    self._upsert_commit_pr(
                        session,
                        repository_id=repo.id,
                        sha=sha,
                        pr_number=number,
                        connection_id=connection_id,
                        synced_at=seen_at,
                    )
                    totals.commit_pr_links_fetched += 1

            if remaining_pending:
                totals.pr_associations_complete = False
                totals.pending_pr_shas = remaining_pending
                if totals.commit_pr_lookups_attempted >= max_lookups:
                    totals.warnings.append("Commit→PR lookup budget exhausted.")
            else:
                totals.pending_pr_shas = []
                # Incomplete only if lookups failed; empty candidate set is complete.
                if not totals.warnings or all(
                    "PR lookup" not in warning for warning in totals.warnings
                ):
                    # Keep false if we already marked failures above.
                    pass
        finally:
            await client.aclose()

        if not totals.snapshots_complete or totals.compares_failed:
            if totals.compares_succeeded == 0 and totals.compares_attempted > 0 and totals.fetched == 0:
                totals.status = "failed" if totals.snapshots_complete is False and totals.compares_succeeded == 0 and totals.compares_failed == totals.compares_attempted else "partial"
            else:
                totals.status = "partial"
            totals.completeness = "partial" if totals.fetched or totals.compares_succeeded else (
                "failed" if totals.compares_failed and not totals.compares_succeeded else "partial"
            )
        else:
            totals.status = "succeeded"
            totals.completeness = "complete"

        # Snapshot completeness drives overall status; PR association is independent.
        if not totals.snapshots_complete:
            if totals.status == "succeeded":
                totals.status = "partial"
            if totals.completeness == "complete":
                totals.completeness = "partial"

        return totals

    def _record_entity_outcomes(
        self,
        session: Session,
        repo: Repository,
        totals: _RepoSyncTotals,
        *,
        effective_mode: str,
        rate_limit_reset: datetime | None,
    ) -> None:
        now = _utc_now()
        snap_cp = self._get_or_create_checkpoint(session, repo, ENTITY_SNAPSHOTS)
        pr_cp = self._get_or_create_checkpoint(session, repo, ENTITY_COMMIT_PRS)
        snap_status = self._get_or_create_entity_status(session, repo, ENTITY_SNAPSHOTS)
        pr_status = self._get_or_create_entity_status(session, repo, ENTITY_COMMIT_PRS)

        snap_status.connection_id = totals.connection_id
        snap_status.last_attempt_at = now
        snap_status.rows_upserted = totals.inserted + totals.updated
        snap_status.warning_codes_json = list(totals.warnings) or None
        snap_status.error_summary = totals.error_summary

        pr_status.connection_id = totals.connection_id
        pr_status.last_attempt_at = now
        pr_status.rows_upserted = totals.commit_pr_links_fetched
        pr_status.warning_codes_json = [
            w for w in totals.warnings if "PR lookup" in w
        ] or None

        prior_pairs: list[dict[str, Any]] = []
        if isinstance(snap_cp.cursor_json, dict):
            raw_prior = snap_cp.cursor_json.get("compare_pairs") or []
            if isinstance(raw_prior, list):
                prior_pairs = [p for p in raw_prior if isinstance(p, dict)]

        # Cumulative merge: completed outcomes survive later incremental syncs.
        # No pruning — analytics date ranges are unbounded.
        merged_pairs = merge_compare_pair_outcomes(prior_pairs, totals.compare_pairs)
        incomplete_by_key: dict[str, dict[str, Any]] = {}
        for pair in merged_pairs:
            if pair_needs_resume(pair):
                incomplete_by_key[
                    pair_key(pair["previous_sha"], pair["head_sha"], pair["component"])
                ] = pair
        # Attempt incompletes still resume even when a durable prior complete was kept.
        for raw in totals.incomplete_pairs:
            normalised = normalize_compare_pair(raw)
            if normalised is None:
                continue
            key = pair_key(
                normalised["previous_sha"],
                normalised["head_sha"],
                normalised["component"],
            )
            if key not in incomplete_by_key:
                incomplete_by_key[key] = {
                    **normalised,
                    "status": "pending",
                    "comparison_complete": False,
                }
        incomplete_merged = list(incomplete_by_key.values())

        snap_cursor: dict[str, Any] = {
            "version": CURSOR_SCHEMA_VERSION,
            "mode": effective_mode,
            "connection_id": totals.connection_id,
            "incomplete": not totals.snapshots_complete or bool(incomplete_merged),
            "compare_pairs": merged_pairs,
            "incomplete_pairs": incomplete_merged,
            "rate_limit_reset_at": (
                rate_limit_reset.isoformat() if rate_limit_reset else None
            ),
        }
        pr_cursor: dict[str, Any] = {
            "version": CURSOR_SCHEMA_VERSION,
            "mode": effective_mode,
            "connection_id": totals.connection_id,
            "incomplete": not totals.pr_associations_complete,
            "pending_shas": totals.pending_pr_shas,
            "lookups_attempted": totals.commit_pr_lookups_attempted,
            "lookups_succeeded": (
                totals.commit_pr_lookups_attempted - len(totals.pending_pr_shas)
                if totals.commit_pr_lookups_attempted >= len(totals.pending_pr_shas)
                else totals.commit_pr_lookups_attempted
            ),
            "lookups_failed": 0 if totals.pr_associations_complete else 1,
            "rate_limit_reset_at": (
                rate_limit_reset.isoformat() if rate_limit_reset else None
            ),
        }

        snap_cp.cursor_json = snap_cursor
        snap_cp.updated_at = now
        pr_cp.cursor_json = pr_cursor
        pr_cp.updated_at = now

        snapshots_durable_complete = (
            totals.snapshots_complete
            and not incomplete_merged
            and totals.status != "failed"
        )
        if snapshots_durable_complete:
            snap_cp.watermark_at = totals.max_deploy_at or totals.range_to
            snap_status.completeness = "complete"
            snap_status.last_success_at = now
            snap_status.error_summary = None
            totals.watermark_advanced = True
        else:
            snap_status.completeness = (
                "failed" if totals.status == "failed" else "partial"
            )
            totals.watermark_advanced = False
            if incomplete_merged and totals.snapshots_complete:
                # e.g. v1 pairs lacking commit_shas still need re-sync.
                totals.snapshots_complete = False
                if totals.completeness == "complete":
                    totals.completeness = "partial"
                if totals.status == "succeeded":
                    totals.status = "partial"

        if totals.pr_associations_complete:
            pr_cp.watermark_at = totals.max_deploy_at or totals.range_to
            pr_status.completeness = "complete"
            pr_status.last_success_at = now
            pr_status.error_summary = None
        else:
            pr_status.completeness = "partial"
            pr_status.error_summary = "Commit→PR association lookups incomplete."

    async def _sync_repository(
        self,
        session: Session,
        repo: Repository,
        mode: SyncMode,
    ) -> RepositorySyncResult:
        range_from, range_to, effective_mode, _ = self._resolve_window(session, repo, mode)
        connection_ids = [link.connection_id for link in repo.connection_links]
        if not connection_ids:
            return RepositorySyncResult(
                repository_full_name=repo.full_name,
                status="failed",
                completeness="failed",
                error_summary="No PAT access mappings for repository.",
                range_from=range_from,
                range_to=range_to,
                snapshots_complete=False,
                pr_associations_complete=False,
            )

        snap_cp = self._get_or_create_checkpoint(session, repo, ENTITY_SNAPSHOTS)
        pr_cp = self._get_or_create_checkpoint(session, repo, ENTITY_COMMIT_PRS)
        pending_pairs: list[dict[str, Any]] = []
        pending_pr_shas: list[str] = []
        if isinstance(snap_cp.cursor_json, dict):
            # Resume incomplete_pairs plus any durable compare_pairs that still
            # need work (v1 complete-without-commit_shas, truncated, failed, …).
            seen_pending: set[str] = set()
            for bucket_key in ("incomplete_pairs", "compare_pairs"):
                raw_list = snap_cp.cursor_json.get(bucket_key) or []
                if not isinstance(raw_list, list):
                    continue
                for item in raw_list:
                    normalised = normalize_compare_pair(item if isinstance(item, dict) else None)
                    if normalised is None or not pair_needs_resume(normalised):
                        continue
                    key = pair_key(
                        normalised["previous_sha"],
                        normalised["head_sha"],
                        normalised["component"],
                    )
                    if key in seen_pending:
                        continue
                    seen_pending.add(key)
                    pending_pairs.append(normalised)
        if isinstance(pr_cp.cursor_json, dict):
            raw_pending = pr_cp.cursor_json.get("pending_shas") or []
            if isinstance(raw_pending, list):
                pending_pr_shas = [str(s) for s in raw_pending if s]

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
                    pending_pairs=pending_pairs,
                    pending_pr_shas=pending_pr_shas,
                )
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
                        rate_limit_reset = _utc_now() + timedelta(
                            seconds=int(exc.retry_after)
                        )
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
                    snapshots_complete=False,
                    pr_associations_complete=False,
                    incomplete_pairs=list(pending_pairs),
                    pending_pr_shas=list(pending_pr_shas),
                )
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
                    snapshots_complete=False,
                    pr_associations_complete=False,
                    incomplete_pairs=list(pending_pairs),
                    pending_pr_shas=list(pending_pr_shas),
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
                    snapshots_complete=False,
                    pr_associations_complete=False,
                )
                break

        if totals is None:
            totals = _RepoSyncTotals(
                range_from=range_from,
                range_to=range_to,
                status="failed",
                completeness="failed",
                error_summary=last_error or "No usable PAT connection.",
                snapshots_complete=False,
                pr_associations_complete=False,
            )

        self._record_entity_outcomes(
            session,
            repo,
            totals,
            effective_mode=effective_mode,
            rate_limit_reset=rate_limit_reset,
        )

        return RepositorySyncResult(
            repository_full_name=repo.full_name,
            connection_id=totals.connection_id,
            status=totals.status,
            completeness=totals.completeness,
            records_fetched=totals.fetched,
            records_inserted=totals.inserted,
            records_updated=totals.updated,
            compares_attempted=totals.compares_attempted,
            compares_succeeded=totals.compares_succeeded,
            compares_failed=totals.compares_failed,
            compares_truncated=totals.compares_truncated,
            commit_pr_lookups_attempted=totals.commit_pr_lookups_attempted,
            commit_pr_links_fetched=totals.commit_pr_links_fetched,
            snapshots_complete=totals.snapshots_complete,
            pr_associations_complete=totals.pr_associations_complete,
            truncated=totals.truncated,
            range_from=range_from,
            range_to=range_to,
            watermark_advanced=totals.watermark_advanced,
            warnings=totals.warnings,
            error_summary=totals.error_summary,
        )

    async def sync_lead_time_commits(
        self,
        *,
        mode: SyncMode = "auto",
        organisation: str | None = None,
        repository: str | None = None,
    ) -> LeadTimeCommitSyncResponse:
        started = _utc_now()
        session = self._session()
        job = SyncJob(
            job_type=JOB_TYPE,
            entity_type=ENTITY_SNAPSHOTS,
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
            "Collection scope: DORA-eligible catalogue repositories only.",
            "Compare-pair completeness stored in versioned sync_checkpoints.cursor_json "
            f"(version={CURSOR_SCHEMA_VERSION}); no commit_compare_results table.",
            "Cursor v2 retains cumulative compare_pairs with commit_shas; no pruning "
            "(analytics date ranges are unbounded).",
            "Prefer Phase 4 workflow_runs; live Actions fetch only when needed for this job.",
            "Commit→PR lookups are optional and tracked independently.",
            "v1 cursors without commit_shas require re-sync before SQLite Lead Time "
            "can treat those pairs as complete.",
        ]
        repository_results: list[RepositorySyncResult] = []
        rate_limit_reset_at: datetime | None = None

        try:
            connections = self._integration._load_connections()
            if not connections:
                raise GitHubNotConnectedError(
                    "No stored GitHub connections available for lead-time commit sync."
                )

            repos = self._list_target_repositories(
                session,
                organisation=organisation,
                repository=repository,
            )
            seen_repo_ids: set[int] = set()
            for repo in repos:
                if repo.id in seen_repo_ids:
                    continue
                seen_repo_ids.add(repo.id)
                result = await self._sync_repository(session, repo, mode)
                repository_results.append(result)
                session.commit()

            fetched = sum(item.records_fetched for item in repository_results)
            inserted = sum(item.records_inserted for item in repository_results)
            updated = sum(item.records_updated for item in repository_results)
            compares_attempted = sum(item.compares_attempted for item in repository_results)
            compares_succeeded = sum(item.compares_succeeded for item in repository_results)
            compares_failed = sum(item.compares_failed for item in repository_results)
            compares_truncated = sum(item.compares_truncated for item in repository_results)
            pr_lookups = sum(
                item.commit_pr_lookups_attempted for item in repository_results
            )
            pr_links = sum(item.commit_pr_links_fetched for item in repository_results)
            succeeded = sum(1 for item in repository_results if item.status == "succeeded")
            failed = sum(1 for item in repository_results if item.status == "failed")
            partial = sum(1 for item in repository_results if item.status == "partial")

            if not repository_results:
                status: SyncJobStatus = "succeeded"
                completeness: SyncCompleteness = "complete"
                message = (
                    "No DORA-eligible catalogue repositories matched the sync scope."
                )
            elif failed and succeeded == 0 and partial == 0:
                status = "failed"
                completeness = "failed"
                message = (
                    "Lead-time commit synchronisation failed for all selected repositories."
                )
            elif failed or partial:
                status = "partial"
                completeness = "partial"
                message = (
                    "Lead-time commit synchronisation completed with partial results."
                )
            else:
                status = "succeeded"
                completeness = "complete"
                message = "Lead-time commit synchronisation completed successfully."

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
                "compares_attempted": compares_attempted,
                "compares_succeeded": compares_succeeded,
                "compares_failed": compares_failed,
                "compares_truncated": compares_truncated,
                "commit_pr_lookups_attempted": pr_lookups,
                "commit_pr_links_fetched": pr_links,
                "cursor_schema_version": CURSOR_SCHEMA_VERSION,
                "notes": notes,
            }
            if status == "failed":
                job.error_summary = message
            session.commit()

            return LeadTimeCommitSyncResponse(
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
                compares_attempted=compares_attempted,
                compares_succeeded=compares_succeeded,
                compares_failed=compares_failed,
                compares_truncated=compares_truncated,
                commit_pr_lookups_attempted=pr_lookups,
                commit_pr_links_fetched=pr_links,
                rate_limit_reset_at=rate_limit_reset_at,
                notes=notes,
                repository_results=repository_results,
                message=message,
            )
        except Exception as exc:
            session.rollback()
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
            logger.exception("Lead-time commit sync job failed")
            return LeadTimeCommitSyncResponse(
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
