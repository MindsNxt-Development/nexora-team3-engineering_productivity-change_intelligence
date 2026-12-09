"""GitHub organisation connection lifecycle (multi-PAT).

Connections are additive: connecting a new PAT never replaces existing ones.
Each connection has a stable id and can be validated or disconnected independently.
"""

from __future__ import annotations

import logging

from app.clients.github_client import (
    OWNER_TYPE_ORGANISATION,
    OWNER_TYPE_USER,
    GitHubClient,
    OrganisationAccessResult,
)
from app.core.config import Settings
from app.core.exceptions import (
    AppError,
    CredentialEncryptionError,
    CredentialStoreError,
    GitHubAuthError,
    GitHubNotConnectedError,
    NotFoundError,
)
from app.core.security import GitHubCredentials
from app.schemas.github import (
    GitHubConnectionSummary,
    GitHubConnectionsResponse,
    GitHubConnectRequest,
    GitHubStatusResponse,
    GitHubValidateRequest,
    GitHubValidationResponse,
)
from sqlalchemy import select

from app.db.models import GitHubConnectionMeta
from app.db.session import get_session_factory
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.credential_store import (
    CONNECTION_STATUS_CONNECTED,
    CONNECTION_STATUS_ERROR,
    CONNECTION_STATUS_INVALID,
    OWNER_TYPE_ORGANISATION as STORE_OWNER_TYPE_ORGANISATION,
    OWNER_TYPE_USER as STORE_OWNER_TYPE_USER,
    CredentialStore,
    StoredGitHubConnection,
)

logger = logging.getLogger(__name__)


