"""Live GitHub ``PullRequestProvider`` for Change Intelligence (Hybrid).

Reuses ``GitHubClient`` for auth, retries, rate-limit handling, and pagination.
Selected by ``create_hybrid_providers`` when a live ``GitHubClient`` is supplied.
Repository snapshots and Checks use dedicated live adapters
(``github_live_snapshot``, ``github_live_checks``), not this module.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from app.change_intelligence.providers.errors import ProviderUnavailableError
from app.change_intelligence.providers.github_live_mapping import (
    map_branch,
    map_changed_file,
    map_commit,
    map_pull_request,
    map_repository,
    map_review,
    merge_contributors,
    normalize_full_name,
    parse_repository_ref,
    repository_id_for,
)
from app.change_intelligence.schemas.context import (
    PullRequestBundle,
    PullRequestContext,
    RepositoryContext,
    SourceSystem,
)
from app.clients.github_client import GitHubClient
from app.core.exceptions import (
    AppError,
    GitHubAPIError,
    GitHubAuthError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubTimeoutError,
    GitHubUnavailableError,
    GitHubValidationError,
    NotFoundError,
)

logger = logging.getLogger(__name__)

_PageFetcher = Callable[[int], Awaitable[tuple[list[dict[str, Any]], bool]]]


class LivePullRequestProvider:
    """GitHub-backed implementation of the Change Intelligence PR provider contract."""

    def __init__(
        self,
        client: GitHubClient,
        *,
        organisation: str | None = None,
        repository_full_names: Sequence[str] | None = None,
        max_list_pages: int = 10,
        per_page: int = 100,
        pull_request_state: str = "all",
    ) -> None:
        if max_list_pages < 1:
            raise ValueError("max_list_pages must be >= 1.")
        if per_page < 1 or per_page > 100:
            raise ValueError("per_page must be between 1 and 100.")
        self._client = client
        org = (organisation or client.organisation or "").strip()
        self._organisation = org
        allowlist = tuple(
            normalize_full_name(name)
            for name in (repository_full_names or ())
            if str(name).strip()
        )
        self._repository_allowlist = allowlist
        self._max_list_pages = max_list_pages
        self._per_page = per_page
        self._pull_request_state = (pull_request_state or "all").strip() or "all"

    @property
    def organisation(self) -> str:
        return self._organisation

    async def list_repositories(self) -> list[RepositoryContext]:
        try:
            if self._repository_allowlist:
                return await self._list_allowlisted_repositories()
            return await self._list_organisation_repositories()
        except Exception as exc:
            raise self._wrap_error(exc, "Failed to list repositories.") from exc

    async def list_pull_requests(
        self, repository_id: str | None = None
    ) -> list[PullRequestContext]:
        try:
            if repository_id is not None:
                return await self._list_pull_requests_for_repository(repository_id)
            repositories = await self.list_repositories()
            results: list[PullRequestContext] = []
            for repository in repositories:
                results.extend(
                    await self._list_pull_requests_for_repository(repository.repository_id)
                )
            return results
        except ProviderUnavailableError:
            raise
        except Exception as exc:
            raise self._wrap_error(exc, "Failed to list pull requests.") from exc

    async def get_pull_request_bundle(
        self, repository_id: str, pull_request_number: int
    ) -> PullRequestBundle | None:
        try:
            owner, repo = parse_repository_ref(repository_id)
            full_name = f"{owner}/{repo}"
            canonical_repo_id = repository_id_for(full_name)
            try:
                pr_payload = await self._client.get_pull_request(
                    owner, repo, int(pull_request_number)
                )
            except NotFoundError:
                return None

            try:
                repo_payload = await self._client.get_repository(owner, repo)
                repository = map_repository(repo_payload)
            except NotFoundError:
                # PR existed; fall back to fields on the PR payload.
                repository = RepositoryContext(
                    repository_id=canonical_repo_id,
                    full_name=full_name,
                    default_branch="main",
                    updated_at=None,
                )

            pull_request = map_pull_request(
                pr_payload,
                repository_id=repository.repository_id,
                full_name=repository.full_name,
            )
            base_ref = pull_request.base_branch
            head_ref = pull_request.head_branch
            base_sha = _ref_sha(pr_payload.get("base"))
            head_sha = _ref_sha(pr_payload.get("head"))
            if not base_sha or not head_sha:
                raise ProviderUnavailableError(
                    SourceSystem.GITHUB,
                    "Pull request is missing base or head commit SHA.",
                )

            base = map_branch(
                repository_id=repository.repository_id,
                name=base_ref,
                commit_sha=base_sha,
            )
            head = map_branch(
                repository_id=repository.repository_id,
                name=head_ref,
                commit_sha=head_sha,
            )

            commit_payloads = await self._paginate(
                lambda page: self._client.list_pull_request_commits(
                    owner,
                    repo,
                    int(pull_request_number),
                    page=page,
                    per_page=self._per_page,
                )
            )
            file_payloads = await self._paginate(
                lambda page: self._client.list_pull_request_files(
                    owner,
                    repo,
                    int(pull_request_number),
                    page=page,
                    per_page=self._per_page,
                )
            )
            review_payloads = await self._paginate(
                lambda page: self._client.list_pull_request_reviews(
                    owner,
                    repo,
                    int(pull_request_number),
                    page=page,
                    per_page=self._per_page,
                )
            )

            commits = [
                map_commit(item, repository_id=repository.repository_id)
                for item in commit_payloads
            ]
            changed_files = [map_changed_file(item) for item in file_payloads]
            reviews = [
                map_review(
                    item,
                    repository_id=repository.repository_id,
                    full_name=repository.full_name,
                    pull_request_number=int(pull_request_number),
                )
                for item in review_payloads
            ]

            contributors = merge_contributors(
                pull_request.creator,
                *[commit.author for commit in commits],
                *[review.reviewer for review in reviews],
            )
            pull_request = pull_request.model_copy(update={"contributors": contributors})

            return PullRequestBundle(
                repository=repository,
                pull_request=pull_request,
                base=base,
                head=head,
                commits=commits,
                changed_files=changed_files,
                reviews=reviews,
            )
        except ProviderUnavailableError:
            raise
        except NotFoundError:
            return None
        except Exception as exc:
            raise self._wrap_error(
                exc,
                f"Failed to load pull request bundle "
                f"{repository_id}#{pull_request_number}.",
            ) from exc

    async def _list_allowlisted_repositories(self) -> list[RepositoryContext]:
        repositories: list[RepositoryContext] = []
        for full_name in self._repository_allowlist:
            owner, repo = full_name.split("/", 1)
            payload = await self._client.get_repository(owner, repo)
            repositories.append(map_repository(payload))
        return repositories

    async def _list_organisation_repositories(self) -> list[RepositoryContext]:
        if not self._organisation:
            raise ProviderUnavailableError(
                SourceSystem.GITHUB,
                "No organisation is configured for live repository discovery.",
            )

        async def fetch(page: int) -> tuple[list[dict[str, Any]], bool]:
            return await self._client.list_organisation_repositories(
                self._organisation,
                page=page,
                per_page=self._per_page,
            )

        payloads = await self._paginate(fetch)
        return [map_repository(item) for item in payloads]

    async def _list_pull_requests_for_repository(
        self, repository_id: str
    ) -> list[PullRequestContext]:
        owner, repo = parse_repository_ref(repository_id)
        full_name = f"{owner}/{repo}"
        canonical_id = repository_id_for(full_name)

        async def fetch(page: int) -> tuple[list[dict[str, Any]], bool]:
            return await self._client.list_pull_requests(
                owner,
                repo,
                state=self._pull_request_state,
                page=page,
                per_page=self._per_page,
            )

        payloads = await self._paginate(fetch)
        return [
            map_pull_request(item, repository_id=canonical_id, full_name=full_name)
            for item in payloads
        ]

    async def _paginate(self, fetch: _PageFetcher) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page = 1
        while page <= self._max_list_pages:
            batch, has_next = await fetch(page)
            items.extend(batch)
            if not batch or not has_next:
                break
            page += 1
        else:
            logger.warning(
                "Stopped GitHub pagination after %s pages (per_page=%s)",
                self._max_list_pages,
                self._per_page,
            )
        return items

    def _wrap_error(self, exc: Exception, message: str) -> ProviderUnavailableError:
        if isinstance(exc, ProviderUnavailableError):
            return exc
        detail = str(exc).strip() or exc.__class__.__name__
        # Preserve typed GitHub failures without leaking tokens (client already redacts).
        if isinstance(
            exc,
            (
                GitHubAuthError,
                GitHubPermissionError,
                GitHubRateLimitError,
                GitHubTimeoutError,
                GitHubUnavailableError,
                GitHubValidationError,
                GitHubAPIError,
                AppError,
            ),
        ):
            detail = str(exc) or exc.__class__.__name__
        return ProviderUnavailableError(
            SourceSystem.GITHUB,
            f"{message} {detail}".strip(),
        )


def create_live_pull_request_provider(
    client: GitHubClient,
    *,
    organisation: str | None = None,
    repository_full_names: Sequence[str] | None = None,
    max_list_pages: int = 10,
    per_page: int = 100,
    pull_request_state: str = "all",
) -> LivePullRequestProvider:
    """Factory for the live GitHub PR provider (not selected by data-mode yet)."""
    return LivePullRequestProvider(
        client,
        organisation=organisation,
        repository_full_names=repository_full_names,
        max_list_pages=max_list_pages,
        per_page=per_page,
        pull_request_state=pull_request_state,
    )


def _ref_sha(ref: Any) -> str:
    if not isinstance(ref, dict):
        return ""
    return str(ref.get("sha") or "").strip()
