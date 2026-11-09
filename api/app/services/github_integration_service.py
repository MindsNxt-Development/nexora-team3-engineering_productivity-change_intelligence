"""GitHub organisation connection lifecycle (Module 1 – Phase 1)."""

from __future__ import annotations

import logging

from app.clients.github_client import GitHubClient, OrganisationAccessResult
from app.core.config import Settings
from app.core.exceptions import (
    AppError,
    CredentialEncryptionError,
    CredentialStoreError,
    GitHubNotConnectedError,
)
from app.core.security import GitHubCredentials
from app.schemas.github import (
    GitHubConnectRequest,
    GitHubStatusResponse,
    GitHubValidateRequest,
    GitHubValidationResponse,
)
from app.services.credential_store import CredentialStore, StoredGitHubConnection

logger = logging.getLogger(__name__)


class GitHubIntegrationService:
    def __init__(self, settings: Settings, store: CredentialStore | None = None) -> None:
        self._settings = settings
        self._store = store

    def _get_store(self) -> CredentialStore:
        if self._store is None:
            self._store = CredentialStore(self._settings)
        return self._store

    def _load_connection(self) -> StoredGitHubConnection | None:
        try:
            return self._get_store().load()
        except CredentialEncryptionError:
            if self._settings.credentials_path.exists():
                raise
            return None

    def get_status(self) -> GitHubStatusResponse:
        try:
            connection = self._load_connection()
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

        if connection is None:
            return GitHubStatusResponse(
                connected=False,
                connection_status="disconnected",
                message="GitHub organisation is not connected.",
            )

        return GitHubStatusResponse(
            connected=True,
            connection_status="connected",
            organisation=connection.organisation,
            organisation_name=connection.organisation_name,
            account_login=connection.account_login,
            membership_verified=connection.membership_verified,
            last_validated_at=connection.last_validated_at,
            message="GitHub organisation is connected.",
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

    def build_client(self) -> GitHubClient:
        credentials = self.require_credentials()
        return GitHubClient(
            self._settings,
            token=credentials.token,
            organisation=credentials.organisation,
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
        return await self._client(token, organisation).validate_organisation_access(
            organisation
        )

    @staticmethod
    def _selection_response(
        result: OrganisationAccessResult,
    ) -> GitHubStatusResponse:
        account = str(result.user.get("login") or "") or None
        return GitHubStatusResponse(
            connected=False,
            connection_status="selection_required",
            account_login=account,
            membership_verified=False,
            message=result.access_notes,
            eligible_organisations=list(result.eligible_organisations),
        )

    def _persist_connection(
        self, *, token: str, result: OrganisationAccessResult
    ) -> GitHubStatusResponse:
        org_login = str(result.organisation.get("login") or "")
        if not org_login:
            raise AppError(
                "Organisation could not be resolved after validation.",
                code="organisation_resolution_error",
            )
        stored = StoredGitHubConnection(
            organisation=org_login,
            personal_access_token=token,
            account_login=str(result.user.get("login") or "") or None,
            organisation_name=str(result.organisation.get("name") or org_login) or None,
            membership_verified=result.membership_verified,
        )
        self._get_store().save(stored)
        return self.get_status()

    async def connect(self, payload: GitHubConnectRequest) -> GitHubStatusResponse:
        """Connect with PAT only; organisation is auto-detected or selected."""
        result = await self._resolve_access(
            token=payload.personal_access_token,
            organisation=payload.organisation,
        )

        if not result.membership_verified:
            return self._selection_response(result)

        return self._persist_connection(
            token=payload.personal_access_token,
            result=result,
        )

    async def validate(
        self, payload: GitHubValidateRequest | None = None
    ) -> GitHubValidationResponse:
        payload = payload or GitHubValidateRequest()
        token = payload.personal_access_token
        organisation = payload.organisation

        if token:
            result = await self._resolve_access(token=token, organisation=organisation)
            if not result.membership_verified:
                return GitHubValidationResponse(
                    valid=False,
                    account_login=str(result.user.get("login") or "") or None,
                    membership_verified=False,
                    selection_required=True,
                    eligible_organisations=list(result.eligible_organisations),
                    message=result.access_notes,
                )

            org_login = str(result.organisation.get("login") or "") or None
            org_name = str(result.organisation.get("name") or org_login or "") or None
            return GitHubValidationResponse(
                valid=True,
                organisation=org_login,
                organisation_name=org_name,
                account_login=str(result.user.get("login") or "") or None,
                membership_verified=True,
                selection_required=False,
                eligible_organisations=list(result.eligible_organisations),
                message=result.access_notes,
            )

        if organisation:
            raise AppError(
                "Provide personal_access_token with an optional organisation selection, "
                "or omit both fields to validate the stored connection.",
                code="validation_input_error",
            )

        connection = self._load_connection()
        if connection is None:
            raise GitHubNotConnectedError(
                "No stored GitHub connection to validate. Connect an organisation first."
            )

        result = await self._resolve_access(
            token=connection.personal_access_token,
            organisation=connection.organisation,
        )
        if not result.membership_verified:
            raise AppError(
                "Stored connection could not be re-validated because organisation "
                "selection is ambiguous for this token.",
                code="validation_selection_required",
            )

        refreshed = StoredGitHubConnection(
            organisation=str(result.organisation.get("login") or connection.organisation),
            personal_access_token=connection.personal_access_token,
            account_login=str(result.user.get("login") or connection.account_login or "")
            or None,
            organisation_name=str(
                result.organisation.get("name")
                or connection.organisation_name
                or connection.organisation
            )
            or None,
            membership_verified=result.membership_verified,
        )
        self._get_store().save(refreshed)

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
            membership_verified=True,
            selection_required=False,
            eligible_organisations=list(result.eligible_organisations),
            message=result.access_notes,
        )

    async def disconnect(self) -> GitHubStatusResponse:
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
        return GitHubStatusResponse(
            connected=False,
            connection_status="disconnected",
            message="GitHub organisation disconnected. Local credentials were removed.",
            eligible_organisations=[],
        )
