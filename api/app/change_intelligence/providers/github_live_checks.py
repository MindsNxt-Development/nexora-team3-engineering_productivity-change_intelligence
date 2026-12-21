"""Live GitHub Checks adapter implementing ``ContinuousIntegrationProvider``.

Maps check-run status/conclusion into Module 10 / risk CI evidence. Missing
permissions or empty evidence are reported as unavailable/partial — never as
passing. Required-check configuration is not invented (branch protection is
out of scope for Phase 4).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from app.change_intelligence.providers.github_live_mapping import (
    parse_datetime,
    parse_repository_ref,
)
from app.change_intelligence.providers.mock_continuous_integration import normalize_checks
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationCheckEvidence,
    ContinuousIntegrationCheckRequirement,
    ContinuousIntegrationCheckStatus,
    ContinuousIntegrationRequirementProvenance,
    ContinuousIntegrationValidationAvailability,
    ContinuousIntegrationValidationResult,
)
from app.clients.github_client import GitHubClient
from app.core.exceptions import (
    GitHubAPIError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubTimeoutError,
    GitHubUnavailableError,
    GitHubValidationError,
    NotFoundError,
)

logger = logging.getLogger(__name__)


class LiveContinuousIntegrationProvider:
    """GitHub Checks → ContinuousIntegrationProvider."""

    def __init__(
        self,
        client: GitHubClient,
        *,
        max_list_pages: int = 10,
        per_page: int = 100,
        required_checks: list[str] | tuple[str, ...] = (),
    ) -> None:
        if max_list_pages < 1:
            raise ValueError("max_list_pages must be >= 1")
        self._client = client
        self._required_checks = tuple(
            dict.fromkeys(name.strip() for name in required_checks if name.strip())
        )
        self._max_list_pages = max_list_pages
        self._per_page = min(100, max(1, int(per_page)))

    async def get_validation_for_pull_request(
        self,
        repository_id: str,
        pull_request_number: int,
        *,
        expected_commit_sha: str | None = None,
    ) -> ContinuousIntegrationValidationResult:
        head_sha = (expected_commit_sha or "").strip() or None
        base_branch: str | None = None
        try:
            owner, repo = parse_repository_ref(repository_id)
            pr = await self._client.get_pull_request(
                owner, repo, int(pull_request_number)
            )
            head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
            base = pr.get("base") if isinstance(pr.get("base"), dict) else {}
            base_branch = str(base.get("ref") or "").strip() or None
            if head_sha is None:
                head_sha = str(head.get("sha") or "").strip() or None
        except Exception as exc:
            if head_sha is None:
                # Without an expected head SHA we refuse to invent one from the PR
                # number alone when the pull request cannot be loaded.
                return self._unavailable(
                    repository_id=repository_id,
                    pull_request_number=pull_request_number,
                    head_commit_sha=None,
                    message=(
                        "Unable to resolve pull request head SHA for Checks lookup: "
                        f"{exc}"
                    ),
                    limitations=[
                        "Pull request head SHA unavailable",
                        "Missing CI evidence must not be treated as passing",
                        "Required-check configuration not available",
                    ],
                )

        result = await self.get_validation_for_revision(repository_id, head_sha)
        checks = [
            item.model_copy(
                update={
                    "pull_request_number": int(pull_request_number),
                    "expected_commit_sha": head_sha,
                }
            )
            for item in result.checks
        ]
        normalized, collapsed = normalize_checks(checks)
        stale = sum(1 for item in normalized if item.stale_relative_to_head)
        availability = result.availability
        limitations = list(result.limitations)
        if stale:
            availability = ContinuousIntegrationValidationAvailability.PARTIAL
            limitations.append("One or more checks target a different commit SHA")
        updated = result.model_copy(
            update={
                "pull_request_number": int(pull_request_number),
                "head_commit_sha": head_sha,
                "checks": normalized,
                "duplicate_checks_collapsed": max(
                    result.duplicate_checks_collapsed, collapsed
                ),
                "stale_check_count": stale,
                "availability": availability,
                "limitations": list(dict.fromkeys(limitations)),
            }
        )
        if updated.availability == ContinuousIntegrationValidationAvailability.UNAVAILABLE:
            return updated
        names, provenance, note = await self._required_check_policy(
            repository_id, base_branch, normalized
        )
        return apply_required_check_policy(
            updated, names=names, provenance=provenance, note=note
        )

    async def _required_check_policy(
        self,
        repository_id: str,
        base_branch: str | None,
        checks: list[ContinuousIntegrationCheckEvidence],
    ) -> tuple[list[str], ContinuousIntegrationRequirementProvenance, str]:
        """Configured list, else base-branch protection, else every reported check."""
        if self._required_checks:
            return (
                list(self._required_checks),
                ContinuousIntegrationRequirementProvenance.CONFIGURED_LIST,
                "Required checks from REQUIRED_CHECKS configuration: "
                + ", ".join(self._required_checks),
            )
        if base_branch:
            try:
                owner, repo = parse_repository_ref(repository_id)
                protected = await self._client.get_branch_required_checks(
                    owner, repo, base_branch
                )
            except Exception as exc:  # pragma: no cover - defensive
                logger.info("branch protection lookup failed: %s", exc)
                protected = None
            if protected:
                return (
                    protected,
                    ContinuousIntegrationRequirementProvenance.BRANCH_PROTECTION,
                    f"Required checks from {base_branch} branch protection: "
                    + ", ".join(protected),
                )
        reported = list(dict.fromkeys(item.name for item in checks))
        return (
            reported,
            ContinuousIntegrationRequirementProvenance.ALL_REPORTED,
            ALL_REPORTED_NOTE,
        )

    async def get_validation_for_revision(
        self,
        repository_id: str,
        revision: str,
    ) -> ContinuousIntegrationValidationResult:
        analyzed_at = datetime.now(UTC)
        try:
            owner, repo = parse_repository_ref(repository_id)
        except ValueError as exc:
            return self._unavailable(
                repository_id=repository_id,
                pull_request_number=None,
                head_commit_sha=revision,
                message=str(exc),
                limitations=[
                    "repository_id is not a resolvable owner/repo identity",
                    "Missing CI evidence must not be treated as passing",
                ],
                analyzed_at=analyzed_at,
            )

        ref = str(revision or "").strip()
        if not ref:
            return self._unavailable(
                repository_id=repository_id,
                pull_request_number=None,
                head_commit_sha=None,
                message="Revision SHA is required for Checks lookup",
                limitations=["Missing CI evidence must not be treated as passing"],
                analyzed_at=analyzed_at,
            )

        try:
            payloads = await self._paginate_check_runs(owner, repo, ref)
        except NotFoundError as exc:
            return self._unavailable(
                repository_id=repository_id,
                pull_request_number=None,
                head_commit_sha=ref,
                message=str(exc),
                limitations=[
                    "Check runs not found for revision",
                    "Missing CI evidence must not be treated as passing",
                    "Required-check configuration not available",
                ],
                analyzed_at=analyzed_at,
            )
        except GitHubPermissionError as exc:
            return self._unavailable(
                repository_id=repository_id,
                pull_request_number=None,
                head_commit_sha=ref,
                message=str(exc),
                limitations=[
                    "Checks: Read permission denied — CI evidence unavailable",
                    "Missing CI evidence must not be treated as passing",
                    "Required-check configuration not available",
                ],
                analyzed_at=analyzed_at,
            )
        except (
            GitHubRateLimitError,
            GitHubTimeoutError,
            GitHubUnavailableError,
            GitHubAPIError,
            GitHubValidationError,
        ) as exc:
            return self._unavailable(
                repository_id=repository_id,
                pull_request_number=None,
                head_commit_sha=ref,
                message=str(exc),
                limitations=[
                    "GitHub Checks API error",
                    "Missing CI evidence must not be treated as passing",
                    "Required-check configuration not available",
                ],
                analyzed_at=analyzed_at,
            )

        checks = [
            map_check_run(
                item,
                repository_id=repository_id,
                expected_commit_sha=ref,
            )
            for item in payloads
            if isinstance(item, dict)
        ]
        normalized, collapsed = normalize_checks(checks)
        stale = sum(1 for item in normalized if item.stale_relative_to_head)
        limitations = [
            "Required-check configuration not fetched (branch protection out of scope)",
            "Missing required-check configuration must not be treated as all-clear",
            "Live GitHub Checks evidence only — Statuses API not merged in Phase 4",
        ]
        if not normalized:
            return ContinuousIntegrationValidationResult(
                repository_id=repository_id,
                head_commit_sha=ref,
                availability=ContinuousIntegrationValidationAvailability.PARTIAL,
                checks=[],
                required_checks_configured=False,
                required_check_names=[],
                duplicate_checks_collapsed=0,
                stale_check_count=0,
                analyzed_at=analyzed_at,
                limitations=[
                    *limitations,
                    "No check runs returned for this revision",
                    "Empty check list is not proof that validation passed",
                ],
                explanation=(
                    "GitHub Checks returned no check runs for the revision; "
                    "evidence is incomplete and must not be treated as passing."
                ),
            )

        availability = ContinuousIntegrationValidationAvailability.AVAILABLE
        if stale or collapsed:
            availability = ContinuousIntegrationValidationAvailability.PARTIAL
            if stale:
                limitations.append("One or more checks target a different commit SHA")

        return ContinuousIntegrationValidationResult(
            repository_id=repository_id,
            head_commit_sha=ref,
            availability=availability,
            checks=normalized,
            required_checks_configured=False,
            required_check_names=[],
            duplicate_checks_collapsed=collapsed,
            stale_check_count=stale,
            analyzed_at=analyzed_at,
            limitations=list(dict.fromkeys(limitations)),
            explanation=(
                f"Live GitHub Checks for {ref[:12]}…: {len(normalized)} check(s); "
                "required-check policy not configured in this adapter."
            ),
        )

    async def _paginate_check_runs(
        self, owner: str, repo: str, ref: str
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page = 1
        while page <= self._max_list_pages:
            batch, has_next, _total = await self._client.list_check_runs_for_ref(
                owner,
                repo,
                ref,
                page=page,
                per_page=self._per_page,
                filter="latest",
            )
            items.extend(batch)
            if not batch or not has_next:
                break
            page += 1
        else:
            logger.warning(
                "Stopped check-run pagination after %s pages for %s/%s@%s",
                self._max_list_pages,
                owner,
                repo,
                ref,
            )
        return items

    @staticmethod
    def _unavailable(
        *,
        repository_id: str,
        pull_request_number: int | None,
        head_commit_sha: str | None,
        message: str,
        limitations: list[str],
        analyzed_at: datetime | None = None,
    ) -> ContinuousIntegrationValidationResult:
        return ContinuousIntegrationValidationResult(
            repository_id=repository_id,
            pull_request_number=pull_request_number,
            head_commit_sha=head_commit_sha,
            availability=ContinuousIntegrationValidationAvailability.UNAVAILABLE,
            checks=[],
            required_checks_configured=False,
            required_check_names=[],
            analyzed_at=analyzed_at or datetime.now(UTC),
            limitations=list(dict.fromkeys(limitations)),
            explanation=message,
        )


def map_check_run(
    payload: dict[str, Any],
    *,
    repository_id: str,
    expected_commit_sha: str | None,
    pull_request_number: int | None = None,
) -> ContinuousIntegrationCheckEvidence:
    """Normalize one GitHub check-run payload into CI evidence."""
    check_id = str(payload.get("id") or payload.get("external_id") or "").strip()
    name = str(payload.get("name") or "").strip() or f"check:{check_id or 'unknown'}"
    if not check_id:
        check_id = f"github:check:{name}"
    else:
        check_id = f"github:check_run:{check_id}"

    status = normalize_check_status(
        status=str(payload.get("status") or ""),
        conclusion=payload.get("conclusion"),
    )
    head_sha = str(payload.get("head_sha") or "").strip() or None
    app = payload.get("app") if isinstance(payload.get("app"), dict) else {}
    workflow_name = str(app.get("name") or "").strip() or None
    html_url = str(payload.get("html_url") or "").strip() or None
    external_id = (
        str(payload.get("external_id")).strip()
        if payload.get("external_id") is not None
        else None
    )

    return ContinuousIntegrationCheckEvidence(
        check_id=check_id,
        name=name,
        status=status,
        repository_id=repository_id,
        pull_request_number=pull_request_number,
        commit_sha=head_sha,
        expected_commit_sha=expected_commit_sha,
        started_at=parse_datetime(payload.get("started_at")),
        completed_at=parse_datetime(payload.get("completed_at")),
        url=html_url,
        external_id=external_id,
        requirement=ContinuousIntegrationCheckRequirement.UNKNOWN,
        requirement_provenance=ContinuousIntegrationRequirementProvenance.NOT_CONFIGURED,
        workflow_name=workflow_name,
        explanation=f"{name} → {status.value} (GitHub Checks)",
        limitations=[
            "Requirement (required/optional) unknown without branch protection data",
        ],
    )


def normalize_check_status(
    *, status: str, conclusion: Any
) -> ContinuousIntegrationCheckStatus:
    """Map GitHub check-run status + conclusion to CI evidence status.

    Incomplete runs stay ``pending``. Unknown conclusions become ``missing`` —
    never ``passed``.
    """
    normalized_status = (status or "").strip().lower()
    if normalized_status in {"queued", "in_progress", "waiting", "requested", "pending"}:
        return ContinuousIntegrationCheckStatus.PENDING

    conclusion_text = (
        str(conclusion).strip().lower() if conclusion is not None else ""
    )
    if not conclusion_text or conclusion_text in {"null", "none"}:
        if normalized_status == "completed":
            return ContinuousIntegrationCheckStatus.MISSING
        return ContinuousIntegrationCheckStatus.PENDING

    if conclusion_text in {"success"}:
        return ContinuousIntegrationCheckStatus.PASSED
    if conclusion_text in {"failure", "timed_out", "startup_failure"}:
        return ContinuousIntegrationCheckStatus.FAILED
    if conclusion_text in {"cancelled", "canceled", "stale", "neutral"}:
        return ContinuousIntegrationCheckStatus.CANCELLED
    if conclusion_text in {"skipped"}:
        return ContinuousIntegrationCheckStatus.SKIPPED
    if conclusion_text in {"action_required"}:
        return ContinuousIntegrationCheckStatus.PENDING
    return ContinuousIntegrationCheckStatus.MISSING


ALL_REPORTED_NOTE = (
    "No required-check configuration or branch protection was found; "
    "all reported checks are treated as required."
)
_NOT_CONFIGURED_NOTES = frozenset(
    {
        "Required-check configuration not fetched (branch protection out of scope)",
        "Missing required-check configuration must not be treated as all-clear",
    }
)
_CHECK_UNKNOWN_NOTE = "Requirement (required/optional) unknown without branch protection data"


def parse_required_checks(value: str | None) -> list[str]:
    return list(dict.fromkeys(item.strip() for item in (value or "").split(",") if item.strip()))


def apply_required_check_policy(
    result: ContinuousIntegrationValidationResult,
    *,
    names: list[str],
    provenance: ContinuousIntegrationRequirementProvenance,
    note: str,
) -> ContinuousIntegrationValidationResult:
    """Mark each check required or optional by ``names`` and record where they came from."""
    required = set(names)
    checks = [
        item.model_copy(
            update={
                "requirement": (
                    ContinuousIntegrationCheckRequirement.REQUIRED
                    if item.name in required
                    else ContinuousIntegrationCheckRequirement.OPTIONAL
                ),
                "requirement_provenance": provenance,
                "limitations": [
                    entry for entry in item.limitations if entry != _CHECK_UNKNOWN_NOTE
                ],
            }
        )
        for item in result.checks
    ]
    limitations = [
        entry for entry in result.limitations if entry not in _NOT_CONFIGURED_NOTES
    ]
    limitations.append(note)
    return result.model_copy(
        update={
            "checks": checks,
            "required_checks_configured": True,
            "required_check_names": list(names),
            "limitations": list(dict.fromkeys(limitations)),
        }
    )


def create_live_continuous_integration_provider(
    client: GitHubClient,
    *,
    max_list_pages: int = 10,
    per_page: int = 100,
    required_checks: list[str] | tuple[str, ...] = (),
) -> LiveContinuousIntegrationProvider:
    return LiveContinuousIntegrationProvider(
        client,
        max_list_pages=max_list_pages,
        per_page=per_page,
        required_checks=required_checks,
    )
