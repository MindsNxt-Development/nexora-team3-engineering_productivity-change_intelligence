"""Deterministic mock ContinuousIntegrationProvider for Phase 5.5.3 tests.

Does not call live GitHub Checks/Statuses APIs. Missing required-check
configuration is reported explicitly when not provided.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationCheckEvidence,
    ContinuousIntegrationCheckRequirement,
    ContinuousIntegrationCheckStatus,
    ContinuousIntegrationRequirementProvenance,
    ContinuousIntegrationValidationAvailability,
    ContinuousIntegrationValidationResult,
)

FIXTURE_TIME = datetime(2026, 3, 5, 12, 0, tzinfo=UTC)
CI_FIXTURE_REPOSITORY_ID = "github:repository:ci-fixture"
CI_HEAD_SHA = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
CI_STALE_SHA = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

# Scenario PR numbers (additive; do not collide with Phase 1–4 fixtures).
CI_ALL_PASSED_PR = 201
CI_REQUIRED_FAILED_PR = 202
CI_OPTIONAL_FAILED_PR = 203
CI_PENDING_PR = 204
CI_MIXED_STATUSES_PR = 205
CI_NO_REQUIRED_CONFIG_PR = 206
CI_STALE_COMMIT_PR = 207
CI_DUPLICATE_CHECKS_PR = 208
CI_EMPTY_PR = 209


def _check(
    *,
    check_id: str,
    name: str,
    status: ContinuousIntegrationCheckStatus,
    repository_id: str,
    pull_request_number: int,
    commit_sha: str | None,
    expected_commit_sha: str | None,
    requirement: ContinuousIntegrationCheckRequirement,
    provenance: ContinuousIntegrationRequirementProvenance,
    url: str | None = None,
    completed_at: datetime | None = FIXTURE_TIME,
) -> ContinuousIntegrationCheckEvidence:
    return ContinuousIntegrationCheckEvidence(
        check_id=check_id,
        name=name,
        status=status,
        repository_id=repository_id,
        pull_request_number=pull_request_number,
        commit_sha=commit_sha,
        expected_commit_sha=expected_commit_sha,
        started_at=FIXTURE_TIME,
        completed_at=completed_at,
        url=url or f"https://example.invalid/checks/{check_id}",
        external_id=check_id,
        requirement=requirement,
        requirement_provenance=provenance,
        workflow_name="ci",
        explanation=f"{name} → {status.value}",
    )


def normalize_checks(
    checks: list[ContinuousIntegrationCheckEvidence],
) -> tuple[list[ContinuousIntegrationCheckEvidence], int]:
    """Collapse duplicate check names deterministically (latest completed_at wins).

    Tie-break: later input order wins when completed_at is equal or missing.
    """
    by_name: dict[str, ContinuousIntegrationCheckEvidence] = {}
    collapsed = 0
    ordered = sorted(
        enumerate(checks),
        key=lambda pair: (
            pair[1].name,
            pair[1].completed_at or datetime.min.replace(tzinfo=UTC),
            pair[0],
        ),
    )
    for _, item in ordered:
        prior = by_name.get(item.name)
        if prior is not None:
            collapsed += 1
        by_name[item.name] = item
    return sorted(by_name.values(), key=lambda item: (item.name, item.check_id)), collapsed


class MockContinuousIntegrationProvider:
    """Local fixture CI validation provider."""

    def __init__(self) -> None:
        self._by_pr: dict[
            tuple[str, int], ContinuousIntegrationValidationResult
        ] = {}
        self._by_revision: dict[
            tuple[str, str], ContinuousIntegrationValidationResult
        ] = {}
        self._seed()

    def _seed(self) -> None:
        repo = CI_FIXTURE_REPOSITORY_ID
        head = CI_HEAD_SHA
        required_names = ["unit-tests", "lint"]
        configured = ContinuousIntegrationRequirementProvenance.CONFIGURED_LIST

        def req(name: str) -> ContinuousIntegrationCheckRequirement:
            return (
                ContinuousIntegrationCheckRequirement.REQUIRED
                if name in required_names
                else ContinuousIntegrationCheckRequirement.OPTIONAL
            )

        # All passed
        self._put_pr(
            repo,
            CI_ALL_PASSED_PR,
            head,
            required_names,
            [
                _check(
                    check_id="pass-unit",
                    name="unit-tests",
                    status=ContinuousIntegrationCheckStatus.PASSED,
                    repository_id=repo,
                    pull_request_number=CI_ALL_PASSED_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=req("unit-tests"),
                    provenance=configured,
                ),
                _check(
                    check_id="pass-lint",
                    name="lint",
                    status=ContinuousIntegrationCheckStatus.PASSED,
                    repository_id=repo,
                    pull_request_number=CI_ALL_PASSED_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=req("lint"),
                    provenance=configured,
                ),
                _check(
                    check_id="pass-docs",
                    name="docs",
                    status=ContinuousIntegrationCheckStatus.PASSED,
                    repository_id=repo,
                    pull_request_number=CI_ALL_PASSED_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=ContinuousIntegrationCheckRequirement.OPTIONAL,
                    provenance=configured,
                ),
            ],
            configured=True,
        )

        # Required failed
        self._put_pr(
            repo,
            CI_REQUIRED_FAILED_PR,
            head,
            required_names,
            [
                _check(
                    check_id="fail-unit",
                    name="unit-tests",
                    status=ContinuousIntegrationCheckStatus.FAILED,
                    repository_id=repo,
                    pull_request_number=CI_REQUIRED_FAILED_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=req("unit-tests"),
                    provenance=configured,
                ),
                _check(
                    check_id="pass-lint-2",
                    name="lint",
                    status=ContinuousIntegrationCheckStatus.PASSED,
                    repository_id=repo,
                    pull_request_number=CI_REQUIRED_FAILED_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=req("lint"),
                    provenance=configured,
                ),
            ],
            configured=True,
        )

        # Optional failed only
        self._put_pr(
            repo,
            CI_OPTIONAL_FAILED_PR,
            head,
            required_names,
            [
                _check(
                    check_id="pass-unit-2",
                    name="unit-tests",
                    status=ContinuousIntegrationCheckStatus.PASSED,
                    repository_id=repo,
                    pull_request_number=CI_OPTIONAL_FAILED_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=req("unit-tests"),
                    provenance=configured,
                ),
                _check(
                    check_id="pass-lint-3",
                    name="lint",
                    status=ContinuousIntegrationCheckStatus.PASSED,
                    repository_id=repo,
                    pull_request_number=CI_OPTIONAL_FAILED_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=req("lint"),
                    provenance=configured,
                ),
                _check(
                    check_id="fail-docs",
                    name="docs",
                    status=ContinuousIntegrationCheckStatus.FAILED,
                    repository_id=repo,
                    pull_request_number=CI_OPTIONAL_FAILED_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=ContinuousIntegrationCheckRequirement.OPTIONAL,
                    provenance=configured,
                ),
            ],
            configured=True,
        )

        # Pending
        self._put_pr(
            repo,
            CI_PENDING_PR,
            head,
            required_names,
            [
                _check(
                    check_id="pend-unit",
                    name="unit-tests",
                    status=ContinuousIntegrationCheckStatus.PENDING,
                    repository_id=repo,
                    pull_request_number=CI_PENDING_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=req("unit-tests"),
                    provenance=configured,
                    completed_at=None,
                ),
                _check(
                    check_id="pass-lint-4",
                    name="lint",
                    status=ContinuousIntegrationCheckStatus.PASSED,
                    repository_id=repo,
                    pull_request_number=CI_PENDING_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=req("lint"),
                    provenance=configured,
                ),
            ],
            configured=True,
            availability=ContinuousIntegrationValidationAvailability.PARTIAL,
            extra_limitations=["Validation incomplete while required checks are pending"],
        )

        # Mixed statuses including cancelled/skipped/missing
        self._put_pr(
            repo,
            CI_MIXED_STATUSES_PR,
            head,
            required_names + ["security"],
            [
                _check(
                    check_id="mix-unit",
                    name="unit-tests",
                    status=ContinuousIntegrationCheckStatus.PASSED,
                    repository_id=repo,
                    pull_request_number=CI_MIXED_STATUSES_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=req("unit-tests"),
                    provenance=configured,
                ),
                _check(
                    check_id="mix-lint-cancel",
                    name="lint",
                    status=ContinuousIntegrationCheckStatus.CANCELLED,
                    repository_id=repo,
                    pull_request_number=CI_MIXED_STATUSES_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=req("lint"),
                    provenance=configured,
                ),
                _check(
                    check_id="mix-docs-skip",
                    name="docs",
                    status=ContinuousIntegrationCheckStatus.SKIPPED,
                    repository_id=repo,
                    pull_request_number=CI_MIXED_STATUSES_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=ContinuousIntegrationCheckRequirement.OPTIONAL,
                    provenance=configured,
                ),
                _check(
                    check_id="mix-sec-missing",
                    name="security",
                    status=ContinuousIntegrationCheckStatus.MISSING,
                    repository_id=repo,
                    pull_request_number=CI_MIXED_STATUSES_PR,
                    commit_sha=None,
                    expected_commit_sha=head,
                    requirement=ContinuousIntegrationCheckRequirement.REQUIRED,
                    provenance=configured,
                    completed_at=None,
                    url=None,
                ),
            ],
            configured=True,
            availability=ContinuousIntegrationValidationAvailability.PARTIAL,
        )

        # No required-check configuration — observed checks only
        self._put_pr(
            repo,
            CI_NO_REQUIRED_CONFIG_PR,
            head,
            [],
            [
                _check(
                    check_id="obs-unit",
                    name="unit-tests",
                    status=ContinuousIntegrationCheckStatus.PASSED,
                    repository_id=repo,
                    pull_request_number=CI_NO_REQUIRED_CONFIG_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=ContinuousIntegrationCheckRequirement.UNKNOWN,
                    provenance=ContinuousIntegrationRequirementProvenance.NOT_CONFIGURED,
                ),
                _check(
                    check_id="obs-fail",
                    name="integration",
                    status=ContinuousIntegrationCheckStatus.FAILED,
                    repository_id=repo,
                    pull_request_number=CI_NO_REQUIRED_CONFIG_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=ContinuousIntegrationCheckRequirement.UNKNOWN,
                    provenance=ContinuousIntegrationRequirementProvenance.NOT_CONFIGURED,
                ),
            ],
            configured=False,
            extra_limitations=[
                "Required-check configuration is not available; "
                "checks are not classified as required vs optional"
            ],
        )

        # Stale commit evidence
        self._put_pr(
            repo,
            CI_STALE_COMMIT_PR,
            head,
            required_names,
            [
                _check(
                    check_id="stale-unit",
                    name="unit-tests",
                    status=ContinuousIntegrationCheckStatus.PASSED,
                    repository_id=repo,
                    pull_request_number=CI_STALE_COMMIT_PR,
                    commit_sha=CI_STALE_SHA,
                    expected_commit_sha=head,
                    requirement=req("unit-tests"),
                    provenance=configured,
                ),
                _check(
                    check_id="fresh-lint",
                    name="lint",
                    status=ContinuousIntegrationCheckStatus.PASSED,
                    repository_id=repo,
                    pull_request_number=CI_STALE_COMMIT_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=req("lint"),
                    provenance=configured,
                ),
            ],
            configured=True,
            availability=ContinuousIntegrationValidationAvailability.PARTIAL,
            extra_limitations=["One or more checks target a commit other than head"],
        )

        # Duplicates
        self._put_pr(
            repo,
            CI_DUPLICATE_CHECKS_PR,
            head,
            required_names,
            [
                _check(
                    check_id="dup-unit-old",
                    name="unit-tests",
                    status=ContinuousIntegrationCheckStatus.FAILED,
                    repository_id=repo,
                    pull_request_number=CI_DUPLICATE_CHECKS_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=req("unit-tests"),
                    provenance=configured,
                    completed_at=datetime(2026, 3, 5, 11, 0, tzinfo=UTC),
                ),
                _check(
                    check_id="dup-unit-new",
                    name="unit-tests",
                    status=ContinuousIntegrationCheckStatus.PASSED,
                    repository_id=repo,
                    pull_request_number=CI_DUPLICATE_CHECKS_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=req("unit-tests"),
                    provenance=configured,
                    completed_at=datetime(2026, 3, 5, 12, 0, tzinfo=UTC),
                ),
                _check(
                    check_id="dup-lint",
                    name="lint",
                    status=ContinuousIntegrationCheckStatus.PASSED,
                    repository_id=repo,
                    pull_request_number=CI_DUPLICATE_CHECKS_PR,
                    commit_sha=head,
                    expected_commit_sha=head,
                    requirement=req("lint"),
                    provenance=configured,
                ),
            ],
            configured=True,
        )

        # Empty / unavailable for known PR with no checks
        self._by_pr[(repo, CI_EMPTY_PR)] = ContinuousIntegrationValidationResult(
            repository_id=repo,
            pull_request_number=CI_EMPTY_PR,
            head_commit_sha=head,
            availability=ContinuousIntegrationValidationAvailability.UNAVAILABLE,
            checks=[],
            required_checks_configured=True,
            required_check_names=required_names,
            analyzed_at=FIXTURE_TIME,
            limitations=["No CI check evidence returned for this pull request"],
            explanation="CI validation evidence unavailable",
        )

        # Revision lookup mirrors all-passed
        self._by_revision[(repo, head)] = self._by_pr[(repo, CI_ALL_PASSED_PR)]

        # Phase 5.5.6 — mirror fixtures onto impact / PR / historical alias repos.
        for alias_repo in (
            "github:repository:ci-fixture-impact",
            "github:repository:ci-fixture-historical-rich",
            "github:repository:ci-fixture-historical-clean",
            "github:repository:ci-fixture-historical-missing",
            "github:repository:ci-fixture-historical-insufficient",
        ):
            self._mirror_repo(repo, alias_repo)

    def _mirror_repo(self, source_repo: str, target_repo: str) -> None:
        """Copy PR fixtures to another repository_id (rewrite check repo ids)."""
        for (repo_id, pr_number), result in list(self._by_pr.items()):
            if repo_id != source_repo:
                continue
            checks = [
                item.model_copy(update={"repository_id": target_repo})
                for item in result.checks
            ]
            self._by_pr[(target_repo, pr_number)] = result.model_copy(
                update={
                    "repository_id": target_repo,
                    "checks": checks,
                }
            )
        for (repo_id, revision), result in list(self._by_revision.items()):
            if repo_id != source_repo:
                continue
            self._by_revision[(target_repo, revision)] = result.model_copy(
                update={"repository_id": target_repo}
            )

    def _put_pr(
        self,
        repository_id: str,
        pull_request_number: int,
        head: str,
        required_names: list[str],
        checks: list[ContinuousIntegrationCheckEvidence],
        *,
        configured: bool,
        availability: ContinuousIntegrationValidationAvailability = (
            ContinuousIntegrationValidationAvailability.AVAILABLE
        ),
        extra_limitations: list[str] | None = None,
    ) -> None:
        normalized, collapsed = normalize_checks(checks)
        stale = sum(1 for item in normalized if item.stale_relative_to_head)
        limitations = list(extra_limitations or [])
        if not configured:
            limitations.append(
                "Required-check configuration missing — requirement designations unknown"
            )
        if collapsed:
            limitations.append(
                f"Collapsed {collapsed} duplicate check record(s); latest completed_at kept"
            )
        if stale:
            limitations.append(f"{stale} stale check(s) relative to head commit")
        self._by_pr[(repository_id, pull_request_number)] = (
            ContinuousIntegrationValidationResult(
                repository_id=repository_id,
                pull_request_number=pull_request_number,
                head_commit_sha=head,
                availability=availability,
                checks=normalized,
                required_checks_configured=configured,
                required_check_names=list(required_names),
                duplicate_checks_collapsed=collapsed,
                stale_check_count=stale,
                analyzed_at=FIXTURE_TIME,
                limitations=limitations,
                explanation=(
                    f"Mock CI validation for PR #{pull_request_number}: "
                    f"{len(normalized)} check(s)"
                ),
            )
        )

    async def get_validation_for_pull_request(
        self,
        repository_id: str,
        pull_request_number: int,
        *,
        expected_commit_sha: str | None = None,
    ) -> ContinuousIntegrationValidationResult:
        result = self._by_pr.get((repository_id, pull_request_number))
        if result is None:
            return ContinuousIntegrationValidationResult(
                repository_id=repository_id,
                pull_request_number=pull_request_number,
                head_commit_sha=expected_commit_sha,
                availability=ContinuousIntegrationValidationAvailability.UNAVAILABLE,
                checks=[],
                required_checks_configured=False,
                analyzed_at=FIXTURE_TIME,
                limitations=[
                    "No mock CI validation fixture for this repository/PR",
                    "Required-check configuration not available",
                ],
                explanation="CI provider has no evidence for the requested pull request",
            )
        if expected_commit_sha and result.head_commit_sha != expected_commit_sha:
            # Re-stamp expected sha on checks without inventing new outcomes.
            checks = [
                item.model_copy(update={"expected_commit_sha": expected_commit_sha})
                for item in result.checks
            ]
            normalized, collapsed = normalize_checks(checks)
            stale = sum(1 for item in normalized if item.stale_relative_to_head)
            return result.model_copy(
                update={
                    "checks": normalized,
                    "head_commit_sha": expected_commit_sha,
                    "duplicate_checks_collapsed": collapsed,
                    "stale_check_count": stale,
                    "availability": ContinuousIntegrationValidationAvailability.PARTIAL,
                    "limitations": list(
                        dict.fromkeys(
                            [
                                *result.limitations,
                                "Caller expected_commit_sha differs from fixture head",
                            ]
                        )
                    ),
                }
            )
        return result.model_copy(deep=True)

    async def get_validation_for_revision(
        self,
        repository_id: str,
        revision: str,
    ) -> ContinuousIntegrationValidationResult:
        result = self._by_revision.get((repository_id, revision))
        if result is None:
            return ContinuousIntegrationValidationResult(
                repository_id=repository_id,
                head_commit_sha=revision,
                availability=ContinuousIntegrationValidationAvailability.UNAVAILABLE,
                checks=[],
                required_checks_configured=False,
                analyzed_at=FIXTURE_TIME,
                limitations=[
                    "No mock CI validation fixture for this repository/revision",
                    "Required-check configuration not available",
                ],
                explanation="CI provider has no evidence for the requested revision",
            )
        return result.model_copy(deep=True)
