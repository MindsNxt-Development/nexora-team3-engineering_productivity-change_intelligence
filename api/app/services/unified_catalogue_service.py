"""Unified repository catalogue across multiple GitHub PAT connections.

Discovers organisations and repositories for every connected PAT, then
deduplicates by canonical ``owner/repository`` (full_name) while retaining
the connection IDs that can access each repository.

A failed PAT never blocks discovery for other valid connections.
Phase 2 optionally write-through persists organisations/repositories/access
mappings to SQLite without changing the live response contract by default.
"""

from __future__ import annotations

import logging

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import (
    AppError,
    GitHubAuthError,
    GitHubNotConnectedError,
    GitHubRateLimitError,
)
from app.db.session import get_session_factory
from app.schemas.repository import (
    CatalogueRepository,
    ConnectionDiscoveryResult,
    RepositorySummary,
    UnifiedRepositoryCatalogue,
)
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.credential_store import (
    CONNECTION_STATUS_CONNECTED,
    CONNECTION_STATUS_ERROR,
    CONNECTION_STATUS_INVALID,
    StoredGitHubConnection,
)
from app.services.github_integration_service import GitHubIntegrationService
from app.services.repository_service import RepositoryService

logger = logging.getLogger(__name__)


class UnifiedCatalogueService:
    def __init__(
        self,
        settings: Settings,
        integration: GitHubIntegrationService,
        persistence: CataloguePersistenceService | None = None,
    ) -> None:
        self._settings = settings
        self._integration = integration
        self._persistence = persistence or CataloguePersistenceService()

    @staticmethod
    def _canonical_key(full_name: str) -> str:
        return full_name.strip().lower()

    @staticmethod
    def _to_catalogue_entry(
        summary: RepositorySummary,
        *,
        connection_id: str,
        organisation: str,
    ) -> CatalogueRepository:
        return CatalogueRepository(
            **summary.model_dump(),
            accessible_via=[connection_id],
            organisations=[organisation] if organisation else [],
        )

    def _merge_repository(
        self,
        catalogue: dict[str, CatalogueRepository],
        summary: RepositorySummary,
        *,
        connection_id: str,
        organisation: str,
    ) -> None:
        key = self._canonical_key(summary.full_name)
        if not key:
            return
        existing = catalogue.get(key)
        if existing is None:
            catalogue[key] = self._to_catalogue_entry(
                summary,
                connection_id=connection_id,
                organisation=organisation,
            )
            return

        if connection_id not in existing.accessible_via:
            existing.accessible_via.append(connection_id)
        if organisation and organisation not in existing.organisations:
            existing.organisations.append(organisation)

    async def _organisations_for_connection(
        self, client: GitHubClient, connection: StoredGitHubConnection
    ) -> tuple[list[str], list[str]]:
        """Return (owner logins, warnings) for a connection's PAT.

        Prefers live eligible-organisation discovery so one PAT can surface
        multiple organisations. Personal-account connections skip org discovery
        and use the stored owner login. Falls back to the stored primary owner.
        """
        warnings: list[str] = []
        owner_type = (getattr(connection, "owner_type", None) or "organisation").strip().lower()
        if owner_type == "user":
            if connection.organisation:
                return [connection.organisation], warnings
            return [], warnings
        try:
            discovery = await client.discover_eligible_organisations()
            logins = [
                item.login for item in discovery.eligible_organisations if item.login
            ]
            if logins:
                return logins, warnings
        except GitHubAuthError:
            # Invalid / expired / revoked tokens must fail this connection.
            raise
        except AppError as exc:
            warnings.append(
                f"Connection {connection.connection_id}: organisation discovery "
                f"failed ({exc.message}); falling back to stored organisation."
            )

        if connection.organisation:
            return [connection.organisation], warnings
        return [], warnings

    async def _discover_org_repositories(
        self,
        *,
        token: str,
        organisation: str,
    ):
        client = GitHubClient(
            self._settings,
            token=token,
            organisation=organisation,
        )
        try:
            return await RepositoryService(client).discover_organisation_repositories()
        finally:
            await client.aclose()

    async def _discover_user_repositories(
        self,
        *,
        token: str,
        owner_login: str,
    ):
        """Discover repositories for a personal-account connection via /user/repos."""
        from app.schemas.repository import OrganisationRepositoryDiscovery
        from app.services.repository_service import map_repository_summary
        from app.utils.pagination import clamp_per_page

        client = GitHubClient(
            self._settings,
            token=token,
            organisation=owner_login,
        )
        try:
            owner_key = owner_login.casefold()
            discovered: list[RepositorySummary] = []
            pages_fetched = 0
            truncated = False
            discovery_complete = False
            warnings: list[str] = []
            page = 1
            page_limit = 20
            per_page = clamp_per_page(100)
            while page <= page_limit:
                payloads, has_next = await client.list_authenticated_user_repositories(
                    page=page,
                    per_page=per_page,
                    affiliation="owner,collaborator",
                )
                pages_fetched += 1
                for payload in payloads:
                    summary = map_repository_summary(payload)
                    if summary.owner_login.casefold() != owner_key:
                        continue
                    discovered.append(summary)
                if not has_next:
                    discovery_complete = True
                    break
                if page >= page_limit:
                    truncated = True
                    warnings.append(
                        "Personal-account repository discovery stopped after "
                        f"{page_limit} page(s); additional repositories may exist."
                    )
                    break
                page += 1

            return OrganisationRepositoryDiscovery(
                organisation=owner_login,
                repositories=discovered,
                pages_fetched=pages_fetched,
                discovery_complete=discovery_complete,
                truncated=truncated,
                truncation_notes=list(warnings),
                warnings=warnings,
            )
        finally:
            await client.aclose()
    async def _discover_for_connection(
        self,
        connection: StoredGitHubConnection,
        catalogue: dict[str, CatalogueRepository],
    ) -> ConnectionDiscoveryResult:
        client = GitHubClient(
            self._settings,
            token=connection.personal_access_token,
            organisation=connection.organisation,
        )
        organisations_discovered: list[str] = []
        pages_fetched = 0
        truncated = False
        discovery_complete = True
        warnings: list[str] = []
        message: str | None = None
        status = CONNECTION_STATUS_CONNECTED
        owner_type = (getattr(connection, "owner_type", None) or "organisation").strip().lower()

        try:
            org_logins, org_warnings = await self._organisations_for_connection(
                client, connection
            )
            warnings.extend(org_warnings)

            if not org_logins:
                return ConnectionDiscoveryResult(
                    connection_id=connection.connection_id,
                    organisation=connection.organisation,
                    account_login=connection.account_login,
                    status=CONNECTION_STATUS_ERROR,
                    organisations_discovered=[],
                    repositories_discovered=0,
                    pages_fetched=0,
                    discovery_complete=False,
                    truncated=False,
                    message=(
                        "No personal-account owner is available for repository discovery."
                        if owner_type == "user"
                        else "No organisations available for repository discovery."
                    ),
                    warnings=warnings,
                )

            organisations_discovered = list(org_logins)

            for org_login in org_logins:
                try:
                    if owner_type == "user":
                        discovery = await self._discover_user_repositories(
                            token=connection.personal_access_token,
                            owner_login=org_login,
                        )
                    else:
                        discovery = await self._discover_org_repositories(
                            token=connection.personal_access_token,
                            organisation=org_login,
                        )
                    pages_fetched += discovery.pages_fetched
                    if discovery.truncated:
                        truncated = True
                        discovery_complete = False
                    if not discovery.discovery_complete:
                        discovery_complete = False
                    warnings.extend(discovery.warnings)
                    for summary in discovery.repositories:
                        self._merge_repository(
                            catalogue,
                            summary,
                            connection_id=connection.connection_id,
                            organisation=org_login,
                        )
                except GitHubAuthError as exc:
                    status = CONNECTION_STATUS_INVALID
                    discovery_complete = False
                    message = exc.message
                    warnings.append(
                        f"Connection {connection.connection_id} organisation "
                        f"{org_login}: authentication failed."
                    )
                    break
                except GitHubRateLimitError as exc:
                    truncated = True
                    discovery_complete = False
                    warnings.append(
                        f"Connection {connection.connection_id} organisation "
                        f"{org_login}: {exc.message}"
                    )
                    message = exc.message
                except AppError as exc:
                    discovery_complete = False
                    warnings.append(
                        f"Connection {connection.connection_id} organisation "
                        f"{org_login}: {exc.message}"
                    )
                    message = exc.message

            if status == CONNECTION_STATUS_CONNECTED and message is None:
                message = (
                    f"Discovered repositories across {len(organisations_discovered)} "
                    f"organisation(s)."
                )
        except GitHubAuthError as exc:
            status = CONNECTION_STATUS_INVALID
            discovery_complete = False
            message = exc.message
            warnings.append(
                f"Connection {connection.connection_id} failed authentication; "
                "other connections continue."
            )
        except GitHubRateLimitError as exc:
            truncated = True
            discovery_complete = False
            status = CONNECTION_STATUS_ERROR
            message = exc.message
            warnings.append(
                f"Connection {connection.connection_id} hit GitHub rate limits; "
                "other connections continue."
            )
        except AppError as exc:
            discovery_complete = False
            status = CONNECTION_STATUS_ERROR
            message = exc.message
            warnings.append(
                f"Connection {connection.connection_id} discovery failed; "
                "other connections continue."
            )
        finally:
            await client.aclose()

        repos_found = sum(
            1
            for entry in catalogue.values()
            if connection.connection_id in entry.accessible_via
        )

        return ConnectionDiscoveryResult(
            connection_id=connection.connection_id,
            organisation=connection.organisation,
            account_login=connection.account_login,
            status=status,
            organisations_discovered=organisations_discovered,
            repositories_discovered=repos_found,
            pages_fetched=pages_fetched,
            discovery_complete=discovery_complete and not truncated,
            truncated=truncated,
            message=message,
            warnings=warnings,
        )

    def _persist_catalogue(
        self,
        result: UnifiedRepositoryCatalogue,
        connections: list[StoredGitHubConnection],
    ) -> None:
        if not self._settings.catalogue_persist_enabled:
            return
        try:
            session_factory = get_session_factory()
        except RuntimeError:
            logger.debug("Catalogue persistence skipped; database is not initialised.")
            return

        session = session_factory()
        try:
            self._persistence.persist_discovered_catalogue(session, result, connections)
            session.commit()
        except Exception:
            session.rollback()
            logger.exception(
                "Catalogue persistence failed; returning live discovery result unchanged."
            )
        finally:
            session.close()

    def _repositories_from_database(self) -> list[CatalogueRepository] | None:
        if not self._settings.catalogue_read_from_database:
            return None
        try:
            session_factory = get_session_factory()
        except RuntimeError:
            logger.warning(
                "catalogue_read_from_database enabled but database is not initialised."
            )
            return None

        session = session_factory()
        try:
            return self._persistence.load_catalogue_repositories(session)
        except Exception:
            logger.exception(
                "Failed to reconstruct catalogue from SQLite; using live repositories."
            )
            return None
        finally:
            session.close()

    async def get_persisted_catalogue_for_analytics(self) -> UnifiedRepositoryCatalogue:
        """Load the unified catalogue from SQLite only (Phase 7.6).

        Used when ``analytics_read_from_sqlite`` is enabled. Never calls GitHub,
        never fans out across PATs, and never falls back to live discovery.
        Repositories remain deduplicated by ``full_name`` as stored in SQLite.
        An empty successful load is complete; a database failure is incomplete.
        """
        try:
            session_factory = get_session_factory()
        except RuntimeError:
            return UnifiedRepositoryCatalogue(
                repositories=[],
                total_repositories=0,
                connection_results=[],
                discovery_complete=False,
                truncated=True,
                warnings=[
                    "SQLite catalogue unavailable; analytics_read_from_sqlite must "
                    "not fall back to live GitHub discovery."
                ],
                message="SQLite catalogue unavailable for analytics.",
            )

        session = session_factory()
        try:
            repositories = self._persistence.load_catalogue_repositories(session)
            repositories = sorted(
                repositories,
                key=lambda item: item.full_name.lower(),
            )
            return UnifiedRepositoryCatalogue(
                repositories=repositories,
                total_repositories=len(repositories),
                connection_results=[],
                discovery_complete=True,
                truncated=False,
                warnings=[],
                message=(
                    f"Unified catalogue reconstructed from SQLite with "
                    f"{len(repositories)} unique "
                    f"repositor{'y' if len(repositories) == 1 else 'ies'}."
                ),
            )
        except Exception as exc:  # noqa: BLE001 — surface incompleteness to callers
            logger.exception(
                "Failed to load SQLite catalogue for analytics; not falling back to GitHub."
            )
            return UnifiedRepositoryCatalogue(
                repositories=[],
                total_repositories=0,
                connection_results=[],
                discovery_complete=False,
                truncated=True,
                warnings=[
                    "Failed to load SQLite catalogue for analytics; "
                    "analytics_read_from_sqlite must not fall back to live GitHub "
                    f"discovery ({exc.__class__.__name__})."
                ],
                message="SQLite catalogue load failed for analytics.",
            )
        finally:
            session.close()

    async def resolve_catalogue_for_analytics(self) -> UnifiedRepositoryCatalogue:
        """Return SQLite catalogue only for full (unscoped) SQLite cutover.

        Scoped allowlists keep live catalogue discovery so unselected repositories
        retain PAT ``accessible_via`` for the live analytics path.
        """
        from app.services.analytics_sqlite_cutover import uses_sqlite_catalogue_fully

        if uses_sqlite_catalogue_fully(self._settings):
            return await self.get_persisted_catalogue_for_analytics()
        return await self.get_catalogue()

    async def get_catalogue(self) -> UnifiedRepositoryCatalogue:
        connections = self._integration._load_connections()
        if not connections:
            raise GitHubNotConnectedError(
                "No stored GitHub connections available for repository discovery."
            )

        catalogue: dict[str, CatalogueRepository] = {}
        connection_results: list[ConnectionDiscoveryResult] = []
        warnings: list[str] = []

        for connection in connections:
            result = await self._discover_for_connection(connection, catalogue)
            connection_results.append(result)
            warnings.extend(result.warnings)

        repositories = sorted(
            catalogue.values(),
            key=lambda item: item.full_name.lower(),
        )
        discovery_complete = bool(connection_results) and all(
            item.discovery_complete for item in connection_results
        )
        truncated = any(item.truncated for item in connection_results)

        live_result = UnifiedRepositoryCatalogue(
            repositories=repositories,
            total_repositories=len(repositories),
            connection_results=connection_results,
            discovery_complete=discovery_complete,
            truncated=truncated,
            warnings=warnings,
            message=(
                f"Unified catalogue contains {len(repositories)} unique "
                f"repositor{'y' if len(repositories) == 1 else 'ies'} across "
                f"{len(connections)} connection(s)."
            ),
        )

        # Write-through: upsert observations only. Empty rate-limited results do
        # not delete historical SQLite rows.
        self._persist_catalogue(live_result, connections)

        db_repositories = self._repositories_from_database()
        if db_repositories is not None:
            live_result.repositories = db_repositories
            live_result.total_repositories = len(db_repositories)
            live_result.message = (
                f"Unified catalogue reconstructed from SQLite with "
                f"{len(db_repositories)} unique "
                f"repositor{'y' if len(db_repositories) == 1 else 'ies'}."
            )

        return live_result
