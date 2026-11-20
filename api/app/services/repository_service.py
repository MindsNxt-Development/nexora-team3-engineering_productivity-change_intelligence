"""Organisation repository, branch, commit and PR discovery (Module 1 Phases 2–5).

Data is fetched live from GitHub on each request. Do not persist engineering
payloads.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.clients.github_client import GitHubClient
from app.core.exceptions import AppError, GitHubRateLimitError, GitHubValidationError
from app.schemas.common import PaginatedResponse
from app.schemas.repository import (
    BranchSummary,
    ChangedFileSummary,
    CommitSummary,
    OrganisationRepositoryDiscovery,
    PullRequestDetail,
    PullRequestSummary,
    RepositoryDetail,
    RepositoryExclusionCounts,
    RepositorySummary,
    ReviewSummary,
)
from app.utils.pagination import clamp_per_page, normalize_page

# Safety bound for complete org walks (100 pages × 100 repos). If exhausted with
# has_next remaining, discovery is marked incomplete — never silently complete.
_MAX_ORG_REPO_DISCOVERY_PAGES = 100
_ORG_REPO_DISCOVERY_PER_PAGE = 100


def _parse_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        # GitHub returns ISO-8601 with Z suffix.
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _owner_login(payload: dict[str, Any]) -> str:
    owner = payload.get("owner") or {}
    if isinstance(owner, dict):
        login = str(owner.get("login") or "").strip()
        if login:
            return login
    full_name = str(payload.get("full_name") or "")
    if "/" in full_name:
        return full_name.split("/", 1)[0]
    return ""


def map_repository_summary(payload: dict[str, Any]) -> RepositorySummary:
    repo_id = payload.get("id")
    name = str(payload.get("name") or "").strip()
    full_name = str(payload.get("full_name") or "").strip() or name
    if repo_id is None or not name:
        raise AppError(
            "GitHub returned an incomplete repository payload.",
            code="github_unexpected_response",
        )

    visibility = payload.get("visibility")
    if visibility is None:
        visibility = "private" if bool(payload.get("private")) else "public"

    return RepositorySummary(
        id=int(repo_id),
        name=name,
        full_name=full_name,
        owner_login=_owner_login(payload),
        description=(str(payload["description"]) if payload.get("description") is not None else None),
        html_url=(str(payload["html_url"]) if payload.get("html_url") else None),
        private=bool(payload.get("private", False)),
        visibility=str(visibility) if visibility is not None else None,
        default_branch=(
            str(payload["default_branch"]) if payload.get("default_branch") else None
        ),
        language=(str(payload["language"]) if payload.get("language") else None),
        created_at=_parse_datetime(payload.get("created_at")),
        updated_at=_parse_datetime(payload.get("updated_at")),
        pushed_at=_parse_datetime(payload.get("pushed_at")),
        archived=bool(payload.get("archived", False)),
        disabled=bool(payload.get("disabled", False)),
        fork=bool(payload.get("fork", False)),
        stargazers_count=(
            int(payload["stargazers_count"])
            if payload.get("stargazers_count") is not None
            else None
        ),
        forks_count=(
            int(payload["forks_count"]) if payload.get("forks_count") is not None else None
        ),
    )


def map_repository_detail(payload: dict[str, Any]) -> RepositoryDetail:
    summary = map_repository_summary(payload)
    return RepositoryDetail(
        **summary.model_dump(),
        clone_url=(str(payload["clone_url"]) if payload.get("clone_url") else None),
        ssh_url=(str(payload["ssh_url"]) if payload.get("ssh_url") else None),
        open_issues_count=(
            int(payload["open_issues_count"])
            if payload.get("open_issues_count") is not None
            else None
        ),
    )


def map_branch_summary(payload: dict[str, Any]) -> BranchSummary:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise AppError(
            "GitHub returned an incomplete branch payload.",
            code="github_unexpected_response",
        )
    commit = payload.get("commit") or {}
    commit_sha = None
    commit_url = None
    if isinstance(commit, dict):
        commit_sha = str(commit["sha"]) if commit.get("sha") else None
        commit_url = str(commit["url"]) if commit.get("url") else None
    return BranchSummary(
        name=name,
        protected=bool(payload.get("protected", False)),
        commit_sha=commit_sha,
        commit_url=commit_url,
    )


def map_commit_summary(payload: dict[str, Any]) -> CommitSummary:
    sha = str(payload.get("sha") or "").strip()
    if not sha:
        raise AppError(
            "GitHub returned an incomplete commit payload.",
            code="github_unexpected_response",
        )

    commit = payload.get("commit") if isinstance(payload.get("commit"), dict) else {}
    author_block = commit.get("author") if isinstance(commit.get("author"), dict) else {}
    github_author = payload.get("author") if isinstance(payload.get("author"), dict) else {}

    message = str(commit.get("message") or "").strip() or "(no commit message)"
    first_line = message.splitlines()[0] if message else "(no commit message)"

    return CommitSummary(
        sha=sha,
        short_sha=sha[:7],
        message=first_line,
        author_name=(str(author_block["name"]) if author_block.get("name") else None),
        author_email=(str(author_block["email"]) if author_block.get("email") else None),
        author_date=_parse_datetime(author_block.get("date")),
        html_url=(str(payload["html_url"]) if payload.get("html_url") else None),
        author_login=(str(github_author["login"]) if github_author.get("login") else None),
        author_avatar_url=(
            str(github_author["avatar_url"]) if github_author.get("avatar_url") else None
        ),
    )


def _ref_name(ref_payload: Any) -> str | None:
    if not isinstance(ref_payload, dict):
        return None
    ref = ref_payload.get("ref")
    return str(ref) if ref else None


def _ref_sha(ref_payload: Any) -> str | None:
    if not isinstance(ref_payload, dict):
        return None
    sha = ref_payload.get("sha")
    return str(sha) if sha else None


def map_pull_request_summary(payload: dict[str, Any]) -> PullRequestSummary:
    number = payload.get("number")
    title = str(payload.get("title") or "").strip()
    state = str(payload.get("state") or "").strip()
    if number is None or not title or not state:
        raise AppError(
            "GitHub returned an incomplete pull request payload.",
            code="github_unexpected_response",
        )

    user = payload.get("user") if isinstance(payload.get("user"), dict) else {}
    body = payload.get("body")
    return PullRequestSummary(
        number=int(number),
        title=title,
        body=(str(body) if body is not None and str(body).strip() != "" else None),
        state=state,
        draft=bool(payload.get("draft", False)),
        user_login=(str(user["login"]) if user.get("login") else None),
        user_avatar_url=(str(user["avatar_url"]) if user.get("avatar_url") else None),
        created_at=_parse_datetime(payload.get("created_at")),
        updated_at=_parse_datetime(payload.get("updated_at")),
        closed_at=_parse_datetime(payload.get("closed_at")),
        merged_at=_parse_datetime(payload.get("merged_at")),
        html_url=(str(payload["html_url"]) if payload.get("html_url") else None),
        base_ref=_ref_name(payload.get("base")),
        head_ref=_ref_name(payload.get("head")),
        head_sha=_ref_sha(payload.get("head")),
        base_sha=_ref_sha(payload.get("base")),
    )


def map_pull_request_detail(payload: dict[str, Any]) -> PullRequestDetail:
    summary = map_pull_request_summary(payload)
    return PullRequestDetail(
        **summary.model_dump(),
        merged=bool(payload["merged"]) if payload.get("merged") is not None else None,
        mergeable=(
            bool(payload["mergeable"]) if payload.get("mergeable") is not None else None
        ),
        comments=int(payload["comments"]) if payload.get("comments") is not None else None,
        review_comments=(
            int(payload["review_comments"])
            if payload.get("review_comments") is not None
            else None
        ),
        commits=int(payload["commits"]) if payload.get("commits") is not None else None,
        additions=(
            int(payload["additions"]) if payload.get("additions") is not None else None
        ),
        deletions=(
            int(payload["deletions"]) if payload.get("deletions") is not None else None
        ),
        changed_files=(
            int(payload["changed_files"])
            if payload.get("changed_files") is not None
            else None
        ),
    )


def map_changed_file(payload: dict[str, Any]) -> ChangedFileSummary:
    filename = str(payload.get("filename") or "").strip()
    status = str(payload.get("status") or "").strip() or "unknown"
    if not filename:
        raise AppError(
            "GitHub returned an incomplete changed-file payload.",
            code="github_unexpected_response",
        )
    patch = payload.get("patch")
    previous = payload.get("previous_filename")
    return ChangedFileSummary(
        filename=filename,
        status=status,
        additions=int(payload.get("additions") or 0),
        deletions=int(payload.get("deletions") or 0),
        changes=int(payload.get("changes") or 0),
        previous_filename=(str(previous) if previous else None),
        patch=(str(patch) if patch is not None and str(patch) != "" else None),
        blob_url=(str(payload["blob_url"]) if payload.get("blob_url") else None),
        raw_url=(str(payload["raw_url"]) if payload.get("raw_url") else None),
        contents_url=(str(payload["contents_url"]) if payload.get("contents_url") else None),
    )


def map_review_summary(payload: dict[str, Any]) -> ReviewSummary:
    review_id = payload.get("id")
    state = str(payload.get("state") or "").strip() or "PENDING"
    if review_id is None:
        raise AppError(
            "GitHub returned an incomplete review payload.",
            code="github_unexpected_response",
        )
    user = payload.get("user") if isinstance(payload.get("user"), dict) else {}
    body = payload.get("body")
    commit_id = payload.get("commit_id")
    return ReviewSummary(
        id=int(review_id),
        user_login=(str(user["login"]) if user.get("login") else None),
        user_avatar_url=(str(user["avatar_url"]) if user.get("avatar_url") else None),
        state=state,
        body=(str(body) if body is not None and str(body).strip() != "" else None),
        submitted_at=_parse_datetime(payload.get("submitted_at")),
        commit_id=(str(commit_id) if commit_id else None),
        html_url=(str(payload["html_url"]) if payload.get("html_url") else None),
    )


class RepositoryService:
    def __init__(self, github_client: GitHubClient) -> None:
        self._github = github_client

    async def list_repositories(
        self,
        *,
        page: int = 1,
        per_page: int = 30,
        type: str = "all",
        sort: str = "updated",
        direction: str = "desc",
    ) -> PaginatedResponse[RepositorySummary]:
        safe_page = normalize_page(page)
        safe_per_page = clamp_per_page(per_page)
        payloads, has_next = await self._github.list_organisation_repositories(
            page=safe_page,
            per_page=safe_per_page,
            type=type,
            sort=sort,
            direction=direction,
        )
        items = [map_repository_summary(item) for item in payloads]
        return PaginatedResponse(
            items=items,
            page=safe_page,
            per_page=safe_per_page,
            has_next=has_next,
        )

    async def discover_organisation_repositories(
        self,
        *,
        exclude_archived: bool = True,
        exclude_forks: bool = True,
        exclude_disabled: bool = True,
        type: str = "all",
        sort: str = "full_name",
        direction: str = "asc",
        max_pages: int = _MAX_ORG_REPO_DISCOVERY_PAGES,
        per_page: int = _ORG_REPO_DISCOVERY_PER_PAGE,
    ) -> OrganisationRepositoryDiscovery:
        """Walk every organisation repository page for org-level metrics.

        Defaults exclude archived, fork and disabled repositories. Private
        repositories remain eligible when the connected PAT can see them.
        Existing paginated ``list_repositories`` behaviour is unchanged.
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

        safe_per_page = clamp_per_page(per_page, maximum=_ORG_REPO_DISCOVERY_PER_PAGE)
        page_limit = max(1, int(max_pages))
        seen_ids: set[int] = set()
        discovered: list[RepositorySummary] = []
        excluded = RepositoryExclusionCounts()
        pages_fetched = 0
        truncated = False
        truncation_notes: list[str] = []
        warnings: list[str] = []
        discovery_complete = False

        page = 1
        try:
            while page <= page_limit:
                payloads, has_next = await self._github.list_organisation_repositories(
                    page=page,
                    per_page=safe_per_page,
                    type=type,
                    sort=sort,
                    direction=direction,
                )
                pages_fetched += 1

                for payload in payloads:
                    summary = map_repository_summary(payload)
                    if summary.id in seen_ids:
                        continue
                    seen_ids.add(summary.id)
                    discovered.append(summary)

                    # Count every matching exclusion reason (a repo can match several).
                    if exclude_archived and summary.archived:
                        excluded.archived += 1
                    if exclude_forks and summary.fork:
                        excluded.fork += 1
                    if exclude_disabled and summary.disabled:
                        excluded.disabled += 1

                if not has_next:
                    discovery_complete = True
                    break

                if page >= page_limit:
                    truncated = True
                    truncation_notes.append(
                        f"Organisation repository discovery stopped after {page_limit} "
                        f"page(s) ({safe_per_page} per page); additional repositories "
                        "may exist."
                    )
                    warnings.append(
                        "Repository discovery is incomplete because the safety page "
                        "limit was reached before GitHub reported the final page."
                    )
                    break

                page += 1
        except GitHubRateLimitError as exc:
            truncated = True
            truncation_notes.append(
                f"Organisation repository discovery interrupted by GitHub rate limit "
                f"after {pages_fetched} page(s)."
            )
            warnings.append(exc.message)
        except AppError as exc:
            truncated = True
            truncation_notes.append(
                f"Organisation repository discovery interrupted by GitHub API error "
                f"after {pages_fetched} page(s)."
            )
            warnings.append(exc.message)

        eligible: list[RepositorySummary] = []
        for repo in discovered:
            if exclude_archived and repo.archived:
                continue
            if exclude_forks and repo.fork:
                continue
            if exclude_disabled and repo.disabled:
                continue
            eligible.append(repo)

        # Stable identity order for downstream aggregation.
        eligible.sort(key=lambda item: item.full_name.lower())

        return OrganisationRepositoryDiscovery(
            organisation=organisation,
            repositories=eligible,
            total_discovered=len(discovered),
            eligible_count=len(eligible),
            excluded=excluded,
            discovery_complete=discovery_complete and not truncated,
            pages_fetched=pages_fetched,
            truncated=truncated,
            truncation_notes=truncation_notes,
            warnings=warnings,
        )

    async def get_repository(self, owner: str, repo: str) -> RepositoryDetail:
        payload = await self._github.get_repository(owner, repo)
        return map_repository_detail(payload)

    async def list_branches(
        self, owner: str, repo: str, *, page: int = 1, per_page: int = 30
    ) -> PaginatedResponse[BranchSummary]:
        safe_page = normalize_page(page)
        safe_per_page = clamp_per_page(per_page)
        payloads, has_next = await self._github.list_repository_branches(
            owner,
            repo,
            page=safe_page,
            per_page=safe_per_page,
        )
        items = [map_branch_summary(item) for item in payloads]
        return PaginatedResponse(
            items=items,
            page=safe_page,
            per_page=safe_per_page,
            has_next=has_next,
        )

    async def list_commits(
        self,
        owner: str,
        repo: str,
        *,
        page: int = 1,
        per_page: int = 30,
        sha: str | None = None,
    ) -> PaginatedResponse[CommitSummary]:
        if not sha or not sha.strip():
            raise GitHubValidationError(
                "Query parameter 'sha' (branch name) is required."
            )

        safe_page = normalize_page(page)
        safe_per_page = clamp_per_page(per_page)
        payloads, has_next = await self._github.list_repository_commits(
            owner,
            repo,
            sha=sha.strip(),
            page=safe_page,
            per_page=safe_per_page,
        )
        items = [map_commit_summary(item) for item in payloads]
        return PaginatedResponse(
            items=items,
            page=safe_page,
            per_page=safe_per_page,
            has_next=has_next,
        )

    async def list_pull_requests(
        self,
        owner: str,
        repo: str,
        *,
        page: int = 1,
        per_page: int = 30,
        state: str = "open",
        sort: str = "updated",
        direction: str = "desc",
    ) -> PaginatedResponse[PullRequestSummary]:
        safe_page = normalize_page(page)
        safe_per_page = clamp_per_page(per_page)
        payloads, has_next = await self._github.list_pull_requests(
            owner,
            repo,
            state=state,
            page=safe_page,
            per_page=safe_per_page,
            sort=sort,
            direction=direction,
        )
        items = [map_pull_request_summary(item) for item in payloads]
        return PaginatedResponse(
            items=items,
            page=safe_page,
            per_page=safe_per_page,
            has_next=has_next,
        )

    async def get_pull_request(
        self, owner: str, repo: str, number: int
    ) -> PullRequestDetail:
        payload = await self._github.get_pull_request(owner, repo, number)
        return map_pull_request_detail(payload)

    async def list_pull_request_files(
        self,
        owner: str,
        repo: str,
        number: int,
        *,
        page: int = 1,
        per_page: int = 30,
    ) -> PaginatedResponse[ChangedFileSummary]:
        safe_page = normalize_page(page)
        safe_per_page = clamp_per_page(per_page)
        payloads, has_next = await self._github.list_pull_request_files(
            owner,
            repo,
            number,
            page=safe_page,
            per_page=safe_per_page,
        )
        items = [map_changed_file(item) for item in payloads]
        return PaginatedResponse(
            items=items,
            page=safe_page,
            per_page=safe_per_page,
            has_next=has_next,
        )

    async def list_reviews(
        self,
        owner: str,
        repo: str,
        number: int,
        *,
        page: int = 1,
        per_page: int = 30,
    ) -> PaginatedResponse[ReviewSummary]:
        safe_page = normalize_page(page)
        safe_per_page = clamp_per_page(per_page)
        payloads, has_next = await self._github.list_pull_request_reviews(
            owner,
            repo,
            number,
            page=safe_page,
            per_page=safe_per_page,
        )
        items = [map_review_summary(item) for item in payloads]
        return PaginatedResponse(
            items=items,
            page=safe_page,
            per_page=safe_per_page,
            has_next=has_next,
        )
