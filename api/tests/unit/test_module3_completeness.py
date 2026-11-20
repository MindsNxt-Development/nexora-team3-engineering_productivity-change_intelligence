"""Module 3 P0–P5 — production vs development completeness decoupling."""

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
from app.services.churn_revisit_service import ChurnRevisitService
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.github_integration_service import GitHubIntegrationService

PAT = "github_pat_module3_completeness_secret"
ORG = "indiacollab"
FRONTEND = "India-collaboration-frontend"


def _run(
    run_id: int,
    *,
    name: str,
    path: str,
    branch: str,
    sha: str,
    conclusion: str | None = "success",
    created: str,
    updated: str | None = None,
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
        "run_number": run_id,
        "run_attempt": 1,
        "created_at": created,
        "run_started_at": created,
        "updated_at": updated or created,
        "completed_at": None,
        "html_url": f"https://github.com/{ORG}/{FRONTEND}/actions/runs/{run_id}",
        "event": "push",
    }


def _prod(run_id: int, *, sha: str, created: str, conclusion: str = "success") -> dict[str, Any]:
    return _run(
        run_id,
        name="Deploy Frontend (Production)",
        path=".github/workflows/production-frontend.yml",
        branch="main",
        sha=sha,
        conclusion=conclusion,
        created=created,
    )


def _dev(run_id: int, *, sha: str, created: str) -> dict[str, Any]:
    return _run(
        run_id,
        name="Deploy Frontend (dev)",
        path=".github/workflows/deploy-frontend.yml",
        branch="ICP-dev",
        sha=sha,
        created=created,
    )


def _pr_list(number: int, *, merged: str) -> dict[str, Any]:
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


