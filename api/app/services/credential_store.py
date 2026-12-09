"""Encrypted local storage for GitHub connection credentials.

Single-user local development only. Uses Fernet symmetric encryption.
Never falls back to plaintext storage.

Supports multiple independently managed PAT connections (v2 envelope) with
safe in-place migration from the legacy single-connection (v1) payload.
"""

from __future__ import annotations

import json
import logging
import shutil
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings
from app.core.exceptions import CredentialEncryptionError, CredentialStoreError

logger = logging.getLogger(__name__)

CREDENTIAL_ENVELOPE_VERSION = 2
CONNECTION_STATUS_CONNECTED = "connected"
CONNECTION_STATUS_INVALID = "invalid"
CONNECTION_STATUS_ERROR = "error"


OWNER_TYPE_ORGANISATION = "organisation"
OWNER_TYPE_USER = "user"


@dataclass(slots=True)
class StoredGitHubConnection:
    organisation: str
    personal_access_token: str
    connection_id: str = ""
    account_login: str | None = None
    organisation_name: str | None = None
    last_validated_at: str | None = None
    membership_verified: bool = False
    status: str = CONNECTION_STATUS_CONNECTED
    # Additive discriminator. Existing encrypted rows default to organisation.
    owner_type: str = OWNER_TYPE_ORGANISATION

    def with_validation_timestamp(
        self, *, status: str | None = None
    ) -> StoredGitHubConnection:
        return StoredGitHubConnection(
            organisation=self.organisation,
            personal_access_token=self.personal_access_token,
            connection_id=self.connection_id or _new_connection_id(),
            account_login=self.account_login,
            organisation_name=self.organisation_name,
            last_validated_at=datetime.now(timezone.utc).isoformat(),
            membership_verified=self.membership_verified,
            status=status or self.status or CONNECTION_STATUS_CONNECTED,
            owner_type=self.owner_type or OWNER_TYPE_ORGANISATION,
        )


def _new_connection_id() -> str:
    return str(uuid.uuid4())


def _normalise_owner_type(value: Any) -> str:
    text = str(value or OWNER_TYPE_ORGANISATION).strip().lower()
    if text in {OWNER_TYPE_USER, "user", "personal", "personal_account"}:
        return OWNER_TYPE_USER
    return OWNER_TYPE_ORGANISATION


def _connection_from_mapping(data: dict[str, Any]) -> StoredGitHubConnection:
    token = str(data.get("personal_access_token") or "").strip()
    organisation = str(data.get("organisation") or "").strip()
    if not token or not organisation:
        raise CredentialStoreError()
    connection_id = str(data.get("connection_id") or data.get("id") or "").strip()
    status = str(data.get("status") or CONNECTION_STATUS_CONNECTED).strip() or (
        CONNECTION_STATUS_CONNECTED
    )
    return StoredGitHubConnection(
        organisation=organisation,
        personal_access_token=token,
        connection_id=connection_id or _new_connection_id(),
        account_login=(str(data["account_login"]) if data.get("account_login") else None),
        organisation_name=(
            str(data["organisation_name"]) if data.get("organisation_name") else None
        ),
        last_validated_at=(
            str(data["last_validated_at"]) if data.get("last_validated_at") else None
        ),
        membership_verified=bool(data.get("membership_verified", False)),
        status=status,
        owner_type=_normalise_owner_type(data.get("owner_type")),
    )


