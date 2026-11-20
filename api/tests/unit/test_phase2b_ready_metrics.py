"""Module 2 Phase 2b — cycle-time and first-review primary/fallback tests."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import NotFoundError
from app.dependencies import github_client, settings_dependency
from app.main import app
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.github_integration_service import GitHubIntegrationService

PAT = "github_pat_module2_phase2b_ready_metrics_secret"
ORG = "acme-org"
REPO = "alpha"


def _pr(
    number: int,
    *,
    state: str = "open",
    draft: bool = False,
    created: str | None = "2024-06-01T00:00:00Z",
    merged: str | None = None,
    closed: str | None = None,
    user: str | None = "octocat",
) -> dict:
    return {
        "number": number,
        "title": f"PR {number}",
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


def _detail(number: int, **kwargs) -> dict:
    base = _pr(
        number,
        state="closed",
        merged=kwargs.get("merged", "2024-06-05T12:00:00Z"),
        closed=kwargs.get("closed", "2024-06-05T12:00:00Z"),
        created=kwargs.get("created", "2024-06-01T00:00:00Z"),
        draft=kwargs.get("draft", False),
        user=kwargs.get("user", "octocat"),
    )
    base.update(
        {
            "merged": True,
            "mergeable": None,
            "comments": 0,
            "review_comments": 0,
            "commits": 1,
            "additions": 4,
            "deletions": 1,
            "changed_files": 1,
        }
    )
    return base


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


def _timeline_event(event: str, created_at: str, event_id: int = 1) -> dict:
    return {
        "event": event,
        "created_at": created_at,
        "id": event_id,
        "actor": {"login": "alice"},
    }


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


def _run_analytics(client: TestClient, *, fake_list, fake_get, fake_reviews, fake_timeline):
    with (
        patch.object(GitHubClient, "list_pull_requests", new=AsyncMock(side_effect=fake_list)),
        patch.object(GitHubClient, "get_pull_request", new=AsyncMock(side_effect=fake_get)),
        patch.object(
            GitHubClient, "list_pull_request_reviews", new=AsyncMock(side_effect=fake_reviews)
        ),
        patch.object(
            GitHubClient, "list_issue_timeline", new=AsyncMock(side_effect=fake_timeline)
        ),
    ):
        return client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )


def test_draft_ready_merge_primary_cycle_time(client: TestClient) -> None:
    closed = [
        _pr(
            1,
            state="closed",
            draft=False,
            created="2024-06-01T00:00:00Z",
            merged="2024-06-05T00:00:00Z",
            closed="2024-06-05T00:00:00Z",
        )
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    async def fake_timeline(owner, repo, issue_number, *, page, per_page):
        return ([_timeline_event("ready_for_review", "2024-06-03T00:00:00Z")], False)

    response = _run_analytics(
        client,
        fake_list=fake_list,
        fake_get=lambda o, r, n: _detail(n, merged="2024-06-05T00:00:00Z"),
        fake_reviews=lambda *a, **k: ([], False),
        fake_timeline=fake_timeline,
    )
    body = response.json()
    assert response.status_code == 200
    assert body["cycle_time"]["median_hours"] == 48.0  # Jun3→Jun5
    assert body["cycle_time"]["primary_count"] == 1
    assert body["cycle_time"]["fallback_count"] == 0
    assert body["cycle_time"]["meta"]["basis"] == "ready_for_review"
    row = body["pull_requests"][0]
    assert row["cycle_time_hours"] == 48.0
    assert row["cycle_time_basis"] == "ready_for_review"
    assert row["cycle_time_fallback"] is False


def test_phase1_regression_when_timeline_absent(client: TestClient) -> None:
    closed = [
        _pr(
            2,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-03T00:00:00Z",
            closed="2024-06-03T00:00:00Z",
        )
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    response = _run_analytics(
        client,
        fake_list=fake_list,
        fake_get=lambda o, r, n: _detail(n, merged="2024-06-03T00:00:00Z"),
        fake_reviews=lambda *a, **k: ([], False),
        fake_timeline=lambda *a, **k: ([], False),
    )
    body = response.json()
    assert body["cycle_time"]["median_hours"] == 48.0
    assert body["cycle_time"]["fallback_count"] == 1
    assert body["cycle_time"]["primary_count"] == 0
    assert body["cycle_time"]["meta"]["basis"] == "created_at"
    assert body["cycle_time"]["meta"]["sample_complete"] is True


def test_timeline_failure_uses_fallback_incomplete(client: TestClient) -> None:
    closed = [
        _pr(
            3,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-03T00:00:00Z",
            closed="2024-06-03T00:00:00Z",
        )
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    async def fake_timeline(*_a, **_k):
        raise NotFoundError("timeline missing")

    response = _run_analytics(
        client,
        fake_list=fake_list,
        fake_get=lambda o, r, n: _detail(n, merged="2024-06-03T00:00:00Z"),
        fake_reviews=lambda *a, **k: ([], False),
        fake_timeline=fake_timeline,
    )
    body = response.json()
    assert body["cycle_time"]["median_hours"] == 48.0
    assert body["cycle_time"]["fallback_count"] == 1
    assert body["cycle_time"]["meta"]["sample_complete"] is False
    assert any("fallback" in w.lower() for w in body["warnings"])


def test_first_review_after_ready_primary(client: TestClient) -> None:
    closed = [
        _pr(
            4,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-05T00:00:00Z",
            closed="2024-06-05T00:00:00Z",
        )
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    async def fake_timeline(*_a, **_k):
        return ([_timeline_event("ready_for_review", "2024-06-02T00:00:00Z")], False)

    async def fake_reviews(*_a, **_k):
        return (
            [
                _review(1, submitted="2024-06-01T12:00:00Z", user="early"),  # before ready
                _review(2, submitted="2024-06-02T12:00:00Z", user="late"),
                _review(3, state="PENDING", submitted=None),
                _review(4, submitted="2024-06-02T06:00:00Z", user="octocat"),  # self
            ],
            False,
        )

    response = _run_analytics(
        client,
        fake_list=fake_list,
        fake_get=lambda o, r, n: _detail(n),
        fake_reviews=fake_reviews,
        fake_timeline=fake_timeline,
    )
    body = response.json()
    assert body["time_to_first_review"]["median_hours"] == 12.0
    assert body["time_to_first_review"]["primary_count"] == 1
    assert body["time_to_first_review"]["fallback_count"] == 0
    assert body["time_to_first_review"]["meta"]["excluded_self_reviews"] >= 1
    assert body["time_to_first_review"]["meta"]["excluded_pending_reviews"] >= 1
    row = next(pr for pr in body["pull_requests"] if pr["number"] == 4)
    assert row["time_to_first_review_basis"] == "ready_for_review"
    assert row["first_review_at"].startswith("2024-06-02T12:00:00")


def test_first_review_only_before_ready_excluded(client: TestClient) -> None:
    closed = [
        _pr(
            5,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-05T00:00:00Z",
            closed="2024-06-05T00:00:00Z",
        )
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    async def fake_timeline(*_a, **_k):
        return ([_timeline_event("ready_for_review", "2024-06-03T00:00:00Z")], False)

    async def fake_reviews(*_a, **_k):
        return ([_review(1, submitted="2024-06-02T00:00:00Z", user="early")], False)

    response = _run_analytics(
        client,
        fake_list=fake_list,
        fake_get=lambda o, r, n: _detail(n),
        fake_reviews=fake_reviews,
        fake_timeline=fake_timeline,
    )
    body = response.json()
    assert body["time_to_first_review"]["meta"]["available"] is False
    assert body["time_to_first_review"]["primary_count"] == 0
    assert any("ready-for-review" in w.lower() for w in body["warnings"])


def test_multiple_ready_cycles_and_negative_duration_excluded(client: TestClient) -> None:
    closed = [
        _pr(
            6,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-04T00:00:00Z",
            closed="2024-06-04T00:00:00Z",
        ),
        _pr(
            7,
            state="closed",
            created="2024-06-05T00:00:00Z",
            merged="2024-06-04T00:00:00Z",  # inverted → exclude
            closed="2024-06-04T00:00:00Z",
        ),
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    async def fake_timeline(owner, repo, issue_number, *, page, per_page):
        if issue_number == 6:
            return (
                [
                    _timeline_event("ready_for_review", "2024-06-01T12:00:00Z", 1),
                    _timeline_event("convert_to_draft", "2024-06-02T00:00:00Z", 2),
                    _timeline_event("ready_for_review", "2024-06-03T00:00:00Z", 3),
                ],
                False,
            )
        return ([], False)

    response = _run_analytics(
        client,
        fake_list=fake_list,
        fake_get=lambda o, r, n: _detail(n, merged=closed[0]["merged_at"] if n == 6 else closed[1]["merged_at"], created=closed[0]["created_at"] if n == 6 else closed[1]["created_at"]),
        fake_reviews=lambda *a, **k: ([], False),
        fake_timeline=fake_timeline,
    )
    body = response.json()
    assert body["throughput"]["count"] == 2
    assert body["cycle_time"]["primary_count"] == 1
    assert body["cycle_time"]["median_hours"] == 24.0  # Jun3→Jun4
    assert body["cycle_time"]["meta"]["excluded_missing_data"] >= 1


def test_date_window_half_open_unchanged(client: TestClient) -> None:
    closed = [
        _pr(
            8,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-01T00:00:00Z",
            closed="2024-06-01T00:00:00Z",
        ),
        _pr(
            9,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-08T00:00:00Z",
            closed="2024-06-08T00:00:00Z",
        ),
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    response = _run_analytics(
        client,
        fake_list=fake_list,
        fake_get=lambda o, r, n: _detail(n),
        fake_reviews=lambda *a, **k: ([], False),
        fake_timeline=lambda *a, **k: ([], False),
    )
    body = response.json()
    assert body["throughput"]["count"] == 1
    assert body["pull_requests"][0]["number"] == 8


def test_missing_timestamps_not_zero(client: TestClient) -> None:
    closed = [
        _pr(
            10,
            state="closed",
            created=None,
            merged="2024-06-03T00:00:00Z",
            closed="2024-06-03T00:00:00Z",
        )
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    response = _run_analytics(
        client,
        fake_list=fake_list,
        fake_get=lambda o, r, n: {**_detail(n), "created_at": None},
        fake_reviews=lambda *a, **k: ([], False),
        fake_timeline=lambda *a, **k: ([], False),
    )
    body = response.json()
    assert body["cycle_time"]["median_hours"] is None
    assert body["cycle_time"]["meta"]["available"] is False
    assert body["cycle_time"]["meta"]["excluded_missing_data"] >= 1
