"""SQLite-backed workflow registry store (Phase 3).

Mirrors ``WorkflowRegistryStore`` load/save semantics so DORA consumers can
switch backends without formula or eligibility changes. Never stores PATs.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.core.config import Settings
from app.core.exceptions import CredentialStoreError
from app.db.models.workflow_registry import WorkflowRegistryEntryRow
from app.db.session import get_session_factory
from app.schemas.workflow_registry import WorkflowRegistryEntry

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _workflow_id_to_db(value: int | str | None) -> str | None:
    if value is None:
        return None
    return str(value)


def _workflow_id_from_db(value: str | None) -> int | str | None:
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return value


def _row_to_entry(row: WorkflowRegistryEntryRow) -> WorkflowRegistryEntry:
    return WorkflowRegistryEntry(
        id=row.id,
        repository_full_name=row.repository_full_name,
        owner_login=row.owner_login,
        repository_name=row.repository_name,
        workflow_id=_workflow_id_from_db(row.workflow_id),
        workflow_name=row.workflow_name,
        workflow_path=row.workflow_path,
        workflow_filename=row.workflow_filename,
        environment=row.environment,  # type: ignore[arg-type]
        component=row.component,  # type: ignore[arg-type]
        expected_branch=row.expected_branch,
        status=row.status,  # type: ignore[arg-type]
        source=row.source,  # type: ignore[arg-type]
        confidence=row.confidence,  # type: ignore[arg-type]
        confidence_score=row.confidence_score,
        classification=row.classification,
        evidence=list(row.evidence or []),
        uncertainty_reasons=list(row.uncertainty_reasons or []),
        rejection_reasons=list(row.rejection_reasons or []),
        stale=bool(row.stale),
        last_seen_at=row.last_seen_at,
        confirmed_at=row.confirmed_at,
        rejected_at=row.rejected_at,
        updated_at=row.updated_at,
        dora_enabled=bool(row.dora_enabled),
        notes=row.notes,
    )


def _apply_entry_to_row(row: WorkflowRegistryEntryRow, entry: WorkflowRegistryEntry) -> None:
    row.repository_full_name = entry.repository_full_name
    row.owner_login = entry.owner_login
    row.repository_name = entry.repository_name
    row.workflow_id = _workflow_id_to_db(entry.workflow_id)
    row.workflow_name = entry.workflow_name
    row.workflow_path = entry.workflow_path
    row.workflow_filename = entry.workflow_filename
    row.environment = entry.environment
    row.component = entry.component
    row.expected_branch = entry.expected_branch
    row.status = entry.status
    row.source = entry.source
    row.confidence = entry.confidence
    row.confidence_score = entry.confidence_score
    row.classification = entry.classification
    row.evidence = list(entry.evidence or [])
    row.uncertainty_reasons = list(entry.uncertainty_reasons or [])
    row.rejection_reasons = list(entry.rejection_reasons or [])
    row.stale = bool(entry.stale)
    row.last_seen_at = entry.last_seen_at
    row.confirmed_at = entry.confirmed_at
    row.rejected_at = entry.rejected_at
    row.updated_at = entry.updated_at
    row.dora_enabled = bool(entry.dora_enabled)
    row.notes = entry.notes
    row.row_updated_at = _utc_now()


class SqliteWorkflowRegistryStore:
    """Persist workflow configuration entries in SQLite."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._path = settings.database_path

    @property
    def path(self) -> Path:
        return self._path

    def exists(self) -> bool:
        try:
            session_factory = get_session_factory()
        except RuntimeError:
            return False
        session = session_factory()
        try:
            row = session.scalar(select(WorkflowRegistryEntryRow.id).limit(1))
            return row is not None
        except Exception:
            return False
        finally:
            session.close()

    def load_entries(self) -> list[WorkflowRegistryEntry]:
        try:
            session_factory = get_session_factory()
        except RuntimeError as exc:
            raise CredentialStoreError(
                "SQLite workflow registry is unavailable; database is not initialised."
            ) from exc

        session = session_factory()
        try:
            rows = session.scalars(select(WorkflowRegistryEntryRow)).all()
            return [_row_to_entry(row) for row in rows]
        except Exception as exc:
            raise CredentialStoreError(
                "Unable to load workflow registry entries from SQLite."
            ) from exc
        finally:
            session.close()

    def save_entries(self, entries: list[WorkflowRegistryEntry]) -> None:
        """Replace the registry snapshot (same semantics as the encrypted store)."""
        try:
            session_factory = get_session_factory()
        except RuntimeError as exc:
            raise CredentialStoreError(
                "SQLite workflow registry is unavailable; database is not initialised."
            ) from exc

        session = session_factory()
        try:
            existing = {
                row.id: row
                for row in session.scalars(select(WorkflowRegistryEntryRow)).all()
            }
            incoming_ids = {entry.id for entry in entries}
            for entry_id, row in list(existing.items()):
                if entry_id not in incoming_ids:
                    session.delete(row)

            now = _utc_now()
            for entry in entries:
                row = existing.get(entry.id)
                if row is None:
                    row = WorkflowRegistryEntryRow(id=entry.id, row_created_at=now)
                    session.add(row)
                _apply_entry_to_row(row, entry)
            session.commit()
        except Exception as exc:
            session.rollback()
            raise CredentialStoreError(
                "Unable to save workflow registry entries to SQLite."
            ) from exc
        finally:
            session.close()
