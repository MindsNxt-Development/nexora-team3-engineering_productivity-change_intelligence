"""Module 3 Phase 3c — Production deployment failure rate and recovery tests."""

from __future__ import annotations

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

PAT = "github_pat_module3_phase3c_failure_recovery_secret"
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
    completed: str | None = None,
    run_number: int = 1,
    run_attempt: int = 1,
) -> dict[str, Any]:
    return {
        "id": run_id,
        "name": name,
        "path": path,
        "head_branch": branch,
        "head_sha": sha,
        "status": status,
        "conclusion": conclusion,
        "workflow_id": 100,
        "run_number": run_number,
        "run_attempt": run_attempt,
        "created_at": created,
        "run_started_at": started,
        "updated_at": updated,
        "completed_at": completed,
        "html_url": f"https://github.com/{ORG}/repo/actions/runs/{run_id}",
        "event": "push",
    }


def _prod_fe(
    run_id: int,
    *,
    sha: str,
    conclusion: str = "success",
    created: str,
    updated: str | None = None,
    completed: str | None = None,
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
        updated=updated or created,
        completed=completed,
        run_number=run_number,
    )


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
    mock.compare_commits = AsyncMock(return_value={"commits": [], "total_commits": 0})
    mock.list_commit_pull_requests = AsyncMock(return_value=([], False))
    mock.list_pull_requests = AsyncMock(return_value=([], False))
    mock.list_pull_request_files = AsyncMock(return_value=([], False))
    mock.get_pull_request = AsyncMock(return_value={})
    app.dependency_overrides[github_client] = lambda: mock


def _url(repo: str = FRONTEND) -> str:
    return f"/api/v1/analytics/repositories/{ORG}/{repo}/engineering-metrics"


def _fe_runs(runs: list[dict[str, Any]]):
    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "production-frontend.yml":
            return (runs, False)
        return ([], False)

    return list_runs