class GitHubIntegrationService:
    def __init__(
        self,
        settings: Settings,
        store: CredentialStore | None = None,
        catalogue_persistence: CataloguePersistenceService | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._catalogue_persistence = catalogue_persistence or CataloguePersistenceService()

    def _get_store(self) -> CredentialStore:
        if self._store is None:
            self._store = CredentialStore(self._settings)
        return self._store

    def _remove_persisted_connection_access(self, connection_id: str) -> None:
        """Drop SQLite access mappings for a PAT; keep historical repository rows."""
        try:
            session_factory = get_session_factory()
        except RuntimeError:
            return
        session = session_factory()
        try:
            self._catalogue_persistence.remove_connection_access(session, connection_id)
            session.commit()
        except Exception:
            session.rollback()
            logger.exception(
                "Failed to remove SQLite access mappings for connection %s",
                connection_id,
            )
        finally:
            session.close()

    def _clear_all_persisted_connection_access(self) -> None:
        try:
            session_factory = get_session_factory()
        except RuntimeError:
            return
        session = session_factory()
        try:
            connection_ids = list(
                session.scalars(select(GitHubConnectionMeta.connection_id)).all()
            )
            for connection_id in connection_ids:
                self._catalogue_persistence.remove_connection_access(
                    session, connection_id
                )
            session.commit()
        except Exception:
            session.rollback()
            logger.exception("Failed to clear SQLite connection access mappings.")
        finally:
            session.close()

    def _load_connections(self) -> list[StoredGitHubConnection]:
        try:
            return self._get_store().load_all()
        except CredentialEncryptionError:
            if self._settings.credentials_path.exists():
                raise
            return []

    def _load_connection(self) -> StoredGitHubConnection | None:
        try:
            return self._get_store().load()
        except CredentialEncryptionError:
            if self._settings.credentials_path.exists():
                raise
            return None

    @staticmethod
    def _owner_type_for_connection(connection: StoredGitHubConnection) -> str:
        raw = (connection.owner_type or STORE_OWNER_TYPE_ORGANISATION).strip().lower()
        return STORE_OWNER_TYPE_USER if raw == STORE_OWNER_TYPE_USER else STORE_OWNER_TYPE_ORGANISATION

    @staticmethod
    def _to_summary(connection: StoredGitHubConnection) -> GitHubConnectionSummary:
        return GitHubConnectionSummary(
            connection_id=connection.connection_id,
            organisation=connection.organisation,
            organisation_name=connection.organisation_name,
            account_login=connection.account_login,
            membership_verified=connection.membership_verified,
            last_validated_at=connection.last_validated_at,
            status=connection.status or CONNECTION_STATUS_CONNECTED,
            owner_type=GitHubIntegrationService._owner_type_for_connection(connection),
        )

    def _status_from_connections(
        self,
        connections: list[StoredGitHubConnection],
        *,
        message: str | None = None,
        eligible_organisations: list | None = None,
        selection_required: bool = False,
    ) -> GitHubStatusResponse:
        summaries = [self._to_summary(item) for item in connections]
        if selection_required:
            return GitHubStatusResponse(
                connected=False,
                connection_status="selection_required",
                connections=summaries,
                message=message,
                eligible_organisations=list(eligible_organisations or []),
            )

        if not connections:
            return GitHubStatusResponse(
                connected=False,
                connection_status="disconnected",
                connections=[],
                message=message or "GitHub organisation is not connected.",
                eligible_organisations=[],
            )

        primary = next(
            (
                item
                for item in connections
                if item.status == CONNECTION_STATUS_CONNECTED
            ),
            connections[0],
        )
        any_connected = any(
            item.status == CONNECTION_STATUS_CONNECTED for item in connections
        )
        owner_type = self._owner_type_for_connection(primary)
        default_message = (
            f"{len(connections)} GitHub connection(s) configured."
            if len(connections) > 1
            else (
                "GitHub personal account is connected."
                if owner_type == STORE_OWNER_TYPE_USER
                else "GitHub organisation is connected."
            )
        )
        return GitHubStatusResponse(
            connected=any_connected,
            connection_status=(
                "connected" if any_connected else (primary.status or "error")
            ),
            organisation=primary.organisation,
            organisation_name=primary.organisation_name,
            account_login=primary.account_login,
            membership_verified=primary.membership_verified,
            last_validated_at=primary.last_validated_at,
            connection_id=primary.connection_id,
            connections=summaries,
            message=message or default_message,
            eligible_organisations=list(eligible_organisations or []),
            owner_type=owner_type,
        )

    def get_status(self) -> GitHubStatusResponse:
        try:
            connections = self._load_connections()
        except CredentialStoreError as exc:
            return GitHubStatusResponse(
                connected=False,
                connection_status="error",
                message=exc.message,
            )
        except CredentialEncryptionError as exc:
            return GitHubStatusResponse(
                connected=False,
                connection_status="error",
                message=exc.message,
            )
        return self._status_from_connections(connections)

    def list_connections(self) -> GitHubConnectionsResponse:
        try:
            connections = self._load_connections()
        except CredentialStoreError as exc:
            return GitHubConnectionsResponse(
                connected=False,
                connection_count=0,
                connections=[],
                message=exc.message,
            )
        except CredentialEncryptionError as exc:
            return GitHubConnectionsResponse(
                connected=False,
                connection_count=0,
                connections=[],
                message=exc.message,
            )
        summaries = [self._to_summary(item) for item in connections]
        any_connected = any(
            item.status == CONNECTION_STATUS_CONNECTED for item in connections
        )
        return GitHubConnectionsResponse(
            connected=any_connected,
            connection_count=len(connections),
            connections=summaries,
            message=(
                f"{len(connections)} GitHub connection(s) configured."
                if connections
                else "GitHub organisation is not connected."
            ),
        )

    def require_credentials(self) -> GitHubCredentials:
        connection = self._load_connection()
        if connection is None:
            raise GitHubNotConnectedError()
        return GitHubCredentials(
            token=connection.personal_access_token,
            organisation=connection.organisation,
            account_login=connection.account_login,
        )

    def require_connection(self, connection_id: str) -> StoredGitHubConnection:
        connection = self._get_store().get_connection(connection_id)
        if connection is None:
            raise NotFoundError(
                f"GitHub connection '{connection_id}' was not found."
            )
        return connection

    def build_client(self) -> GitHubClient:
        credentials = self.require_credentials()
        return GitHubClient(
            self._settings,
            token=credentials.token,
            organisation=credentials.organisation,
        )

    def build_client_for(self, connection_id: str) -> GitHubClient:
        connection = self.require_connection(connection_id)
        return GitHubClient(
            self._settings,
            token=connection.personal_access_token,
            organisation=connection.organisation,
        )

    def _client(self, token: str, organisation: str | None = None) -> GitHubClient:
        return GitHubClient(
            self._settings,
            token=token,
            organisation=organisation,
        )

    async def _resolve_access(
        self, *, token: str, organisation: str | None = None
    ) -> OrganisationAccessResult:
        client = self._client(token, organisation)
        try:
            return await client.validate_organisation_access(organisation)
        finally:
            await client.aclose()

    @staticmethod
    def _selection_response(
        result: OrganisationAccessResult,
        *,
        existing: list[StoredGitHubConnection] | None = None,
    ) -> GitHubStatusResponse:
        account = str(result.user.get("login") or "") or None
        summaries = [
            GitHubIntegrationService._to_summary(item) for item in (existing or [])
        ]
        any_connected = any(
            item.status == CONNECTION_STATUS_CONNECTED for item in (existing or [])
        )
        return GitHubStatusResponse(
            connected=any_connected,
            connection_status="selection_required",
            account_login=account,
            membership_verified=False,
            message=result.access_notes,
            eligible_organisations=list(result.eligible_organisations),
            connections=summaries,
            owner_type=None,
        )

    def _persist_connection(
        self, *, token: str, result: OrganisationAccessResult
    ) -> GitHubStatusResponse:
        org_login = str(result.organisation.get("login") or "")
        if not org_login:
            raise AppError(
                "GitHub owner could not be resolved after validation.",
                code="organisation_resolution_error",
            )
        owner_type = (
            STORE_OWNER_TYPE_USER
            if result.owner_type == OWNER_TYPE_USER
            else STORE_OWNER_TYPE_ORGANISATION
        )
        stored = StoredGitHubConnection(
            organisation=org_login,
            personal_access_token=token,
            account_login=str(result.user.get("login") or "") or None,
            organisation_name=str(result.organisation.get("name") or org_login) or None,
            membership_verified=result.membership_verified,
            status=CONNECTION_STATUS_CONNECTED,
            owner_type=owner_type,
        )
        self._get_store().add_connection(stored)
        return self.get_status()

    async def connect(self, payload: GitHubConnectRequest) -> GitHubStatusResponse:
        """Add a PAT connection without replacing existing connections."""
        existing = self._load_connections()
        result = await self._resolve_access(
            token=payload.personal_access_token,
            organisation=payload.organisation,
        )

        if not result.access_verified:
            return self._selection_response(result, existing=existing)

        return self._persist_connection(
            token=payload.personal_access_token,
            result=result,
        )

    async def _validate_stored(
        self, connection: StoredGitHubConnection
    ) -> GitHubValidationResponse:
        owner_type = self._owner_type_for_connection(connection)
        try:
            result = await self._resolve_access(
                token=connection.personal_access_token,
                organisation=connection.organisation,
            )
        except GitHubAuthError as exc:
            invalidated = StoredGitHubConnection(
                organisation=connection.organisation,
                personal_access_token=connection.personal_access_token,
                connection_id=connection.connection_id,
                account_login=connection.account_login,
                organisation_name=connection.organisation_name,
                membership_verified=False,
                status=CONNECTION_STATUS_INVALID,
                owner_type=owner_type,
            )
            self._get_store().save(invalidated)
            return GitHubValidationResponse(
                valid=False,
                organisation=connection.organisation,
                organisation_name=connection.organisation_name,
                account_login=connection.account_login,
                membership_verified=False,
                selection_required=False,
                connection_id=connection.connection_id,
                status=CONNECTION_STATUS_INVALID,
                message=exc.message,
                owner_type=owner_type,
            )
        except AppError as exc:
            errored = StoredGitHubConnection(
                organisation=connection.organisation,
                personal_access_token=connection.personal_access_token,
                connection_id=connection.connection_id,
                account_login=connection.account_login,
                organisation_name=connection.organisation_name,
                membership_verified=connection.membership_verified,
                status=CONNECTION_STATUS_ERROR,
                owner_type=owner_type,
            )
            self._get_store().save(errored)
            return GitHubValidationResponse(
                valid=False,
                organisation=connection.organisation,
                organisation_name=connection.organisation_name,
                account_login=connection.account_login,
                membership_verified=connection.membership_verified,
                selection_required=False,
                connection_id=connection.connection_id,
                status=CONNECTION_STATUS_ERROR,
                message=exc.message,
                owner_type=owner_type,
            )

        if not result.access_verified:
            raise AppError(
                "Stored connection could not be re-validated because owner "
                "selection is ambiguous for this token.",
                code="validation_selection_required",
            )

        resolved_owner_type = (
            STORE_OWNER_TYPE_USER
            if result.owner_type == OWNER_TYPE_USER
            else STORE_OWNER_TYPE_ORGANISATION
        )
        refreshed = StoredGitHubConnection(
            organisation=str(result.organisation.get("login") or connection.organisation),
            personal_access_token=connection.personal_access_token,
            connection_id=connection.connection_id,
            account_login=str(result.user.get("login") or connection.account_login or "")
            or None,
            organisation_name=str(
                result.organisation.get("name")
                or connection.organisation_name
                or connection.organisation
            )
            or None,
            membership_verified=result.membership_verified,
            status=CONNECTION_STATUS_CONNECTED,
            owner_type=resolved_owner_type,
        )
        saved = self._get_store().save(refreshed)

        return GitHubValidationResponse(
            valid=True,
            organisation=str(result.organisation.get("login") or "") or None,
            organisation_name=str(
                result.organisation.get("name")
                or result.organisation.get("login")
                or ""
            )
            or None,
            account_login=str(result.user.get("login") or "") or None,
            membership_verified=result.membership_verified,
            selection_required=False,
            eligible_organisations=list(result.eligible_organisations),
            connection_id=saved.connection_id,
            status=CONNECTION_STATUS_CONNECTED,
            message=result.access_notes,
            owner_type=resolved_owner_type,
        )

    async def validate(
        self, payload: GitHubValidateRequest | None = None
    ) -> GitHubValidationResponse:
        payload = payload or GitHubValidateRequest()
        token = payload.personal_access_token
        organisation = payload.organisation
        connection_id = payload.connection_id

        if token:
            result = await self._resolve_access(token=token, organisation=organisation)
            if not result.access_verified:
                return GitHubValidationResponse(
                    valid=False,
                    account_login=str(result.user.get("login") or "") or None,
                    membership_verified=False,
                    selection_required=True,
                    eligible_organisations=list(result.eligible_organisations),
                    message=result.access_notes,
                    owner_type=None,
                )

            org_login = str(result.organisation.get("login") or "") or None
            org_name = str(result.organisation.get("name") or org_login or "") or None
            owner_type = (
                STORE_OWNER_TYPE_USER
                if result.owner_type == OWNER_TYPE_USER
                else STORE_OWNER_TYPE_ORGANISATION
            )
            return GitHubValidationResponse(
                valid=True,
                organisation=org_login,
                organisation_name=org_name,
                account_login=str(result.user.get("login") or "") or None,
                membership_verified=result.membership_verified,
                selection_required=False,
                eligible_organisations=list(result.eligible_organisations),
                message=result.access_notes,
                owner_type=owner_type,
            )

        if organisation and not connection_id:
            raise AppError(
                "Provide personal_access_token with an optional organisation selection, "
                "or omit both fields to validate the stored connection.",
                code="validation_input_error",
            )

        if connection_id:
            connection = self.require_connection(connection_id)
            return await self._validate_stored(connection)

        connection = self._load_connection()
        if connection is None:
            raise GitHubNotConnectedError(
                "No stored GitHub connection to validate. Connect an organisation first."
            )
        return await self._validate_stored(connection)

    async def validate_connection(
        self, connection_id: str
    ) -> GitHubValidationResponse:
        return await self.validate(
            GitHubValidateRequest(connection_id=connection_id)
        )

    async def disconnect_connection(self, connection_id: str) -> GitHubStatusResponse:
        removed = self._get_store().delete_connection(connection_id)
        if not removed:
            raise NotFoundError(
                f"GitHub connection '{connection_id}' was not found."
            )
        self._remove_persisted_connection_access(connection_id)
        status = self.get_status()
        if status.connected:
            status.message = (
                f"Disconnected connection '{connection_id}'. "
                "Other GitHub connections remain intact."
            )
        else:
            status.message = (
                f"Disconnected connection '{connection_id}'. "
                "No GitHub connections remain."
            )
        return status

    async def disconnect(self) -> GitHubStatusResponse:
        """Disconnect all stored PATs (legacy behaviour)."""
        try:
            self._get_store().delete()
        except CredentialEncryptionError:
            path = self._settings.credentials_path
            if path.exists():
                path.unlink()
            leftover = path.with_suffix(path.suffix + ".tmp")
            if leftover.exists():
                leftover.unlink()
            logger.info("Removed credential file during disconnect without decryption.")
        self._clear_all_persisted_connection_access()
        return GitHubStatusResponse(
            connected=False,
            connection_status="disconnected",
            message="GitHub organisation disconnected. Local credentials were removed.",
            eligible_organisations=[],
            connections=[],
        )
