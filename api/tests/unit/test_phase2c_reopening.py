"""Module 2 Phase 2c — reopening analytics API integration tests."""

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

PAT = "github_pat_module2_phase2c_reopening_secret"
ORG = "acme-org"
REPO = "alpha"


def _pr(
    number: int,
    *,
    state: str = "closed",
    draft: bool = False,
    created: str | None = "2024-06-01T00:00:00Z",
    merged: str | None = "2024-06-05T00:00:00Z",
    closed: str | None = "2024-06-05T00:00:00Z",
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


def _get(client: TestClient, *, fake_list, fake_timeline, fake_reviews=None):
    with (
        patch.object(GitHubClient, "list_pull_requests", new=AsyncMock(side_effect=fake_list)),
        patch.object(GitHubClient, "get_pull_request", new=AsyncMock(side_effect=lambda o, r, n: _detail(n))),
        patch.object(
            GitHubClient,
            "list_pull_request_reviews",
            new=AsyncMock(side_effect=fake_reviews or (lambda *a, **k: ([], False))),
        ),
        patch.object(GitHubClient, "list_issue_timeline", new=AsyncMock(side_effect=fake_timeline)),
    ):
        return client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )


def test_no_reopen_complete_timeline(client: TestClient) -> None:
    closed = [_pr(1)]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    response = _get(
        client,
        fake_list=fake_list,
        fake_timeline=lambda *a, **k: ([], False),
    )
    body = response.json()
    assert body["reopen_summary"]["prs_reopened"] == 0
    assert body["reopen_summary"]["total_reopen_events"] == 0
    assert body["reopen_summary"]["sample_size"] == 1
    assert body["reopen_summary"]["sample_complete"] is True
    row = body["pull_requests"][0]
    assert row["reopening_data_available"] is True
    assert row["reopen_count"] == 0
    assert row["reopened_at_least_once"] is False
    # Phase 2b regression: empty timeline still created_at fallback.
    assert body["cycle_time"]["fallback_count"] == 1
    assert body["cycle_time"]["primary_count"] == 0


def test_one_and_multiple_reopens_across_prs(client: TestClient) -> None:
    closed = [_pr(1), _pr(2, merged="2024-06-06T00:00:00Z", closed="2024-06-06T00:00:00Z")]
    # Current state closed/merged even though historically reopened.
    closed[0]["state"] = "closed"

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    async def fake_timeline(owner, repo, issue_number, *, page, per_page):
        if issue_number == 1:
            return ([_timeline_event("reopened", "2024-06-02T00:00:00Z", 1)], False)
        return (
            [
                _timeline_event("reopened", "2024-06-02T00:00:00Z", 10),
                _timeline_event("reopened", "2024-06-03T00:00:00Z", 11),
                _timeline_event("review_requested", "2024-06-03T12:00:00Z", 12),
            ],
            False,
        )

    response = _get(client, fake_list=fake_list, fake_timeline=fake_timeline)
    body = response.json()
    assert body["reopen_summary"]["prs_reopened"] == 2
    assert body["reopen_summary"]["total_reopen_events"] == 3
    assert body["reopen_summary"]["sample_size"] == 2
    by_number = {pr["number"]: pr for pr in body["pull_requests"]}
    assert by_number[1]["reopen_count"] == 1
    assert by_number[2]["reopen_count"] == 2
    assert by_number[1]["state"] == "closed"  # current state from PR payload
    assert by_number[1]["reopened_at_least_once"] is True


def test_timeline_failure_not_counted_as_zero(client: TestClient) -> None:
    closed = [_pr(3), _pr(4, merged="2024-06-06T00:00:00Z", closed="2024-06-06T00:00:00Z")]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    async def fake_timeline(owner, repo, issue_number, *, page, per_page):
        if issue_number == 3:
            raise NotFoundError("timeline missing")
        return ([_timeline_event("reopened", "2024-06-02T00:00:00Z", 1)], False)

    response = _get(client, fake_list=fake_list, fake_timeline=fake_timeline)
    body = response.json()
    assert body["reopen_summary"]["prs_reopened"] == 1
    assert body["reopen_summary"]["total_reopen_events"] == 1
    assert body["reopen_summary"]["sample_size"] == 1
    assert body["reopen_summary"]["excluded_unavailable"] == 1
    assert body["reopen_summary"]["sample_complete"] is False
    by_number = {pr["number"]: pr for pr in body["pull_requests"]}
    assert by_number[3]["reopening_data_available"] is False
    assert by_number[3]["reopen_count"] is None
    assert by_number[3]["reopened_at_least_once"] is None
    assert by_number[4]["reopen_count"] == 1
    assert any("unavailable" in w.lower() for w in body["warnings"])


def test_timeline_pages_capped_unavailable(client: TestClient) -> None:
    closed = [_pr(5)]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    async def fake_timeline(owner, repo, issue_number, *, page, per_page):
        # Always has next → pages capped; include a reopen that must NOT count.
        return ([_timeline_event("reopened", "2024-06-02T00:00:00Z", page)], True)

    response = _get(client, fake_list=fake_list, fake_timeline=fake_timeline)
    body = response.json()
    assert body["timeline_enrichment"]["pages_capped"] == 1
    assert body["reopen_summary"]["sample_size"] == 0
    assert body["reopen_summary"]["prs_reopened"] == 0
    assert body["reopen_summary"]["available"] is False
    row = body["pull_requests"][0]
    assert row["reopening_data_available"] is False
    assert row["reopen_count"] is None
    # Phase 2b still applies created_at fallback for incomplete timeline.
    assert body["cycle_time"]["fallback_count"] == 1
    assert body["cycle_time"]["meta"]["sample_complete"] is False
