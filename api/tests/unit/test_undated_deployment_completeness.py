"""Priority 2 — undated production deployment timestamp-classification completeness."""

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

PAT = "github_pat_module3_undated_completeness_secret"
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
    created: str | None = "2024-06-05T10:00:00Z",
    updated: str | None = "2024-06-05T10:15:00Z",
    started: str | None = "2024-06-05T10:01:00Z",
    completed: str | None = "2024-06-05T10:15:00Z",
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
        "run_started_at": started,
        "updated_at": updated,
        "completed_at": completed,
        "html_url": f"https://github.com/{ORG}/repo/actions/runs/{run_id}",
        "event": "push",
    }


def _prod(
    run_id: int,
    *,
    sha: str,
    conclusion: str = "success",
    created: str | None = "2024-06-05T10:00:00Z",
    updated: str | None = None,
    started: str | None = None,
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
        updated=updated if updated is not None else created,
        started=started if started is not None else created,
        completed=completed,
        run_number=run_number,
    )


def _strip_all_timestamps(payload: dict[str, Any]) -> dict[str, Any]:
    out = dict(payload)
    out["created_at"] = None
    out["updated_at"] = None
    out["run_started_at"] = None
    out["completed_at"] = None
    return out


def _invalidate_all_timestamps(payload: dict[str, Any]) -> dict[str, Any]:
    out = dict(payload)
    out["created_at"] = "not-a-date"
    out["updated_at"] = "also-bad"
    out["run_started_at"] = ""
    out["completed_at"] = "???"
    return out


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
        metrics_baseline_lookback_days=30,
        metrics_recovery_lookahead_days=30,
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


def _wire(mock: AsyncMock) -> None:
    mock.compare_commits = AsyncMock(return_value={"commits": [], "total_commits": 0})
    mock.list_commit_pull_requests = AsyncMock(return_value=([], False))
    mock.list_pull_requests = AsyncMock(return_value=([], False))
    mock.list_pull_request_files = AsyncMock(return_value=([], False))
    mock.get_pull_request = AsyncMock(return_value={})
    app.dependency_overrides[github_client] = lambda: mock


def _fe_runs(runs: list[dict[str, Any]]):
    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "production-frontend.yml":
            return (runs, False)
        return ([], False)

    return list_runs


def _url() -> str:
    return f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/engineering-metrics"


