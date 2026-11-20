"""Persist unified catalogue organisations, repositories, and multi-PAT access.

Never stores PAT plaintext. Partial / rate-limited discoveries only upsert what
was observed — they never wipe previously stored catalogue rows.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import (
    GitHubConnectionMeta,
    Organisation,
    Repository,
    RepositoryConnection,
    RepositoryOrganisation,
)
from app.schemas.repository import (
    CatalogueRepository,
    RepositorySummary,
    UnifiedRepositoryCatalogue,
)
from app.services.credential_store import StoredGitHubConnection

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        normalised = value.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalised)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


class CataloguePersistenceService:
    """SQLite write/read helpers for Phase 2 catalogue persistence."""

    def upsert_organisation(
        self,
        session: Session,
        *,
        login: str,
        name: str | None = None,
        synced_at: datetime | None = None,
    ) -> Organisation:
        normalised = login.strip()
        if not normalised:
            raise ValueError("organisation login is required")
        row = session.get(Organisation, normalised)
        stamp = synced_at or _utc_now()
        if row is None:
            row = Organisation(login=normalised, name=name, synced_at=stamp)
            session.add(row)
        else:
            if name:
                row.name = name
            row.synced_at = stamp
        session.flush()
        return row

    def upsert_connection_meta(
        self,
        session: Session,
        connection: StoredGitHubConnection,
        *,
        updated_at: datetime | None = None,
    ) -> GitHubConnectionMeta:
        """Persist connection metadata only — PAT fields are never written."""
        stamp = updated_at or _utc_now()
        row = session.get(GitHubConnectionMeta, connection.connection_id)
        if row is None:
            row = GitHubConnectionMeta(connection_id=connection.connection_id)
            session.add(row)
        row.organisation = connection.organisation
        row.organisation_name = connection.organisation_name
        row.account_login = connection.account_login
        row.membership_verified = bool(connection.membership_verified)
        row.status = connection.status
        row.last_validated_at = _parse_iso_datetime(connection.last_validated_at)
        row.updated_at = stamp
        session.flush()
        return row

    def upsert_repository(
        self,
        session: Session,
        summary: RepositorySummary,
        *,
        seen_at: datetime | None = None,
    ) -> Repository:
        """Upsert by GitHub numeric id; keep a unique normalised full_name."""
        stamp = seen_at or _utc_now()
        full_name = summary.full_name.strip()
        row = session.scalar(
            select(Repository).where(Repository.github_id == summary.id)
        )
        if row is None:
            # Handle rare rename / id remap collisions on full_name.
            row = session.scalar(
                select(Repository).where(Repository.full_name == full_name)
            )
        if row is None:
            row = Repository(github_id=summary.id, full_name=full_name)
            session.add(row)

        row.github_id = summary.id
        row.full_name = full_name
        row.owner_login = summary.owner_login
        row.name = summary.name
        row.description = summary.description
        row.html_url = summary.html_url
        row.private = bool(summary.private)
        row.visibility = summary.visibility
        row.default_branch = summary.default_branch
        row.language = summary.language
        row.created_at = summary.created_at
        row.updated_at = summary.updated_at
        row.pushed_at = summary.pushed_at
        row.archived = bool(summary.archived)
        row.disabled = bool(summary.disabled)
        row.fork = bool(summary.fork)
        row.stargazers_count = summary.stargazers_count
        row.forks_count = summary.forks_count
        row.last_catalogue_sync_at = stamp
        row.last_seen_at = stamp
        session.flush()
        return row

    def ensure_repository_organisation(
        self,
        session: Session,
        *,
        repository_id: int,
        org_login: str,
    ) -> RepositoryOrganisation:
        login = org_login.strip()
        self.upsert_organisation(session, login=login)
        row = session.get(RepositoryOrganisation, (repository_id, login))
        if row is None:
            row = RepositoryOrganisation(repository_id=repository_id, org_login=login)
            session.add(row)
            session.flush()
        return row

    def ensure_repository_connection(
        self,
        session: Session,
        *,
        repository_id: int,
        connection_id: str,
        verified_at: datetime | None = None,
    ) -> RepositoryConnection:
        stamp = verified_at or _utc_now()
        row = session.get(RepositoryConnection, (repository_id, connection_id))
        if row is None:
            row = RepositoryConnection(
                repository_id=repository_id,
                connection_id=connection_id,
                last_verified_at=stamp,
            )
            session.add(row)
        else:
            row.last_verified_at = stamp
        session.flush()
        return row

    def persist_discovered_catalogue(
        self,
        session: Session,
        catalogue: UnifiedRepositoryCatalogue,
        connections: list[StoredGitHubConnection],
    ) -> int:
        """Upsert observed catalogue rows.

        Empty / rate-limited discoveries with zero repositories are a no-op for
        repository rows and never delete historical records.
        """
        stamp = _utc_now()
        for connection in connections:
            self.upsert_connection_meta(session, connection, updated_at=stamp)

        if not catalogue.repositories:
            logger.info(
                "Catalogue persistence skipped repository upserts "
                "(empty discovery result; historical rows retained)."
            )
            return 0

        persisted = 0
        for entry in catalogue.repositories:
            repo = self.upsert_repository(session, entry, seen_at=stamp)
            for org_login in entry.organisations:
                if org_login:
                    self.ensure_repository_organisation(
                        session,
                        repository_id=repo.id,
                        org_login=org_login,
                    )
            if not entry.organisations and entry.owner_login:
                self.ensure_repository_organisation(
                    session,
                    repository_id=repo.id,
                    org_login=entry.owner_login,
                )
            for connection_id in entry.accessible_via:
                if not connection_id:
                    continue
                # Ensure meta row exists even if connection was not in the
                # current Fernet snapshot (should be rare).
                if session.get(GitHubConnectionMeta, connection_id) is None:
                    session.add(
                        GitHubConnectionMeta(
                            connection_id=connection_id,
                            status="connected",
                            updated_at=stamp,
                        )
                    )
                    session.flush()
                self.ensure_repository_connection(
                    session,
                    repository_id=repo.id,
                    connection_id=connection_id,
                    verified_at=stamp,
                )
            persisted += 1
        return persisted

    def remove_connection_access(self, session: Session, connection_id: str) -> int:
        """Remove access mappings and connection meta; keep repository history."""
        links = session.scalars(
            select(RepositoryConnection).where(
                RepositoryConnection.connection_id == connection_id
            )
        ).all()
        removed = len(links)
        for link in links:
            session.delete(link)
        meta = session.get(GitHubConnectionMeta, connection_id)
        if meta is not None:
            session.delete(meta)
        session.flush()
        return removed

    def load_catalogue_repositories(self, session: Session) -> list[CatalogueRepository]:
        rows = session.scalars(
            select(Repository)
            .options(
                selectinload(Repository.organisation_links),
                selectinload(Repository.connection_links),
            )
            .order_by(Repository.full_name.asc())
        ).all()
        results: list[CatalogueRepository] = []
        for row in rows:
            organisations = sorted({link.org_login for link in row.organisation_links})
            accessible_via = sorted(
                {link.connection_id for link in row.connection_links}
            )
            results.append(
                CatalogueRepository(
                    id=row.github_id,
                    name=row.name,
                    full_name=row.full_name,
                    owner_login=row.owner_login,
                    description=row.description,
                    html_url=row.html_url,
                    private=row.private,
                    visibility=row.visibility,
                    default_branch=row.default_branch,
                    language=row.language,
                    created_at=row.created_at,
                    updated_at=row.updated_at,
                    pushed_at=row.pushed_at,
                    archived=row.archived,
                    disabled=row.disabled,
                    fork=row.fork,
                    stargazers_count=row.stargazers_count,
                    forks_count=row.forks_count,
                    accessible_via=accessible_via,
                    organisations=organisations,
                )
            )
        return results
