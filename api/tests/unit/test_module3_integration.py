"""Module 3 final integration — full Engineering Metrics response contracts.

Uses mocked GitHub responses (CI-safe). Covers cross-metric sections, nulls vs
genuine zeros, unsupported repos, Actions permission and rate-limit handling.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import GitHubPermissionError, GitHubRateLimitError
from app.dependencies import github_client, settings_dependency
from app.main import app
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.github_integration_service import GitHubIntegrationService

PAT = "github_pat_module3_integration_secret"
ORG = "indiacollab"
FRONTEND = "India-collaboration-frontend"
UNSUPPORTED = "some-other-repo"

REQUIRED_METRIC_KEYS = (
    "deployment_frequency",
    "lead_time_for_changes",
    "production_deployment_failure_rate",
    "deployment_recovery_time",
    "code_churn",
    "file_revisit_rate",
)

METRIC_QUALITY_FIELDS = (
    "available",
    "value",
    "unit",
    "basis",
    "sample_complete",
    "warnings",
    "reason",
)


def _run(
    run_id: int,
    *,
    name: str,
    path: str,
    branch: str,
    sha: str,
    conclusion: str | None = "success",
    created: str = "2024-06-05T10:00:00Z",
    updated: str | None = None,
    completed: str | None = None,
    run_number: int = 1,
) -> dict[str, Any]:
    return {
        "id": run_id,
        "name": name,
        "path": path,
        "head_branch": branch,
        "head_sha": sha,
        "status": "completed",
        "conclusion": conclusion,
        "workflow_id": 100,
        "run_number": run_number,
        "run_attempt": 1,
        "created_at": created,
        "run_started_at": created,
        "updated_at": updated or created,
        "completed_at": completed,
        "html_url": f"https://github.com/{ORG}/{FRONTEND}/actions/runs/{run_id}",
        "event": "push",
    }


def _prod_fe(
    run_id: int,
    *,
    sha: str,
    conclusion: str = "success",
    created: str,
    run_number: int = 1,
) -> dict[str, Any]:
    return _run(
        run_id,
        name="Deploy Frontend (Production)",
        path=".github/workflows/production-frontend.yml",
        branch="main",
        sha=sha,
        conclusion=conclusion,
        created=created,
        run_number=run_number,
    )


def _pr_list_item(number: int, *, merged: str) -> dict[str, Any]:
    return {
        "number": number,
        "title": f"PR {number}",
        "html_url": f"https://github.com/{ORG}/{FRONTEND}/pull/{number}",
        "user": {"login": "alice"},
        "state": "closed",
        "draft": False,
        "merged_at": merged,
        "created_at": merged,
        "updated_at": merged,
        "closed_at": merged,
    }


def _pr_detail(
    number: int,
    *,
    merged: str,
    additions: int | None,
    deletions: int | None,
) -> dict[str, Any]:
    return {
        **_pr_list_item(number, merged=merged),
        "additions": additions,
        "deletions": deletions,
        "changed_files": 1,
        "commits": 1,
        "merge_commit_sha": "a" * 40,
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
        deployments_max_pages_per_workflow=3,
        deployments_github_per_page=30,
        metrics_baseline_lookback_days=90,
        metrics_recovery_lookahead_days=90,
        metrics_max_compares_per_request=20,
        metrics_max_supporting_commits=50,
        metrics_max_commit_pr_lookups=0,
        metrics_churn_max_closed_pages=2,
        metrics_churn_max_prs=20,
        metrics_churn_max_detail_fetches=20,
        metrics_revisit_max_file_prs=10,
        metrics_revisit_max_file_pages_per_pr=1,
    )
    CredentialStore(cfg).save(
        StoredGitHubConnection(
            organisation=ORG,
            personal_access_token=PAT,
            account_login="octocat",
            organisation_name="India Collab",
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


def _metrics_url(repo: str = FRONTEND) -> str:
    return f"/api/v1/analytics/repositories/{ORG}/{repo}/engineering-metrics"


def _wire_churn_empty(mock: AsyncMock) -> None:
    mock.list_pull_requests = AsyncMock(return_value=([], False))
    mock.list_pull_request_files = AsyncMock(return_value=([], False))
    mock.get_pull_request = AsyncMock(return_value={})
    mock.compare_commits = AsyncMock(return_value={"commits": [], "total_commits": 0})
    app.dependency_overrides[github_client] = lambda: mock


def test_full_engineering_metrics_response_sections(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    sha1 = "a" * 40
    sha2 = "b" * 40

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "production-frontend.yml":
            return (
                [
                    _prod_fe(10, sha=sha1, created="2024-06-02T10:00:00Z"),
                    _prod_fe(11, sha=sha2, created="2024-06-05T10:00:00Z"),
                    _prod_fe(
                        12,
                        sha="c" * 40,
                        conclusion="failure",
                        created="2024-06-04T10:00:00Z",
                    ),
                ],
                False,
            )
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(
        return_value={
            "total_commits": 1,
            "commits": [
                {
                    "sha": "d" * 40,
                    "commit": {
                        "message": "feat",
                        "author": {"date": "2024-06-04T12:00:00Z"},
                        "committer": {"date": "2024-06-04T12:00:00Z"},
                    },
                    "parents": [{}],
                }
            ],
        }
    )
    mock.list_pull_requests = AsyncMock(
        return_value=([_pr_list_item(7, merged="2024-06-03T12:00:00Z")], False)
    )
    mock.get_pull_request = AsyncMock(
        return_value=_pr_detail(7, merged="2024-06-03T12:00:00Z", additions=10, deletions=2)
    )
    mock.list_pull_request_files = AsyncMock(
        return_value=([{"filename": "src/app.ts", "status": "modified", "additions": 10, "deletions": 2}], False)
    )
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        _metrics_url(),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    body = response.json()

    for key in REQUIRED_METRIC_KEYS:
        assert key in body, f"missing metric section {key}"
        metric = body[key]
        for field in METRIC_QUALITY_FIELDS:
            assert field in metric, f"{key} missing {field}"

    assert body["configured"] is True
    assert body["event_source"] == "github_actions"
    assert body["deployment_frequency"]["available"] is True
    assert body["deployment_frequency"]["value"] == 2
    assert body["deployment_frequency"]["by_component"]["frontend"] == 2
    assert body["deployment_frequency"]["by_component"]["backend"] == 0

    assert body["production_deployment_failure_rate"]["available"] is True
    assert body["production_deployment_failure_rate"]["metric_kind"] == "operational_proxy"
    assert "not incident" in (
        body["production_deployment_failure_rate"]["dora_disclaimer"] or ""
    ).lower() or any(
        "proxy" in w.lower() for w in body["production_deployment_failure_rate"]["warnings"]
    )
    # 1 failure / (2 success + 1 failure) = 33.3...
    assert body["production_deployment_failure_rate"]["failed_deployments"] == 1
    assert body["production_deployment_failure_rate"]["successful_deployments"] == 2
    assert body["production_deployment_failure_rate"]["completed_deployments"] == 3

    assert body["deployment_recovery_time"]["metric_kind"] == "operational_proxy"
    assert body["code_churn"]["available"] is True
    assert body["code_churn"]["total_churn"] == 12
    assert body["code_churn"]["total_additions"] == 10
    assert body["code_churn"]["total_deletions"] == 2
    assert body["file_revisit_rate"]["revisit_window_days"] == 30
    assert "limits" in body
    assert body["limits"]["github_requests_used"] >= 1
    assert body["limits"]["churn_requests_used"] >= 1


def test_unavailable_metrics_use_null_not_zero(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )

    async def list_runs(owner, repo, workflow_id, **kwargs):
        # Truncate sample so DF/FR become unavailable.
        if workflow_id == "production-frontend.yml":
            return ([_prod_fe(1, sha="a" * 40, created="2024-06-05T10:00:00Z")], True)
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    _wire_churn_empty(mock)
    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)

    response = client.get(
        _metrics_url(),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    body = response.json()
    df = body["deployment_frequency"]
    assert df["sample_complete"] is False
    assert df["available"] is False
    assert df["value"] is None
    assert df["value"] != 0


def test_genuine_zero_df_when_complete(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    mock.list_workflow_runs = AsyncMock(return_value=([], False))
    _wire_churn_empty(mock)
    mock.list_workflow_runs = AsyncMock(return_value=([], False))

    response = client.get(
        _metrics_url(),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["deployment_frequency"]["sample_complete"] is True
    assert body["deployment_frequency"]["available"] is True
    assert body["deployment_frequency"]["value"] == 0
    assert body["code_churn"]["available"] is True
    assert body["code_churn"]["value"] == 0
    assert body["code_churn"]["sample_complete"] is True


def test_date_range_filters_consistently(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "production-frontend.yml":
            return (
                [
                    _prod_fe(1, sha="a" * 40, created="2024-05-31T23:59:59Z"),
                    _prod_fe(2, sha="b" * 40, created="2024-06-01T00:00:00Z"),
                    _prod_fe(3, sha="c" * 40, created="2024-06-07T23:59:59Z"),
                    _prod_fe(4, sha="d" * 40, created="2024-06-08T00:00:00Z"),
                ],
                False,
            )
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    _wire_churn_empty(mock)
    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)

    response = client.get(
        _metrics_url(),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["deployment_frequency"]["value"] == 2
    assert set(body["deployment_frequency"]["deployment_ids"]) == {
        f"{ORG}/{FRONTEND}/actions/2",
        f"{ORG}/{FRONTEND}/actions/3",
    }


def test_unsupported_repository_keeps_churn_available(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 9, "full_name": f"{ORG}/{UNSUPPORTED}", "name": UNSUPPORTED}
    )
    mock.list_workflow_runs = AsyncMock(return_value=([], False))
    mock.list_pull_requests = AsyncMock(return_value=([], False))
    mock.list_pull_request_files = AsyncMock(return_value=([], False))
    mock.get_pull_request = AsyncMock(return_value={})
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        _metrics_url(UNSUPPORTED),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["configured"] is False
    assert body["deployment_frequency"]["available"] is False
    assert body["deployment_frequency"]["value"] is None
    assert body["lead_time_for_changes"]["value"] is None
    assert body["production_deployment_failure_rate"]["value"] is None
    assert body["deployment_recovery_time"]["value"] is None
    # Churn/revisit still compute for accessible repos.
    assert "code_churn" in body
    assert "file_revisit_rate" in body
    assert body["code_churn"]["available"] is True
    assert body["code_churn"]["value"] == 0


def test_actions_permission_error_propagates(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    mock.list_workflow_runs = AsyncMock(
        side_effect=GitHubPermissionError(
            "GitHub token lacks repository Actions: Read permission required "
            "to retrieve workflow runs for deployment metrics."
        )
    )
    _wire_churn_empty(mock)
    mock.list_workflow_runs = AsyncMock(
        side_effect=GitHubPermissionError(
            "GitHub token lacks repository Actions: Read permission required "
            "to retrieve workflow runs for deployment metrics."
        )
    )

    response = client.get(
        _metrics_url(),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 403
    body = response.json()
    assert body["code"] == "github_permission_error"
    assert "Actions: Read" in body["message"]


def test_rate_limit_error_propagates(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    mock.list_workflow_runs = AsyncMock(
        side_effect=GitHubRateLimitError(
            "GitHub API rate limit exceeded. Retry after approximately 30 seconds.",
            retry_after=30,
        )
    )
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        _metrics_url(),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 429
    body = response.json()
    assert body["code"] == "github_rate_limit"


def test_request_bounds_reported_on_limits(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    mock.list_workflow_runs = AsyncMock(return_value=([], False))
    mock.list_pull_requests = AsyncMock(return_value=([], False))
    mock.list_pull_request_files = AsyncMock(return_value=([], False))
    mock.get_pull_request = AsyncMock(return_value={})
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        _metrics_url(),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    limits = response.json()["limits"]
    assert limits["baseline_lookback_days"] == 90
    assert limits["recovery_lookahead_days"] == 90
    assert limits["revisit_window_days"] == 30
    assert limits["churn_max_prs"] == 20
    assert limits["max_compares_per_request"] == 20
    assert isinstance(limits["github_requests_used"], int)
    assert limits["github_requests_used"] >= 1


def test_partial_churn_warnings_propagate(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    mock.list_workflow_runs = AsyncMock(return_value=([], False))
    mock.list_pull_requests = AsyncMock(
        return_value=([_pr_list_item(3, merged="2024-06-03T12:00:00Z")], False)
    )
    mock.get_pull_request = AsyncMock(
        return_value=_pr_detail(3, merged="2024-06-03T12:00:00Z", additions=None, deletions=None)
    )
    mock.list_pull_request_files = AsyncMock(return_value=([], False))
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        _metrics_url(),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    churn = response.json()["code_churn"]
    assert churn["available"] is False
    assert churn["value"] is None
    assert churn["sample_complete"] is False
    assert churn["missing_size_pr_count"] == 1
    assert any("missing" in w.lower() for w in churn["warnings"])


def test_module1_health_and_github_status_intact(client: TestClient) -> None:
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    status = client.get("/api/v1/integrations/github/status")
    assert status.status_code == 200
    assert status.json()["connected"] is True
    assert status.json()["organisation"] == ORG


def test_module2_pr_workflow_route_still_registered(client: TestClient) -> None:
    """Module 2 contract surface remains present (mocked empty PR list)."""
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    mock.list_pull_requests = AsyncMock(return_value=([], False))
    app.dependency_overrides[github_client] = lambda: mock
    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/pr-workflow",
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    body = response.json()
    assert "metrics" in body or "pull_requests" in body or "range_from" in body
