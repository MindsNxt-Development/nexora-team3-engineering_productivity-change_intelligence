"""GitHub REST API client for Module 1 retrieval and validation.

Single authenticated client used by all Phase 1–5 FastAPI services.
GitHub remains the source of truth; responses are never persisted.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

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


OWNER_TYPE_ORGANISATION = "organisation"
OWNER_TYPE_USER = "user"

_BRANCH_RULE_ERRORS = (
    GitHubAPIError,
    GitHubAuthError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubTimeoutError,
    GitHubUnavailableError,
    GitHubValidationError,
    NotFoundError,
)


@dataclass(frozen=True, slots=True)
class OrganisationAccessResult:
    """Outcome of GitHub owner access checks (organisation or personal account).

    ``owner_type`` distinguishes organisation membership from personal-account
    ownership. ``membership_verified`` remains True only for organisation
    membership. Persistable personal-account connections set ``owner_type`` to
    ``user`` with a populated ``organisation`` payload that carries the user
    login (compatibility with the stored ``organisation`` field).
    """

    user: dict[str, Any]
    organisation: dict[str, Any]
    membership: dict[str, Any] | None
    membership_verified: bool
    access_notes: str
    eligible_organisations: tuple[OrganisationOption, ...] = ()
    owner_type: str = OWNER_TYPE_ORGANISATION

    @property
    def access_verified(self) -> bool:
        """True when the result is ready to persist as a connection."""
        if self.owner_type == OWNER_TYPE_USER:
            return bool(str(self.organisation.get("login") or "").strip())
        return self.membership_verified


@dataclass(frozen=True, slots=True)
class OrganisationDiscoveryResult:
    """PAT validation plus discovered active organisation memberships."""

    user: dict[str, Any]
    eligible_organisations: tuple[OrganisationOption, ...]
    memberships_by_login: dict[str, dict[str, Any]]


@dataclass(frozen=True, slots=True)
class RepositoryAccessResult:
    """Outcome of repository-scoped permission checks for a PAT."""

    owner: str
    repository: str
    full_name: str
    private: bool
    authenticated_login: str | None
    can_read_metadata: bool
    can_read_contents: bool
    can_read_pull_requests: bool
    can_read_checks: bool
    access_notes: str
    limitations: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RepositoryFileContent:
    """Decoded repository file payload from the GitHub Contents API.

    Used by DORA Discovery Phase 1 for workflow YAML retrieval. Engineering
    events are not persisted — callers hold this in memory only.
    """

    path: str
    name: str
    sha: str | None
    size: int | None
    encoding: str | None
    content_base64: str | None
    decoded_text: str | None
    download_url: str | None
    html_url: str | None
    type: str
    raw: dict[str, Any]


class GitHubClient:
    """Thin async wrapper around the GitHub REST API.

    One ``httpx.AsyncClient`` is owned per ``GitHubClient`` instance (request-scoped
    via FastAPI dependencies). Clients are never shared across PATs/tokens.
    Call ``aclose()`` at the end of the request lifecycle.
    """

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
        self._http: httpx.AsyncClient | None = None
        self._closed = False
        # Request-scoped instrumentation / memo (not shared across users).
        self.http_requests_attempted = 0
        self.http_requests_completed = 0
        self.transient_retries = 0
        self._pr_detail_cache: dict[tuple[str, str, int], dict[str, Any]] = {}
        self._compare_cache: dict[tuple[str, str, str, str], dict[str, Any]] = {}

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

    def _ensure_http(self) -> httpx.AsyncClient:
        if self._closed:
            raise GitHubUnavailableError("GitHub client has been closed.")
        if self._http is None:
            # Connection reuse within this GitHubClient / PAT lifecycle only.
            self._http = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout,
                headers=self._headers(),
            )
        return self._http

    def ensure_http_ready(self) -> None:
        """Eagerly create the shared HTTP session before concurrent awaits."""
        self._ensure_http()

    async def aclose(self) -> None:
        """Close the underlying HTTP client. Safe to call multiple times."""
        self._closed = True
        client = self._http
        self._http = None
        if client is not None:
            await client.aclose()

    async def __aenter__(self) -> GitHubClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        raise_for_status: bool = True,
    ) -> httpx.Response:
        """Perform one GitHub request with bounded retries for transient failures."""
        attempts = self._transient_retries + 1
        last_error: Exception | None = None
        http = self._ensure_http()

        for attempt in range(attempts):
            self.http_requests_attempted += 1
            try:
                response = await http.request(
                    method,
                    path,
                    params=params,
                )
            except httpx.TimeoutException as exc:
                last_error = GitHubTimeoutError()
                if attempt + 1 >= attempts:
                    raise last_error from exc
                self.transient_retries += 1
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
                self.transient_retries += 1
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
                self.transient_retries += 1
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
                self.transient_retries += 1
                await self._backoff(attempt)
                continue

            if raise_for_status:
                self._raise_for_status(response, path=path)
            else:
                self._raise_if_auth_or_rate_limit(response)
            self.http_requests_completed += 1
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
        if response.status_code == 403 and "/actions/" in path:
            raise GitHubPermissionError(
                "GitHub token lacks repository Actions: Read permission required "
                "to retrieve workflow runs for deployment metrics. Grant Actions: Read "
                "on the fine-grained PAT for the connected organisation repositories. "
                "Actions write, Secrets, SSH, and Deployments write are not required."
            )
        if response.status_code == 403 and "/contents/" in path:
            raise GitHubPermissionError(
                "GitHub token lacks repository Contents: Read permission required "
                "to retrieve workflow YAML and other repository files. Grant "
                "Contents: Read on the fine-grained PAT for the target repositories."
            )
        if response.status_code == 403 and "/check-runs" in path:
            raise GitHubPermissionError(
                "GitHub token lacks repository Checks: Read permission required "
                "to retrieve check runs for CI validation evidence. Grant Checks: Read "
                "on the fine-grained PAT for the target repositories. Missing Checks "
                "evidence must not be treated as passing."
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
        if "/actions/workflows/" in path and path.rstrip("/").endswith("/runs"):
            return NotFoundError(
                "Deployment workflow was not found or Actions are not available "
                "for this repository with this token."
            )
        if "/actions/workflows" in path:
            return NotFoundError(
                "GitHub Actions workflows were not found or are not accessible "
                "with this token for this repository."
            )
        if "/actions/" in path:
            return NotFoundError(
                "GitHub Actions resource was not found or is not accessible with this token."
            )
        if "/contents/" in path:
            return NotFoundError(
                "Repository file or directory was not found or is not accessible "
                "with this token."
            )
        if "/git/trees/" in path:
            return NotFoundError(
                "Git tree was not found or is not accessible with this token."
            )
        if "/check-runs" in path:
            return NotFoundError(
                "Check runs were not found or Checks are not accessible with this token."
            )
        if "/compare/" in path:
            return NotFoundError(
                "Commit comparison was not found for the requested base/head SHAs."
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
        """GET /repos/{owner}/{repo}/pulls/{pull_number}.

        Request-local memoization avoids duplicate detail fetches for the same PR
        within a single GitHubClient lifecycle.
        """
        cache_key = (owner.strip(), repo.strip(), int(pull_number))
        cached = self._pr_detail_cache.get(cache_key)
        if cached is not None:
            return cached
        response = await self.request(
            "GET",
            f"/repos/{owner}/{repo}/pulls/{pull_number}",
        )
        payload = response.json()
        if not isinstance(payload, dict):
            raise GitHubAPIError("Unexpected GitHub pull request response.")
        self._pr_detail_cache[cache_key] = payload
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

    async def list_pull_request_commits(
        self,
        owner: str,
        repo: str,
        pull_number: int,
        *,
        page: int = 1,
        per_page: int = 30,
    ) -> tuple[list[dict[str, Any]], bool]:
        """GET /repos/{owner}/{repo}/pulls/{pull_number}/commits — one page."""
        response = await self.request(
            "GET",
            f"/repos/{owner}/{repo}/pulls/{pull_number}/commits",
            params=github_list_params(page=page, per_page=per_page),
        )
        payload = response.json()
        if not isinstance(payload, list):
            raise GitHubAPIError("Unexpected GitHub pull request commits response.")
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

    async def list_workflow_runs(
        self,
        owner: str,
        repo: str,
        workflow_id: str | int,
        *,
        page: int = 1,
        per_page: int = 30,
        branch: str | None = None,
        status: str | None = None,
        created: str | None = None,
        exclude_pull_requests: bool = True,
    ) -> tuple[list[dict[str, Any]], bool]:
        """GET /repos/{owner}/{repo}/actions/workflows/{workflow_id}/runs.

        ``workflow_id`` may be a numeric id or a workflow filename
        (for example ``deploy-frontend.yml``). Returns one page of runs and
        whether Link indicates another page. Requires Actions: Read.
        """
        workflow_ref = str(workflow_id).strip()
        if not workflow_ref:
            raise GitHubValidationError("A workflow id or filename is required.")

        extra: dict[str, Any] = {
            "exclude_pull_requests": "true" if exclude_pull_requests else "false",
        }
        if branch:
            extra["branch"] = branch
        if status:
            extra["status"] = status
        if created:
            extra["created"] = created

        response = await self.request(
            "GET",
            f"/repos/{owner}/{repo}/actions/workflows/{workflow_ref}/runs",
            params=github_list_params(page=page, per_page=per_page, extra=extra),
        )
        payload = response.json()
        if not isinstance(payload, dict):
            raise GitHubAPIError("Unexpected GitHub workflow runs response.")
        runs = payload.get("workflow_runs")
        if not isinstance(runs, list):
            raise GitHubAPIError("Unexpected GitHub workflow runs payload.")
        return runs, has_next_page(response.headers.get("Link"))

    async def list_workflows(
        self,
        owner: str,
        repo: str,
        *,
        page: int = 1,
        per_page: int = 30,
    ) -> tuple[list[dict[str, Any]], bool, int | None]:
        """GET /repos/{owner}/{repo}/actions/workflows — one page of workflows.

        Returns ``(workflows, has_next, total_count)``. ``total_count`` is taken
        from the GitHub payload when present. Callers must bound fan-out across
        pages; this method never walks all pages itself. Requires Actions: Read.

        Does not classify workflows as deployments — discovery Phase 1 only.
        """
        owner_ref = owner.strip()
        repo_ref = repo.strip()
        if not owner_ref or not repo_ref:
            raise GitHubValidationError(
                "Repository owner and name are required to list workflows."
            )

        response = await self.request(
            "GET",
            f"/repos/{owner_ref}/{repo_ref}/actions/workflows",
            params=github_list_params(page=page, per_page=per_page),
        )
        payload = response.json()
        if not isinstance(payload, dict):
            raise GitHubAPIError("Unexpected GitHub workflows response.")
        workflows = payload.get("workflows")
        if not isinstance(workflows, list):
            raise GitHubAPIError("Unexpected GitHub workflows payload.")
        total_raw = payload.get("total_count")
        total_count = int(total_raw) if isinstance(total_raw, int) else None
        return workflows, has_next_page(response.headers.get("Link")), total_count

    async def get_repository_file_content(
        self,
        owner: str,
        repo: str,
        path: str,
        *,
        ref: str | None = None,
    ) -> RepositoryFileContent:
        """GET /repos/{owner}/{repo}/contents/{path} for a single file.

        Decodes base64 file content into ``decoded_text`` when encoding is
        ``base64``. Raises ``GitHubValidationError`` when the path resolves to a
        directory listing (Phase 1 targets workflow YAML files only).
        Requires Contents: Read. Does not persist file contents.
        """
        owner_ref = owner.strip()
        repo_ref = repo.strip()
        file_path = path.strip().lstrip("/")
        if not owner_ref or not repo_ref:
            raise GitHubValidationError(
                "Repository owner and name are required to fetch file contents."
            )
        if not file_path:
            raise GitHubValidationError("A repository file path is required.")

        encoded_path = quote(file_path, safe="/")
        params: dict[str, Any] | None = None
        ref_value = (ref or "").strip()
        if ref_value:
            params = {"ref": ref_value}

        response = await self.request(
            "GET",
            f"/repos/{owner_ref}/{repo_ref}/contents/{encoded_path}",
            params=params,
        )
        payload = response.json()
        if isinstance(payload, list):
            raise GitHubValidationError(
                "Repository path refers to a directory; provide a file path "
                "to retrieve workflow YAML or other file contents."
            )
        if not isinstance(payload, dict):
            raise GitHubAPIError("Unexpected GitHub contents response.")
        if payload.get("type") == "dir":
            raise GitHubValidationError(
                "Repository path refers to a directory; provide a file path "
                "to retrieve workflow YAML or other file contents."
            )

        encoding = payload.get("encoding")
        content_raw = payload.get("content")
        content_base64 = content_raw if isinstance(content_raw, str) else None
        decoded_text: str | None = None
        if (
            isinstance(encoding, str)
            and encoding.lower() == "base64"
            and content_base64
        ):
            try:
                # GitHub may wrap base64 with newlines.
                compact = "".join(content_base64.split())
                decoded_text = base64.b64decode(compact, validate=False).decode(
                    "utf-8",
                    errors="replace",
                )
            except (binascii.Error, ValueError) as exc:
                raise GitHubAPIError(
                    "GitHub file content could not be decoded as base64 text."
                ) from exc

        path_value = payload.get("path")
        name_value = payload.get("name")
        return RepositoryFileContent(
            path=str(path_value) if path_value else file_path,
            name=str(name_value) if name_value else file_path.rsplit("/", 1)[-1],
            sha=str(payload["sha"]) if payload.get("sha") is not None else None,
            size=int(payload["size"]) if isinstance(payload.get("size"), int) else None,
            encoding=str(encoding) if isinstance(encoding, str) else None,
            content_base64=content_base64,
            decoded_text=decoded_text,
            download_url=(
                str(payload["download_url"])
                if payload.get("download_url") is not None
                else None
            ),
            html_url=(
                str(payload["html_url"]) if payload.get("html_url") is not None else None
            ),
            type=str(payload.get("type") or "file"),
            raw=payload,
        )

    async def get_commit(self, owner: str, repo: str, ref: str) -> dict[str, Any]:
        """GET /repos/{owner}/{repo}/commits/{ref} — commit metadata including tree SHA."""
        owner_ref = owner.strip()
        repo_ref = repo.strip()
        commit_ref = str(ref or "").strip()
        if not owner_ref or not repo_ref or not commit_ref:
            raise GitHubValidationError(
                "Owner, repository, and commit ref are required to fetch a commit."
            )
        encoded_ref = quote(commit_ref, safe="")
        response = await self.request(
            "GET",
            f"/repos/{owner_ref}/{repo_ref}/commits/{encoded_ref}",
        )
        payload = response.json()
        if not isinstance(payload, dict):
            raise GitHubAPIError("Unexpected GitHub commit response.")
        return payload

    async def get_git_tree(
        self,
        owner: str,
        repo: str,
        tree_sha: str,
        *,
        recursive: bool = True,
    ) -> dict[str, Any]:
        """GET /repos/{owner}/{repo}/git/trees/{tree_sha}.

        When ``recursive`` is true, GitHub may set ``truncated: true`` for large
        trees — callers must treat that as incomplete inventory, never as full.
        """
        owner_ref = owner.strip()
        repo_ref = repo.strip()
        sha = str(tree_sha or "").strip()
        if not owner_ref or not repo_ref or not sha:
            raise GitHubValidationError(
                "Owner, repository, and tree SHA are required to fetch a git tree."
            )
        params: dict[str, Any] | None = {"recursive": "1"} if recursive else None
        response = await self.request(
            "GET",
            f"/repos/{owner_ref}/{repo_ref}/git/trees/{quote(sha, safe='')}",
            params=params,
        )
        payload = response.json()
        if not isinstance(payload, dict):
            raise GitHubAPIError("Unexpected GitHub git tree response.")
        return payload

    async def get_branch_required_checks(
        self, owner: str, repo: str, branch: str
    ) -> list[str] | None:
        """Required status-check names for ``branch`` from protection and rulesets.

        Reads GET /repos/{owner}/{repo}/branches/{branch} (classic protection)
        and GET /repos/{owner}/{repo}/rules/branches/{branch} (rulesets).
        Returns ``None`` when neither could be read, else the (possibly empty)
        list of required check names.
        """
        names: list[str] = []
        read_any = False
        branch_ref = quote(branch.strip(), safe="")
        try:
            response = await self.request(
                "GET", f"/repos/{owner.strip()}/{repo.strip()}/branches/{branch_ref}"
            )
            payload = response.json()
            read_any = True
            protection = payload.get("protection") if isinstance(payload, dict) else None
            status_checks = (
                protection.get("required_status_checks")
                if isinstance(protection, dict)
                else None
            )
            if isinstance(status_checks, dict):
                names.extend(str(item) for item in status_checks.get("contexts") or [])
                names.extend(
                    str(item.get("context"))
                    for item in status_checks.get("checks") or []
                    if isinstance(item, dict) and item.get("context")
                )
        except _BRANCH_RULE_ERRORS:
            pass
        try:
            response = await self.request(
                "GET", f"/repos/{owner.strip()}/{repo.strip()}/rules/branches/{branch_ref}"
            )
            rules = response.json()
            read_any = True
            for rule in rules if isinstance(rules, list) else []:
                if not isinstance(rule, dict) or rule.get("type") != "required_status_checks":
                    continue
                parameters = rule.get("parameters") or {}
                names.extend(
                    str(item.get("context"))
                    for item in parameters.get("required_status_checks") or []
                    if isinstance(item, dict) and item.get("context")
                )
        except _BRANCH_RULE_ERRORS:
            pass
        if not read_any:
            return None
        return list(dict.fromkeys(name.strip() for name in names if name.strip()))

    async def list_check_runs_for_ref(
        self,
        owner: str,
        repo: str,
        ref: str,
        *,
        page: int = 1,
        per_page: int = 100,
        filter: str = "latest",
    ) -> tuple[list[dict[str, Any]], bool, int | None]:
        """GET /repos/{owner}/{repo}/commits/{ref}/check-runs — one page.

        Returns ``(check_runs, has_next, total_count)``. Requires Checks: Read
        (or equivalent). Does not invent required-check configuration.
        """
        owner_ref = owner.strip()
        repo_ref = repo.strip()
        commit_ref = str(ref or "").strip()
        if not owner_ref or not repo_ref or not commit_ref:
            raise GitHubValidationError(
                "Owner, repository, and commit ref are required to list check runs."
            )
        response = await self.request(
            "GET",
            f"/repos/{owner_ref}/{repo_ref}/commits/{quote(commit_ref, safe='')}/check-runs",
            params=github_list_params(
                page=page,
                per_page=per_page,
                extra={"filter": filter} if filter else None,
            ),
        )
        payload = response.json()
        if not isinstance(payload, dict):
            raise GitHubAPIError("Unexpected GitHub check-runs response.")
        runs = payload.get("check_runs")
        if not isinstance(runs, list):
            raise GitHubAPIError("Unexpected GitHub check-runs payload.")
        total_raw = payload.get("total_count")
        total_count = int(total_raw) if isinstance(total_raw, int) else None
        return runs, has_next_page(response.headers.get("Link")), total_count

    async def compare_commits(
        self,
        owner: str,
        repo: str,
        base: str,
        head: str,
    ) -> dict[str, Any]:
        """GET /repos/{owner}/{repo}/compare/{base}...{head}.

        Returns the comparison payload. GitHub truncates the ``commits`` array
        at 250 entries; callers must check ``total_commits`` / ``ahead_by``.
        Request-local memoization avoids duplicate compares for the same pair.
        """
        base_ref = str(base or "").strip()
        head_ref = str(head or "").strip()
        if not base_ref or not head_ref:
            raise GitHubValidationError(
                "Both base and head commit SHAs are required for comparison."
            )
        cache_key = (owner.strip(), repo.strip(), base_ref, head_ref)
        cached = self._compare_cache.get(cache_key)
        if cached is not None:
            return cached
        response = await self.request(
            "GET",
            f"/repos/{owner}/{repo}/compare/{base_ref}...{head_ref}",
        )
        payload = response.json()
        if not isinstance(payload, dict):
            raise GitHubAPIError("Unexpected GitHub compare response.")
        self._compare_cache[cache_key] = payload
        return payload

    async def list_commit_pull_requests(
        self,
        owner: str,
        repo: str,
        sha: str,
        *,
        page: int = 1,
        per_page: int = 30,
    ) -> tuple[list[dict[str, Any]], bool]:
        """GET /repos/{owner}/{repo}/commits/{sha}/pulls — PRs associated with a commit."""
        commit_sha = str(sha or "").strip()
        if not commit_sha:
            raise GitHubValidationError("A commit SHA is required to list associated pull requests.")
        response = await self.request(
            "GET",
            f"/repos/{owner}/{repo}/commits/{commit_sha}/pulls",
            params=github_list_params(page=page, per_page=per_page),
        )
        payload = response.json()
        if not isinstance(payload, list):
            raise GitHubAPIError("Unexpected GitHub commit pull requests response.")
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
        """Validate the PAT and discover active organisation memberships.

        An empty organisation list is allowed: personal-account PATs may have
        zero organisation memberships. Callers that require an organisation
        must handle emptiness explicitly (see ``validate_organisation_access``).
        """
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
                owner_type=OWNER_TYPE_ORGANISATION,
            )
            eligible.append(option)
            memberships_by_login[option.login.lower()] = membership

        # Stable, deterministic ordering for UI selection.
        eligible.sort(key=lambda item: item.login.lower())
        return OrganisationDiscoveryResult(
            user=user,
            eligible_organisations=tuple(eligible),
            memberships_by_login=memberships_by_login,
        )

    def _personal_account_option(self, user: dict[str, Any]) -> OrganisationOption | None:
        login = str(user.get("login") or "").strip()
        if not login:
            return None
        name = str(user.get("name") or login).strip() or login
        return OrganisationOption(
            login=login,
            name=name,
            role="owner",
            owner_type=OWNER_TYPE_USER,
        )

    def _personal_account_access_result(
        self,
        *,
        user: dict[str, Any],
        eligible_organisations: tuple[OrganisationOption, ...],
    ) -> OrganisationAccessResult:
        option = self._personal_account_option(user)
        if option is None:
            raise GitHubAuthError(
                "GitHub authenticated user identity could not be resolved from this token."
            )
        # Compatibility: store personal login in the organisation payload/fields.
        organisation = {
            "login": option.login,
            "name": option.name or option.login,
            "type": "User",
        }
        notes = (
            f"Personal GitHub account verified for {option.login}. "
            "Organisation membership is not required for personal-account repository owners."
        )
        return OrganisationAccessResult(
            user=user,
            organisation=organisation,
            membership=None,
            membership_verified=False,
            access_notes=notes,
            eligible_organisations=eligible_organisations,
            owner_type=OWNER_TYPE_USER,
        )

    async def validate_organisation_access(
        self,
        org: str | None = None,
        *,
        discovery: OrganisationDiscoveryResult | None = None,
    ) -> OrganisationAccessResult:
        """Validate PAT and resolve organisation or personal-account access."""
        discovered = discovery or await self.discover_eligible_organisations()
        eligible = discovered.eligible_organisations
        user_login = str(discovered.user.get("login") or "").strip()
        personal_option = self._personal_account_option(discovered.user)

        # Explicit selection of the authenticated personal account.
        if org and user_login and org.strip().casefold() == user_login.casefold():
            return self._personal_account_access_result(
                user=discovered.user,
                eligible_organisations=eligible,
            )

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
        elif len(eligible) == 0:
            # No organisation memberships — connect as the personal account.
            if personal_option is None:
                raise GitHubNoEligibleOrganisationError()
            return self._personal_account_access_result(
                user=discovered.user,
                eligible_organisations=eligible,
            )
        else:
            # One or more organisations: auto-pick only when a single organisation
            # is eligible and no distinct personal-account owner is available.
            # Otherwise present selection so personal-account repositories remain
            # connectable even when the PAT also has organisation memberships.
            selection_options = list(eligible)
            if personal_option is not None and not any(
                item.login.casefold() == personal_option.login.casefold()
                for item in selection_options
            ):
                selection_options.append(personal_option)

            if len(selection_options) == 1:
                match = selection_options[0]
            else:
                selection_options.sort(key=lambda item: item.login.lower())
                return OrganisationAccessResult(
                    user=discovered.user,
                    organisation={},
                    membership=None,
                    membership_verified=False,
                    access_notes=(
                        f"Multiple eligible GitHub owners detected ({len(selection_options)}). "
                        "Select one organisation or personal account to complete the connection."
                    ),
                    eligible_organisations=tuple(selection_options),
                    owner_type=OWNER_TYPE_ORGANISATION,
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
            owner_type=OWNER_TYPE_ORGANISATION,
        )

    async def list_authenticated_user_repositories(
        self,
        *,
        page: int = 1,
        per_page: int = 30,
        affiliation: str = "owner,collaborator",
        sort: str = "updated",
        direction: str = "desc",
    ) -> tuple[list[dict[str, Any]], bool]:
        """GET /user/repos — repositories visible to the authenticated account."""
        response = await self.request(
            "GET",
            "/user/repos",
            params=github_list_params(
                page=page,
                per_page=per_page,
                extra={
                    "affiliation": affiliation,
                    "sort": sort,
                    "direction": direction,
                },
            ),
        )
        payload = response.json()
        if not isinstance(payload, list):
            raise GitHubAPIError("Unexpected GitHub user repositories response.")
        return payload, has_next_page(response.headers.get("Link"))

    async def validate_repository_access(
        self, owner: str, repo: str
    ) -> RepositoryAccessResult:
        """Verify repository metadata/contents/PR/Checks access for this PAT.

        Missing Checks permission is recorded as a limitation — never treated as
        successful CI validation.
        """
        owner_login = (owner or "").strip()
        repo_name = (repo or "").strip()
        if not owner_login or not repo_name:
            raise GitHubValidationError("Repository owner and name are required.")

        user: dict[str, Any] | None = None
        try:
            user = await self.get_authenticated_user()
        except GitHubAuthError:
            raise
        except Exception:
            user = None
        authenticated_login = str((user or {}).get("login") or "").strip() or None

        limitations: list[str] = []
        can_meta = False
        can_contents = False
        can_prs = False
        can_checks = False
        private = False
        full_name = f"{owner_login}/{repo_name}"

        try:
            repository = await self.get_repository(owner_login, repo_name)
            can_meta = True
            private = bool(repository.get("private"))
            full_name = str(repository.get("full_name") or full_name)
            default_branch = str(repository.get("default_branch") or "").strip() or None
        except NotFoundError as exc:
            raise NotFoundError(
                f"Repository '{full_name}' was not found or is not accessible with this token."
            ) from exc
        except GitHubPermissionError as exc:
            raise GitHubPermissionError(
                f"This token cannot read repository metadata for '{full_name}'."
            ) from exc

        # Contents: list root of default branch when known.
        try:
            if default_branch:
                await self.request(
                    "GET",
                    f"/repos/{owner_login}/{repo_name}/contents/",
                    params={"ref": default_branch},
                )
            else:
                await self.request("GET", f"/repos/{owner_login}/{repo_name}/contents/")
            can_contents = True
        except (GitHubPermissionError, NotFoundError, GitHubAPIError):
            limitations.append(
                f"Contents: Read is unavailable for '{full_name}'. "
                "Repository file snapshots may be incomplete."
            )

        try:
            await self.request(
                "GET",
                f"/repos/{owner_login}/{repo_name}/pulls",
                params=github_list_params(page=1, per_page=1, extra={"state": "all"}),
            )
            can_prs = True
        except (GitHubPermissionError, NotFoundError, GitHubAPIError):
            limitations.append(
                f"Pull requests are not readable for '{full_name}' with this token."
            )

        try:
            # Probe Checks API; empty results are fine — 403 means missing scope.
            await self.request(
                "GET",
                f"/repos/{owner_login}/{repo_name}/commits/"
                f"{quote((default_branch or 'HEAD'), safe='')}/check-runs",
                params={"per_page": 1},
            )
            can_checks = True
        except (GitHubPermissionError, NotFoundError, GitHubAPIError):
            can_checks = False
            limitations.append(
                "Checks: Read is unavailable. Missing Checks permission must not be "
                "treated as passing CI validation."
            )

        notes = (
            f"Repository access verified for {full_name} "
            f"(metadata={can_meta}, contents={can_contents}, "
            f"pull_requests={can_prs}, checks={can_checks})."
        )
        return RepositoryAccessResult(
            owner=owner_login,
            repository=repo_name,
            full_name=full_name,
            private=private,
            authenticated_login=authenticated_login,
            can_read_metadata=can_meta,
            can_read_contents=can_contents,
            can_read_pull_requests=can_prs,
            can_read_checks=can_checks,
            access_notes=notes,
            limitations=tuple(limitations),
        )
