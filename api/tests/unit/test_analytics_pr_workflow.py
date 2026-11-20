"""Module 2 Phase 1 — live PR workflow analytics tests."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import GitHubRateLimitError
from app.dependencies import github_client, settings_dependency
from app.main import app
from app.services.analytics_service import (
    hours_between,
    median_or_none,
    resolve_date_range,
)
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.github_integration_service import GitHubIntegrationService

PAT = "github_pat_module2_phase1_analytics_secret"
ORG = "acme-org"
REPO = "alpha"


def _pr(
    number: int,
    *,
    state: str = "open",
    draft: bool = False,
    created: str | None = "2024-06-01T10:00:00Z",
    merged: str | None = None,
    closed: str | None = None,
    user: str | None = "octocat",
    title: str | None = None,
) -> dict:
    payload = {
        "number": number,
        "title": title or f"PR {number}",
        "body": "body",
        "state": state,
        "draft": draft,
        "user": {"login": user, "avatar_url": "https://avatars.githubusercontent.com/u/1"}
        if user
        else None,
        "created_at": created,
        "updated_at": created,
        "closed_at": closed,
        "merged_at": merged,
        "html_url": f"https://github.com/{ORG}/{REPO}/pull/{number}",
        "base": {"ref": "main", "sha": "b" * 40},
        "head": {"ref": f"feature/{number}", "sha": "a" * 40},
    }
    return payload


def _detail(number: int, *, additions: int | None = 10, deletions: int | None = 2, files: int | None = 3) -> dict:
    payload = _pr(number, state="closed", merged="2024-06-05T12:00:00Z", closed="2024-06-05T12:00:00Z")
    payload.update(
        {
            "merged": True,
            "mergeable": None,
            "comments": 1,
            "review_comments": 0,
            "commits": 2,
            "additions": additions,
            "deletions": deletions,
            "changed_files": files,
        }
    )
    return payload


def _review(
    review_id: int,
    *,
    state: str = "APPROVED",
    submitted: str | None = "2024-06-02T12:00:00Z",
    user: str | None = "reviewer",
) -> dict:
    return {
        "id": review_id,
        "user": {"login": user, "avatar_url": "https://avatars.githubusercontent.com/u/2"}
        if user
        else None,
        "state": state,
        "body": "ok",
        "submitted_at": submitted,
        "commit_id": "a" * 40,
        "html_url": f"https://github.com/{ORG}/{REPO}/pull/1#pullrequestreview-{review_id}",
    }


def _empty_timeline(*_args, **_kwargs):
    return [], False


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    key = Fernet.generate_key().decode()
    path = tmp_path / "github_connection.enc"
    cfg = Settings(
        credentials_encryption_key=key,
        credentials_file_path=str(path),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        github_api_timeout_seconds=5.0,
        github_api_transient_retries=0,
        analytics_max_open_prs=10,
        analytics_max_closed_prs=10,
        analytics_max_closed_pages=1,
        analytics_max_detail_fetches=10,
        analytics_max_review_fetches=10,
        analytics_max_timeline_prs=10,
        analytics_max_timeline_pages=2,
    )
    CredentialStore(cfg).save(
        StoredGitHubConnection(
            organisation=ORG,
            personal_access_token=PAT,
            account_login="octocat",
            organisation_name="Acme",
            membership_verified=True,
        )
    )
    return cfg


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app.dependency_overrides[settings_dependency] = lambda: settings
    app.dependency_overrides[github_client] = (
        lambda: GitHubIntegrationService(settings).build_client()
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_resolve_date_range_and_helpers() -> None:
    start, end = resolve_date_range("2024-06-01", "2024-06-08T00:00:00Z")
    assert start == datetime(2024, 6, 1, tzinfo=timezone.utc)
    assert end == datetime(2024, 6, 8, tzinfo=timezone.utc)
    assert median_or_none([1.0, 3.0, 2.0]) == 2.0
    assert (
        hours_between(
            datetime(2024, 6, 1, 10, tzinfo=timezone.utc),
            datetime(2024, 6, 1, 12, tzinfo=timezone.utc),
        )
        == 2.0
    )


def test_short_cycle_durations_preserve_precision() -> None:
    created = datetime(2026, 11, 6, 14, 59, 22, tzinfo=timezone.utc)
    merged = datetime(2026, 11, 6, 15, 0, 2, tzinfo=timezone.utc)
    hours = hours_between(created, merged)
    assert abs(hours - (40 / 3600)) < 1e-12
    assert hours != 0.0
    # Median over unrounded short durations stays sub-hour (not rounded to 0).
    median = median_or_none([hours, 0.003333, hours])
    assert median is not None
    assert abs(median - hours) < 1e-12
    assert median < 0.05


def test_negative_duration_not_used_as_zero() -> None:
    # inverted timestamps produce a negative value; callers must exclude it.
    value = hours_between(
        datetime(2024, 6, 2, tzinfo=timezone.utc),
        datetime(2024, 6, 1, tzinfo=timezone.utc),
    )
    assert value < 0


def test_pr_workflow_metrics_happy_path(client: TestClient) -> None:
    open_prs = [
        _pr(1, draft=True, created="2024-06-07T00:00:00Z"),
        _pr(2, draft=False, created="2024-06-06T00:00:00Z"),
    ]
    closed_prs = [
        _pr(
            3,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-03T00:00:00Z",
            closed="2024-06-03T00:00:00Z",
        ),
        _pr(
            4,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged=None,
            closed="2024-06-04T00:00:00Z",
        ),
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        if state == "open":
            return open_prs, False
        return closed_prs, False

    async def fake_get(owner, repo, number):
        if number == 3:
            return _detail(3, additions=8, deletions=2, files=2)
        if number == 1:
            return {**_pr(1, draft=True), "merged": False, "additions": None, "deletions": None, "changed_files": None, "comments": 0, "review_comments": 0, "commits": 1, "mergeable": None}
        return {**_pr(number), "merged": False, "additions": 1, "deletions": 1, "changed_files": 1, "comments": 0, "review_comments": 0, "commits": 1, "mergeable": None}

    async def fake_reviews(owner, repo, number, *, page, per_page):
        if number == 3:
            return (
                [
                    _review(10, state="COMMENTED", submitted="2024-06-01T12:00:00Z", user="reviewer"),
                    _review(11, state="APPROVED", submitted="2024-06-02T00:00:00Z", user="reviewer"),
                    _review(12, state="PENDING", submitted=None, user="reviewer"),
                    _review(13, state="APPROVED", submitted="2024-06-01T13:00:00Z", user="octocat"),
                ],
                False,
            )
        if number == 2:
            return ([_review(20, state="CHANGES_REQUESTED", submitted="2024-06-06T12:00:00Z")], False)
        return ([], False)

    with (
        patch.object(GitHubClient, "list_pull_requests", new=AsyncMock(side_effect=fake_list)),
        patch.object(GitHubClient, "get_pull_request", new=AsyncMock(side_effect=fake_get)),
        patch.object(
            GitHubClient, "list_pull_request_reviews", new=AsyncMock(side_effect=fake_reviews)
        ),
        patch.object(
            GitHubClient, "list_issue_timeline", new=AsyncMock(side_effect=_empty_timeline)
        ),
    ):
        response = client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )

    assert response.status_code == 200
    body = response.json()
    assert body["owner"] == ORG
    assert body["repo"] == REPO
    assert body["data_freshness"] == "live_github"
    assert PAT not in response.text

    assert body["throughput"]["count"] == 1
    assert body["throughput"]["meta"]["basis"] == "merged_at"

    # Empty timeline + non-draft → Phase 1 created_at fallback (Phase 2b).
    assert body["cycle_time"]["meta"]["basis"] == "created_at"
    assert body["cycle_time"]["meta"]["available"] is True
    assert body["cycle_time"]["median_hours"] == 48.0
    assert body["cycle_time"]["mean_hours"] == 48.0
    assert body["cycle_time"]["primary_count"] == 0
    assert body["cycle_time"]["fallback_count"] == 1

    assert body["open_pr_age"]["open_count"] == 2
    assert body["open_pr_age"]["draft_count"] == 1
    assert body["open_pr_age"]["ready_count"] == 1
    assert body["open_pr_age"]["meta"]["basis"] == "created_at"
    assert body["open_pr_age"]["median_age_hours"] is not None

    assert body["time_to_first_review"]["meta"]["basis"] == "created_at"
    assert body["time_to_first_review"]["meta"]["available"] is True
    assert body["time_to_first_review"]["fallback_count"] >= 1
    # PR3 first qualifying non-self review at 12:00 on Jun 1 → 12 hours from created midnight
    assert body["time_to_first_review"]["meta"]["excluded_self_reviews"] >= 1
    assert body["time_to_first_review"]["meta"]["excluded_pending_reviews"] >= 1

    assert body["review_activity"]["submitted_review_count"] >= 1
    assert body["review_activity"]["approved_review_count"] >= 1
    assert body["pr_size"]["average_lines_touched"] is not None
    assert any(pr["number"] == 3 for pr in body["pull_requests"])
    assert body["limits"]["github_requests_used"] >= 3
    # Phase 2a diagnostics present; Phase 1 formulas unchanged above.
    assert body["timeline_enrichment"]["enabled"] is True
    assert body["timeline_enrichment"]["prs_attempted"] == 3
    assert body["timeline_enrichment"]["prs_succeeded"] == 3
    assert body["timeline_enrichment"]["prs_failed"] == 0
    assert body["limits"]["max_timeline_prs"] == 10


def test_missing_timestamps_exclude_not_zero(client: TestClient) -> None:
    closed = [
        _pr(5, state="closed", created=None, merged="2024-06-03T00:00:00Z", closed="2024-06-03T00:00:00Z"),
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        if state == "open":
            return ([_pr(9, created=None)], False)
        return closed, False

    with (
        patch.object(GitHubClient, "list_pull_requests", new=AsyncMock(side_effect=fake_list)),
        patch.object(GitHubClient, "get_pull_request", new=AsyncMock(return_value=_detail(5))),
        patch.object(
            GitHubClient, "list_pull_request_reviews", new=AsyncMock(return_value=([], False))
        ),
        patch.object(
            GitHubClient, "list_issue_timeline", new=AsyncMock(side_effect=_empty_timeline)
        ),
    ):
        response = client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )

    body = response.json()
    assert body["cycle_time"]["meta"]["available"] is False
    assert body["cycle_time"]["median_hours"] is None
    assert body["cycle_time"]["meta"]["excluded_missing_data"] >= 1
    assert body["open_pr_age"]["meta"]["excluded_missing_data"] >= 1
    assert body["open_pr_age"]["median_age_hours"] is None


def test_merged_window_is_half_open(client: TestClient) -> None:
    closed = [
        _pr(
            1,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-01T00:00:00Z",
            closed="2024-06-01T00:00:00Z",
        ),
        _pr(
            2,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-08T00:00:00Z",
            closed="2024-06-08T00:00:00Z",
        ),
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    with (
        patch.object(GitHubClient, "list_pull_requests", new=AsyncMock(side_effect=fake_list)),
        patch.object(GitHubClient, "get_pull_request", new=AsyncMock(side_effect=lambda o, r, n: _detail(n))),
        patch.object(
            GitHubClient, "list_pull_request_reviews", new=AsyncMock(return_value=([], False))
        ),
        patch.object(
            GitHubClient, "list_issue_timeline", new=AsyncMock(side_effect=_empty_timeline)
        ),
    ):
        response = client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )

    body = response.json()
    assert body["throughput"]["count"] == 1
    assert body["pull_requests"][0]["number"] == 1


def test_missing_size_fields_remain_null(client: TestClient) -> None:
    closed = [
        _pr(
            7,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-02T00:00:00Z",
            closed="2024-06-02T00:00:00Z",
        )
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    detail = _detail(7, additions=None, deletions=None, files=None)

    with (
        patch.object(GitHubClient, "list_pull_requests", new=AsyncMock(side_effect=fake_list)),
        patch.object(GitHubClient, "get_pull_request", new=AsyncMock(return_value=detail)),
        patch.object(
            GitHubClient, "list_pull_request_reviews", new=AsyncMock(return_value=([], False))
        ),
        patch.object(
            GitHubClient, "list_issue_timeline", new=AsyncMock(side_effect=_empty_timeline)
        ),
    ):
        response = client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )

    body = response.json()
    assert body["pr_size"]["average_lines_touched"] is None
    assert body["pr_size"]["meta"]["size_unknown"] >= 1
    row = body["pull_requests"][0]
    assert row["additions"] is None
    assert row["lines_touched"] is None


def test_empty_repository(client: TestClient) -> None:
    with (
        patch.object(
            GitHubClient, "list_pull_requests", new=AsyncMock(return_value=([], False))
        ),
        patch.object(GitHubClient, "get_pull_request", new=AsyncMock()),
        patch.object(GitHubClient, "list_pull_request_reviews", new=AsyncMock()),
        patch.object(GitHubClient, "list_issue_timeline", new=AsyncMock()),
    ):
        response = client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )
    assert response.status_code == 200
    body = response.json()
    assert body["throughput"]["count"] == 0
    assert body["cycle_time"]["meta"]["available"] is False
    assert body["open_pr_age"]["open_count"] == 0
    assert body["pull_requests"] == []
    assert body["limits"]["github_requests_used"] == 2  # open + closed list only
    assert body["timeline_enrichment"]["prs_attempted"] == 0
    assert body["timeline_enrichment"]["timeline_requests_used"] == 0


def test_invalid_date_range(client: TestClient) -> None:
    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
        "?from=2024-06-10&to=2024-06-01"
    )
    assert response.status_code == 422
    assert response.json()["code"] == "github_validation_error"


def test_truncated_marks_sample_incomplete(client: TestClient, settings: Settings) -> None:
    # Force closed list truncation by returning has_next=True.
    closed = [
        _pr(
            i,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-02T00:00:00Z",
            closed="2024-06-02T00:00:00Z",
        )
        for i in range(1, settings.analytics_max_closed_prs + 1)
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        if state == "open":
            return ([], False)
        return closed, True

    with (
        patch.object(GitHubClient, "list_pull_requests", new=AsyncMock(side_effect=fake_list)),
        patch.object(GitHubClient, "get_pull_request", new=AsyncMock(side_effect=lambda o, r, n: _detail(n))),
        patch.object(
            GitHubClient, "list_pull_request_reviews", new=AsyncMock(return_value=([], False))
        ),
        patch.object(
            GitHubClient, "list_issue_timeline", new=AsyncMock(side_effect=_empty_timeline)
        ),
    ):
        response = client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )

    body = response.json()
    assert body["limits"]["truncated"] is True
    assert body["throughput"]["meta"]["sample_complete"] is False
    assert body["cycle_time"]["meta"]["sample_complete"] is False
    assert any("incomplete" in w.lower() or "capped" in w.lower() for w in body["warnings"])


def test_rate_limit_surfaces(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_pull_requests",
        new=AsyncMock(side_effect=GitHubRateLimitError(retry_after=30)),
    ):
        response = client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )
    assert response.status_code == 429
    assert response.json()["code"] == "github_rate_limit"


def test_disconnected_github(tmp_path: Path) -> None:
    cfg = Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "missing.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
    )
    app.dependency_overrides[settings_dependency] = lambda: cfg
    app.dependency_overrides[github_client] = (
        lambda: GitHubIntegrationService(cfg).build_client()
    )
    response = TestClient(app).get(
        f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
    )
    app.dependency_overrides.clear()
    assert response.status_code == 400
    assert response.json()["code"] == "github_not_connected"
