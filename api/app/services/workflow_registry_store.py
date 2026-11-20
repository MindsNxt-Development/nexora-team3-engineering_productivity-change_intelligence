"""Encrypted local store for deployment workflow configuration (Phase 3).

Persists workflow registry entries only — never GitHub runs or metric samples.
Uses the same Fernet key convention as CredentialStore.

Phase 3 SQLite backend is selected via ``create_workflow_registry_store`` when
``workflow_registry_use_database`` is enabled. Encrypted file remains the
default source of truth until parity validation succeeds.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings
from app.core.exceptions import CredentialEncryptionError, CredentialStoreError
from app.schemas.workflow_registry import WorkflowRegistryEntry

logger = logging.getLogger(__name__)

REGISTRY_ENVELOPE_VERSION = 1


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_registry_id() -> str:
    return str(uuid.uuid4())


@runtime_checkable
class WorkflowRegistryStoreProtocol(Protocol):
    """Shared contract for encrypted and SQLite registry backends."""

    @property
    def path(self) -> Path: ...

    def exists(self) -> bool: ...

    def load_entries(self) -> list[WorkflowRegistryEntry]: ...

    def save_entries(self, entries: list[WorkflowRegistryEntry]) -> None: ...


class WorkflowRegistryStore:
    """Encrypt and persist workflow configuration entries to a local file."""

    def __init__(self, settings: Settings) -> None:
        self._path = settings.workflow_registry_path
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

    def _encrypt_payload(self, payload: dict[str, Any]) -> bytes:
        try:
            return self._fernet.encrypt(json.dumps(payload).encode("utf-8"))
        except Exception as exc:  # pragma: no cover
            raise CredentialStoreError(
                "Unable to encrypt deployment workflow registry."
            ) from exc

    def _atomic_write(self, encrypted: bytes) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self._path.with_suffix(self._path.suffix + ".tmp")
        temp_path.write_bytes(encrypted)
        temp_path.replace(self._path)

    def exists(self) -> bool:
        return self._path.is_file() and self._path.stat().st_size > 0

    def load_entries(self) -> list[WorkflowRegistryEntry]:
        if not self.exists():
            return []
        try:
            raw = self._path.read_bytes()
            decrypted = self._fernet.decrypt(raw)
            payload = json.loads(decrypted.decode("utf-8"))
        except InvalidToken as exc:
            raise CredentialStoreError(
                "Deployment workflow registry could not be decrypted. "
                "Check CREDENTIALS_ENCRYPTION_KEY."
            ) from exc
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise CredentialStoreError(
                "Deployment workflow registry file is missing or corrupted."
            ) from exc

        if not isinstance(payload, dict):
            raise CredentialStoreError(
                "Deployment workflow registry envelope is invalid."
            )
        items = payload.get("entries")
        if not isinstance(items, list):
            return []
        entries: list[WorkflowRegistryEntry] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                entries.append(WorkflowRegistryEntry.model_validate(item))
            except Exception:
                logger.warning("Skipping invalid workflow registry entry")
        return entries

    def save_entries(self, entries: list[WorkflowRegistryEntry]) -> None:
        payload = {
            "version": REGISTRY_ENVELOPE_VERSION,
            "updated_at": _utc_now(),
            "entries": [entry.model_dump(mode="json") for entry in entries],
        }
        self._atomic_write(self._encrypt_payload(payload))

    @property
    def path(self) -> Path:
        return self._path


def create_workflow_registry_store(settings: Settings) -> WorkflowRegistryStoreProtocol:
    """Factory: encrypted file by default; SQLite when feature flag is enabled."""
    if settings.workflow_registry_use_database:
        from app.services.sqlite_workflow_registry_store import SqliteWorkflowRegistryStore

        return SqliteWorkflowRegistryStore(settings)
    return WorkflowRegistryStore(settings)
