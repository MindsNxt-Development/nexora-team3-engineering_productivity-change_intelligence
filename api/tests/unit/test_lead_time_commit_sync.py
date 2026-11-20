"""Phase 6 — lead-time commit snapshot synchronisation tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select, text

from app.core.config import Settings
from app.core.deployment_workflows import list_all_deployment_workflows
from app.core.exceptions import GitHubAuthError, GitHubRateLimitError
from app.db.base import Base
from app.db.models import (
    CommitPullRequest,
    CommitSnapshot,
    GitHubConnectionMeta,
    Repository,
    RepositoryConnection,
    WorkflowRun,
)
from app.db.models.sync import SyncCheckpoint, SyncEntityStatus
from app.db.session import get_engine, get_session_factory, init_db, shutdown_db
from app.dependencies import settings_dependency
from app.main import app
from app.schemas.repository import CatalogueRepository, UnifiedRepositoryCatalogue
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.dora_workflow_config import seed_icp_entries
from app.services.github_integration_service import GitHubIntegrationService
from app.services.lead_time_commit_sync_service import (
    CURSOR_SCHEMA_VERSION,
    LeadTimeCommitSyncService,
)
from app.services.workflow_registry_store import WorkflowRegistryStore


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values = {
        "credentials_encryption_key": Fernet.generate_key().decode(),
        "credentials_file_path": str(tmp_path / "github_connection.enc"),
        "workflow_registry_file_path": str(tmp_path / "deployment_workflow_registry.enc"),
        "database_file_path": str(tmp_path / "nexora.db"),
        "workflow_registry_use_database": False,
        "sync_lead_time_commits_initial_days": 180,
        "sync_lead_time_commits_overlap_days": 2,
        "sync_lead_time_max_compares_per_repo": 10,
        "sync_lead_time_max_commit_pr_lookups": 5,
        "sync_lead_time_commit_pr_per_page": 5,
        "sync_lead_time_workflow_runs_max_pages": 3,
        "sync_lead_time_workflow_runs_per_page": 50,
        "metrics_baseline_lookback_days": 90,
    }
    values.update(overrides)
    return Settings(**values)


def _iso(days_ago: float = 0) -> str:
    stamp = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return stamp.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _sha(char: str) -> str:
    return (char * 40)[:40]


def _raw_commit(
    sha: str,
    *,
    author_date: str | None = None,
    committer_date: str | None = None,
    message: str = "feat: change",
    parents: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    commit_block: dict[str, Any] = {
        "message": message,
        "author": {"date": author_date} if author_date else {},
        "committer": {"date": committer_date} if committer_date else {},
    }
    return {
        "sha": sha,
        "commit": commit_block,
        "parents": parents if parents is not None else [{"sha": "p" * 40}],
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
            personal_access_token="github_pat_lt_sync_one_do_not_leak",
            account_login="octocat",
            membership_verified=True,
        )
    )
    registry = WorkflowRegistryStore(settings)
    now = datetime.now(timezone.utc).isoformat()
    registry.save_entries(seed_icp_entries([], now=now))

    # Use production frontend ICP workflow.
    prod_fe = next(
        wf
        for wf in list_all_deployment_workflows()
        if wf.environment == "production" and wf.component == "frontend"
    )
    owner, _, name = prod_fe.repository_full_name.partition("/")
    persistence = CataloguePersistenceService()
    session = get_session_factory()()
    try:
        persistence.persist_discovered_catalogue(
            session,
            UnifiedRepositoryCatalogue(
                repositories=[
                    CatalogueRepository(
                        id=3001,
                        name=name,
                        full_name=prod_fe.repository_full_name,
                        owner_login=owner,
                        accessible_via=[connection.connection_id],
                        organisations=[owner],
                    ),
                    # Non-DORA catalogue repo should be ignored by sync scope.
                    CatalogueRepository(
                        id=3002,
                        name="other",
                        full_name="acme/other",
                        owner_login="acme",
                        accessible_via=[connection.connection_id],
                        organisations=["acme"],
                    ),
                ],
                total_repositories=2,
            ),
            [connection],
        )
        session.commit()
        repo = session.scalar(
            select(Repository).where(
                Repository.full_name == prod_fe.repository_full_name
            )
        )
        assert repo is not None
        # Seed two production successes (baseline + current) inside window.
        baseline_at = datetime.now(timezone.utc) - timedelta(days=5)
        current_at = datetime.now(timezone.utc) - timedelta(days=1)
        session.add_all(
            [
                WorkflowRun(
                    github_run_id=101,
                    repository_id=repo.id,
                    head_sha=_sha("a"),
                    head_branch=prod_fe.expected_branch,
                    status="completed",
                    conclusion="success",
                    path=prod_fe.workflow_path,
                    created_at=baseline_at,
                    completed_at=baseline_at,
                    synced_at=datetime.now(timezone.utc),
                ),
                WorkflowRun(
                    github_run_id=102,
                    repository_id=repo.id,
                    head_sha=_sha("b"),
                    head_branch=prod_fe.expected_branch,
                    status="completed",
                    conclusion="success",
                    path=prod_fe.workflow_path,
                    created_at=current_at,
                    completed_at=current_at,
                    synced_at=datetime.now(timezone.utc),
                ),
            ]
        )
        session.commit()
        repo_id = repo.id
    finally:
        session.close()

    integration = GitHubIntegrationService(settings, store)
    service = LeadTimeCommitSyncService(settings, integration, registry)
    try:
        yield settings, service, connection.connection_id, prod_fe, repo_id
    finally:
        shutdown_db()


def _compare_payload(commits: list[dict[str, Any]], *, total: int | None = None) -> dict[str, Any]:
    return {
        "commits": commits,
        "total_commits": total if total is not None else len(commits),
        "ahead_by": total if total is not None else len(commits),
    }


@pytest.mark.asyncio
async def test_snapshot_and_pr_association_upserts(prepared) -> None:
    _settings_obj, service, _conn, prod_fe, _repo_id = prepared
    commits = [
        _raw_commit(
            _sha("1"),
            author_date=_iso(3),
            message="feat: one\n\nbody",
            parents=[{"sha": "p1"}, {"sha": "p2"}],  # merge
        ),
        _raw_commit(_sha("1"), author_date=_iso(3)),  # duplicate SHA in compare
        _raw_commit(
            _sha("2"),
            author_date=None,
            committer_date=_iso(2),
            message="fix: two",
        ),
    ]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.compare_commits",
            AsyncMock(return_value=_compare_payload(commits)),
        )
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_commit_pull_requests",
            AsyncMock(
                side_effect=[
                    ([{"number": 11}, {"number": 12}], False),
                    ([{"number": 21}], False),
                ]
            ),
        )
        result = await service.sync_lead_time_commits(mode="initial")

    assert result.status == "succeeded"
    assert result.entity_type == "commit_snapshots"
    assert result.collection_scope == "dora_eligible_repositories"
    assert result.compares_attempted == 1
    assert result.records_fetched == 2

    session = get_session_factory()()
    try:
        snaps = list(session.scalars(select(CommitSnapshot)).all())
        assert len(snaps) == 2
        by_sha = {row.sha: row for row in snaps}
        assert by_sha[_sha("1")].is_merge_commit is True
        assert by_sha[_sha("1")].parent_count == 2
        assert by_sha[_sha("1")].message_subject == "feat: one"
        assert by_sha[_sha("1")].author_date is not None
        # Committer fallback when author missing.
        assert by_sha[_sha("2")].author_date is None
        assert by_sha[_sha("2")].committer_date is not None
        assert by_sha[_sha("2")].is_merge_commit is False
        links = list(session.scalars(select(CommitPullRequest)).all())
        assert {(item.sha, item.pr_number) for item in links} == {
            (_sha("1"), 11),
            (_sha("1"), 12),
            (_sha("2"), 21),
        }
        # No sensitive / patch columns.
        assert not hasattr(CommitSnapshot, "patch")
        assert not hasattr(CommitSnapshot, "author_email")
    finally:
        session.close()


@pytest.mark.asyncio
async def test_initial_180_day_window_and_baseline_lookback(prepared) -> None:
    settings, service, _conn, prod_fe, repo_id = prepared
    # Add a baseline outside the 180d window but inside lookback relative to an
    # older current deploy — seed an older pair via live fetch path by clearing DB runs
    # and capturing created filter on live list.
    session = get_session_factory()()
    try:
        for row in session.scalars(select(WorkflowRun)).all():
            session.delete(row)
        session.commit()
    finally:
        session.close()

    captured_created: list[str] = []

    async def list_runs(owner, repo, workflow_id, **kwargs):
        created = kwargs.get("created")
        if created:
            captured_created.append(created)
        # Only respond for production frontend filename.
        if str(workflow_id) != prod_fe.workflow_filename:
            return [], False
        now = datetime.now(timezone.utc)
        return [
            {
                "id": 201,
                "head_sha": _sha("a"),
                "head_branch": prod_fe.expected_branch,
                "status": "completed",
                "conclusion": "success",
                "created_at": (now - timedelta(days=10)).isoformat().replace("+00:00", "Z"),
                "completed_at": (now - timedelta(days=10)).isoformat().replace("+00:00", "Z"),
            },
            {
                "id": 202,
                "head_sha": _sha("b"),
                "head_branch": prod_fe.expected_branch,
                "status": "completed",
                "conclusion": "success",
                "created_at": (now - timedelta(days=2)).isoformat().replace("+00:00", "Z"),
                "completed_at": (now - timedelta(days=2)).isoformat().replace("+00:00", "Z"),
            },
        ], False

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_workflow_runs",
            AsyncMock(side_effect=list_runs),
        )
        mp.setattr(
            "app.clients.github_client.GitHubClient.compare_commits",
            AsyncMock(
                return_value=_compare_payload(
                    [_raw_commit(_sha("9"), author_date=_iso(3))]
                )
            ),
        )
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_commit_pull_requests",
            AsyncMock(return_value=([], False)),
        )
        result = await service.sync_lead_time_commits(mode="initial")

    assert result.repository_results
    span = (
        result.repository_results[0].range_to - result.repository_results[0].range_from
    ).days
    assert 178 <= span <= 181
    assert captured_created
    start_s, end_s = captured_created[0].split("..")
    start = datetime.fromisoformat(start_s).date()
    end = datetime.fromisoformat(end_s).date()
    # Fetch window includes baseline lookback beyond the 180d sync window.
    assert (end - start).days >= 180 + settings.metrics_baseline_lookback_days - 2
    assert result.records_fetched == 1


@pytest.mark.asyncio
async def test_incremental_overlap_and_checkpoint(prepared) -> None:
    _settings_obj, service, _conn, _prod_fe, _repo_id = prepared
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.compare_commits",
            AsyncMock(
                return_value=_compare_payload(
                    [_raw_commit(_sha("c"), author_date=_iso(2))]
                )
            ),
        )
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_commit_pull_requests",
            AsyncMock(return_value=([], False)),
        )
        first = await service.sync_lead_time_commits(mode="initial")
    assert first.repository_results[0].watermark_advanced is True

    session = get_session_factory()()
    try:
        watermark = session.scalar(
            select(SyncCheckpoint).where(
                SyncCheckpoint.entity_type == "commit_snapshots"
            )
        ).watermark_at
        cursor = session.scalar(
            select(SyncCheckpoint).where(
                SyncCheckpoint.entity_type == "commit_snapshots"
            )
        ).cursor_json
        assert cursor["version"] == CURSOR_SCHEMA_VERSION
        assert cursor["incomplete"] is False
    finally:
        session.close()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.compare_commits",
            AsyncMock(
                return_value=_compare_payload(
                    [_raw_commit(_sha("c"), author_date=_iso(1), message="updated")]
                )
            ),
        )
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_commit_pull_requests",
            AsyncMock(return_value=([], False)),
        )
        second = await service.sync_lead_time_commits(mode="incremental")

    assert second.repository_results[0].range_from is not None
    session = get_session_factory()()
    try:
        assert session.scalar(select(func.count()).select_from(CommitSnapshot)) == 1
        row = session.scalar(select(CommitSnapshot))
        assert row is not None
        assert row.message_subject == "updated"
        new_wm = session.scalar(
            select(SyncCheckpoint).where(
                SyncCheckpoint.entity_type == "commit_snapshots"
            )
        ).watermark_at
        assert new_wm is not None
        if watermark.tzinfo is None:
            watermark = watermark.replace(tzinfo=timezone.utc)
        if new_wm.tzinfo is None:
            new_wm = new_wm.replace(tzinfo=timezone.utc)
        assert new_wm >= watermark
    finally:
        session.close()


@pytest.mark.asyncio
async def test_compare_truncation_keeps_partial_and_blocks_watermark(prepared) -> None:
    _settings_obj, service, _conn, _prod_fe, _repo_id = prepared
    commits = [
        _raw_commit(("x" * 39) + str(i), author_date=_iso(1)) for i in range(3)
    ]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.compare_commits",
            AsyncMock(return_value=_compare_payload(commits, total=300)),
        )
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_commit_pull_requests",
            AsyncMock(return_value=([], False)),
        )
        result = await service.sync_lead_time_commits(mode="initial")

    assert result.status == "partial"
    assert result.compares_truncated == 1
    assert result.repository_results[0].watermark_advanced is False
    assert result.repository_results[0].snapshots_complete is False
    session = get_session_factory()()
    try:
        assert session.scalar(select(func.count()).select_from(CommitSnapshot)) == 3
        checkpoint = session.scalar(
            select(SyncCheckpoint).where(
                SyncCheckpoint.entity_type == "commit_snapshots"
            )
        )
        assert checkpoint.watermark_at is None or checkpoint.cursor_json["incomplete"] is True
        assert checkpoint.cursor_json["version"] == CURSOR_SCHEMA_VERSION
        assert checkpoint.cursor_json["incomplete_pairs"]
        assert checkpoint.cursor_json["incomplete_pairs"][0]["status"] == "truncated"
        assert (
            checkpoint.cursor_json["incomplete_pairs"][0]["commits_returned"] == 3
        )
        assert (
            checkpoint.cursor_json["incomplete_pairs"][0]["commits_total_reported"]
            == 300
        )
    finally:
        session.close()


@pytest.mark.asyncio
async def test_pr_lookup_failure_does_not_fail_snapshots(prepared) -> None:
    _settings_obj, service, _conn, _prod_fe, _repo_id = prepared
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.compare_commits",
            AsyncMock(
                return_value=_compare_payload(
                    [_raw_commit(_sha("d"), author_date=_iso(1))]
                )
            ),
        )
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_commit_pull_requests",
            AsyncMock(side_effect=RuntimeError("lookup boom")),
        )
        result = await service.sync_lead_time_commits(mode="initial")

    # Snapshots succeeded; PR associations incomplete independently.
    assert result.records_fetched == 1
    assert result.repository_results[0].snapshots_complete is True
    assert result.repository_results[0].pr_associations_complete is False
    assert result.repository_results[0].watermark_advanced is True
    session = get_session_factory()()
    try:
        assert session.scalar(select(func.count()).select_from(CommitSnapshot)) == 1
        pr_status = session.scalar(
            select(SyncEntityStatus).where(
                SyncEntityStatus.entity_type == "commit_pull_requests"
            )
        )
        assert pr_status is not None
        assert pr_status.completeness == "partial"
        snap_status = session.scalar(
            select(SyncEntityStatus).where(
                SyncEntityStatus.entity_type == "commit_snapshots"
            )
        )
        assert snap_status is not None
        assert snap_status.completeness == "complete"
    finally:
        session.close()


@pytest.mark.asyncio
async def test_rate_limit_preserves_data_and_watermark(prepared) -> None:
    _settings_obj, service, _conn, _prod_fe, _repo_id = prepared
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.compare_commits",
            AsyncMock(
                return_value=_compare_payload(
                    [_raw_commit(_sha("e"), author_date=_iso(1))]
                )
            ),
        )
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_commit_pull_requests",
            AsyncMock(return_value=([], False)),
        )
        await service.sync_lead_time_commits(mode="initial")

    session = get_session_factory()()
    try:
        watermark = session.scalar(
            select(SyncCheckpoint).where(
                SyncCheckpoint.entity_type == "commit_snapshots"
            )
        ).watermark_at
        assert session.scalar(select(func.count()).select_from(CommitSnapshot)) == 1
    finally:
        session.close()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.compare_commits",
            AsyncMock(side_effect=GitHubRateLimitError("rate limited", retry_after=30)),
        )
        result = await service.sync_lead_time_commits(mode="incremental")

    assert result.status in {"failed", "partial"}
    session = get_session_factory()()
    try:
        assert session.scalar(select(func.count()).select_from(CommitSnapshot)) == 1
        checkpoint = session.scalar(
            select(SyncCheckpoint).where(
                SyncCheckpoint.entity_type == "commit_snapshots"
            )
        )
        assert checkpoint.watermark_at == watermark
        assert checkpoint.cursor_json.get("incomplete") is True
    finally:
        session.close()


@pytest.mark.asyncio
async def test_multi_pat_failover(prepared) -> None:
    settings, service, connection_a, prod_fe, _repo_id = prepared
    store = CredentialStore(settings)
    connection_b = store.add_connection(
        StoredGitHubConnection(
            organisation="indiacollab",
            personal_access_token="github_pat_lt_sync_two_do_not_leak",
            account_login="hubot",
            membership_verified=True,
        )
    )
    session = get_session_factory()()
    try:
        repo = session.scalar(
            select(Repository).where(
                Repository.full_name == prod_fe.repository_full_name
            )
        )
        assert repo is not None
        if session.get(GitHubConnectionMeta, connection_b.connection_id) is None:
            session.add(
                GitHubConnectionMeta(
                    connection_id=connection_b.connection_id,
                    organisation="indiacollab",
                    status="connected",
                )
            )
        session.add(
            RepositoryConnection(
                repository_id=repo.id,
                connection_id=connection_b.connection_id,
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
            client.compare_commits = AsyncMock(side_effect=GitHubAuthError("bad token"))
        else:
            client.compare_commits = AsyncMock(
                return_value=_compare_payload(
                    [_raw_commit(_sha("f"), author_date=_iso(1))]
                )
            )
            client.list_commit_pull_requests = AsyncMock(return_value=([], False))
        return client

    service._integration.build_client_for = tracking_build  # type: ignore[method-assign]
    result = await service.sync_lead_time_commits(mode="initial")
    assert len(calls) >= 2
    assert result.repositories_selected == 1
    assert result.repository_results[0].connection_id != first_connection_id
    session = get_session_factory()()
    try:
        assert session.scalar(select(func.count()).select_from(CommitSnapshot)) == 1
    finally:
        session.close()


@pytest.mark.asyncio
async def test_dora_eligible_scope_only(prepared) -> None:
    _settings_obj, service, _conn, prod_fe, _repo_id = prepared
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.compare_commits",
            AsyncMock(
                return_value=_compare_payload(
                    [_raw_commit(_sha("g"), author_date=_iso(1))]
                )
            ),
        )
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_commit_pull_requests",
            AsyncMock(return_value=([], False)),
        )
        result = await service.sync_lead_time_commits(mode="initial")

    names = {item.repository_full_name for item in result.repository_results}
    assert prod_fe.repository_full_name in names
    assert "acme/other" not in names
    assert result.repositories_selected == 1


@pytest.mark.asyncio
async def test_identical_sha_redeploy_skips_compare(prepared) -> None:
    _settings_obj, service, _conn, prod_fe, repo_id = prepared
    session = get_session_factory()()
    try:
        for row in session.scalars(select(WorkflowRun)).all():
            session.delete(row)
        now = datetime.now(timezone.utc)
        session.add_all(
            [
                WorkflowRun(
                    github_run_id=301,
                    repository_id=repo_id,
                    head_sha=_sha("z"),
                    head_branch=prod_fe.expected_branch,
                    status="completed",
                    conclusion="success",
                    path=prod_fe.workflow_path,
                    completed_at=now - timedelta(days=3),
                    created_at=now - timedelta(days=3),
                ),
                WorkflowRun(
                    github_run_id=302,
                    repository_id=repo_id,
                    head_sha=_sha("z"),
                    head_branch=prod_fe.expected_branch,
                    status="completed",
                    conclusion="success",
                    path=prod_fe.workflow_path,
                    completed_at=now - timedelta(days=1),
                    created_at=now - timedelta(days=1),
                ),
            ]
        )
        session.commit()
    finally:
        session.close()

    compare_mock = AsyncMock()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.compare_commits",
            compare_mock,
        )
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_commit_pull_requests",
            AsyncMock(return_value=([], False)),
        )
        result = await service.sync_lead_time_commits(mode="initial")

    compare_mock.assert_not_called()
    assert result.compares_attempted == 0
    assert result.records_fetched == 0
    assert result.status == "succeeded"


def test_alembic_phase6_upgrade_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
    api_root = Path(__file__).resolve().parents[2]
    config = Config(str(api_root / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(config, "head")
    engine = create_engine(settings.database_url)
    tables = set(inspect(engine).get_table_names())
    assert "commit_snapshots" in tables
    assert "commit_pull_requests" in tables
    assert "pull_requests" in tables

    command.downgrade(config, "20261116_0005")
    tables = set(inspect(engine).get_table_names())
    assert "commit_snapshots" not in tables
    assert "commit_pull_requests" not in tables
    assert "pull_requests" in tables
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == (
            "20261116_0005"
        )
    command.upgrade(config, "head")


def test_manual_sync_endpoint_exists(prepared, monkeypatch: pytest.MonkeyPatch) -> None:
    settings, service, _conn, _prod_fe, _repo_id = prepared
    monkeypatch.setattr(
        "app.clients.github_client.GitHubClient.compare_commits",
        AsyncMock(return_value=_compare_payload([])),
    )
    monkeypatch.setattr(
        "app.clients.github_client.GitHubClient.list_commit_pull_requests",
        AsyncMock(return_value=([], False)),
    )
    monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    app.dependency_overrides[settings_dependency] = lambda: settings
    from app.dependencies import lead_time_commit_sync_service

    app.dependency_overrides[lead_time_commit_sync_service] = lambda: service
    with TestClient(app) as client:
        response = client.post("/api/v1/sync/lead-time-commits?mode=initial")
    app.dependency_overrides.clear()
    assert response.status_code == 200
    body = response.json()
    assert body["entity_type"] == "commit_snapshots"
    assert body["job_type"] == "lead_time_commits_sync"
    assert body["collection_scope"] == "dora_eligible_repositories"
    assert "compares_attempted" in body
    assert "commit_pr_links_fetched" in body
    assert body.get("job_id") is not None
