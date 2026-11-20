"""Module 2 Phase 2d — review-request wait API integration tests."""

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

PAT = "github_pat_module2_phase2d_review_wait_secret"
ORG = "acme-org"
REPO = "alpha"


def _pr(
    number: int,
    *,
    state: str = "closed",
    created: str = "2024-06-01T00:00:00Z",
    merged: str = "2024-06-05T00:00:00Z",
    closed: str = "2024-06-05T00:00:00Z",
    user: str = "octocat",
) -> dict:
    return {
        "number": number,
        "title": f"PR {number}",
        "body": "body",
        "state": state,
        "draft": False,
        "user": {"login": user, "avatar_url": "https://avatars.githubusercontent.com/u/1"},
        "created_at": created,
        "updated_at": created,
        "closed_at": closed,
        "merged_at": merged,
        "html_url": f"https://github.com/{ORG}/{REPO}/pull/{number}",
        "base": {"ref": "main", "sha": "b" * 40},
        "head": {"ref": f"feature/{number}", "sha": "a" * 40},
    }


def _detail(number: int) -> dict:
    payload = _pr(number)
    payload.update(
        {
            "merged": True,
            "mergeable": None,
            "comments": 0,
            "review_comments": 0,
            "commits": 1,
            "additions": 2,
            "deletions": 1,
            "changed_files": 1,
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


def _timeline_event(event: str, created_at: str, *, event_id: int = 1, reviewer: str | None = None, team: dict | None = None) -> dict:
    payload: dict = {
        "event": event,
        "created_at": created_at,
        "id": event_id,
        "actor": {"login": "alice"},
    }
    if reviewer is not None:
        payload["requested_reviewer"] = {"login": reviewer}
    if team is not None:
        payload["requested_team"] = team
    return payload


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


def _get(client: TestClient, *, fake_list, fake_timeline, fake_reviews):
    with (
        patch.object(GitHubClient, "list_pull_requests", new=AsyncMock(side_effect=fake_list)),
        patch.object(GitHubClient, "get_pull_request", new=AsyncMock(side_effect=lambda o, r, n: _detail(n))),
        patch.object(
            GitHubClient, "list_pull_request_reviews", new=AsyncMock(side_effect=fake_reviews)
        ),
        patch.object(GitHubClient, "list_issue_timeline", new=AsyncMock(side_effect=fake_timeline)),
    ):
        return client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )


def test_matched_review_request_wait_happy_path(client: TestClient) -> None:
    closed = [_pr(1)]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    async def fake_timeline(*_a, **_k):
        return (
            [_timeline_event("review_requested", "2024-06-01T10:00:00Z", reviewer="dana")],
            False,
        )

    async def fake_reviews(*_a, **_k):
        return (
            [
                _review(1, state="PENDING", submitted=None, user="dana"),
                _review(2, submitted="2024-06-01T12:00:00Z", user="octocat"),  # self
                _review(3, submitted="2024-06-01T14:00:00Z", user="dana"),
            ],
            False,
        )

    response = _get(
        client, fake_list=fake_list, fake_timeline=fake_timeline, fake_reviews=fake_reviews
    )
    body = response.json()
    assert response.status_code == 200
    wait = body["review_request_wait"]
    assert wait["meta"]["basis"] == "review_requested"
    assert wait["meta"]["available"] is True
    assert wait["median_hours"] == 4.0
    assert wait["matched_request_count"] == 1
    assert wait["fallback_count"] == 0
    assert wait["primary_count"] == 1
    assert body["time_to_first_review"]["meta"]["excluded_self_reviews"] >= 1
    assert body["time_to_first_review"]["meta"]["excluded_pending_reviews"] >= 1
    # Phase 2b/2c unchanged presence
    assert body["cycle_time"]["fallback_count"] == 1
    assert body["reopen_summary"]["sample_size"] == 1
    row = body["pull_requests"][0]
    assert row["review_request_data_available"] is True
    assert row["review_request_wait_median_hours"] == 4.0
    assert row["matched_review_request_count"] == 1


def test_team_only_and_cancelled_unavailable_or_excluded(client: TestClient) -> None:
    closed = [_pr(2), _pr(3, merged="2024-06-06T00:00:00Z", closed="2024-06-06T00:00:00Z")]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    async def fake_timeline(owner, repo, issue_number, *, page, per_page):
        if issue_number == 2:
            return (
                [
                    _timeline_event(
                        "review_requested",
                        "2024-06-01T10:00:00Z",
                        team={"slug": "platform", "name": "Platform"},
                    )
                ],
                False,
            )
        return (
            [
                _timeline_event("review_requested", "2024-06-01T10:00:00Z", reviewer="erin", event_id=1),
                _timeline_event("review_request_removed", "2024-06-01T11:00:00Z", reviewer="erin", event_id=2),
            ],
            False,
        )

    async def fake_reviews(owner, repo, number, *, page, per_page):
        if number == 2:
            return ([_review(10, submitted="2024-06-01T12:00:00Z", user="erin")], False)
        return ([_review(11, submitted="2024-06-01T12:00:00Z", user="erin")], False)

    response = _get(
        client, fake_list=fake_list, fake_timeline=fake_timeline, fake_reviews=fake_reviews
    )
    body = response.json()
    wait = body["review_request_wait"]
    assert wait["meta"]["available"] is False
    assert wait["median_hours"] is None
    assert wait["matched_request_count"] == 0
    assert wait["cancelled_request_excluded_count"] >= 1


def test_timeline_failure_marks_incomplete(client: TestClient) -> None:
    closed = [_pr(4)]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    async def fake_timeline(*_a, **_k):
        raise NotFoundError("timeline missing")

    async def fake_reviews(*_a, **_k):
        return ([_review(1, submitted="2024-06-01T12:00:00Z", user="dana")], False)

    response = _get(
        client, fake_list=fake_list, fake_timeline=fake_timeline, fake_reviews=fake_reviews
    )
    body = response.json()
    wait = body["review_request_wait"]
    assert wait["meta"]["available"] is False
    assert wait["meta"]["sample_complete"] is False
    assert body["pull_requests"][0]["review_request_data_available"] is False
    assert body["pull_requests"][0]["matched_review_request_count"] is None
    # Phase 2c reopen also unavailable for failed timeline
    assert body["reopen_summary"]["excluded_unavailable"] == 1