def test_undated_production_success_marks_df_incomplete(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    undated = _strip_all_timestamps(
        _prod(1, sha="a" * 40, created="2024-06-05T10:00:00Z", completed="2024-06-05T10:00:00Z")
    )
    mock.list_workflow_runs = AsyncMock(side_effect=_fe_runs([undated]))
    _wire(mock)

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    df = body["deployment_frequency"]
    assert df["available"] is True
    assert df["value"] == 0.0
    assert df["sample_complete"] is False
    assert any("usable effective timestamp" in w for w in df["warnings"])
    assert body["deployment_completeness"]["unclassifiable_production_events"] == 1
    assert body["deployment_completeness"]["timestamp_classification_complete"] is False
    assert df["deployment_ids"] == []


def test_undated_production_failure_marks_fr_incomplete(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    undated = _strip_all_timestamps(
        _prod(
            2,
            sha="b" * 40,
            conclusion="failure",
            created="2024-06-05T10:00:00Z",
            completed="2024-06-05T10:00:00Z",
        )
    )
    mock.list_workflow_runs = AsyncMock(side_effect=_fe_runs([undated]))
    _wire(mock)

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    fr = body["production_deployment_failure_rate"]
    assert fr["available"] is False
    assert fr["failed_deployments"] == 0
    assert fr["sample_complete"] is False
    assert any("usable effective timestamp" in w for w in fr["warnings"])


def test_mixed_dated_and_undated_successes(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    dated = _prod(
        10,
        sha="a" * 40,
        created="2024-06-05T10:00:00Z",
        completed="2024-06-05T10:15:00Z",
    )
    undated = _strip_all_timestamps(
        _prod(11, sha="b" * 40, created="2024-06-06T10:00:00Z", run_number=2)
    )
    mock.list_workflow_runs = AsyncMock(side_effect=_fe_runs([dated, undated]))
    _wire(mock)

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    df = body["deployment_frequency"]
    assert df["available"] is True
    assert df["value"] == 1.0
    assert df["sample_complete"] is False
    assert len(df["deployment_ids"]) == 1
    assert body["deployment_completeness"]["unclassifiable_production_events"] == 1


def test_mixed_dated_and_undated_failures(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    success = _prod(
        20,
        sha="a" * 40,
        created="2024-06-05T12:00:00Z",
        completed="2024-06-05T12:30:00Z",
    )
    dated_fail = _prod(
        21,
        sha="b" * 40,
        conclusion="failure",
        created="2024-06-05T10:00:00Z",
        completed="2024-06-05T10:15:00Z",
        run_number=2,
    )
    undated_fail = _strip_all_timestamps(
        _prod(
            22,
            sha="c" * 40,
            conclusion="failure",
            created="2024-06-06T10:00:00Z",
            run_number=3,
        )
    )
    mock.list_workflow_runs = AsyncMock(
        side_effect=_fe_runs([success, dated_fail, undated_fail])
    )
    _wire(mock)

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    fr = body["production_deployment_failure_rate"]
    assert fr["available"] is True
    assert fr["failed_deployments"] == 1
    assert fr["successful_deployments"] == 1
    assert fr["sample_complete"] is False
    assert fr["value"] == pytest.approx(50.0)


def test_undated_failure_affects_recovery_completeness(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    dated_fail = _prod(
        30,
        sha="a" * 40,
        conclusion="failure",
        created="2024-06-05T10:00:00Z",
        completed="2024-06-05T10:15:00Z",
    )
    recovery = _prod(
        31,
        sha="b" * 40,
        created="2024-06-05T12:00:00Z",
        completed="2024-06-05T12:15:00Z",
        run_number=2,
    )
    undated_fail = _strip_all_timestamps(
        _prod(
            32,
            sha="c" * 40,
            conclusion="failure",
            created="2024-06-06T10:00:00Z",
            run_number=3,
        )
    )
    mock.list_workflow_runs = AsyncMock(
        side_effect=_fe_runs([dated_fail, recovery, undated_fail])
    )
    _wire(mock)

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    rt = body["deployment_recovery_time"]
    assert rt["available"] is True
    assert rt["matched_failures"] == 1
    assert rt["unmatched_failures"] >= 1
    assert rt["sample_complete"] is False
    assert any(m["failure_timestamp_source"] == "missing" for m in rt["matches"])


def test_undated_success_affects_recovery_completeness(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    dated_fail = _prod(
        40,
        sha="a" * 40,
        conclusion="failure",
        created="2024-06-05T10:00:00Z",
        completed="2024-06-05T10:15:00Z",
    )
    dated_recovery = _prod(
        41,
        sha="b" * 40,
        created="2024-06-05T12:00:00Z",
        completed="2024-06-05T12:15:00Z",
        run_number=2,
    )
    undated_success = _strip_all_timestamps(
        _prod(42, sha="c" * 40, created="2024-06-06T10:00:00Z", run_number=3)
    )
    mock.list_workflow_runs = AsyncMock(
        side_effect=_fe_runs([dated_fail, dated_recovery, undated_success])
    )
    _wire(mock)

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    rt = body["deployment_recovery_time"]
    assert rt["matched_failures"] == 1
    assert rt["sample_complete"] is False
    assert any("usable effective timestamp" in w for w in rt["warnings"])


def test_updated_at_fallback_is_not_unclassifiable(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    run = _prod(
        50,
        sha="a" * 40,
        created="2024-06-05T10:00:00Z",
        updated="2024-06-05T10:30:00Z",
        completed=None,
    )
    mock.list_workflow_runs = AsyncMock(side_effect=_fe_runs([run]))
    _wire(mock)

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    df = body["deployment_frequency"]
    assert df["available"] is True
    assert df["value"] == 1.0
    assert df["sample_complete"] is True
    assert body["deployment_completeness"]["unclassifiable_production_events"] == 0
    assert any("updated_at" in w for w in df["warnings"])
    assert not any("lack a usable effective timestamp" in w for w in df["warnings"])


def test_run_started_at_fallback(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    run = _prod(
        51,
        sha="a" * 40,
        created="2024-06-05T10:00:00Z",
        updated=None,
        started="2024-06-05T10:05:00Z",
        completed=None,
    )
    run["updated_at"] = None
    mock.list_workflow_runs = AsyncMock(side_effect=_fe_runs([run]))
    _wire(mock)

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    df = body["deployment_frequency"]
    assert df["value"] == 1.0
    assert df["sample_complete"] is True
    assert any("run_started_at" in w for w in df["warnings"])


def test_created_at_fallback(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    run = _prod(
        52,
        sha="a" * 40,
        created="2024-06-05T10:00:00Z",
        completed=None,
    )
    run["updated_at"] = None
    run["run_started_at"] = None
    mock.list_workflow_runs = AsyncMock(side_effect=_fe_runs([run]))
    _wire(mock)

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    df = body["deployment_frequency"]
    assert df["value"] == 1.0
    assert df["sample_complete"] is True
    assert any("created_at" in w for w in df["warnings"])


def test_invalid_timestamps_treated_as_unclassifiable(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    dated = _prod(
        60,
        sha="a" * 40,
        created="2024-06-05T10:00:00Z",
        completed="2024-06-05T10:15:00Z",
    )
    bad = _invalidate_all_timestamps(
        _prod(61, sha="b" * 40, created="2024-06-06T10:00:00Z", run_number=2)
    )
    mock.list_workflow_runs = AsyncMock(side_effect=_fe_runs([dated, bad]))
    _wire(mock)

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    assert body["deployment_frequency"]["value"] == 1.0
    assert body["deployment_frequency"]["sample_complete"] is False
    assert body["deployment_completeness"]["unclassifiable_production_events"] == 1


def test_dated_out_of_window_excluded(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    outside = _prod(
        70,
        sha="a" * 40,
        created="2024-05-01T10:00:00Z",
        completed="2024-05-01T10:15:00Z",
    )
    inside = _prod(
        71,
        sha="b" * 40,
        created="2024-06-05T10:00:00Z",
        completed="2024-06-05T10:15:00Z",
        run_number=2,
    )
    mock.list_workflow_runs = AsyncMock(side_effect=_fe_runs([outside, inside]))
    _wire(mock)

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    df = body["deployment_frequency"]
    assert df["value"] == 1.0
    assert df["sample_complete"] is True


def test_undated_not_assigned_to_reporting_window(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    undated = _strip_all_timestamps(
        _prod(80, sha="a" * 40, created="2024-06-05T10:00:00Z")
    )
    mock.list_workflow_runs = AsyncMock(side_effect=_fe_runs([undated]))
    _wire(mock)

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    assert body["deployment_frequency"]["value"] == 0.0
    assert body["production_deployments"] == []
    assert undated["id"] not in [
        int(d["run_id"]) for d in body["production_deployments"]
    ]


def test_dev_pagination_does_not_affect_classification_gate(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "production-frontend.yml":
            return (
                [
                    _prod(
                        90,
                        sha="a" * 40,
                        created="2024-06-05T10:00:00Z",
                        completed="2024-06-05T10:15:00Z",
                    )
                ],
                False,
            )
        # Development never requested on metrics path.
        return ([], True)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    _wire(mock)
    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    assert body["deployment_frequency"]["sample_complete"] is True
    assert body["deployment_completeness"]["production_sample_complete"] is True
    called = {
        c.kwargs.get("workflow_id") or (c.args[2] if len(c.args) > 2 else None)
        for c in mock.list_workflow_runs.await_args_list
    }
    assert "deploy-frontend.yml" not in called


def test_churn_independent_of_undated_deployments(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    undated = _strip_all_timestamps(
        _prod(100, sha="a" * 40, created="2024-06-05T10:00:00Z")
    )
    mock.list_workflow_runs = AsyncMock(side_effect=_fe_runs([undated]))
    mock.list_pull_requests = AsyncMock(return_value=([], False))
    mock.list_pull_request_files = AsyncMock(return_value=([], False))
    mock.get_pull_request = AsyncMock(return_value={})
    mock.compare_commits = AsyncMock(return_value={"commits": [], "total_commits": 0})
    app.dependency_overrides[github_client] = lambda: mock

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    assert body["deployment_frequency"]["sample_complete"] is False
    assert body["code_churn"]["available"] is True
    assert body["code_churn"]["sample_complete"] is True
    assert body["code_churn"]["value"] == 0.0
    assert body["file_revisit_rate"]["available"] is True
    assert body["file_revisit_rate"]["sample_complete"] is True


def test_genuine_zero_df_still_complete_without_undated(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    mock.list_workflow_runs = AsyncMock(side_effect=_fe_runs([]))
    _wire(mock)

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    df = body["deployment_frequency"]
    assert df["available"] is True
    assert df["value"] == 0.0
    assert df["sample_complete"] is True
    assert body["deployment_completeness"]["unclassifiable_production_events"] == 0


def test_lead_time_partial_with_undated_baseline_candidate(client: TestClient) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{ORG}/{FRONTEND}", "name": FRONTEND}
    )
    baseline = _prod(
        110,
        sha="1" * 40,
        created="2024-06-02T10:00:00Z",
        completed="2024-06-02T10:15:00Z",
    )
    deploy = _prod(
        111,
        sha="2" * 40,
        created="2024-06-05T10:00:00Z",
        completed="2024-06-05T10:15:00Z",
        run_number=2,
    )
    undated = _strip_all_timestamps(
        _prod(112, sha="3" * 40, created="2024-06-06T10:00:00Z", run_number=3)
    )
    mock.list_workflow_runs = AsyncMock(side_effect=_fe_runs([baseline, deploy, undated]))
    _wire(mock)
    mock.compare_commits = AsyncMock(
        return_value={
            "total_commits": 1,
            "commits": [
                {
                    "sha": "4" * 40,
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

    body = client.get(_url(), params={"from": "2024-06-01", "to": "2024-06-08"}).json()
    lt = body["lead_time_for_changes"]
    assert lt["available"] is True
    assert lt["sample_count"] >= 1
    assert lt["sample_complete"] is False
    assert any("usable effective timestamp" in w for w in lt["warnings"])
    assert any("partial sample" in w.lower() for w in lt["warnings"])
