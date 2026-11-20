"""Module 3 Phase 3b — Production Deployment Frequency and Lead Time tests."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.dependencies import github_client, settings_dependency
from app.main import app
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.github_integration_service import GitHubIntegrationService

PAT = "github_pat_module3_phase3b_dora_secret"
ORG = "indiacollab"
FRONTEND = "India-collaboration-frontend"
BACKEND = "india-collaboration-backend"


def _run(
    run_id: int,
    *,
    name: str,
    path: str,
    branch: str,
    sha: str,
    status: str = "completed",
    conclusion: str | None = "success",
    created: str = "2024-06-05T10:00:00Z",
    updated: str | None = "2024-06-05T10:15:00Z",
    started: str | None = "2024-06-05T10:01:00Z",
    run_number: int = 1,
    run_attempt: int = 1,
    workflow_id: int = 100,
) -> dict[str, Any]:
    return {
        "id": run_id,
        "name": name,
        "path": path,
        "head_branch": branch,
        "head_sha": sha,
        "status": status,
        "conclusion": conclusion,
        "workflow_id": workflow_id,
        "run_number": run_number,
        "run_attempt": run_attempt,
        "created_at": created,
        "run_started_at": started,
        "updated_at": updated,
        "html_url": f"https://github.com/{ORG}/repo/actions/runs/{run_id}",
        "event": "push",
    }


def _commit(
    sha: str,
    *,
    authored: str,
    message: str = "change",
    parents: list[str] | None = None,
) -> dict[str, Any]:
    parent_list = [{"sha": p} for p in (parents or ["0" * 40])]
    return {
        "sha": sha,
        "commit": {
            "message": message,
            "author": {"date": authored, "name": "dev"},
            "committer": {"date": authored, "name": "dev"},
        },
        "parents": parent_list,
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
        metrics_max_compares_per_request=20,
        metrics_max_supporting_commits=50,
        metrics_max_commit_pr_lookups=5,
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


def _mock_repo(mock: AsyncMock, owner: str, repo: str) -> None:
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{owner}/{repo}", "name": repo}
    )


def _wire(mock: AsyncMock) -> None:
    # Phase 3d churn/revisit collection — empty by default so deploy metrics stay focused.
    mock.list_pull_requests = AsyncMock(return_value=([], False))
    mock.list_pull_request_files = AsyncMock(return_value=([], False))
    mock.get_pull_request = AsyncMock(return_value={})
    app.dependency_overrides[github_client] = lambda: mock


def _metrics_url(repo: str) -> str:
    return f"/api/v1/analytics/repositories/{ORG}/{repo}/engineering-metrics"


# --- Deployment Frequency ---


def test_df_successful_production_frontend(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    sha = "a" * 40

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "production-frontend.yml":
            return (
                [
                    _run(
                        1,
                        name="Deploy Frontend (Production)",
                        path=".github/workflows/production-frontend.yml",
                        branch="main",
                        sha=sha,
                    )
                ],
                False,
            )
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(return_value={"commits": [], "total_commits": 0})
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    df = response.json()["deployment_frequency"]
    assert df["available"] is True
    assert df["value"] == 1
    assert df["by_component"]["frontend"] == 1
    assert df["by_component"]["backend"] == 0
    assert df["sample_complete"] is True


def test_df_successful_production_backend(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, BACKEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "production-backend.yml":
            return (
                [
                    _run(
                        2,
                        name="Deploy Backend (Production)",
                        path=".github/workflows/production-backend.yml",
                        branch="main",
                        sha="b" * 40,
                    )
                ],
                False,
            )
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(return_value={"commits": [], "total_commits": 0})
    _wire(mock)

    response = client.get(
        _metrics_url(BACKEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    df = response.json()["deployment_frequency"]
    assert df["value"] == 1
    assert df["by_component"]["backend"] == 1
    assert df["by_component"]["frontend"] == 0


def test_df_development_excluded(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "deploy-frontend.yml":
            return (
                [
                    _run(
                        3,
                        name="Deploy Frontend (dev)",
                        path=".github/workflows/deploy-frontend.yml",
                        branch="ICP-dev",
                        sha="c" * 40,
                    )
                ],
                False,
            )
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    df = response.json()["deployment_frequency"]
    assert df["available"] is True
    assert df["value"] == 0
    assert df["by_component"]["total"] == 0


def test_df_failed_and_cancelled_excluded(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    4,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="d" * 40,
                    conclusion="failure",
                ),
                _run(
                    5,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="e" * 40,
                    conclusion="cancelled",
                    created="2024-06-05T11:00:00Z",
                    updated="2024-06-05T11:05:00Z",
                ),
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    assert response.json()["deployment_frequency"]["value"] == 0


def test_df_ci_never_requested(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, BACKEND)
    requested: list[str] = []

    async def list_runs(owner, repo, workflow_id, **kwargs):
        requested.append(str(workflow_id))
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    _wire(mock)

    response = client.get(
        _metrics_url(BACKEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    assert "ci.yml" not in requested


def test_df_same_sha_two_runs_counted_twice(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    sha = "f" * 40

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    10,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha=sha,
                    created="2024-06-05T10:00:00Z",
                    updated="2024-06-05T10:15:00Z",
                    run_number=1,
                ),
                _run(
                    11,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha=sha,
                    created="2024-06-06T10:00:00Z",
                    updated="2024-06-06T10:15:00Z",
                    run_number=2,
                ),
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(return_value={"commits": [], "total_commits": 0})
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    assert response.json()["deployment_frequency"]["value"] == 2


def test_df_rerun_attempt_not_double_counted(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    # Same run_id appearing twice (should de-dupe).
    payload = _run(
        12,
        name="Deploy Frontend (Production)",
        path=".github/workflows/production-frontend.yml",
        branch="main",
        sha="1" * 40,
        run_attempt=2,
    )

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return ([payload, dict(payload)], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(return_value={"commits": [], "total_commits": 0})
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    assert response.json()["deployment_frequency"]["value"] == 1


def test_df_utc_boundaries(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        assert "created" in kwargs
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    20,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="2" * 40,
                    created="2024-05-31T23:00:00Z",
                    updated="2024-05-31T23:30:00Z",
                ),
                _run(
                    21,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="3" * 40,
                    created="2024-06-07T23:00:00Z",
                    updated="2024-06-07T23:30:00Z",
                ),
                _run(
                    22,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="4" * 40,
                    created="2024-06-08T00:00:00Z",
                    updated="2024-06-08T00:30:00Z",
                ),
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(return_value={"commits": [], "total_commits": 0})
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    df = response.json()["deployment_frequency"]
    assert df["value"] == 1
    assert df["deployment_ids"] == [f"{ORG}/{FRONTEND}/actions/21"]


def test_df_genuine_zero_complete(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(return_value=([], False))
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    df = response.json()["deployment_frequency"]
    assert df["available"] is True
    assert df["value"] == 0
    assert df["sample_complete"] is True


def test_df_unavailable_when_incomplete(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        page = kwargs["page"]
        if page == 1:
            return (
                [
                    _run(
                        30 + i,
                        name="Deploy Frontend (Production)",
                        path=".github/workflows/production-frontend.yml",
                        branch="main",
                        sha=f"{i:040d}",
                        created=f"2024-06-05T{10 + i:02d}:00:00Z",
                        updated=f"2024-06-05T{10 + i:02d}:10:00Z",
                        run_number=i,
                    )
                    for i in range(3)
                ],
                True,
            )
        if page == 2:
            return (
                [
                    _run(
                        40,
                        name="Deploy Frontend (Production)",
                        path=".github/workflows/production-frontend.yml",
                        branch="main",
                        sha="5" * 40,
                        created="2024-06-06T10:00:00Z",
                        updated="2024-06-06T10:10:00Z",
                    )
                ],
                True,
            )
        if page == 3:
            return (
                [
                    _run(
                        41,
                        name="Deploy Frontend (Production)",
                        path=".github/workflows/production-frontend.yml",
                        branch="main",
                        sha="6" * 40,
                        created="2024-06-06T12:00:00Z",
                        updated="2024-06-06T12:10:00Z",
                    )
                ],
                True,
            )
        raise AssertionError("unexpected page")

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    df = response.json()["deployment_frequency"]
    assert df["available"] is False
    assert df["value"] is None
    assert df["sample_complete"] is False


# --- Lead Time ---


def test_lt_single_commit_between_deployments(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    base_sha = "a" * 40
    head_sha = "b" * 40
    mid_sha = "c" * 40

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    100,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha=base_sha,
                    created="2024-06-01T10:00:00Z",
                    updated="2024-06-01T10:20:00Z",
                    run_number=1,
                ),
                _run(
                    101,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha=head_sha,
                    created="2024-06-05T10:00:00Z",
                    updated="2024-06-05T12:00:00Z",
                    run_number=2,
                ),
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(
        return_value={
            "commits": [
                _commit(mid_sha, authored="2024-06-04T12:00:00Z", message="feat: one"),
            ],
            "total_commits": 1,
            "ahead_by": 1,
        }
    )
    mock.list_commit_pull_requests = AsyncMock(return_value=([], False))
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    lt = response.json()["lead_time_for_changes"]
    assert lt["available"] is True
    assert lt["sample_count"] == 1
    assert lt["median"] == pytest.approx(24.0)
    assert lt["mean"] == pytest.approx(24.0)
    assert lt["value"] == pytest.approx(24.0)


def test_lt_multiple_commits(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    base_sha = "a" * 40
    head_sha = "b" * 40

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    110,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha=base_sha,
                    created="2024-06-01T08:00:00Z",
                    updated="2024-06-01T08:30:00Z",
                ),
                _run(
                    111,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha=head_sha,
                    created="2024-06-05T08:00:00Z",
                    updated="2024-06-05T08:00:00Z",
                    run_number=2,
                ),
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(
        return_value={
            "commits": [
                _commit("1" * 40, authored="2024-06-03T08:00:00Z"),
                _commit("2" * 40, authored="2024-06-04T08:00:00Z"),
            ],
            "total_commits": 2,
            "ahead_by": 2,
        }
    )
    mock.list_commit_pull_requests = AsyncMock(return_value=([], False))
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    lt = response.json()["lead_time_for_changes"]
    assert lt["sample_count"] == 2
    assert lt["median"] == pytest.approx(36.0)  # 48h and 24h
    assert lt["mean"] == pytest.approx(36.0)


def test_lt_multiple_prs_supporting_context(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    base_sha = "a" * 40
    head_sha = "b" * 40
    c1 = "1" * 40
    c2 = "2" * 40

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    120,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha=base_sha,
                    created="2024-06-01T10:00:00Z",
                    updated="2024-06-01T10:10:00Z",
                ),
                _run(
                    121,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha=head_sha,
                    created="2024-06-05T10:00:00Z",
                    updated="2024-06-05T10:10:00Z",
                    run_number=2,
                ),
            ],
            False,
        )

    async def pulls(owner, repo, sha, **kwargs):
        if sha == c1:
            return ([{"number": 10}], False)
        if sha == c2:
            return ([{"number": 11}], False)
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(
        return_value={
            "commits": [
                _commit(c1, authored="2024-06-04T10:00:00Z"),
                _commit(c2, authored="2024-06-04T12:00:00Z"),
            ],
            "total_commits": 2,
        }
    )
    mock.list_commit_pull_requests = AsyncMock(side_effect=pulls)
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    commits = response.json()["lead_time_for_changes"]["supporting_commits"]
    prs = {tuple(c["associated_pr_numbers"]) for c in commits}
    assert (10,) in prs
    assert (11,) in prs


def test_lt_baseline_outside_reporting_window(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    base_sha = "a" * 40
    head_sha = "b" * 40

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    130,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha=base_sha,
                    created="2024-05-01T10:00:00Z",
                    updated="2024-05-01T10:20:00Z",
                ),
                _run(
                    131,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha=head_sha,
                    created="2024-06-05T10:00:00Z",
                    updated="2024-06-05T14:00:00Z",
                    run_number=2,
                ),
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(
        return_value={
            "commits": [_commit("9" * 40, authored="2024-06-05T10:00:00Z")],
            "total_commits": 1,
        }
    )
    mock.list_commit_pull_requests = AsyncMock(return_value=([], False))
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    body = response.json()
    assert body["deployment_frequency"]["value"] == 1
    lt = body["lead_time_for_changes"]
    assert lt["available"] is True
    assert lt["sample_count"] == 1
    assert lt["deployments_with_baseline"] == 1
    assert lt["median"] == pytest.approx(4.0)


def test_lt_first_deployment_without_baseline(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    140,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="a" * 40,
                )
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock()
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    lt = response.json()["lead_time_for_changes"]
    assert lt["available"] is False
    assert lt["value"] is None
    assert lt["deployments_without_baseline"] == 1
    mock.compare_commits.assert_not_called()


def test_lt_identical_sha_redeploy(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    sha = "a" * 40

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    150,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha=sha,
                    created="2024-06-01T10:00:00Z",
                    updated="2024-06-01T10:10:00Z",
                ),
                _run(
                    151,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha=sha,
                    created="2024-06-05T10:00:00Z",
                    updated="2024-06-05T10:10:00Z",
                    run_number=2,
                ),
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock()
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    body = response.json()
    assert body["deployment_frequency"]["value"] == 2
    lt = body["lead_time_for_changes"]
    assert lt["sample_count"] == 0
    assert lt["available"] is False
    mock.compare_commits.assert_not_called()


def test_lt_missing_commit_timestamp(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    160,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="a" * 40,
                    created="2024-06-01T10:00:00Z",
                    updated="2024-06-01T10:10:00Z",
                ),
                _run(
                    161,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="b" * 40,
                    created="2024-06-05T10:00:00Z",
                    updated="2024-06-05T10:10:00Z",
                    run_number=2,
                ),
            ],
            False,
        )

    bad = _commit("1" * 40, authored="2024-06-04T10:00:00Z")
    bad["commit"]["author"]["date"] = None
    bad["commit"]["committer"]["date"] = None

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(
        return_value={"commits": [bad], "total_commits": 1}
    )
    mock.list_commit_pull_requests = AsyncMock(return_value=([], False))
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    lt = response.json()["lead_time_for_changes"]
    assert lt["sample_count"] == 0
    assert lt["available"] is False
    assert any("missing timestamp" in w.lower() for w in lt["warnings"])


def test_lt_truncated_comparison(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    170,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="a" * 40,
                    created="2024-06-01T10:00:00Z",
                    updated="2024-06-01T10:10:00Z",
                ),
                _run(
                    171,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="b" * 40,
                    created="2024-06-05T10:00:00Z",
                    updated="2024-06-05T12:00:00Z",
                    run_number=2,
                ),
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(
        return_value={
            "commits": [
                _commit("1" * 40, authored="2024-06-04T12:00:00Z"),
            ],
            "total_commits": 300,
            "ahead_by": 300,
        }
    )
    mock.list_commit_pull_requests = AsyncMock(return_value=([], False))
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    lt = response.json()["lead_time_for_changes"]
    assert lt["available"] is True
    assert lt["sample_complete"] is False
    assert any("truncated" in w.lower() for w in lt["warnings"])


def test_lt_negative_lead_time_excluded(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    180,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="a" * 40,
                    created="2024-06-01T10:00:00Z",
                    updated="2024-06-01T10:10:00Z",
                ),
                _run(
                    181,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="b" * 40,
                    created="2024-06-05T10:00:00Z",
                    updated="2024-06-05T10:10:00Z",
                    run_number=2,
                ),
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(
        return_value={
            "commits": [
                _commit("1" * 40, authored="2024-06-06T10:00:00Z"),  # after deploy
            ],
            "total_commits": 1,
        }
    )
    mock.list_commit_pull_requests = AsyncMock(return_value=([], False))
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    lt = response.json()["lead_time_for_changes"]
    assert lt["sample_count"] == 0
    assert any("negative" in w.lower() for w in lt["warnings"])
    assert all(
        (c.get("lead_time_hours") is None) or c["lead_time_hours"] >= 0
        for c in lt["supporting_commits"]
    )


def test_lt_frontend_backend_baseline_isolation(client: TestClient) -> None:
    """Backend production SHA must not become the frontend baseline."""
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)

    # Only frontend production workflows exist on this repo; isolation is enforced
    # by component matching. Simulate two frontend deploys only.
    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    190,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="a" * 40,
                    created="2024-06-01T10:00:00Z",
                    updated="2024-06-01T10:10:00Z",
                ),
                _run(
                    191,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="b" * 40,
                    created="2024-06-05T10:00:00Z",
                    updated="2024-06-05T11:10:00Z",
                    run_number=2,
                ),
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(
        return_value={
            "commits": [_commit("1" * 40, authored="2024-06-05T10:10:00Z")],
            "total_commits": 1,
        }
    )
    mock.list_commit_pull_requests = AsyncMock(return_value=([], False))
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    samples = response.json()["lead_time_for_changes"]["supporting_deployments"]
    assert all(s["component"] == "frontend" for s in samples)
    assert samples[-1]["previous_sha"] == "a" * 40


def test_lt_merge_commit_included_once(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    200,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="a" * 40,
                    created="2024-06-01T10:00:00Z",
                    updated="2024-06-01T10:10:00Z",
                ),
                _run(
                    201,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="b" * 40,
                    created="2024-06-05T10:00:00Z",
                    updated="2024-06-05T12:00:00Z",
                    run_number=2,
                ),
            ],
            False,
        )

    merge = _commit(
        "m" * 40,
        authored="2024-06-04T12:00:00Z",
        message="Merge pull request #9",
        parents=["p" * 40, "q" * 40],
    )
    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(
        return_value={"commits": [merge], "total_commits": 1}
    )
    mock.list_commit_pull_requests = AsyncMock(
        return_value=([{"number": 9}], False)
    )
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    lt = response.json()["lead_time_for_changes"]
    assert lt["sample_count"] == 1
    assert lt["supporting_commits"][0]["is_merge_commit"] is True
    assert lt["supporting_commits"][0]["associated_pr_numbers"] == [9]


def test_lt_incomplete_history_warnings(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        page = kwargs["page"]
        if page < 3:
            return (
                [
                    _run(
                        300 + page,
                        name="Deploy Frontend (Production)",
                        path=".github/workflows/production-frontend.yml",
                        branch="main",
                        sha=f"{page:040d}",
                        created=f"2024-06-05T{10 + page:02d}:00:00Z",
                        updated=f"2024-06-05T{10 + page:02d}:10:00Z",
                        run_number=page,
                    )
                ],
                True,
            )
        return (
            [
                _run(
                    310,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    sha="9" * 40,
                    created="2024-06-06T10:00:00Z",
                    updated="2024-06-06T10:10:00Z",
                )
            ],
            True,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    _wire(mock)

    response = client.get(
        _metrics_url(FRONTEND),
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    body = response.json()
    assert body["deployment_frequency"]["available"] is False
    assert body["deployment_frequency"]["value"] is None
    assert body["lead_time_for_changes"]["available"] is False
    assert body["lead_time_for_changes"]["value"] is None
    assert any("incomplete" in w.lower() for w in body["warnings"])


def test_unconfigured_repository_metrics(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(return_value={"id": 1, "name": "alpha"})
    _wire(mock)
    response = client.get(
        "/api/v1/analytics/repositories/acme/alpha/engineering-metrics",
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["configured"] is False
    assert body["deployment_frequency"]["value"] is None
    assert body["lead_time_for_changes"]["value"] is None
    assert body["code_churn"]["available"] is True
    assert body["code_churn"]["value"] == 0
    assert body["file_revisit_rate"]["available"] is True
