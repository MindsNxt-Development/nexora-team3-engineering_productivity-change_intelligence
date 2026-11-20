"""Module 2 Phase 2e — cross-feature consistency and completeness checks."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.dependencies import github_client, settings_dependency
from app.main import app
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.github_integration_service import GitHubIntegrationService

PAT = "github_pat_module2_phase2e_consistency_secret"
ORG = "acme-org"
REPO = "alpha"


def _pr(number: int, *, merged: str = "2024-06-03T00:00:00Z") -> dict:
    return {
        "number": number,
        "title": f"PR {number}",
        "body": "body",
        "state": "closed",
        "draft": False,
        "user": {"login": "octocat", "avatar_url": "https://avatars.githubusercontent.com/u/1"},
        "created_at": "2024-06-01T00:00:00Z",
        "updated_at": "2024-06-01T00:00:00Z",
        "closed_at": merged,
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


def test_primary_fallback_reconciles_with_supporting_rows(client: TestClient) -> None:
    closed = [
        _pr(1, merged="2024-06-03T00:00:00Z"),
        _pr(2, merged="2024-06-04T00:00:00Z"),
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    async def fake_timeline(owner, repo, issue_number, *, page, per_page):
        if issue_number == 1:
            return (
                [
                    {
                        "event": "ready_for_review",
                        "created_at": "2024-06-02T00:00:00Z",
                        "id": 1,
                        "actor": {"login": "alice"},
                    }
                ],
                False,
            )
        return ([], False)

    with (
        patch.object(GitHubClient, "list_pull_requests", new=AsyncMock(side_effect=fake_list)),
        patch.object(GitHubClient, "get_pull_request", new=AsyncMock(side_effect=lambda o, r, n: _detail(n))),
        patch.object(
            GitHubClient, "list_pull_request_reviews", new=AsyncMock(return_value=([], False))
        ),
        patch.object(GitHubClient, "list_issue_timeline", new=AsyncMock(side_effect=fake_timeline)),
    ):
        response = client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )

    body = response.json()
    assert PAT not in response.text
    cycle = body["cycle_time"]
    assert cycle["primary_count"] + cycle["fallback_count"] == cycle["meta"]["sample_size"]
    rows = [pr for pr in body["pull_requests"] if pr.get("cycle_time_hours") is not None]
    primary_rows = sum(1 for pr in rows if pr.get("cycle_time_basis") == "ready_for_review")
    fallback_rows = sum(1 for pr in rows if pr.get("cycle_time_basis") == "created_at")
    assert primary_rows == cycle["primary_count"]
    assert fallback_rows == cycle["fallback_count"]
    assert body["reopen_summary"]["sample_complete"] is True
    assert body["reopen_summary"]["prs_reopened"] == 0
    assert body["review_request_wait"]["fallback_count"] == 0
    assert body["review_request_wait"]["meta"]["basis"] == "review_requested"
    # Empty timeline success is complete for timeline-dependent metrics.
    assert body["review_request_wait"]["meta"]["sample_complete"] is True
    assert body["throughput"]["count"] == 2
    assert body["limits"]["max_timeline_prs"] == 10
    assert body["limits"]["max_timeline_pages"] == 2
