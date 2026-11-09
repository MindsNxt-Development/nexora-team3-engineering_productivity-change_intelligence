"""Encrypted local storage for GitHub connection credentials.

Single-user local development only. Uses Fernet symmetric encryption.
Never falls back to plaintext storage.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings
from app.core.exceptions import CredentialEncryptionError, CredentialStoreError

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class StoredGitHubConnection:
    organisation: str
    personal_access_token: str
    account_login: str | None = None
    organisation_name: str | None = None
    last_validated_at: str | None = None
    membership_verified: bool = False

    def with_validation_timestamp(self) -> StoredGitHubConnection:
        return StoredGitHubConnection(
            organisation=self.organisation,
            personal_access_token=self.personal_access_token,
            account_login=self.account_login,
            organisation_name=self.organisation_name,
            last_validated_at=datetime.now(timezone.utc).isoformat(),
            membership_verified=self.membership_verified,
        )


class CredentialStore:
    """Encrypt and persist GitHub credentials to a local file."""

    def __init__(self, settings: Settings) -> None:
        self._path = settings.credentials_path
        self._fernet = self._build_fernet(settings.credentials_encryption_key)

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

    def save(self, connection: StoredGitHubConnection) -> None:
        payload = asdict(connection.with_validation_timestamp())
        try:
            token = self._fernet.encrypt(json.dumps(payload).encode("utf-8"))
        except Exception as exc:  # pragma: no cover - Fernet encrypt rarely fails
            raise CredentialStoreError("Unable to encrypt GitHub credentials.") from exc

        self._path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self._path.with_suffix(self._path.suffix + ".tmp")
        temp_path.write_bytes(token)
        temp_path.replace(self._path)
        logger.info(
            "Stored encrypted GitHub connection for organisation=%s account=%s",
            connection.organisation,
            connection.account_login or "unknown",
        )

    def load(self) -> StoredGitHubConnection | None:
        if not self._path.exists():
            return None
        try:
            encrypted = self._path.read_bytes()
            decrypted = self._fernet.decrypt(encrypted)
            data = json.loads(decrypted.decode("utf-8"))
            token = str(data.get("personal_access_token") or "").strip()
            organisation = str(data.get("organisation") or "").strip()
            if not token or not organisation:
                raise CredentialStoreError()
            return StoredGitHubConnection(
                organisation=organisation,
                personal_access_token=token,
                account_login=(str(data["account_login"]) if data.get("account_login") else None),
                organisation_name=(
                    str(data["organisation_name"]) if data.get("organisation_name") else None
                ),
                last_validated_at=(
                    str(data["last_validated_at"]) if data.get("last_validated_at") else None
                ),
                membership_verified=bool(data.get("membership_verified", False)),
            )
        except CredentialEncryptionError:
            raise
        except InvalidToken as exc:
            raise CredentialStoreError(
                "Stored GitHub credentials could not be decrypted. "
                "The encryption key may have changed, or the file is corrupted."
            ) from exc
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise CredentialStoreError() from exc

    def delete(self) -> None:
        try:
            if self._path.exists():
                self._path.unlink()
            leftover = self._path.with_suffix(self._path.suffix + ".tmp")
            if leftover.exists():
                leftover.unlink()
        except OSError as exc:
            raise CredentialStoreError("Unable to remove stored GitHub credentials.") from exc
        logger.info("Removed local GitHub connection credentials.")

    @property
    def path(self) -> Path:
        return self._path
