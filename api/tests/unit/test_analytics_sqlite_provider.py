"""Phase 7.0/7.1 — SQLite analytics provider and deployment adapter tests."""

from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.core.config import Settings
from app.core.deployment_workflows import list_all_deployment_workflows
from app.db.base import Base
from app.db.models import Repository, WorkflowRun
from app.db.models.sync import SyncCheckpoint, SyncEntityStatus
from app.db.session import get_engine, get_session_factory, init_db, shutdown_db
from app.schemas.repository import CatalogueRepository, UnifiedRepositoryCatalogue
from app.services.analytics_sqlite_deployment_adapter import (
    normalize_workflow_run,
    workflow_run_to_github_payload,
)
from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.deployment_service import DeploymentService
from app.services.dora_workflow_config import seed_icp_entries
from app.services.workflow_registry_store import WorkflowRegistryStore


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values = {
        "credentials_encryption_key": Fernet.generate_key().decode(),
        "credentials_file_path": str(tmp_path / "github_connection.enc"),
        "workflow_registry_file_path": str(tmp_path / "deployment_workflow_registry.enc"),
        "database_file_path": str(tmp_path / "nexora.db"),
        "workflow_registry_use_database": False,
        "analytics_read_from_sqlite": False,
        "analytics_sqlite_parity_compare": False,
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
def prepared(tmp_path: Path):
    settings = _settings(tmp_path)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())

    store = CredentialStore(settings)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation="indiacollab",
            personal_access_token="github_pat_phase7_do_not_leak",
            account_login="octocat",
            membership_verified=True,
        )
    )
    registry = WorkflowRegistryStore(settings)
    now = datetime.now(timezone.utc).isoformat()
    registry.save_entries(seed_icp_entries([], now=now))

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
                        id=7001,
                        name=name,
                        full_name=prod_fe.repository_full_name,
                        owner_login=owner,
                        accessible_via=[connection.connection_id],
                        organisations=[owner],
                    ),
                    CatalogueRepository(
                        id=7002,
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
        stamp = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)
        session.add(
            WorkflowRun(
                github_run_id=8801,
                repository_id=repo.id,
                github_workflow_id=42,
                run_number=7,
                run_attempt=1,
                head_sha="a" * 40,
                head_branch=prod_fe.expected_branch,
                status="completed",
                conclusion="success",
                name=prod_fe.workflow_name,
                path=prod_fe.workflow_path,
                html_url="https://github.com/example/actions/runs/8801",
                created_at=stamp,
                run_started_at=stamp,
                updated_at=stamp,
                completed_at=stamp,
                synced_at=datetime.now(timezone.utc),
                source_connection_id=connection.connection_id,
            )
        )
        # Branch mismatch — must be excluded by normalization.
        session.add(
            WorkflowRun(
                github_run_id=8802,
                repository_id=repo.id,
                head_sha="b" * 40,
                head_branch="feature/x",
                status="completed",
                conclusion="success",
                path=prod_fe.workflow_path,
                completed_at=stamp + timedelta(hours=1),
                created_at=stamp + timedelta(hours=1),
            )
        )
        session.add(
            SyncEntityStatus(
                repository_id=repo.id,
                entity_type="workflow_runs",
                completeness="complete",
                last_success_at=datetime.now(timezone.utc),
                last_attempt_at=datetime.now(timezone.utc),
                rows_upserted=1,
            )
        )
        session.add(
            SyncCheckpoint(
                scope_type="repository",
                scope_key=repo.full_name.lower(),
                entity_type="workflow_runs",
                watermark_at=stamp,
                updated_at=datetime.now(timezone.utc),
                cursor_json={"incomplete": False},
            )
        )
        session.commit()
        repo_id = repo.id
    finally:
        session.close()

    provider = AnalyticsSqliteDataProvider(settings, registry)
    try:
        yield settings, provider, prod_fe, repo_id, connection.connection_id
    finally:
        shutdown_db()