def test_zero_failures_with_successes(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(
        side_effect=_fe_runs(
            [
                _prod_fe(1, sha="a" * 40, created="2024-06-05T10:00:00Z", completed="2024-06-05T10:15:00Z"),
                _prod_fe(2, sha="b" * 40, created="2024-06-06T10:00:00Z", completed="2024-06-06T10:15:00Z", run_number=2),
            ]
        )
    )
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    assert response.status_code == 200
    fr = response.json()["production_deployment_failure_rate"]
    assert fr["available"] is True
    assert fr["value"] == 0.0
    assert fr["failed_deployments"] == 0
    assert fr["successful_deployments"] == 2
    assert fr["completed_deployments"] == 2
    assert fr["sample_complete"] is True


def test_one_failed_deployment(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(
        side_effect=_fe_runs(
            [
                _prod_fe(
                    3,
                    sha="c" * 40,
                    conclusion="failure",
                    created="2024-06-05T10:00:00Z",
                    completed="2024-06-05T10:15:00Z",
                )
            ]
        )
    )
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    fr = response.json()["production_deployment_failure_rate"]
    assert fr["available"] is True
    assert fr["value"] == 100.0
    assert fr["failed_deployments"] == 1
    assert fr["successful_deployments"] == 0


def test_mixed_success_and_failure(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(
        side_effect=_fe_runs(
            [
                _prod_fe(4, sha="a" * 40, created="2024-06-05T10:00:00Z", completed="2024-06-05T10:10:00Z"),
                _prod_fe(
                    5,
                    sha="b" * 40,
                    conclusion="failure",
                    created="2024-06-05T12:00:00Z",
                    completed="2024-06-05T12:10:00Z",
                    run_number=2,
                ),
                _prod_fe(
                    6,
                    sha="c" * 40,
                    created="2024-06-06T10:00:00Z",
                    completed="2024-06-06T10:10:00Z",
                    run_number=3,
                ),
            ]
        )
    )
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    fr = response.json()["production_deployment_failure_rate"]
    assert fr["value"] == pytest.approx(100 / 3)
    assert fr["failed_deployments"] == 1
    assert fr["successful_deployments"] == 2
    assert fr["completed_deployments"] == 3


def test_cancelled_and_timed_out_excluded_from_denominator(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(
        side_effect=_fe_runs(
            [
                _prod_fe(7, sha="a" * 40, created="2024-06-05T10:00:00Z", completed="2024-06-05T10:10:00Z"),
                _prod_fe(
                    8,
                    sha="b" * 40,
                    conclusion="cancelled",
                    created="2024-06-05T11:00:00Z",
                    completed="2024-06-05T11:05:00Z",
                    run_number=2,
                ),
                _prod_fe(
                    9,
                    sha="c" * 40,
                    conclusion="timed_out",
                    created="2024-06-05T12:00:00Z",
                    completed="2024-06-05T12:30:00Z",
                    run_number=3,
                ),
            ]
        )
    )
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    fr = response.json()["production_deployment_failure_rate"]
    assert fr["completed_deployments"] == 1
    assert fr["value"] == 0.0


def test_development_and_ci_excluded(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    requested: list[str] = []

    async def list_runs(owner, repo, workflow_id, **kwargs):
        requested.append(str(workflow_id))
        if workflow_id == "deploy-frontend.yml":
            return (
                [
                    _run(
                        10,
                        name="Deploy Frontend (dev)",
                        path=".github/workflows/deploy-frontend.yml",
                        branch="ICP-dev",
                        sha="d" * 40,
                        conclusion="failure",
                        created="2024-06-05T10:00:00Z",
                        updated="2024-06-05T10:10:00Z",
                        completed="2024-06-05T10:10:00Z",
                    )
                ],
                False,
            )
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    fr = response.json()["production_deployment_failure_rate"]
    assert "ci.yml" not in requested
    assert fr["available"] is False
    assert fr["value"] is None
    assert fr["completed_deployments"] == 0


def test_frontend_backend_separation(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, BACKEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "production-backend.yml":
            return (
                [
                    _run(
                        11,
                        name="Deploy Backend (Production)",
                        path=".github/workflows/production-backend.yml",
                        branch="main",
                        sha="e" * 40,
                        conclusion="failure",
                        created="2024-06-05T10:00:00Z",
                        completed="2024-06-05T10:10:00Z",
                    ),
                    _run(
                        12,
                        name="Deploy Backend (Production)",
                        path=".github/workflows/production-backend.yml",
                        branch="main",
                        sha="f" * 40,
                        created="2024-06-05T12:00:00Z",
                        completed="2024-06-05T12:10:00Z",
                        run_number=2,
                    ),
                ],
                False,
            )
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    _wire(mock)

    response = client.get(_url(BACKEND), params={"from": "2024-06-01", "to": "2024-06-08"})
    fr = response.json()["production_deployment_failure_rate"]
    assert fr["by_component"]["backend"]["failed_deployments"] == 1
    assert fr["by_component"]["backend"]["successful_deployments"] == 1
    assert fr["by_component"]["frontend"]["completed_deployments"] == 0
    assert fr["by_component"]["frontend"]["available"] is False
    assert fr["by_component"]["frontend"]["value"] is None


def test_no_completed_events_unavailable(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(return_value=([], False))
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    fr = response.json()["production_deployment_failure_rate"]
    assert fr["available"] is False
    assert fr["value"] is None


def test_incomplete_history_unavailable(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        page = kwargs["page"]
        return (
            [
                _prod_fe(
                    100 + page,
                    sha=f"{page:040d}",
                    created=f"2024-06-05T{10 + page:02d}:00:00Z",
                    completed=f"2024-06-05T{10 + page:02d}:10:00Z",
                    run_number=page,
                )
            ],
            True,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    body = response.json()
    assert body["production_deployment_failure_rate"]["available"] is False
    assert body["production_deployment_failure_rate"]["value"] is None
    assert body["deployment_recovery_time"]["available"] is False
    assert body["deployment_recovery_time"]["value"] is None


def test_failure_followed_by_success_recovery(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(
        side_effect=_fe_runs(
            [
                _prod_fe(
                    20,
                    sha="a" * 40,
                    conclusion="failure",
                    created="2024-06-05T10:00:00Z",
                    completed="2024-06-05T10:00:00Z",
                ),
                _prod_fe(
                    21,
                    sha="b" * 40,
                    created="2024-06-05T14:00:00Z",
                    completed="2024-06-05T14:00:00Z",
                    run_number=2,
                ),
            ]
        )
    )
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    rt = response.json()["deployment_recovery_time"]
    assert rt["available"] is True
    assert rt["sample_count"] == 1
    assert rt["median"] == pytest.approx(4.0)
    assert rt["mean"] == pytest.approx(4.0)
    assert rt["matched_failures"] == 1
    assert rt["unmatched_failures"] == 0
    assert rt["matches"][0]["matched"] is True
    assert rt["matches"][0]["failure_deployment_id"].endswith("/20")
    assert rt["matches"][0]["recovery_deployment_id"].endswith("/21")


def test_failure_without_subsequent_success(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(
        side_effect=_fe_runs(
            [
                _prod_fe(
                    22,
                    sha="a" * 40,
                    conclusion="failure",
                    created="2024-06-05T10:00:00Z",
                    completed="2024-06-05T10:00:00Z",
                )
            ]
        )
    )
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    rt = response.json()["deployment_recovery_time"]
    assert rt["available"] is False
    assert rt["value"] is None
    assert rt["unmatched_failures"] == 1
    assert rt["matches"][0]["matched"] is False
    assert rt["matches"][0]["recovery_hours"] is None


def test_multiple_failures_before_success_shared_flag(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(
        side_effect=_fe_runs(
            [
                _prod_fe(
                    30,
                    sha="a" * 40,
                    conclusion="failure",
                    created="2024-06-05T10:00:00Z",
                    completed="2024-06-05T10:00:00Z",
                ),
                _prod_fe(
                    31,
                    sha="b" * 40,
                    conclusion="failure",
                    created="2024-06-05T11:00:00Z",
                    completed="2024-06-05T11:00:00Z",
                    run_number=2,
                ),
                _prod_fe(
                    32,
                    sha="c" * 40,
                    created="2024-06-05T16:00:00Z",
                    completed="2024-06-05T16:00:00Z",
                    run_number=3,
                ),
            ]
        )
    )
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    rt = response.json()["deployment_recovery_time"]
    assert rt["sample_count"] == 2
    assert rt["median"] == pytest.approx(5.5)  # 6h and 5h
    assert all(m["shared_recovery_success"] for m in rt["matches"] if m["matched"])
    assert any("shared" in w.lower() for w in rt["warnings"])


def test_consecutive_failures_ordering(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(
        side_effect=_fe_runs(
            [
                _prod_fe(
                    40,
                    sha="a" * 40,
                    conclusion="failure",
                    created="2024-06-05T10:00:00Z",
                    completed="2024-06-05T10:00:00Z",
                ),
                _prod_fe(
                    41,
                    sha="b" * 40,
                    created="2024-06-05T12:00:00Z",
                    completed="2024-06-05T12:00:00Z",
                    run_number=2,
                ),
                _prod_fe(
                    42,
                    sha="c" * 40,
                    conclusion="failure",
                    created="2024-06-05T13:00:00Z",
                    completed="2024-06-05T13:00:00Z",
                    run_number=3,
                ),
                _prod_fe(
                    43,
                    sha="d" * 40,
                    created="2024-06-05T15:00:00Z",
                    completed="2024-06-05T15:00:00Z",
                    run_number=4,
                ),
            ]
        )
    )
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    rt = response.json()["deployment_recovery_time"]
    matched = {m["failure_deployment_id"].split("/")[-1]: m for m in rt["matches"]}
    assert matched["40"]["recovery_deployment_id"].endswith("/41")
    assert matched["42"]["recovery_deployment_id"].endswith("/43")
    assert matched["40"]["recovery_hours"] == pytest.approx(2.0)
    assert matched["42"]["recovery_hours"] == pytest.approx(2.0)


def test_missing_timestamps(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    bad = _prod_fe(50, sha="a" * 40, conclusion="failure", created="2024-06-05T10:00:00Z")
    bad["created_at"] = None
    bad["updated_at"] = None
    bad["run_started_at"] = None
    bad["completed_at"] = None
    mock.list_workflow_runs = AsyncMock(side_effect=_fe_runs([bad]))
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    # Missing timestamps exclude from reporting window → no completed events,
    # and classification incompleteness prevents a complete sample.
    body = response.json()
    fr = body["production_deployment_failure_rate"]
    rt = body["deployment_recovery_time"]
    assert fr["value"] is None or fr["failed_deployments"] == 0
    assert fr["sample_complete"] is False
    assert rt["value"] is None
    assert rt["sample_complete"] is False
    assert body["deployment_completeness"]["unclassifiable_production_events"] == 1
    assert any(m.get("failure_timestamp_source") == "missing" for m in rt["matches"])


def test_updated_at_fallback_warning(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(
        side_effect=_fe_runs(
            [
                _prod_fe(
                    60,
                    sha="a" * 40,
                    conclusion="failure",
                    created="2024-06-05T10:00:00Z",
                    updated="2024-06-05T10:30:00Z",
                    completed=None,
                ),
                _prod_fe(
                    61,
                    sha="b" * 40,
                    created="2024-06-05T12:00:00Z",
                    updated="2024-06-05T12:30:00Z",
                    completed=None,
                    run_number=2,
                ),
            ]
        )
    )
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    body = response.json()
    assert any("updated_at" in w for w in body["production_deployment_failure_rate"]["warnings"])
    assert any("updated_at" in w for w in body["deployment_recovery_time"]["warnings"])
    match = body["deployment_recovery_time"]["matches"][0]
    assert match["failure_timestamp_source"] == "updated_at"
    assert match["recovery_timestamp_source"] == "updated_at"


def test_duplicate_run_handling(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    payload = _prod_fe(
        70,
        sha="a" * 40,
        conclusion="failure",
        created="2024-06-05T10:00:00Z",
        completed="2024-06-05T10:00:00Z",
        run_number=1,
    )
    mock.list_workflow_runs = AsyncMock(side_effect=_fe_runs([payload, dict(payload)]))
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    fr = response.json()["production_deployment_failure_rate"]
    assert fr["failed_deployments"] == 1


def test_utc_boundaries(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(
        side_effect=_fe_runs(
            [
                _prod_fe(
                    80,
                    sha="a" * 40,
                    conclusion="failure",
                    created="2024-05-31T23:00:00Z",
                    completed="2024-05-31T23:30:00Z",
                ),
                _prod_fe(
                    81,
                    sha="b" * 40,
                    conclusion="failure",
                    created="2024-06-07T22:00:00Z",
                    completed="2024-06-07T23:00:00Z",
                    run_number=2,
                ),
                _prod_fe(
                    82,
                    sha="c" * 40,
                    conclusion="failure",
                    created="2024-06-08T00:00:00Z",
                    completed="2024-06-08T00:30:00Z",
                    run_number=3,
                ),
            ]
        )
    )
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    fr = response.json()["production_deployment_failure_rate"]
    assert fr["failed_deployments"] == 1
    assert fr["failed_deployment_ids"] == [f"{ORG}/{FRONTEND}/actions/81"]


def test_no_false_zero_recovery(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(
        side_effect=_fe_runs(
            [
                _prod_fe(
                    90,
                    sha="a" * 40,
                    conclusion="failure",
                    created="2024-06-05T10:00:00Z",
                    completed="2024-06-05T10:00:00Z",
                )
            ]
        )
    )
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    rt = response.json()["deployment_recovery_time"]
    assert rt["value"] is None
    assert rt["median"] is None
    assert rt["mean"] is None
    assert rt["value"] != 0


def test_aliases_populated(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(
        side_effect=_fe_runs(
            [
                _prod_fe(91, sha="a" * 40, created="2024-06-05T10:00:00Z", completed="2024-06-05T10:00:00Z"),
            ]
        )
    )
    _wire(mock)

    response = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"})
    body = response.json()
    assert body["change_failure_rate"]["value"] == 0.0
    assert body["failed_deployment_recovery_time"]["value"] is None
