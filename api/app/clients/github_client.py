"""GitHub REST API client for Module 1 retrieval and validation.

Single authenticated client used by all Phase 1–5 FastAPI services.
GitHub remains the source of truth; responses are never persisted.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.config import Settings
from app.core.exceptions import (
    GitHubAPIError,
    GitHubAuthError,
    GitHubNoEligibleOrganisationError,
    GitHubOrganisationNotFoundError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubTimeoutError,
    GitHubUnavailableError,
    GitHubValidationError,
    NotFoundError,
)
from app.core.security import redact_secrets
from app.schemas.github import OrganisationOption
from app.utils.pagination import github_list_params, has_next_page

logger = logging.getLogger(__name__)

_TRANSIENT_STATUS_CODES = frozenset({502, 503, 504})


@dataclass(frozen=True, slots=True)
class OrganisationAccessResult:
    """Outcome of organisation access checks against GitHub."""

    user: dict[str, Any]
    organisation: dict[str, Any]
    membership: dict[str, Any] | None
    membership_verified: bool
    access_notes: str
    eligible_organisations: tuple[OrganisationOption, ...] = ()


@dataclass(frozen=True, slots=True)
class OrganisationDiscoveryResult:
    """PAT validation plus discovered active organisation memberships."""

    user: dict[str, Any]
    eligible_organisations: tuple[OrganisationOption, ...]
    memberships_by_login: dict[str, dict[str, Any]]


class GitHubClient:
    """Thin async wrapper around the GitHub REST API."""

    def __init__(
        self,
        settings: Settings,
        *,
        token: str,
        organisation: str | None = None,
    ) -> None:
        self._base_url = settings.github_api_base_url.rstrip("/")
        self._timeout = settings.github_api_timeout_seconds
        self._transient_retries = max(0, int(settings.github_api_transient_retries))
        self._retry_backoff = max(0.0, float(settings.github_api_retry_backoff_seconds))
        self._token = token.strip()
        self._organisation = (organisation or "").strip()

    @property
    def organisation(self) -> str:
        return self._organisation

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "nexora-team3-module1",
        }

    def _safe_log_message(self, message: str) -> str:
        return redact_secrets(message, self._token)

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        raise_for_status: bool = True,
    ) -> httpx.Response:
        """Perform one GitHub request with bounded retries for transient failures."""
        url = f"{self._base_url}{path}"
        attempts = self._transient_retries + 1
        last_error: Exception | None = None

        for attempt in range(attempts):
            try:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await client.request(
                        method,
                        url,
                        headers=self._headers(),
                        params=params,
                    )
            except httpx.TimeoutException as exc:
                last_error = GitHubTimeoutError()
                if attempt + 1 >= attempts:
                    raise last_error from exc
                await self._backoff(attempt)
                continue
            except httpx.ConnectError as exc:
                last_error = GitHubUnavailableError(
                    "Unable to connect to the GitHub API."
                )
                logger.warning(
                    "GitHub connection failure for %s %s: %s",
                    method,
                    path,
                    self._safe_log_message(str(exc)),
                )
                if attempt + 1 >= attempts:
                    raise last_error from exc
                await self._backoff(attempt)
                continue
            except httpx.HTTPError as exc:
                last_error = GitHubUnavailableError(
                    "Unable to reach the GitHub API."
                )
                logger.warning(
                    "GitHub network error for %s %s: %s",
                    method,
                    path,
                    self._safe_log_message(str(exc)),
                )
                if attempt + 1 >= attempts:
                    raise last_error from exc
                await self._backoff(attempt)
                continue

            if (
                response.status_code in _TRANSIENT_STATUS_CODES
                and attempt + 1 < attempts
            ):
                logger.warning(
                    "Transient GitHub %s for %s %s (attempt %s/%s)",
                    response.status_code,
                    method,
                    path,
                    attempt + 1,
                    attempts,
                )
                await self._backoff(attempt)
                continue

            if raise_for_status:
                self._raise_for_status(response, path=path)
            else:
                self._raise_if_auth_or_rate_limit(response)
            return response

        # Unreachable: loop either returns or raises.
        if last_error is not None:  # pragma: no cover
            raise last_error
        raise GitHubUnavailableError()  # pragma: no cover

    async def _backoff(self, attempt: int) -> None:
        if self._retry_backoff <= 0:
            return
        delay = self._retry_backoff * (2**attempt)
        await asyncio.sleep(delay)

    def _raise_if_auth_or_rate_limit(self, response: httpx.Response) -> None:
        if response.status_code == 401:
            raise GitHubAuthError()
        if self._is_rate_limited(response):
            raise self._rate_limit_error(response)

    def _raise_for_status(self, response: httpx.Response, *, path: str) -> None:
        if response.status_code < 400:
            return

        self._log_error_response(response, path=path)
        self._raise_if_auth_or_rate_limit(response)

        if response.status_code in {403, 404} and "/memberships" in path:
            raise GitHubPermissionError(
                "Unable to list or verify organisation memberships. "
                "Grant the fine-grained PAT Organisation → Members: Read "
                "and ensure it is authorised for the target organisation."
            )
        if response.status_code == 403:
            raise GitHubPermissionError()
        if response.status_code == 404:
            raise self._not_found_for_path(path)
        if response.status_code == 422:
            raise GitHubValidationError(
                "GitHub rejected the request as invalid or unprocessable "
                "(for example an invalid branch, commit, or pull request reference)."
            )
        if response.status_code == 429:
            raise self._rate_limit_error(response)
        if response.status_code >= 500:
            raise GitHubAPIError(
                "GitHub API is experiencing a server error. Try again later.",
                status_code=response.status_code,
            )
        raise GitHubAPIError(
            "GitHub API request failed.",
            status_code=response.status_code,
        )

    def _log_error_response(self, response: httpx.Response, *, path: str) -> None:
        # Never log Authorization headers or response bodies that may echo tokens.
        remaining = response.headers.get("X-RateLimit-Remaining")
        reset = response.headers.get("X-RateLimit-Reset")
        retry_after = response.headers.get("Retry-After")
        logger.info(
            "GitHub API error status=%s path=%s rate_remaining=%s rate_reset=%s retry_after=%s",
            response.status_code,
            path,
            remaining,
            reset,
            retry_after,
        )

    @staticmethod
    def _not_found_for_path(path: str) -> NotFoundError | GitHubOrganisationNotFoundError:
        if "/pulls/" in path and path.rstrip("/").split("/")[-1].isdigit():
            return NotFoundError(
                "Pull request not found or not accessible with this token."
            )
        if "/pulls/" in path and (
            path.endswith("/files") or path.endswith("/reviews")
        ):
            return NotFoundError(
                "Pull request files or reviews were not found for this pull request."
            )
        if path.endswith("/timeline") and "/issues/" in path:
            return NotFoundError(
                "Issue timeline was not found or is not accessible with this token."
            )
        if path.endswith("/commits") or "/commits?" in path or "/commits/" in path:
            return NotFoundError(
                "Branch or commit reference was not found for this repository."
            )
        if "/branches" in path:
            return NotFoundError(
                "Repository branches were not found or are not accessible with this token."
            )
        if "/repos/" in path:
            return NotFoundError(
                "Repository not found or not accessible with this token."
            )
        if path.startswith("/orgs/"):
            return GitHubOrganisationNotFoundError()
        return NotFoundError()

    @classmethod
    def _is_rate_limited(cls, response: httpx.Response) -> bool:
        if response.status_code == 429:
            return True
        if response.status_code != 403:
            return False
        remaining = response.headers.get("X-RateLimit-Remaining")
        if remaining == "0":
            return True
        if response.headers.get("Retry-After"):
            # GitHub may signal secondary rate limits via Retry-After on 403.
            body = response.text.lower()
            if "rate limit" in body or "secondary rate limit" in body:
                return True
        body = response.text.lower()
        return "rate limit" in body or "api rate limit exceeded" in body

    @classmethod
    def _rate_limit_error(cls, response: httpx.Response) -> GitHubRateLimitError:
        retry_after = cls._parse_int_header(response.headers.get("Retry-After"))
        reset_at = cls._parse_int_header(response.headers.get("X-RateLimit-Reset"))
        message = "GitHub API rate limit exceeded. Try again later."
        if retry_after is not None:
            message = (
                f"GitHub API rate limit exceeded. Retry after approximately "
                f"{retry_after} seconds."
            )
        elif reset_at is not None:
            message = (
                "GitHub API rate limit exceeded. Wait until the rate-limit window resets."
            )
        return GitHubRateLimitError(
            message,
            retry_after=retry_after,
            reset_at=reset_at,
        )

    @staticmethod
    def _parse_int_header(value: str | None) -> int | None:
        if value is None or value.strip() == "":
            return None
        try:
            return int(value.strip())
        except ValueError:
            return None

    async def get_authenticated_user(self) -> dict[str, Any]:
        response = await self.request("GET", "/user")
        return response.json()

    async def get_organisation(self, org: str) -> dict[str, Any]:
        response = await self.request("GET", f"/orgs/{org}")
        return response.json()

    async def list_organisation_repositories(
        self,
        org: str | None = None,
        *,
        page: int = 1,
        per_page: int = 30,
        type: str = "all",
        sort: str = "updated",
        direction: str = "desc",
    ) -> tuple[list[dict[str, Any]], bool]:
        """GET /orgs/{org}/repos — one page of organisation repositories."""
        login = (org or self._organisation).strip()
        if not login:
            raise GitHubOrganisationNotFoundError(
                "No connected organisation is available for repository discovery."
            )

        response = await self.request(
            "GET",
            f"/orgs/{login}/repos",
            params=github_list_params(
                page=page,
                per_page=per_page,
                extra={"type": type, "sort": sort, "direction": direction},
            ),
        )
        payload = response.json()
        if not isinstance(payload, list):
            raise GitHubAPIError("Unexpected GitHub repositories response.")
        return payload, has_next_page(response.headers.get("Link"))

    async def get_repository(self, owner: str, repo: str) -> dict[str, Any]:
        """GET /repos/{owner}/{repo}."""
        response = await self.request("GET", f"/repos/{owner}/{repo}")
        payload = response.json()
        if not isinstance(payload, dict):
            raise GitHubAPIError("Unexpected GitHub repository response.")
        return payload

    async def list_repository_branches(
        self,
        owner: str,
        repo: str,
        *,
        page: int = 1,
        per_page: int = 30,
    ) -> tuple[list[dict[str, Any]], bool]:
        """GET /repos/{owner}/{repo}/branches — one page of branches."""
        response = await self.request(
            "GET",
            f"/repos/{owner}/{repo}/branches",
            params=github_list_params(page=page, per_page=per_page),
        )
        payload = response.json()
        if not isinstance(payload, list):
            raise GitHubAPIError("Unexpected GitHub branches response.")
        return payload, has_next_page(response.headers.get("Link"))

    async def list_repository_commits(
        self,
        owner: str,
        repo: str,
        *,
        sha: str,
        page: int = 1,
        per_page: int = 30,
    ) -> tuple[list[dict[str, Any]], bool]:
        """GET /repos/{owner}/{repo}/commits?sha={branch} — one page of commits."""
        branch = sha.strip()
        if not branch:
            raise GitHubValidationError(
                "A branch name (sha) is required to list commits."
            )

        response = await self.request(
            "GET",
            f"/repos/{owner}/{repo}/commits",
            params=github_list_params(
                page=page,
                per_page=per_page,
                extra={"sha": branch},
            ),
        )
        payload = response.json()
        if not isinstance(payload, list):
            raise GitHubAPIError("Unexpected GitHub commits response.")
        return payload, has_next_page(response.headers.get("Link"))

    async def list_pull_requests(
        self,
        owner: str,
        repo: str,
        *,
        state: str = "open",
        page: int = 1,
        per_page: int = 30,
        sort: str = "updated",
        direction: str = "desc",
    ) -> tuple[list[dict[str, Any]], bool]:
        """GET /repos/{owner}/{repo}/pulls — one page of pull requests."""
        response = await self.request(
            "GET",
            f"/repos/{owner}/{repo}/pulls",
            params=github_list_params(
                page=page,
                per_page=per_page,
                extra={"state": state, "sort": sort, "direction": direction},
            ),
        )
        payload = response.json()
        if not isinstance(payload, list):
            raise GitHubAPIError("Unexpected GitHub pull requests response.")
        return payload, has_next_page(response.headers.get("Link"))

    async def get_pull_request(
        self, owner: str, repo: str, pull_number: int
    ) -> dict[str, Any]:
        """GET /repos/{owner}/{repo}/pulls/{pull_number}."""
        response = await self.request(
            "GET",
            f"/repos/{owner}/{repo}/pulls/{pull_number}",
        )
        payload = response.json()
        if not isinstance(payload, dict):
            raise GitHubAPIError("Unexpected GitHub pull request response.")
        return payload

    async def list_pull_request_files(
        self,
        owner: str,
        repo: str,
        pull_number: int,
        *,
        page: int = 1,
        per_page: int = 30,
    ) -> tuple[list[dict[str, Any]], bool]:
        """GET /repos/{owner}/{repo}/pulls/{pull_number}/files."""
        response = await self.request(
            "GET",
            f"/repos/{owner}/{repo}/pulls/{pull_number}/files",
            params=github_list_params(page=page, per_page=per_page),
        )
        payload = response.json()
        if not isinstance(payload, list):
            raise GitHubAPIError("Unexpected GitHub pull request files response.")
        return payload, has_next_page(response.headers.get("Link"))

    async def list_pull_request_reviews(
        self,
        owner: str,
        repo: str,
        pull_number: int,
        *,
        page: int = 1,
        per_page: int = 30,
    ) -> tuple[list[dict[str, Any]], bool]:
        """GET /repos/{owner}/{repo}/pulls/{pull_number}/reviews."""
        response = await self.request(
            "GET",
            f"/repos/{owner}/{repo}/pulls/{pull_number}/reviews",
            params=github_list_params(page=page, per_page=per_page),
        )
        payload = response.json()
        if not isinstance(payload, list):
            raise GitHubAPIError("Unexpected GitHub pull request reviews response.")
        return payload, has_next_page(response.headers.get("Link"))

    async def list_issue_timeline(
        self,
        owner: str,
        repo: str,
        issue_number: int,
        *,
        page: int = 1,
        per_page: int = 100,
    ) -> tuple[list[dict[str, Any]], bool]:
        """GET /repos/{owner}/{repo}/issues/{issue_number}/timeline.

        Returns one page of timeline events and whether Link indicates another page.
        Uses the same authenticated client, retries, and rate-limit handling as other
        list endpoints. Prefer per_page=100 for enrichment budgets.
        """
        response = await self.request(
            "GET",
            f"/repos/{owner}/{repo}/issues/{issue_number}/timeline",
            params=github_list_params(page=page, per_page=per_page),
        )
        payload = response.json()
        if not isinstance(payload, list):
            raise GitHubAPIError("Unexpected GitHub issue timeline response.")
        return payload, has_next_page(response.headers.get("Link"))

    async def list_active_organisation_memberships(self) -> list[dict[str, Any]]:
        """Paginate GET /user/memberships/orgs?state=active."""
        memberships: list[dict[str, Any]] = []
        page = 1
        per_page = 100

        while True:
            response = await self.request(
                "GET",
                "/user/memberships/orgs",
                params=github_list_params(
                    page=page,
                    per_page=per_page,
                    extra={"state": "active"},
                ),
            )
            batch = response.json()
            if not isinstance(batch, list):
                raise GitHubAPIError("Unexpected GitHub memberships response.")
            memberships.extend(batch)
            # Prefer GitHub Link headers as the pagination source of truth.
            if not batch or not has_next_page(response.headers.get("Link")):
                break
            page += 1
            if page > 20:
                # Safety bound for pathological pagination.
                logger.warning(
                    "Stopped organisation membership pagination after %s pages",
                    page - 1,
                )
                break

        return memberships

    async def discover_eligible_organisations(self) -> OrganisationDiscoveryResult:
        """Validate the PAT and discover active organisation memberships."""
        user = await self.get_authenticated_user()
        memberships = await self.list_active_organisation_memberships()

        eligible: list[OrganisationOption] = []
        memberships_by_login: dict[str, dict[str, Any]] = {}

        for membership in memberships:
            if str(membership.get("state") or "") != "active":
                continue
            organization = membership.get("organization") or {}
            login = str(organization.get("login") or "").strip()
            if not login:
                continue

            # Confirm the organisation remains reachable with this token.
            try:
                org_details = await self.get_organisation(login)
            except GitHubOrganisationNotFoundError:
                continue
            except GitHubPermissionError:
                continue

            option = OrganisationOption(
                login=str(org_details.get("login") or login),
                name=str(org_details.get("name") or organization.get("login") or login)
                or None,
                role=str(membership.get("role") or "") or None,
            )
            eligible.append(option)
            memberships_by_login[option.login.lower()] = membership

        if not eligible:
            raise GitHubNoEligibleOrganisationError()

        # Stable, deterministic ordering for UI selection.
        eligible.sort(key=lambda item: item.login.lower())
        return OrganisationDiscoveryResult(
            user=user,
            eligible_organisations=tuple(eligible),
            memberships_by_login=memberships_by_login,
        )

    async def validate_organisation_access(
        self,
        org: str | None = None,
        *,
        discovery: OrganisationDiscoveryResult | None = None,
    ) -> OrganisationAccessResult:
        """Validate PAT and resolve organisation access via membership discovery."""
        discovered = discovery or await self.discover_eligible_organisations()
        eligible = discovered.eligible_organisations

        if org:
            selected_login = org.strip()
            match = next(
                (item for item in eligible if item.login.lower() == selected_login.lower()),
                None,
            )
            if match is None:
                raise GitHubOrganisationNotFoundError(
                    "Selected organisation is not an eligible active membership for this token."
                )
        elif len(eligible) == 1:
            match = eligible[0]
        else:
            # Caller must present selection UI; do not auto-pick arbitrarily.
            return OrganisationAccessResult(
                user=discovered.user,
                organisation={},
                membership=None,
                membership_verified=False,
                access_notes=(
                    f"Multiple eligible organisations detected ({len(eligible)}). "
                    "Select one organisation to complete the connection."
                ),
                eligible_organisations=eligible,
            )

        membership = discovered.memberships_by_login.get(match.login.lower())
        organisation = await self.get_organisation(match.login)
        notes = (
            f"Organisation membership verified for {match.login} "
            f"(role={match.role or 'unknown'})."
        )
        return OrganisationAccessResult(
            user=discovered.user,
            organisation=organisation,
            membership=membership,
            membership_verified=True,
            access_notes=notes,
            eligible_organisations=eligible,
        )
