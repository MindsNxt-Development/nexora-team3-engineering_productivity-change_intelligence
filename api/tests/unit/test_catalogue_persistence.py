"""Phase 2 — organisation / repository / multi-PAT catalogue persistence."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from sqlalchemy import func, inspect, select, text

from app.clients.github_client import GitHubClient, OrganisationDiscoveryResult
from app.core.config import Settings
from app.core.exceptions import GitHubRateLimitError
from app.db.base import Base
from app.db.models import (
    GitHubConnectionMeta,
    Organisation,
    Repository,
    RepositoryConnection,
    RepositoryOrganisation,
)
from app.db.session import get_engine, get_session_factory, init_db, shutdown_db
from app.schemas.github import OrganisationOption
from app.schemas.repository import (
    CatalogueRepository,
    ConnectionDiscoveryResult,
    OrganisationRepositoryDiscovery,
    RepositorySummary,
    UnifiedRepositoryCatalogue,
)
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.github_integration_service import GitHubIntegrationService
from app.services.repository_service import RepositoryService
from app.services.unified_catalogue_service import UnifiedCatalogueService

PAT_1 = "github_pat_persist_one_do_not_leak"
PAT_2 = "github_pat_persist_two_do_not_leak"
ORG_A = "acme-org"
ORG_B = "beta-org"


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values = {
        "credentials_encryption_key": Fernet.generate_key().decode(),
        "credentials_file_path": str(tmp_path / "github_connection.enc"),
        "workflow_registry_file_path": str(tmp_path / "deployment_workflow_registry.enc"),
        "database_file_path": str(tmp_path / "nexora.db"),
        "catalogue_persist_enabled": True,
        "catalogue_read_from_database": False,
    }
    values.update(overrides)
    return Settings(**values)


def _repo(
    *,
    repo_id: int,
    owner: str,
    name: str,
) -> RepositorySummary:
    return RepositorySummary(
        id=repo_id,
        name=name,
        full_name=f"{owner}/{name}",
        owner_login=owner,
        private=False,
        visibility="public",
        default_branch="main",
    )


def _catalogue_entry(
    summary: RepositorySummary,
    *,
    accessible_via: list[str],
    organisations: list[str],
) -> CatalogueRepository:
    return CatalogueRepository(
        **summary.model_dump(),
        accessible_via=accessible_via,
        organisations=organisations,
    )


def _discovery(
    organisation: str,
    repositories: list[RepositorySummary],
) -> OrganisationRepositoryDiscovery:
    return OrganisationRepositoryDiscovery(
        organisation=organisation,
        repositories=repositories,
        total_discovered=len(repositories),
        eligible_count=len(repositories),
        discovery_complete=True,
        pages_fetched=1,
        truncated=False,
    )


def _alembic_config(database_path: Path) -> Config:
    api_root = Path(__file__).resolve().parents[2]
    config = Config(str(api_root / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


@pytest.fixture
def db_session(tmp_path: Path):
    settings = _settings(tmp_path)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    session = get_session_factory()()
    try:
        yield session, settings
        session.commit()
    finally:
        session.close()
        shutdown_db()


def test_organisation_and_repository_upserts(db_session) -> None:
    session, _settings = db_session
    service = CataloguePersistenceService()

    service.upsert_organisation(session, login=ORG_A, name="Acme")
    service.upsert_organisation(session, login=ORG_A, name="Acme Org")
    repo = service.upsert_repository(session, _repo(repo_id=101, owner=ORG_A, name="alpha"))
    again = service.upsert_repository(
        session,
        _repo(repo_id=101, owner=ORG_A, name="alpha"),
    )
    session.commit()

    orgs = session.scalars(select(Organisation)).all()
    assert len(orgs) == 1
    assert orgs[0].name == "Acme Org"
    assert repo.id == again.id
    assert session.scalar(select(func.count()).select_from(Repository)) == 1


def test_duplicate_repository_merges_across_pats(db_session) -> None:
    session, _settings = db_session
    service = CataloguePersistenceService()
    conn_a = StoredGitHubConnection(
        connection_id="conn-a",
        organisation=ORG_A,
        personal_access_token=PAT_1,
        account_login="octocat",
        membership_verified=True,
    )
    conn_b = StoredGitHubConnection(
        connection_id="conn-b",
        organisation=ORG_A,
        personal_access_token=PAT_2,
        account_login="hubot",
        membership_verified=True,
    )
    summary = _repo(repo_id=7, owner=ORG_A, name="shared")
    catalogue = UnifiedRepositoryCatalogue(
        repositories=[
            _catalogue_entry(
                summary,
                accessible_via=["conn-a", "conn-b"],
                organisations=[ORG_A],
            )
        ],
        total_repositories=1,
        discovery_complete=True,
    )
    service.persist_discovered_catalogue(session, catalogue, [conn_a, conn_b])
    session.commit()

    assert session.scalar(select(func.count()).select_from(Repository)) == 1
    links = session.scalars(select(RepositoryConnection)).all()
    assert {link.connection_id for link in links} == {"conn-a", "conn-b"}
    assert session.scalar(select(func.count()).select_from(RepositoryOrganisation)) == 1


def test_organisation_associations_and_load_reconstruction(db_session) -> None:
    session, _settings = db_session
    service = CataloguePersistenceService()
    connection = StoredGitHubConnection(
        connection_id="conn-a",
        organisation=ORG_A,
        personal_access_token=PAT_1,
        account_login="octocat",
        membership_verified=True,
    )
    catalogue = UnifiedRepositoryCatalogue(
        repositories=[
            _catalogue_entry(
                _repo(repo_id=1, owner=ORG_A, name="alpha"),
                accessible_via=["conn-a"],
                organisations=[ORG_A, ORG_B],
            )
        ],
        total_repositories=1,
        discovery_complete=True,
    )
    # ORG_B association requires the organisation row.
    service.upsert_organisation(session, login=ORG_B, name="Beta")
    service.persist_discovered_catalogue(session, catalogue, [connection])
    session.commit()

    loaded = service.load_catalogue_repositories(session)
    assert len(loaded) == 1
    assert loaded[0].full_name == f"{ORG_A}/alpha"
    assert loaded[0].accessible_via == ["conn-a"]
    assert set(loaded[0].organisations) == {ORG_A, ORG_B}


def test_empty_rate_limit_discovery_preserves_history(db_session) -> None:
    session, _settings = db_session
    service = CataloguePersistenceService()
    connection = StoredGitHubConnection(
        connection_id="conn-a",
        organisation=ORG_A,
        personal_access_token=PAT_1,
        account_login="octocat",
        membership_verified=True,
    )
    first = UnifiedRepositoryCatalogue(
        repositories=[
            _catalogue_entry(
                _repo(repo_id=1, owner=ORG_A, name="alpha"),
                accessible_via=["conn-a"],
                organisations=[ORG_A],
            )
        ],
        total_repositories=1,
        discovery_complete=True,
    )
    service.persist_discovered_catalogue(session, first, [connection])
    session.commit()

    empty = UnifiedRepositoryCatalogue(
        repositories=[],
        total_repositories=0,
        discovery_complete=False,
        truncated=True,
        warnings=["rate limited"],
        connection_results=[
            ConnectionDiscoveryResult(
                connection_id="conn-a",
                organisation=ORG_A,
                status="error",
                discovery_complete=False,
                truncated=True,
            )
        ],
    )
    service.persist_discovered_catalogue(session, empty, [connection])
    session.commit()

    assert session.scalar(select(func.count()).select_from(Repository)) == 1
    assert session.scalar(select(func.count()).select_from(RepositoryConnection)) == 1


@pytest.mark.asyncio
async def test_disconnect_removes_access_not_repositories(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    init_db(settings)
    from app.db.session import get_engine

    Base.metadata.create_all(bind=get_engine())

    store = CredentialStore(settings)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation=ORG_A,
            personal_access_token=PAT_1,
            account_login="octocat",
            membership_verified=True,
        )
    )
    persistence = CataloguePersistenceService()
    session = get_session_factory()()
    try:
        persistence.persist_discovered_catalogue(
            session,
            UnifiedRepositoryCatalogue(
                repositories=[
                    _catalogue_entry(
                        _repo(repo_id=1, owner=ORG_A, name="alpha"),
                        accessible_via=[connection.connection_id],
                        organisations=[ORG_A],
                    )
                ],
                total_repositories=1,
            ),
            [connection],
        )
        session.commit()
    finally:
        session.close()

    integration = GitHubIntegrationService(settings, store, persistence)
    await integration.disconnect_connection(connection.connection_id)

    session = get_session_factory()()
    try:
        assert session.scalar(select(func.count()).select_from(Repository)) == 1
        assert session.scalar(select(func.count()).select_from(RepositoryConnection)) == 0
        assert session.get(GitHubConnectionMeta, connection.connection_id) is None
    finally:
        session.close()
        shutdown_db()


@pytest.mark.asyncio
async def test_live_catalogue_write_through_and_optional_db_read(tmp_path: Path) -> None:
    settings = _settings(tmp_path, catalogue_read_from_database=True)
    init_db(settings)
    from app.db.session import get_engine

    Base.metadata.create_all(bind=get_engine())
    store = CredentialStore(settings)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation=ORG_A,
            personal_access_token=PAT_1,
            account_login="octocat",
            membership_verified=True,
        )
    )
    integration = GitHubIntegrationService(settings, store)
    service = UnifiedCatalogueService(settings, integration)

    async def fake_discover(self: RepositoryService):
        return _discovery(ORG_A, [_repo(repo_id=42, owner=ORG_A, name="alpha")])

    with (
        patch.object(
            GitHubClient,
            "discover_eligible_organisations",
            new=AsyncMock(
                return_value=OrganisationDiscoveryResult(
                    user={"login": "octocat"},
                    eligible_organisations=(
                        OrganisationOption(login=ORG_A, name="Acme", role="member"),
                    ),
                    memberships_by_login={},
                )
            ),
        ),
        patch.object(RepositoryService, "discover_organisation_repositories", new=fake_discover),
    ):
        result = await service.get_catalogue()

    assert result.total_repositories == 1
    assert result.repositories[0].full_name == f"{ORG_A}/alpha"
    assert connection.connection_id in result.repositories[0].accessible_via

    session = get_session_factory()()
    try:
        assert session.scalar(select(func.count()).select_from(Repository)) == 1
        assert session.scalar(
            select(Repository.github_id).where(Repository.full_name == f"{ORG_A}/alpha")
        ) == 42
    finally:
        session.close()
        shutdown_db()


@pytest.mark.asyncio
async def test_partial_rate_limit_does_not_erase_other_pat_mappings(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    init_db(settings)
    from app.db.session import get_engine

    Base.metadata.create_all(bind=get_engine())
    store = CredentialStore(settings)
    first = store.add_connection(
        StoredGitHubConnection(
            organisation=ORG_A,
            personal_access_token=PAT_1,
            account_login="octocat",
            membership_verified=True,
        )
    )
    second = store.add_connection(
        StoredGitHubConnection(
            organisation=ORG_B,
            personal_access_token=PAT_2,
            account_login="hubot",
            membership_verified=True,
        )
    )
    integration = GitHubIntegrationService(settings, store)
    service = UnifiedCatalogueService(settings, integration)

    shared = _repo(repo_id=9, owner=ORG_A, name="shared")

    async def fake_discover(self: RepositoryService):
        org = self._github.organisation
        if org == ORG_A:
            return _discovery(ORG_A, [shared])
        raise GitHubRateLimitError("rate limited")

    with (
        patch.object(
            GitHubClient,
            "discover_eligible_organisations",
            new=AsyncMock(
                side_effect=[
                    OrganisationDiscoveryResult(
                        user={"login": "octocat"},
                        eligible_organisations=(
                            OrganisationOption(login=ORG_A, name="A", role="member"),
                        ),
                        memberships_by_login={},
                    ),
                    OrganisationDiscoveryResult(
                        user={"login": "hubot"},
                        eligible_organisations=(
                            OrganisationOption(login=ORG_B, name="B", role="member"),
                        ),
                        memberships_by_login={},
                    ),
                ]
            ),
        ),
        patch.object(RepositoryService, "discover_organisation_repositories", new=fake_discover),
    ):
        result = await service.get_catalogue()

    assert any(item.truncated or not item.discovery_complete for item in result.connection_results)

    session = get_session_factory()()
    try:
        repo = session.scalar(select(Repository).where(Repository.github_id == 9))
        assert repo is not None
        connection_ids = {
            link.connection_id
            for link in session.scalars(
                select(RepositoryConnection).where(
                    RepositoryConnection.repository_id == repo.id
                )
            ).all()
        }
        # Healthy PAT mapping retained; rate-limited PAT has no mapping.
        assert first.connection_id in connection_ids
        assert second.connection_id not in connection_ids
    finally:
        session.close()
        shutdown_db()


def test_alembic_phase2_upgrade_and_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    database_path = tmp_path / "nexora.db"
    settings = _settings(tmp_path)
    monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
    config = _alembic_config(database_path)

    command.upgrade(config, "head")
    inspector = inspect(
        __import__("sqlalchemy").create_engine(f"sqlite:///{database_path}")
    )
    tables = set(inspector.get_table_names())
    assert {
        "organisations",
        "repositories",
        "repository_organisations",
        "github_connections_meta",
        "repository_connections",
        "alembic_version",
    } <= tables

    command.downgrade(config, "20261116_0001")
    inspector = inspect(
        __import__("sqlalchemy").create_engine(f"sqlite:///{database_path}")
    )
    tables = set(inspector.get_table_names())
    assert "organisations" not in tables
    assert "repositories" not in tables
    assert "alembic_version" in tables

    with __import__("sqlalchemy").create_engine(f"sqlite:///{database_path}").connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == (
            "20261116_0001"
        )

    command.upgrade(config, "head")
