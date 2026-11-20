"""Phase 5 — synchronise pull request graph into SQLite.

Syncs all catalogue repositories with persisted access mappings (not
DORA-gated). Persists PRs, reviews, changed files (no patch), and filtered
timeline events. Analytics remain on live GitHub.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import (
    AppError,
    GitHubAuthError,
    GitHubNotConnectedError,
    GitHubPermissionError,
    GitHubRateLimitError,
    NotFoundError,
)
from app.db.models import Repository
from app.db.models.pull_requests import (
    PullRequest,
    PullRequestFile,
    PullRequestReview,
    PullRequestTimelineEvent,
)
from app.db.models.sync import SyncCheckpoint, SyncEntityStatus, SyncJob
from app.db.session import get_session_factory
from app.schemas.sync import (
    PullRequestGraphSyncResponse,
    RepositorySyncResult,
    SyncCompleteness,
    SyncJobStatus,
    SyncMode,
)
from app.services.deployment_service import parse_github_datetime
from app.services.github_integration_service import GitHubIntegrationService
from app.services.timeline_events import SUPPORTED_TIMELINE_EVENTS, map_timeline_event

logger = logging.getLogger(__name__)

ENTITY_PRS = "pull_requests"
ENTITY_REVIEWS = "pull_request_reviews"
ENTITY_FILES = "pull_request_files"
ENTITY_TIMELINE = "pull_request_timeline_events"
JOB_TYPE = "pull_requests_sync"

CHILD_ENTITIES = (ENTITY_REVIEWS, ENTITY_FILES, ENTITY_TIMELINE)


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


def _ref_name(value: Any) -> str | None:
    if not isinstance(value, dict):
        return None
    ref = value.get("ref")
    return str(ref) if ref else None


def _ref_sha(value: Any) -> str | None:
    if not isinstance(value, dict):
        return None
    sha = value.get("sha")
    return str(sha) if sha else None


def _timeline_event_key(
    pull_request_id: int,
    *,
    event_id: int | None,
    node_id: str | None,
    event: str,
    created_at: datetime,
    actor_login: str | None,
    requested_reviewer_login: str | None,
    requested_team_slug: str | None,
) -> str:
    if event_id is not None:
        return f"gh:{event_id}"
    if node_id:
        return f"node:{node_id}"
    raw = "|".join(
        [
            str(pull_request_id),
            event,
            created_at.isoformat(),
            actor_login or "",
            requested_reviewer_login or "",
            requested_team_slug or "",
        ]
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"composite:{digest}"


@dataclass
class _RepoSyncTotals:
    fetched: int = 0
    inserted: int = 0
    updated: int = 0
    reviews_fetched: int = 0
    files_fetched: int = 0
    timeline_fetched: int = 0
    incomplete_child_prs: int = 0
    truncated: bool = False
    list_complete: bool = True
    reviews_complete: bool = True
    files_complete: bool = True
    timeline_complete: bool = True
    warnings: list[str] = field(default_factory=list)
    error_summary: str | None = None
    connection_id: str | None = None
    range_from: datetime | None = None
    range_to: datetime | None = None
    watermark_advanced: bool = False
    status: SyncJobStatus = "succeeded"
    completeness: SyncCompleteness = "complete"
    max_pr_updated_at: datetime | None = None


class PullRequestGraphSyncService:
    def __init__(
        self,
        settings: Settings,
        integration: GitHubIntegrationService,
    ) -> None:
        self._settings = settings
        self._integration = integration

    def _session(self) -> Session:
        return get_session_factory()()

    def _list_target_repositories(
        self,
        session: Session,
        *,
        organisation: str | None,
        repository: str | None,
    ) -> list[Repository]:
        """All catalogue repositories with at least one access mapping."""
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
                SyncCheckpoint.entity_type == ENTITY_PRS,
            )
        )
        has_watermark = checkpoint is not None and checkpoint.watermark_at is not None
        # Without a watermark, initial history is the only safe window (including
        # explicit incremental calls after a partial/failed first sync).
        if mode == "initial" or not has_watermark:
            days = self._settings.sync_pull_requests_initial_days
            from_dt = now - timedelta(days=days)
            return from_dt, to_dt, "initial", True

        overlap = timedelta(days=self._settings.sync_pull_requests_overlap_days)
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

    def _upsert_pr_from_list(
        self,
        session: Session,
        *,
        repository_id: int,
        raw: dict[str, Any],
        connection_id: str,
        seen_at: datetime,
    ) -> tuple[PullRequest | None, bool, bool, bool]:
        """Return (row, inserted, updated, needs_child_refresh)."""
        number_raw = raw.get("number")
        try:
            number = int(number_raw)
        except (TypeError, ValueError):
            return None, False, False, False

        title = str(raw.get("title") or "").strip()
        state = str(raw.get("state") or "").strip()
        if not title or not state:
            return None, False, False, False

        row = session.scalar(
            select(PullRequest).where(
                PullRequest.repository_id == repository_id,
                PullRequest.number == number,
            )
        )
        if row is None:
            for pending in session.new:
                if (
                    isinstance(pending, PullRequest)
                    and pending.repository_id == repository_id
                    and pending.number == number
                ):
                    row = pending
                    break

        inserted = row is None
        previous_updated = _ensure_aware(row.updated_at) if row is not None else None
        if row is None:
            row = PullRequest(
                repository_id=repository_id,
                number=number,
                title=title,
                state=state,
            )
            session.add(row)

        user = raw.get("user") if isinstance(raw.get("user"), dict) else {}
        body = raw.get("body")
        new_updated = _ensure_aware(parse_github_datetime(raw.get("updated_at")))

        row.title = title
        row.body = str(body) if body is not None and str(body).strip() != "" else None
        row.state = state
        row.draft = bool(raw.get("draft", False))
        row.user_login = str(user["login"]) if user.get("login") else None
        row.user_avatar_url = str(user["avatar_url"]) if user.get("avatar_url") else None
        row.html_url = str(raw["html_url"]) if raw.get("html_url") else None
        row.created_at = parse_github_datetime(raw.get("created_at"))
        row.updated_at = new_updated
        row.closed_at = parse_github_datetime(raw.get("closed_at"))
        row.merged_at = parse_github_datetime(raw.get("merged_at"))
        row.base_ref = _ref_name(raw.get("base"))
        row.head_ref = _ref_name(raw.get("head"))
        row.head_sha = _ref_sha(raw.get("head"))
        row.base_sha = _ref_sha(raw.get("base"))
        row.last_seen_at = seen_at
        row.source_connection_id = connection_id

        updated = not inserted
        updated_changed = (
            inserted
            or previous_updated is None
            or new_updated is None
            or previous_updated != new_updated
        )
        incomplete_children = (
            not row.reviews_complete
            or not row.files_complete
            or not row.timeline_complete
            or row.detail_synced_at is None
        )
        needs_child_refresh = updated_changed or incomplete_children
        if updated_changed and not inserted:
            # Dirty PR — force child re-sync.
            row.reviews_complete = False
            row.files_complete = False
            row.timeline_complete = False
        session.flush()
        return row, inserted, updated, needs_child_refresh

    def _apply_pr_detail(self, row: PullRequest, raw: dict[str, Any], synced_at: datetime) -> None:
        if raw.get("merged") is not None:
            row.merged = bool(raw["merged"])
        if raw.get("mergeable") is not None:
            row.mergeable = bool(raw["mergeable"])
        if raw.get("comments") is not None:
            row.comments = int(raw["comments"])
        if raw.get("review_comments") is not None:
            row.review_comments = int(raw["review_comments"])
        if raw.get("commits") is not None:
            row.commits_count = int(raw["commits"])
        if raw.get("additions") is not None:
            row.additions = int(raw["additions"])
        if raw.get("deletions") is not None:
            row.deletions = int(raw["deletions"])
        if raw.get("changed_files") is not None:
            row.changed_files = int(raw["changed_files"])
        # Detail may refresh list fields too.
        if raw.get("title"):
            row.title = str(raw["title"]).strip() or row.title
        if raw.get("state"):
            row.state = str(raw["state"]).strip() or row.state
        if "draft" in raw:
            row.draft = bool(raw.get("draft", False))
        if raw.get("updated_at"):
            row.updated_at = parse_github_datetime(raw.get("updated_at"))
        if raw.get("merged_at") is not None or "merged_at" in raw:
            row.merged_at = parse_github_datetime(raw.get("merged_at"))
        if raw.get("closed_at") is not None or "closed_at" in raw:
            row.closed_at = parse_github_datetime(raw.get("closed_at"))
        row.detail_synced_at = synced_at

    async def _collect_pr_payloads(
        self,
        client: GitHubClient,
        *,
        owner: str,
        repo: str,
        from_dt: datetime,
    ) -> tuple[list[dict[str, Any]], bool]:
        max_pages = self._settings.sync_pull_requests_max_pages
        per_page = self._settings.sync_pull_requests_per_page
        collected: list[dict[str, Any]] = []
        truncated = False
        seen_numbers: set[int] = set()

        async def _page_state(state: str, *, stop_before: datetime | None) -> bool:
            nonlocal truncated
            for page in range(1, max_pages + 1):
                items, has_next = await client.list_pull_requests(
                    owner,
                    repo,
                    state=state,
                    page=page,
                    per_page=per_page,
                    sort="updated",
                    direction="desc",
                )
                stop = False
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    number_raw = item.get("number")
                    try:
                        number = int(number_raw)
                    except (TypeError, ValueError):
                        continue
                    updated = _ensure_aware(parse_github_datetime(item.get("updated_at")))
                    if stop_before is not None and updated is not None and updated < stop_before:
                        stop = True
                        break
                    if number in seen_numbers:
                        continue
                    seen_numbers.add(number)
                    collected.append(item)
                if stop or not has_next:
                    return False
                if page == max_pages:
                    truncated = True
                    return True
            return False

        # Open PRs: always include (regardless of age).
        await _page_state("open", stop_before=None)
        # Closed/merged: updated-time window with pagination stop.
        await _page_state("closed", stop_before=from_dt)
        return collected, truncated

    async def _sync_reviews_for_pr(
        self,
        session: Session,
        client: GitHubClient,
        *,
        owner: str,
        repo: str,
        pr: PullRequest,
    ) -> tuple[int, bool]:
        max_pages = self._settings.sync_pull_request_reviews_max_pages
        per_page = self._settings.sync_pull_request_child_per_page
        fetched = 0
        seen_ids: set[int] = set()
        truncated = False
        for page in range(1, max_pages + 1):
            items, has_next = await client.list_pull_request_reviews(
                owner,
                repo,
                pr.number,
                page=page,
                per_page=per_page,
            )
            for raw in items:
                if not isinstance(raw, dict):
                    continue
                review_id_raw = raw.get("id")
                try:
                    github_review_id = int(review_id_raw)
                except (TypeError, ValueError):
                    continue
                seen_ids.add(github_review_id)
                fetched += 1
                row = session.scalar(
                    select(PullRequestReview).where(
                        PullRequestReview.github_review_id == github_review_id
                    )
                )
                if row is None:
                    for pending in session.new:
                        if (
                            isinstance(pending, PullRequestReview)
                            and pending.github_review_id == github_review_id
                        ):
                            row = pending
                            break
                if row is None:
                    row = PullRequestReview(
                        github_review_id=github_review_id,
                        pull_request_id=pr.id,
                        state="PENDING",
                    )
                    session.add(row)
                user = raw.get("user") if isinstance(raw.get("user"), dict) else {}
                body = raw.get("body")
                commit_id = raw.get("commit_id")
                row.pull_request_id = pr.id
                row.user_login = str(user["login"]) if user.get("login") else None
                row.user_avatar_url = (
                    str(user["avatar_url"]) if user.get("avatar_url") else None
                )
                row.state = str(raw.get("state") or "").strip() or "PENDING"
                row.body = (
                    str(body) if body is not None and str(body).strip() != "" else None
                )
                row.submitted_at = parse_github_datetime(raw.get("submitted_at"))
                row.commit_id = str(commit_id) if commit_id else None
                row.html_url = str(raw["html_url"]) if raw.get("html_url") else None
            if not has_next:
                break
            if page == max_pages:
                truncated = True

        if not truncated:
            # Remove reviews no longer returned (complete re-fetch only).
            existing = session.scalars(
                select(PullRequestReview).where(
                    PullRequestReview.pull_request_id == pr.id
                )
            ).all()
            for row in existing:
                if row.github_review_id not in seen_ids:
                    session.delete(row)

        session.flush()
        return fetched, not truncated

    async def _sync_files_for_pr(
        self,
        session: Session,
        client: GitHubClient,
        *,
        owner: str,
        repo: str,
        pr: PullRequest,
    ) -> tuple[int, bool]:
        max_pages = self._settings.sync_pull_request_files_max_pages
        per_page = self._settings.sync_pull_request_child_per_page
        fetched = 0
        seen_names: set[str] = set()
        truncated = False
        for page in range(1, max_pages + 1):
            items, has_next = await client.list_pull_request_files(
                owner,
                repo,
                pr.number,
                page=page,
                per_page=per_page,
            )
            for raw in items:
                if not isinstance(raw, dict):
                    continue
                filename = str(raw.get("filename") or "").strip()
                if not filename:
                    continue
                seen_names.add(filename)
                fetched += 1
                row = session.scalar(
                    select(PullRequestFile).where(
                        PullRequestFile.pull_request_id == pr.id,
                        PullRequestFile.filename == filename,
                    )
                )
                if row is None:
                    for pending in session.new:
                        if (
                            isinstance(pending, PullRequestFile)
                            and pending.pull_request_id == pr.id
                            and pending.filename == filename
                        ):
                            row = pending
                            break
                if row is None:
                    row = PullRequestFile(
                        pull_request_id=pr.id,
                        filename=filename,
                        status="unknown",
                    )
                    session.add(row)
                previous = raw.get("previous_filename")
                row.status = str(raw.get("status") or "").strip() or "unknown"
                row.additions = int(raw.get("additions") or 0)
                row.deletions = int(raw.get("deletions") or 0)
                row.changes = int(raw.get("changes") or 0)
                row.previous_filename = str(previous) if previous else None
                # Explicitly never persist patch bodies.
            if not has_next:
                break
            if page == max_pages:
                truncated = True

        if not truncated:
            existing = session.scalars(
                select(PullRequestFile).where(PullRequestFile.pull_request_id == pr.id)
            ).all()
            for row in existing:
                if row.filename not in seen_names:
                    session.delete(row)

        session.flush()
        return fetched, not truncated

    async def _sync_timeline_for_pr(
        self,
        session: Session,
        client: GitHubClient,
        *,
        owner: str,
        repo: str,
        pr: PullRequest,
    ) -> tuple[int, bool]:
        max_pages = self._settings.sync_pull_request_timeline_max_pages
        per_page = self._settings.sync_pull_request_child_per_page
        fetched = 0
        seen_keys: set[str] = set()
        truncated = False
        for page in range(1, max_pages + 1):
            items, has_next = await client.list_issue_timeline(
                owner,
                repo,
                pr.number,
                page=page,
                per_page=per_page,
            )
            for raw in items:
                mapped = map_timeline_event(raw)
                if mapped is None:
                    continue
                if mapped.event_type not in SUPPORTED_TIMELINE_EVENTS:
                    continue
                event_key = _timeline_event_key(
                    pr.id,
                    event_id=mapped.event_id,
                    node_id=mapped.node_id,
                    event=mapped.event_type,
                    created_at=mapped.created_at,
                    actor_login=mapped.actor_login,
                    requested_reviewer_login=mapped.requested_reviewer_login,
                    requested_team_slug=mapped.requested_team_slug,
                )
                seen_keys.add(event_key)
                fetched += 1
                row = session.scalar(
                    select(PullRequestTimelineEvent).where(
                        PullRequestTimelineEvent.event_key == event_key
                    )
                )
                if row is None:
                    for pending in session.new:
                        if (
                            isinstance(pending, PullRequestTimelineEvent)
                            and pending.event_key == event_key
                        ):
                            row = pending
                            break
                if row is None:
                    row = PullRequestTimelineEvent(
                        pull_request_id=pr.id,
                        event_key=event_key,
                        event=mapped.event_type,
                        created_at=mapped.created_at,
                    )
                    session.add(row)
                row.pull_request_id = pr.id
                row.github_event_id = mapped.event_id
                row.node_id = mapped.node_id
                row.event = mapped.event_type
                row.created_at = mapped.created_at
                row.actor_login = mapped.actor_login
                row.requested_reviewer_login = mapped.requested_reviewer_login
                row.requested_team_slug = mapped.requested_team_slug
                row.requested_team_name = mapped.requested_team_name
            if not has_next:
                break
            if page == max_pages:
                truncated = True

        if not truncated:
            existing = session.scalars(
                select(PullRequestTimelineEvent).where(
                    PullRequestTimelineEvent.pull_request_id == pr.id
                )
            ).all()
            for row in existing:
                if row.event_key not in seen_keys:
                    session.delete(row)

        session.flush()
        return fetched, not truncated

    async def _refresh_pr_children(
        self,
        session: Session,
        client: GitHubClient,
        *,
        owner: str,
        repo_name: str,
        pr: PullRequest,
        totals: _RepoSyncTotals,
    ) -> None:
        synced_at = _utc_now()
        try:
            detail = await client.get_pull_request(owner, repo_name, pr.number)
            self._apply_pr_detail(pr, detail, synced_at)
        except NotFoundError:
            totals.warnings.append(f"PR #{pr.number} detail unavailable; preserving prior row.")
            totals.incomplete_child_prs += 1
            totals.reviews_complete = False
            totals.files_complete = False
            totals.timeline_complete = False
            return
        except (GitHubRateLimitError, GitHubAuthError, GitHubPermissionError):
            raise
        except Exception as exc:  # noqa: BLE001
            totals.warnings.append(
                f"PR #{pr.number} detail failed: {exc.__class__.__name__}."
            )
            totals.incomplete_child_prs += 1
            totals.reviews_complete = False
            totals.files_complete = False
            totals.timeline_complete = False
            return

        child_ok = True
        try:
            count, complete = await self._sync_reviews_for_pr(
                session, client, owner=owner, repo=repo_name, pr=pr
            )
            totals.reviews_fetched += count
            pr.reviews_synced_at = synced_at
            pr.reviews_complete = complete
            if not complete:
                child_ok = False
                totals.reviews_complete = False
                totals.warnings.append(f"PR #{pr.number} reviews pagination capped.")
        except NotFoundError:
            child_ok = False
            totals.reviews_complete = False
            totals.warnings.append(f"PR #{pr.number} reviews unavailable; preserving prior.")
        except (GitHubRateLimitError, GitHubAuthError, GitHubPermissionError):
            raise
        except Exception as exc:  # noqa: BLE001
            child_ok = False
            totals.reviews_complete = False
            totals.warnings.append(
                f"PR #{pr.number} reviews failed: {exc.__class__.__name__}."
            )

        try:
            count, complete = await self._sync_files_for_pr(
                session, client, owner=owner, repo=repo_name, pr=pr
            )
            totals.files_fetched += count
            pr.files_synced_at = synced_at
            pr.files_complete = complete
            if not complete:
                child_ok = False
                totals.files_complete = False
                totals.warnings.append(f"PR #{pr.number} files pagination capped.")
        except NotFoundError:
            child_ok = False
            totals.files_complete = False
            totals.warnings.append(f"PR #{pr.number} files unavailable; preserving prior.")
        except (GitHubRateLimitError, GitHubAuthError, GitHubPermissionError):
            raise
        except Exception as exc:  # noqa: BLE001
            child_ok = False
            totals.files_complete = False
            totals.warnings.append(
                f"PR #{pr.number} files failed: {exc.__class__.__name__}."
            )

        try:
            count, complete = await self._sync_timeline_for_pr(
                session, client, owner=owner, repo=repo_name, pr=pr
            )
            totals.timeline_fetched += count
            pr.timeline_synced_at = synced_at
            pr.timeline_complete = complete
            if not complete:
                child_ok = False
                totals.timeline_complete = False
                totals.warnings.append(f"PR #{pr.number} timeline pagination capped.")
        except NotFoundError:
            child_ok = False
            totals.timeline_complete = False
            totals.warnings.append(
                f"PR #{pr.number} timeline unavailable; preserving prior."
            )
        except (GitHubRateLimitError, GitHubAuthError, GitHubPermissionError):
            raise
        except Exception as exc:  # noqa: BLE001
            child_ok = False
            totals.timeline_complete = False
            totals.warnings.append(
                f"PR #{pr.number} timeline failed: {exc.__class__.__name__}."
            )

        if not child_ok:
            totals.incomplete_child_prs += 1
        session.flush()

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
        client = self._integration.build_client_for(connection_id)
        seen_at = _utc_now()
        try:
            payloads, truncated = await self._collect_pr_payloads(
                client,
                owner=repo.owner_login,
                repo=repo.name,
                from_dt=range_from,
            )
            if truncated:
                totals.truncated = True
                totals.list_complete = False
                totals.warnings.append("PR list pagination capped.")

            dirty: list[PullRequest] = []
            for raw in payloads:
                totals.fetched += 1
                row, inserted, updated, needs_refresh = self._upsert_pr_from_list(
                    session,
                    repository_id=repo.id,
                    raw=raw,
                    connection_id=connection_id,
                    seen_at=seen_at,
                )
                if row is None:
                    continue
                if inserted:
                    totals.inserted += 1
                elif updated:
                    totals.updated += 1
                pr_updated = _ensure_aware(row.updated_at)
                if pr_updated is not None and (
                    totals.max_pr_updated_at is None or pr_updated > totals.max_pr_updated_at
                ):
                    totals.max_pr_updated_at = pr_updated
                if needs_refresh:
                    dirty.append(row)

            # Also refresh incomplete children for PRs already in DB within window.
            existing_incomplete = session.scalars(
                select(PullRequest).where(
                    PullRequest.repository_id == repo.id,
                    (
                        (PullRequest.reviews_complete.is_(False))
                        | (PullRequest.files_complete.is_(False))
                        | (PullRequest.timeline_complete.is_(False))
                        | (PullRequest.detail_synced_at.is_(None))
                    ),
                )
            ).all()
            dirty_ids = {pr.id for pr in dirty}
            for pr in existing_incomplete:
                if pr.id not in dirty_ids:
                    dirty.append(pr)
                    dirty_ids.add(pr.id)

            for pr in dirty:
                await self._refresh_pr_children(
                    session,
                    client,
                    owner=repo.owner_login,
                    repo_name=repo.name,
                    pr=pr,
                    totals=totals,
                )
        finally:
            await client.aclose()

        if not totals.list_complete or totals.incomplete_child_prs:
            totals.status = "partial"
            totals.completeness = "partial"
        else:
            totals.status = "succeeded"
            totals.completeness = "complete"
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
        pr_checkpoint = self._get_or_create_checkpoint(session, repo, ENTITY_PRS)
        pr_status = self._get_or_create_entity_status(session, repo, ENTITY_PRS)
        pr_status.connection_id = totals.connection_id
        pr_status.last_attempt_at = now
        pr_status.rows_upserted = totals.inserted + totals.updated
        pr_status.warning_codes_json = list(totals.warnings) or None
        pr_status.error_summary = totals.error_summary

        review_status = self._get_or_create_entity_status(session, repo, ENTITY_REVIEWS)
        files_status = self._get_or_create_entity_status(session, repo, ENTITY_FILES)
        timeline_status = self._get_or_create_entity_status(session, repo, ENTITY_TIMELINE)
        review_cp = self._get_or_create_checkpoint(session, repo, ENTITY_REVIEWS)
        files_cp = self._get_or_create_checkpoint(session, repo, ENTITY_FILES)
        timeline_cp = self._get_or_create_checkpoint(session, repo, ENTITY_TIMELINE)

        for status_row, count, complete in (
            (review_status, totals.reviews_fetched, totals.reviews_complete),
            (files_status, totals.files_fetched, totals.files_complete),
            (timeline_status, totals.timeline_fetched, totals.timeline_complete),
        ):
            status_row.connection_id = totals.connection_id
            status_row.last_attempt_at = now
            status_row.rows_upserted = count
            status_row.completeness = (
                "complete" if complete and totals.status != "failed" else (
                    "failed" if totals.status == "failed" else "partial"
                )
            )
            status_row.error_summary = totals.error_summary if not complete else None

        pr_list_ok = totals.list_complete and totals.status != "failed"
        if pr_list_ok and totals.completeness == "complete":
            # Advance watermark to max observed updated_at, else range_to.
            watermark = totals.max_pr_updated_at or totals.range_to
            pr_checkpoint.watermark_at = watermark
            pr_checkpoint.cursor_json = {
                "mode": effective_mode,
                "connection_id": totals.connection_id,
            }
            pr_checkpoint.updated_at = now
            pr_status.completeness = "complete"
            pr_status.last_success_at = now
            totals.watermark_advanced = True
        else:
            pr_checkpoint.cursor_json = {
                "mode": effective_mode,
                "connection_id": totals.connection_id,
                "incomplete": True,
                "rate_limit_reset_at": (
                    rate_limit_reset.isoformat() if rate_limit_reset else None
                ),
            }
            pr_checkpoint.updated_at = now
            pr_status.completeness = totals.completeness
            totals.watermark_advanced = False

        for checkpoint, complete, count in (
            (review_cp, totals.reviews_complete, totals.reviews_fetched),
            (files_cp, totals.files_complete, totals.files_fetched),
            (timeline_cp, totals.timeline_complete, totals.timeline_fetched),
        ):
            checkpoint.updated_at = now
            if complete and totals.status != "failed":
                checkpoint.watermark_at = totals.max_pr_updated_at or totals.range_to
                checkpoint.cursor_json = {
                    "mode": effective_mode,
                    "connection_id": totals.connection_id,
                    "rows": count,
                }
                if checkpoint.entity_type == ENTITY_REVIEWS:
                    review_status.last_success_at = now
                elif checkpoint.entity_type == ENTITY_FILES:
                    files_status.last_success_at = now
                else:
                    timeline_status.last_success_at = now
            else:
                checkpoint.cursor_json = {
                    "mode": effective_mode,
                    "connection_id": totals.connection_id,
                    "incomplete": True,
                    "rows": count,
                }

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
                    list_complete=False,
                    reviews_complete=False,
                    files_complete=False,
                    timeline_complete=False,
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
                    list_complete=False,
                    reviews_complete=False,
                    files_complete=False,
                    timeline_complete=False,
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
                    list_complete=False,
                    reviews_complete=False,
                    files_complete=False,
                    timeline_complete=False,
                )
                break

        if totals is None:
            totals = _RepoSyncTotals(
                range_from=range_from,
                range_to=range_to,
                status="failed",
                completeness="failed",
                error_summary=last_error or "No usable PAT connection.",
                list_complete=False,
                reviews_complete=False,
                files_complete=False,
                timeline_complete=False,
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
            reviews_fetched=totals.reviews_fetched,
            files_fetched=totals.files_fetched,
            timeline_events_fetched=totals.timeline_fetched,
            incomplete_child_prs=totals.incomplete_child_prs,
            truncated=totals.truncated,
            range_from=range_from,
            range_to=range_to,
            watermark_advanced=totals.watermark_advanced,
            warnings=totals.warnings,
            error_summary=totals.error_summary,
        )

    async def sync_pull_request_graph(
        self,
        *,
        mode: SyncMode = "auto",
        organisation: str | None = None,
        repository: str | None = None,
    ) -> PullRequestGraphSyncResponse:
        started = _utc_now()
        session = self._session()
        job = SyncJob(
            job_type=JOB_TYPE,
            entity_type=ENTITY_PRS,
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
            "Collection scope: all catalogue repositories with PAT access mappings.",
            "Not gated on DORA workflow eligibility.",
            "Analytics remain on live GitHub; this sync only writes SQLite.",
            "Changed-file patch bodies are not persisted.",
        ]
        repository_results: list[RepositorySyncResult] = []
        rate_limit_reset_at: datetime | None = None

        try:
            connections = self._integration._load_connections()
            if not connections:
                raise GitHubNotConnectedError(
                    "No stored GitHub connections available for pull-request sync."
                )

            repos = self._list_target_repositories(
                session,
                organisation=organisation,
                repository=repository,
            )
            # Deduplicate by repository id — each repo syncs once even with multi-PAT.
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
            reviews = sum(item.reviews_fetched for item in repository_results)
            files = sum(item.files_fetched for item in repository_results)
            timeline = sum(item.timeline_events_fetched for item in repository_results)
            succeeded = sum(1 for item in repository_results if item.status == "succeeded")
            failed = sum(1 for item in repository_results if item.status == "failed")
            partial = sum(1 for item in repository_results if item.status == "partial")

            if not repository_results:
                status: SyncJobStatus = "succeeded"
                completeness: SyncCompleteness = "complete"
                message = "No catalogue repositories with access mappings matched the sync scope."
            elif failed and succeeded == 0 and partial == 0:
                status = "failed"
                completeness = "failed"
                message = "Pull-request graph synchronisation failed for all selected repositories."
            elif failed or partial:
                status = "partial"
                completeness = "partial"
                message = "Pull-request graph synchronisation completed with partial results."
            else:
                status = "succeeded"
                completeness = "complete"
                message = "Pull-request graph synchronisation completed successfully."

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
                "reviews_fetched": reviews,
                "files_fetched": files,
                "timeline_events_fetched": timeline,
                "notes": notes,
            }
            if status == "failed":
                job.error_summary = message
            session.commit()

            return PullRequestGraphSyncResponse(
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
                reviews_fetched=reviews,
                files_fetched=files,
                timeline_events_fetched=timeline,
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
            logger.exception("Pull-request graph sync job failed")
            return PullRequestGraphSyncResponse(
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