def _pr_detail(number: int, *, merged: str, additions: int, deletions: int) -> dict[str, Any]:
    return {
        **_pr_list(number, merged=merged),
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
        deployments_max_pages_per_workflow=1,
        deployments_github_per_page=30,
        metrics_baseline_lookback_days=30,
        metrics_recovery_lookahead_days=30,
        metrics_max_compares_per_request=20,
        metrics_max_supporting_commits=50,
        metrics_max_commit_pr_lookups=0,
        metrics_churn_max_prs=5,
        metrics_churn_max_closed_pages=2,
        metrics_churn_max_detail_fetches=20,
        metrics_revisit_max_file_prs=5,
        metrics_revisit_max_file_pages_per_pr=1,
        metrics_revisit_window_days=30,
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


def _wire_churn_empty(mock: AsyncMock, *, reset_compare: bool = True) -> None:
    mock.list_pull_requests = AsyncMock(return_value=([], False))
    mock.list_pull_request_files = AsyncMock(return_value=([], False))
    mock.get_pull_request = AsyncMock(return_value={})
    if reset_compare:
        mock.compare_commits = AsyncMock(return_value={"commits": [], "total_commits": 0})


def test_dev_pagination_incomplete_production_metrics_available(client: TestClient) -> None:
    """P0: development truncation must not invalidate production metrics."""
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    sha1, sha2 = "a" * 40, "b" * 40

    async def list_runs(owner, repo, workflow_id, **kwargs):
        # Metrics path only requests production; if called for deploys history separately,
        # production stays complete.
        if workflow_id == "production-frontend.yml":
            return (
                [
                    _prod(1, sha=sha1, created="2024-06-02T10:00:00Z"),
                    _prod(2, sha=sha2, created="2024-06-05T10:00:00Z"),
                ],
                False,
            )
        if workflow_id == "deploy-frontend.yml":
            return ([_dev(9, sha="c" * 40, created="2024-06-03T10:00:00Z")], True)
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    _wire_churn_empty(mock, reset_compare=False)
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
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/engineering-metrics",
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["deployment_completeness"]["production_sample_complete"] is True
    assert body["deployment_frequency"]["available"] is True
    assert body["deployment_frequency"]["value"] == 2
    assert body["lead_time_for_changes"]["available"] is True
    assert body["lead_time_for_changes"]["sample_count"] >= 1
    # Metrics path should not even fetch the busy development workflow.
    called_workflows = {
        call.kwargs.get("workflow_id") or (call.args[2] if len(call.args) > 2 else None)
        for call in mock.list_workflow_runs.await_args_list
    }
    assert "production-frontend.yml" in called_workflows
    assert "deploy-frontend.yml" not in called_workflows


def test_production_pagination_incomplete_metrics_unavailable(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "production-frontend.yml":
            return ([_prod(1, sha="a" * 40, created="2024-06-05T10:00:00Z")], True)
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    _wire_churn_empty(mock)
    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/engineering-metrics",
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["deployment_completeness"]["production_sample_complete"] is False
    assert body["deployment_frequency"]["available"] is False
    assert body["deployment_frequency"]["value"] is None
    assert "production" in (body["deployment_frequency"]["reason"] or "").lower()
    assert body["lead_time_for_changes"]["available"] is False
    assert body["lead_time_for_changes"]["sample_count"] == 0


def test_complete_production_history_runs_lead_time_compares(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    sha1, sha2 = "1" * 40, "2" * 40

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "production-frontend.yml":
            return (
                [
                    _prod(1, sha=sha1, created="2024-06-02T10:00:00Z"),
                    _prod(2, sha=sha2, created="2024-06-05T10:00:00Z"),
                ],
                False,
            )
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    _wire_churn_empty(mock, reset_compare=False)
    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    mock.compare_commits = AsyncMock(
        return_value={
            "total_commits": 1,
            "commits": [
                {
                    "sha": "3" * 40,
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
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/engineering-metrics",
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["limits"]["compares_used"] >= 1
    assert body["lead_time_for_changes"]["available"] is True
    assert body["lead_time_for_changes"]["sample_count"] == 1
    mock.compare_commits.assert_awaited()


@pytest.mark.asyncio
async def test_churn_available_with_incomplete_lookback(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    # 3 in-window + 4 lookback = 7 > max_prs=5 → lookback capped, in-window kept.
    items = [
        _pr_list(1, merged="2024-05-01T12:00:00Z"),
        _pr_list(2, merged="2024-05-05T12:00:00Z"),
        _pr_list(3, merged="2024-05-10T12:00:00Z"),
        _pr_list(4, merged="2024-05-20T12:00:00Z"),
        _pr_list(10, merged="2024-06-02T12:00:00Z"),
        _pr_list(11, merged="2024-06-05T12:00:00Z"),
        _pr_list(12, merged="2024-06-07T12:00:00Z"),
    ]
    mock.list_pull_requests = AsyncMock(return_value=(items, False))

    async def detail(owner, repo, number):
        return _pr_detail(number, merged="2024-06-02T12:00:00Z", additions=5, deletions=1)

    mock.get_pull_request = AsyncMock(side_effect=detail)
    mock.list_pull_request_files = AsyncMock(
        return_value=([{"filename": "a.py", "status": "modified"}], False)
    )
    svc = ChurnRevisitService(mock, settings)
    result = await svc.compute(
        ORG,
        FRONTEND,
        range_from=datetime(2024, 6, 1, tzinfo=timezone.utc),
        range_to=datetime(2024, 6, 10, tzinfo=timezone.utc),
    )
    assert result.code_churn.available is True
    assert result.code_churn.eligible_pr_count == 3
    assert result.code_churn.measured_pr_count == 3
    assert any("lookback" in w.lower() for w in result.code_churn.warnings)
    assert result.file_revisit_rate.available is False
    assert result.file_revisit_rate.sample_complete is False


@pytest.mark.asyncio
async def test_churn_unavailable_when_in_window_sizes_missing(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=([_pr_list(7, merged="2024-06-03T12:00:00Z")], False)
    )
    mock.get_pull_request = AsyncMock(
        return_value={
            **_pr_list(7, merged="2024-06-03T12:00:00Z"),
            "additions": None,
            "deletions": None,
            "changed_files": None,
        }
    )
    mock.list_pull_request_files = AsyncMock(return_value=([], False))
    svc = ChurnRevisitService(mock, settings)
    result = await svc.compute(
        ORG,
        FRONTEND,
        range_from=datetime(2024, 6, 1, tzinfo=timezone.utc),
        range_to=datetime(2024, 6, 10, tzinfo=timezone.utc),
    )
    assert result.code_churn.available is False
    assert result.code_churn.value is None
    assert result.code_churn.missing_size_pr_count == 1


@pytest.mark.asyncio
async def test_file_revisit_unavailable_on_incomplete_lookback(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    items = [_pr_list(i, merged=f"2024-05-{i:02d}T12:00:00Z") for i in range(1, 6)]
    items += [
        _pr_list(10, merged="2024-06-02T12:00:00Z"),
        _pr_list(11, merged="2024-06-05T12:00:00Z"),
    ]
    mock.list_pull_requests = AsyncMock(return_value=(items, False))
    mock.get_pull_request = AsyncMock(
        side_effect=lambda o, r, n: _pr_detail(n, merged="2024-06-02T12:00:00Z", additions=1, deletions=0)
    )
    mock.list_pull_request_files = AsyncMock(
        return_value=([{"filename": "x.py", "status": "modified"}], False)
    )
    svc = ChurnRevisitService(mock, settings)
    result = await svc.compute(
        ORG,
        FRONTEND,
        range_from=datetime(2024, 6, 1, tzinfo=timezone.utc),
        range_to=datetime(2024, 6, 10, tzinfo=timezone.utc),
    )
    assert result.file_revisit_rate.available is False
    assert any("incomplete" in w.lower() for w in result.file_revisit_rate.warnings)


@pytest.mark.asyncio
async def test_truncated_file_pages_keep_revisit_unavailable(settings: Settings) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.list_pull_requests = AsyncMock(
        return_value=(
            [
                _pr_list(10, merged="2024-06-02T12:00:00Z"),
                _pr_list(11, merged="2024-06-05T12:00:00Z"),
            ],
            False,
        )
    )
    mock.get_pull_request = AsyncMock(
        side_effect=lambda o, r, n: _pr_detail(n, merged="2024-06-02T12:00:00Z", additions=2, deletions=1)
    )

    async def files(owner, repo, number, **kwargs):
        page = kwargs.get("page", 1)
        batch = [{"filename": f"f{page}.py", "status": "modified"}]
        # Always claim another page exists so base + selective extra remain truncated.
        return batch, True

    mock.list_pull_request_files = AsyncMock(side_effect=files)
    svc = ChurnRevisitService(mock, settings)
    result = await svc.compute(
        ORG,
        FRONTEND,
        range_from=datetime(2024, 6, 1, tzinfo=timezone.utc),
        range_to=datetime(2024, 6, 10, tzinfo=timezone.utc),
    )
    assert result.file_revisit_rate.available is False
    assert result.file_revisit_rate.sample_complete is False
    assert any(
        "file" in w.lower() or "truncated" in w.lower() or "incomplete" in w.lower()
        for w in result.file_revisit_rate.warnings
    )


def test_timestamp_fallbacks_attributed_to_failure_metric(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "production-frontend.yml":
            return (
                [
                    _prod(1, sha="a" * 40, created="2024-06-02T10:00:00Z"),
                    _prod(2, sha="b" * 40, created="2024-06-05T10:00:00Z", conclusion="failure"),
                ],
                False,
            )
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    _wire_churn_empty(mock)
    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/engineering-metrics",
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    body = response.json()
    fr_warnings = body["production_deployment_failure_rate"]["warnings"]
    assert any("updated_at" in w for w in fr_warnings)
    # Development pagination language must not be the failure-rate reason.
    assert body["production_deployment_failure_rate"]["available"] is True
    assert "development" not in (body["production_deployment_failure_rate"]["reason"] or "").lower()


def test_deployments_endpoint_still_includes_development(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "production-frontend.yml":
            return ([_prod(1, sha="a" * 40, created="2024-06-05T10:00:00Z")], False)
        if workflow_id == "deploy-frontend.yml":
            return ([_dev(2, sha="b" * 40, created="2024-06-04T10:00:00Z")], False)
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    body = response.json()
    envs = {item["environment"] for item in body["items"]}
    assert "production" in envs
    assert "development" in envs
    assert "production_sample_complete" in body["completeness"]
    assert "development_sample_complete" in body["completeness"]
