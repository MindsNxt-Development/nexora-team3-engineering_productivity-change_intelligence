"""Phase 4 — workflow-run SQLite synchronisation tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select, text

from app.core.config import Settings
from app.core.exceptions import GitHubAuthError, GitHubRateLimitError
from app.core.deployment_workflows import list_all_deployment_workflows
from app.db.base import Base
from app.db.models import Repository, RepositoryConnection, WorkflowRun
from app.db.models.sync import SyncCheckpoint, SyncJob
from app.db.session import get_engine, get_session_factory, init_db, shutdown_db
from app.dependencies import settings_dependency
from app.main import app
from app.schemas.workflow_registry import WorkflowRegistryEntry
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.dora_workflow_config import compute_dora_enabled, seed_icp_entries
from app.services.github_integration_service import GitHubIntegrationService
from app.services.workflow_registry_store import WorkflowRegistryStore, new_registry_id
from app.services.workflow_run_sync_service import WorkflowRunSyncService
from app.schemas.repository import CatalogueRepository, UnifiedRepositoryCatalogue


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values = {
        "credentials_encryption_key": Fernet.generate_key().decode(),
        "credentials_file_path": str(tmp_path / "github_connection.enc"),
        "workflow_registry_file_path": str(tmp_path / "deployment_workflow_registry.enc"),
        "database_file_path": str(tmp_path / "nexora.db"),
        "workflow_registry_use_database": False,
        "sync_workflow_runs_initial_days": 180,
        "sync_workflow_runs_overlap_days": 2,
        "sync_workflow_runs_max_pages_per_workflow": 3,
        "sync_workflow_runs_per_page": 2,
    }
    values.update(overrides)
    return Settings(**values)


def _raw_run(
    *,
    run_id: int,
    path: str,
    branch: str = "main",
    status: str = "completed",
    conclusion: str = "success",
    attempt: int = 1,
    created_at: str | None = None,
) -> dict[str, Any]:
    stamp = created_at or "2026-10-01T12:00:00Z"
    return {
        "id": run_id,
        "workflow_id": 99,
        "run_number": run_id,
        "run_attempt": attempt,
        "head_sha": f"{'a' * 39}{run_id % 10}",
        "head_branch": branch,
        "status": status,
        "conclusion": conclusion,
        "name": "Deploy",
        "path": path,
        "html_url": f"https://github.com/example/run/{run_id}",
        "created_at": stamp,
        "run_started_at": stamp,
        "updated_at": stamp,
        "completed_at": stamp,
    }


@pytest.fixture
def prepared(tmp_path: Path):
    settings = _settings(tmp_path)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())

    store = CredentialStore(settings)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation="indiacollab",
            personal_access_token="github_pat_sync_one_do_not_leak",
            account_login="octocat",
            membership_verified=True,
        )
    )
    registry = WorkflowRegistryStore(settings)
    now = datetime.now(timezone.utc).isoformat()
    registry.save_entries(seed_icp_entries([], now=now))

    # Persist one ICP frontend repo into catalogue tables.
    icp = list_all_deployment_workflows()[0]
    owner, _, name = icp.repository_full_name.partition("/")
    persistence = CataloguePersistenceService()
    session = get_session_factory()()
    try:
        persistence.persist_discovered_catalogue(
            session,
            UnifiedRepositoryCatalogue(
                repositories=[
                    CatalogueRepository(
                        id=1001,
                        name=name,
                        full_name=icp.repository_full_name,
                        owner_login=owner,
                        accessible_via=[connection.connection_id],
                        organisations=[owner],
                    )
                ],
                total_repositories=1,
            ),
            [connection],
        )
        session.commit()
    finally:
        session.close()

    integration = GitHubIntegrationService(settings, store)
    service = WorkflowRunSyncService(settings, integration, registry)
    try:
        yield settings, service, connection.connection_id, icp
    finally:
        shutdown_db()


@pytest.mark.asyncio
async def test_workflow_run_upsert_and_duplicate_ids(prepared) -> None:
    settings, service, _connection_id, icp = prepared
    path = icp.workflow_path
    branch = icp.expected_branch

    async def fake_list(owner, repo, workflow_id, **kwargs):
        page = kwargs.get("page", 1)
        if page == 1:
            return [
                _raw_run(run_id=501, path=path, branch=branch, attempt=1),
                _raw_run(run_id=501, path=path, branch=branch, attempt=1),
            ], False
        return [], False

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_workflow_runs",
            AsyncMock(side_effect=fake_list),
        )
        # Sync will call list for each eligible workflow on the repo.
        # Return empty for other workflows.
        async def selective(owner, repo, workflow_id, **kwargs):
            if str(workflow_id) == icp.workflow_filename:
                return await fake_list(owner, repo, workflow_id, **kwargs)
            return [], False

        mp.setattr(
            "app.clients.github_client.GitHubClient.list_workflow_runs",
            AsyncMock(side_effect=selective),
        )
        result = await service.sync_workflow_runs(mode="initial")

    assert result.status in {"succeeded", "partial"}
    session = get_session_factory()()
    try:
        count = session.scalar(select(func.count()).select_from(WorkflowRun))
        assert count == 1
        row = session.scalar(select(WorkflowRun).where(WorkflowRun.github_run_id == 501))
        assert row is not None
        assert row.path == path
    finally:
        session.close()


@pytest.mark.asyncio
async def test_updated_run_attempt_upserts(prepared) -> None:
    _settings_obj, service, _connection_id, icp = prepared

    async def first_pass(owner, repo, workflow_id, **kwargs):
        if str(workflow_id) != icp.workflow_filename:
            return [], False
        payload = _raw_run(
            run_id=777,
            path=icp.workflow_path,
            branch=icp.expected_branch,
            attempt=1,
            status="in_progress",
            conclusion="success",
        )
        payload["conclusion"] = None
        return [payload], False

    async def second_pass(owner, repo, workflow_id, **kwargs):
        if str(workflow_id) != icp.workflow_filename:
            return [], False
        return [
            _raw_run(
                run_id=777,
                path=icp.workflow_path,
                branch=icp.expected_branch,
                attempt=2,
                status="completed",
                conclusion="success",
            )
        ], False

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_workflow_runs",
            AsyncMock(side_effect=first_pass),
        )
        await service.sync_workflow_runs(mode="initial")
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_workflow_runs",
            AsyncMock(side_effect=second_pass),
        )
        result = await service.sync_workflow_runs(mode="incremental")

    assert result.records_updated >= 1 or result.records_inserted >= 1
    session = get_session_factory()()
    try:
        row = session.scalar(select(WorkflowRun).where(WorkflowRun.github_run_id == 777))
        assert row is not None
        assert row.run_attempt == 2
        assert row.status == "completed"
        assert row.conclusion == "success"
        assert session.scalar(select(func.count()).select_from(WorkflowRun)) == 1
    finally:
        session.close()


@pytest.mark.asyncio
async def test_initial_window_is_180_days_and_checkpoint_advances(prepared) -> None:
    settings, service, _connection_id, icp = prepared

    captured: list[str] = []

    async def capture(owner, repo, workflow_id, **kwargs):
        created = kwargs.get("created")
        if created:
            captured.append(created)
        return [], False

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_workflow_runs",
            AsyncMock(side_effect=capture),
        )
        before = datetime.now(timezone.utc)
        result = await service.sync_workflow_runs(mode="auto")
        after = datetime.now(timezone.utc)

    assert captured
    start_s, end_s = captured[0].split("..")
    start = datetime.fromisoformat(start_s).date()
    end = datetime.fromisoformat(end_s).date()
    span = (end - start).days
    assert 178 <= span <= 181
    assert result.repository_results
    assert result.repository_results[0].watermark_advanced is True

    session = get_session_factory()()
    try:
        checkpoint = session.scalar(select(SyncCheckpoint))
        assert checkpoint is not None
        assert checkpoint.watermark_at is not None
        watermark = checkpoint.watermark_at
        if watermark.tzinfo is None:
            watermark = watermark.replace(tzinfo=timezone.utc)
        assert before - timedelta(minutes=1) <= watermark <= after + timedelta(minutes=1)
    finally:
        session.close()


@pytest.mark.asyncio
async def test_incremental_overlap_and_failed_sync_keeps_watermark(prepared) -> None:
    _settings_obj, service, _connection_id, icp = prepared

    async def ok(owner, repo, workflow_id, **kwargs):
        return [], False

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_workflow_runs",
            AsyncMock(side_effect=ok),
        )
        await service.sync_workflow_runs(mode="initial")

    session = get_session_factory()()
    try:
        watermark = session.scalar(select(SyncCheckpoint)).watermark_at
    finally:
        session.close()

    async def boom(owner, repo, workflow_id, **kwargs):
        raise GitHubRateLimitError("rate limited", retry_after=30)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_workflow_runs",
            AsyncMock(side_effect=boom),
        )
        result = await service.sync_workflow_runs(mode="incremental")

    assert result.status in {"failed", "partial"}
    session = get_session_factory()()
    try:
        checkpoint = session.scalar(select(SyncCheckpoint))
        assert checkpoint.watermark_at == watermark
        assert checkpoint.cursor_json.get("incomplete") is True
    finally:
        session.close()


@pytest.mark.asyncio
async def test_multi_pat_failover(prepared, tmp_path: Path) -> None:
    settings, service, connection_a, icp = prepared
    store = CredentialStore(settings)
    connection_b = store.add_connection(
        StoredGitHubConnection(
            organisation="indiacollab",
            personal_access_token="github_pat_sync_two_do_not_leak",
            account_login="hubot",
            membership_verified=True,
        )
    )
    session = get_session_factory()()
    try:
        repo = session.scalar(select(Repository))
        assert repo is not None
        session.add(
            RepositoryConnection(
                repository_id=repo.id,
                connection_id=connection_b.connection_id,
            )
        )
        # Ensure meta exists for FK if needed — repository_connections FK to meta.
        from app.db.models import GitHubConnectionMeta

        if session.get(GitHubConnectionMeta, connection_b.connection_id) is None:
            session.add(
                GitHubConnectionMeta(
                    connection_id=connection_b.connection_id,
                    organisation="indiacollab",
                    status="connected",
                )
            )
        session.commit()
    finally:
        session.close()

    calls: list[str] = []
    first_connection_id: str | None = None
    original_build = service._integration.build_client_for

    def tracking_build(connection_id: str):
        nonlocal first_connection_id
        calls.append(connection_id)
        client = original_build(connection_id)
        if first_connection_id is None:
            first_connection_id = connection_id
        if connection_id == first_connection_id:
            client.list_workflow_runs = AsyncMock(
                side_effect=GitHubAuthError("bad token")
            )
        else:
            client.list_workflow_runs = AsyncMock(return_value=([], False))
        return client

    service._integration.build_client_for = tracking_build  # type: ignore[method-assign]
    result = await service.sync_workflow_runs(mode="initial")
    assert len(calls) >= 2
    assert first_connection_id in calls
    assert connection_b.connection_id in calls or connection_a in calls
    assert result.repository_results
    assert result.repository_results[0].connection_id != first_connection_id


@pytest.mark.asyncio
async def test_partial_failure_preserves_existing_runs(prepared) -> None:
    _settings_obj, service, _connection_id, icp = prepared

    async def seed(owner, repo, workflow_id, **kwargs):
        if str(workflow_id) != icp.workflow_filename:
            return [], False
        return [
            _raw_run(run_id=900, path=icp.workflow_path, branch=icp.expected_branch)
        ], False

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_workflow_runs",
            AsyncMock(side_effect=seed),
        )
        await service.sync_workflow_runs(mode="initial")

    async def fail_all(owner, repo, workflow_id, **kwargs):
        raise RuntimeError("boom")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_workflow_runs",
            AsyncMock(side_effect=fail_all),
        )
        await service.sync_workflow_runs(mode="incremental")

    session = get_session_factory()()
    try:
        assert session.scalar(select(func.count()).select_from(WorkflowRun)) == 1
        assert session.scalar(select(WorkflowRun.github_run_id)) == 900
    finally:
        session.close()


def test_dora_eligibility_unchanged_for_pending_rejected(prepared) -> None:
    _settings_obj, _service, _connection_id, _icp = prepared
    pending = WorkflowRegistryEntry(
        id=new_registry_id(),
        repository_full_name="acme/x",
        owner_login="acme",
        repository_name="x",
        workflow_path=".github/workflows/x.yml",
        workflow_filename="x.yml",
        environment="production",
        component="backend",
        expected_branch="main",
        status="pending",
        source="discovered",
        confidence="medium",
        dora_enabled=False,
    )
    rejected = pending.model_copy(update={"id": new_registry_id(), "status": "rejected"})
    assert compute_dora_enabled(pending) is False
    assert compute_dora_enabled(rejected) is False


def test_alembic_phase4_upgrade_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
    api_root = Path(__file__).resolve().parents[2]
    config = Config(str(api_root / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(config, "head")
    engine = create_engine(settings.database_url)
    tables = set(inspect(engine).get_table_names())
    assert "workflow_runs" in tables
    assert "sync_jobs" in tables
    assert "sync_checkpoints" in tables
    assert "sync_entity_status" in tables

    command.downgrade(config, "20261116_0003")
    tables = set(inspect(engine).get_table_names())
    assert "workflow_runs" not in tables
    assert "sync_jobs" not in tables
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == (
            "20261116_0003"
        )
    command.upgrade(config, "head")


def test_manual_sync_endpoint_exists(prepared, monkeypatch: pytest.MonkeyPatch) -> None:
    settings, service, _connection_id, icp = prepared

    async def ok(owner, repo, workflow_id, **kwargs):
        return [], False

    monkeypatch.setattr(
        "app.clients.github_client.GitHubClient.list_workflow_runs",
        AsyncMock(side_effect=ok),
    )
    monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    app.dependency_overrides[settings_dependency] = lambda: settings
    from app.dependencies import workflow_run_sync_service

    app.dependency_overrides[workflow_run_sync_service] = lambda: service
    with TestClient(app) as client:
        response = client.post("/api/v1/sync/workflow-runs?mode=initial")
    app.dependency_overrides.clear()
    assert response.status_code == 200
    body = response.json()
    assert body["entity_type"] == "workflow_runs"
    assert body["collection_scope"] == "dora_eligible_workflows"
    assert "job_id" in body