class CredentialStore:
    """Encrypt and persist one or more GitHub PAT connections to a local file."""

    def __init__(self, settings: Settings) -> None:
        self._path = settings.credentials_path
        self._fernet = self._build_fernet(settings.credentials_encryption_key)
        self._v1_backup_path = self._path.with_suffix(self._path.suffix + ".v1.bak")

    @staticmethod
    def _build_fernet(raw_key: str) -> Fernet:
        key = (raw_key or "").strip()
        if not key:
            raise CredentialEncryptionError()
        try:
            return Fernet(key.encode("utf-8"))
        except (ValueError, TypeError, Exception) as exc:
            raise CredentialEncryptionError(
                "CREDENTIALS_ENCRYPTION_KEY is invalid. "
                "Generate a Fernet key with: "
                'python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
            ) from exc

    def _encrypt_payload(self, payload: dict[str, Any]) -> bytes:
        try:
            return self._fernet.encrypt(json.dumps(payload).encode("utf-8"))
        except Exception as exc:  # pragma: no cover - Fernet encrypt rarely fails
            raise CredentialStoreError("Unable to encrypt GitHub credentials.") from exc

    def _atomic_write(self, encrypted: bytes) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self._path.with_suffix(self._path.suffix + ".tmp")
        temp_path.write_bytes(encrypted)
        temp_path.replace(self._path)

    def _write_connections(self, connections: list[StoredGitHubConnection]) -> None:
        normalised: list[StoredGitHubConnection] = []
        for connection in connections:
            stamped = connection
            if not stamped.connection_id:
                stamped = StoredGitHubConnection(
                    organisation=stamped.organisation,
                    personal_access_token=stamped.personal_access_token,
                    connection_id=_new_connection_id(),
                    account_login=stamped.account_login,
                    organisation_name=stamped.organisation_name,
                    last_validated_at=stamped.last_validated_at,
                    membership_verified=stamped.membership_verified,
                    status=stamped.status or CONNECTION_STATUS_CONNECTED,
                    owner_type=stamped.owner_type or OWNER_TYPE_ORGANISATION,
                )
            normalised.append(stamped)

        envelope = {
            "version": CREDENTIAL_ENVELOPE_VERSION,
            "connections": [asdict(item) for item in normalised],
        }
        self._atomic_write(self._encrypt_payload(envelope))
        logger.info(
            "Stored encrypted GitHub connections count=%s organisations=%s",
            len(normalised),
            ",".join(item.organisation for item in normalised) or "none",
        )

    def _backup_v1_if_needed(self) -> None:
        """Preserve the original encrypted v1 blob before rewriting as v2."""
        if not self._path.exists() or self._v1_backup_path.exists():
            return
        try:
            shutil.copy2(self._path, self._v1_backup_path)
            logger.info(
                "Preserved legacy credential file backup at %s",
                self._v1_backup_path,
            )
        except OSError as exc:
            raise CredentialStoreError(
                "Unable to preserve legacy GitHub credentials before migration."
            ) from exc

    def _decode_payload(self) -> tuple[list[StoredGitHubConnection], bool]:
        """Decrypt and parse the credential file.

        Returns (connections, migrated_from_v1).
        """
        if not self._path.exists():
            return [], False
        try:
            encrypted = self._path.read_bytes()
            decrypted = self._fernet.decrypt(encrypted)
            data = json.loads(decrypted.decode("utf-8"))
            if not isinstance(data, dict):
                raise CredentialStoreError()

            # v2 envelope
            if isinstance(data.get("connections"), list) and int(
                data.get("version") or 0
            ) >= CREDENTIAL_ENVELOPE_VERSION:
                connections = [
                    _connection_from_mapping(item)
                    for item in data["connections"]
                    if isinstance(item, dict)
                ]
                if not connections and data["connections"]:
                    raise CredentialStoreError()
                return connections, False

            # Legacy v1 single-object payload
            if data.get("personal_access_token") and data.get("organisation"):
                return [_connection_from_mapping(data)], True

            raise CredentialStoreError()
        except CredentialEncryptionError:
            raise
        except InvalidToken as exc:
            raise CredentialStoreError(
                "Stored GitHub credentials could not be decrypted. "
                "The encryption key may have changed, or the file is corrupted."
            ) from exc
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise CredentialStoreError() from exc

    def load_all(self, *, persist_migration: bool = True) -> list[StoredGitHubConnection]:
        """Load every stored connection, migrating v1 → v2 when needed.

        When a legacy v1 payload is detected, the original encrypted file is
        copied to ``*.v1.bak`` before the v2 envelope is written. Migration is
        skipped (in-memory only) when ``persist_migration`` is False.
        """
        connections, migrated = self._decode_payload()
        if migrated and connections and persist_migration:
            self._backup_v1_if_needed()
            self._write_connections(connections)
        return list(connections)

    def load(self) -> StoredGitHubConnection | None:
        """Return the primary connection (first connected, else first), if any."""
        connections = self.load_all()
        if not connections:
            return None
        for connection in connections:
            if connection.status == CONNECTION_STATUS_CONNECTED:
                return connection
        return connections[0]

    def get_connection(self, connection_id: str) -> StoredGitHubConnection | None:
        needle = (connection_id or "").strip()
        if not needle:
            return None
        for connection in self.load_all():
            if connection.connection_id == needle:
                return connection
        return None

    def save(self, connection: StoredGitHubConnection) -> StoredGitHubConnection:
        """Upsert a connection into the encrypted store (backward-compatible).

        Legacy single-connection callers continue to work: a save without an id
        updates the sole existing connection when exactly one is stored, otherwise
        appends a new connection.
        """
        stamped = connection.with_validation_timestamp()
        connections = self.load_all()
        updated = self._upsert_into(connections, stamped)
        self._write_connections(updated)
        match = next(
            (item for item in updated if item.connection_id == stamped.connection_id),
            stamped,
        )
        logger.info(
            "Stored encrypted GitHub connection id=%s organisation=%s account=%s",
            match.connection_id,
            match.organisation,
            match.account_login or "unknown",
        )
        return match

    def add_connection(
        self, connection: StoredGitHubConnection
    ) -> StoredGitHubConnection:
        """Add a connection without replacing other PATs.

        If the same PAT + organisation is already stored, refresh that entry
        instead of creating a duplicate.
        """
        stamped = connection.with_validation_timestamp()
        if not stamped.connection_id:
            stamped = StoredGitHubConnection(
                organisation=stamped.organisation,
                personal_access_token=stamped.personal_access_token,
                connection_id=_new_connection_id(),
                account_login=stamped.account_login,
                organisation_name=stamped.organisation_name,
                last_validated_at=stamped.last_validated_at,
                membership_verified=stamped.membership_verified,
                status=stamped.status,
                owner_type=stamped.owner_type or OWNER_TYPE_ORGANISATION,
            )
        connections = self.load_all()
        for existing in connections:
            if (
                existing.personal_access_token == stamped.personal_access_token
                and existing.organisation.lower() == stamped.organisation.lower()
            ):
                refreshed = StoredGitHubConnection(
                    organisation=stamped.organisation,
                    personal_access_token=stamped.personal_access_token,
                    connection_id=existing.connection_id,
                    account_login=stamped.account_login,
                    organisation_name=stamped.organisation_name,
                    last_validated_at=stamped.last_validated_at,
                    membership_verified=stamped.membership_verified,
                    status=stamped.status,
                    owner_type=stamped.owner_type or existing.owner_type or OWNER_TYPE_ORGANISATION,
                )
                return self.save(refreshed)
        connections.append(stamped)
        self._write_connections(connections)
        return stamped

    def replace_all(self, connections: list[StoredGitHubConnection]) -> None:
        self._write_connections(list(connections))

    def delete_connection(self, connection_id: str) -> bool:
        needle = (connection_id or "").strip()
        if not needle:
            return False
        connections = self.load_all()
        remaining = [item for item in connections if item.connection_id != needle]
        if len(remaining) == len(connections):
            return False
        if not remaining:
            self.delete()
            return True
        self._write_connections(remaining)
        logger.info("Removed GitHub connection id=%s", needle)
        return True

    def delete(self) -> None:
        try:
            if self._path.exists():
                self._path.unlink()
            leftover = self._path.with_suffix(self._path.suffix + ".tmp")
            if leftover.exists():
                leftover.unlink()
        except OSError as exc:
            raise CredentialStoreError(
                "Unable to remove stored GitHub credentials."
            ) from exc
        logger.info("Removed local GitHub connection credentials.")

    @staticmethod
    def _upsert_into(
        connections: list[StoredGitHubConnection],
        incoming: StoredGitHubConnection,
    ) -> list[StoredGitHubConnection]:
        if incoming.connection_id:
            for index, existing in enumerate(connections):
                if existing.connection_id == incoming.connection_id:
                    updated = list(connections)
                    updated[index] = incoming
                    return updated

        for index, existing in enumerate(connections):
            if (
                existing.personal_access_token == incoming.personal_access_token
                and existing.organisation.lower() == incoming.organisation.lower()
            ):
                updated = list(connections)
                updated[index] = StoredGitHubConnection(
                    organisation=incoming.organisation,
                    personal_access_token=incoming.personal_access_token,
                    connection_id=existing.connection_id,
                    account_login=incoming.account_login,
                    organisation_name=incoming.organisation_name,
                    last_validated_at=incoming.last_validated_at,
                    membership_verified=incoming.membership_verified,
                    status=incoming.status,
                    owner_type=incoming.owner_type or existing.owner_type or OWNER_TYPE_ORGANISATION,
                )
                return updated

        # Legacy single-connection overwrite when the store holds exactly one entry
        # and the caller omitted a connection id (pre-multi-PAT validate/save path).
        if len(connections) == 1 and not incoming.connection_id:
            sole = connections[0]
            return [
                StoredGitHubConnection(
                    organisation=incoming.organisation,
                    personal_access_token=incoming.personal_access_token,
                    connection_id=sole.connection_id,
                    account_login=incoming.account_login,
                    organisation_name=incoming.organisation_name,
                    last_validated_at=incoming.last_validated_at,
                    membership_verified=incoming.membership_verified,
                    status=incoming.status,
                    owner_type=incoming.owner_type or sole.owner_type or OWNER_TYPE_ORGANISATION,
                )
            ]

        stamped = incoming
        if not stamped.connection_id:
            stamped = StoredGitHubConnection(
                organisation=incoming.organisation,
                personal_access_token=incoming.personal_access_token,
                connection_id=_new_connection_id(),
                account_login=incoming.account_login,
                organisation_name=incoming.organisation_name,
                last_validated_at=incoming.last_validated_at,
                membership_verified=incoming.membership_verified,
                status=incoming.status,
                owner_type=incoming.owner_type or OWNER_TYPE_ORGANISATION,
            )
        return [*connections, stamped]

    @property
    def path(self) -> Path:
        return self._path

    @property
    def v1_backup_path(self) -> Path:
        return self._v1_backup_path