def test_feature_flag_defaults(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    assert settings.analytics_read_from_sqlite is False
    assert settings.analytics_sqlite_parity_compare is False


def test_provider_module_does_not_import_github_client() -> None:
    path = (
        Path(__file__).resolve().parents[2]
        / "app"
        / "services"
        / "analytics_sqlite_provider.py"
    )
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.add(node.module)
    assert "app.clients.github_client" not in imported
    assert not any(name.endswith("github_client") for name in imported)
    # Docstrings may mention GitHubClient as a forbidden dependency; imports must not.
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "GitHubClient":
            pytest.fail("GitHubClient name used in provider module AST")
        if isinstance(node, ast.Attribute) and node.attr == "GitHubClient":
            pytest.fail("GitHubClient attribute used in provider module AST")


def test_live_behaviour_unchanged_when_flags_disabled(prepared) -> None:
    settings, _provider, _prod_fe, _repo_id, _conn = prepared
    assert settings.analytics_read_from_sqlite is False
    # Engineering metrics service construction still requires a GitHub client —
    # flags do not alter that path. Smoke: Settings defaults keep live SoT.
    assert Settings.model_fields["analytics_read_from_sqlite"].default is False
    assert Settings.model_fields["analytics_sqlite_parity_compare"].default is False


def test_repository_and_organisation_scoping(prepared) -> None:
    _settings_obj, provider, prod_fe, _repo_id, _conn = prepared
    all_repos = provider.list_repositories()
    assert {r.full_name for r in all_repos} >= {prod_fe.repository_full_name, "acme/other"}

    owner = prod_fe.repository_full_name.split("/", 1)[0]
    org_scoped = provider.list_repositories(organisation=owner)
    assert all(
        r.owner_login.lower() == owner.lower()
        or any(link.org_login.lower() == owner.lower() for link in r.organisation_links)
        for r in org_scoped
    )
    assert prod_fe.repository_full_name in {r.full_name for r in org_scoped}

    one = provider.list_repositories(repository=prod_fe.repository_full_name)
    assert len(one) == 1
    assert one[0].full_name == prod_fe.repository_full_name

    found = provider.get_repository_by_full_name(prod_fe.repository_full_name)
    assert found is not None
    assert found.id == one[0].id


def test_workflow_run_retrieval_and_utc_date_filter(prepared) -> None:
    _settings_obj, provider, prod_fe, repo_id, _conn = prepared
    all_runs = provider.list_workflow_runs(repo_id)
    assert len(all_runs) == 2

    start = datetime(2026, 10, 15, 0, 0, 0, tzinfo=timezone.utc)
    end = datetime(2026, 10, 15, 12, 30, 0, tzinfo=timezone.utc)
    filtered = provider.list_workflow_runs(repo_id, range_from=start, range_to=end)
    assert len(filtered) == 1
    assert filtered[0].github_run_id == 8801
    # Outside window (exclusive end before second run).
    empty = provider.list_workflow_runs(
        repo_id,
        range_from=datetime(2026, 10, 16, tzinfo=timezone.utc),
        range_to=datetime(2026, 10, 17, tzinfo=timezone.utc),
    )
    assert empty == []
    # Normalized event timestamps are timezone-aware UTC.
    owner, _, name = prod_fe.repository_full_name.partition("/")
    result = provider.collect_normalized_deployments(
        owner=owner,
        repo=name,
        range_from=start,
        range_to=end,
    )
    assert len(result.events) == 1
    assert result.events[0].completed_at is not None
    assert result.events[0].completed_at.tzinfo is not None


def test_registry_eligibility_and_normalization_parity(prepared) -> None:
    _settings_obj, provider, prod_fe, repo_id, _conn = prepared
    workflows = provider.list_dora_eligible_workflows(prod_fe.repository_full_name)
    assert any(
        w.environment == "production" and w.component == "frontend" for w in workflows
    )

    session = get_session_factory()()
    try:
        row = session.scalar(
            select(WorkflowRun).where(WorkflowRun.github_run_id == 8801)
        )
        assert row is not None
        payload = workflow_run_to_github_payload(row)
        live = DeploymentService._normalize_run(
            payload,
            prod_fe,
            prod_fe.repository_full_name.split("/", 1)[0],
            prod_fe.repository_full_name.split("/", 1)[1],
        )
        adapted = normalize_workflow_run(
            row,
            workflow=prod_fe,
            owner=prod_fe.repository_full_name.split("/", 1)[0],
            repo=prod_fe.repository_full_name.split("/", 1)[1],
        )
    finally:
        session.close()

    assert live is not None and adapted is not None
    assert live.model_dump() == adapted.model_dump()
    assert live.deployment_id.endswith("/actions/8801")
    assert live.environment == "production"
    assert live.component == "frontend"
    assert live.status == "success"


def test_collect_normalized_deployments_excludes_branch_mismatch(prepared) -> None:
    _settings_obj, provider, prod_fe, _repo_id, _conn = prepared
    owner, _, name = prod_fe.repository_full_name.partition("/")
    result = provider.collect_normalized_deployments(owner=owner, repo=name)
    assert result.configured is True
    assert result.data_missing is False
    assert result.sync_status is not None
    assert result.sync_status.completeness == "complete"
    assert len(result.events) == 1
    assert result.events[0].run_id == 8801
    assert result.workflow_runs_loaded == 2


def test_partial_sync_flagged_explicitly(prepared) -> None:
    _settings_obj, provider, prod_fe, repo_id, _conn = prepared
    session = get_session_factory()()
    try:
        status = session.scalar(
            select(SyncEntityStatus).where(
                SyncEntityStatus.repository_id == repo_id,
                SyncEntityStatus.entity_type == "workflow_runs",
            )
        )
        assert status is not None
        status.completeness = "partial"
        status.error_summary = "pagination capped"
        checkpoint = session.scalar(
            select(SyncCheckpoint).where(
                SyncCheckpoint.scope_key == prod_fe.repository_full_name.lower()
            )
        )
        assert checkpoint is not None
        checkpoint.cursor_json = {"incomplete": True}
        session.commit()
    finally:
        session.close()

    owner, _, name = prod_fe.repository_full_name.partition("/")
    result = provider.collect_normalized_deployments(owner=owner, repo=name)
    assert result.data_incomplete is True
    assert result.sync_status is not None
    assert result.sync_status.completeness == "partial"
    assert result.sync_status.cursor_incomplete is True
    assert any("partial" in note.lower() for note in result.notes)


def test_missing_catalogue_repository(prepared) -> None:
    _settings_obj, provider, _prod_fe, _repo_id, _conn = prepared
    result = provider.collect_normalized_deployments(owner="nope", repo="missing")
    assert result.repository is None
    assert result.data_missing is True
    assert result.configured is False
    assert result.events == []
    assert any("must not fall back" in note for note in result.notes)


def test_missing_workflow_records(prepared) -> None:
    settings, provider, _prod_fe, _repo_id, _conn = prepared
    # acme/other has no DORA workflows and no runs.
    result = provider.collect_normalized_deployments(owner="acme", repo="other")
    assert result.repository is not None
    assert result.configured is False
    assert result.events == []
    assert result.eligible_workflows == []


def test_environment_filter_on_collection(prepared) -> None:
    _settings_obj, provider, prod_fe, _repo_id, _conn = prepared
    owner, _, name = prod_fe.repository_full_name.partition("/")
    prod = provider.collect_normalized_deployments(
        owner=owner, repo=name, environment="production"
    )
    assert len(prod.events) == 1
    none = provider.collect_normalized_deployments(
        owner=owner, repo=name, environment="development"
    )
    # Development workflows may be eligible but this run is production path only.
    assert none.events == [] or all(e.environment == "development" for e in none.events)
    assert all(e.run_id != 8801 for e in none.events)
