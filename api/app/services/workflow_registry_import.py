"""Import encrypted workflow registry entries into SQLite (Phase 3).

Explicit, repeatable import with reconciliation rules. Leaves the encrypted
``.enc`` file unchanged as a recovery backup. Never logs PATs or keys.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select

from app.core.config import Settings
from app.core.exceptions import CredentialEncryptionError, CredentialStoreError
from app.db.models.workflow_registry import WorkflowRegistryEntryRow
from app.db.session import get_session_factory, init_db
from app.schemas.workflow_registry import WorkflowRegistryEntry
from app.services.sqlite_workflow_registry_store import _apply_entry_to_row, _utc_now
from app.services.workflow_registry_store import WorkflowRegistryStore

logger = logging.getLogger(__name__)


@dataclass
class WorkflowRegistryImportReport:
    source_filename: str
    source_entry_count: int = 0
    inserted: int = 0
    updated: int = 0
    skipped_newer_db: int = 0
    skipped_natural_key_conflict: int = 0
    skipped_invalid: int = 0
    errors: list[str] = field(default_factory=list)
    success: bool = True

    def as_dict(self) -> dict[str, object]:
        return {
            "source_filename": self.source_filename,
            "source_entry_count": self.source_entry_count,
            "inserted": self.inserted,
            "updated": self.updated,
            "skipped_newer_db": self.skipped_newer_db,
            "skipped_natural_key_conflict": self.skipped_natural_key_conflict,
            "skipped_invalid": self.skipped_invalid,
            "errors": list(self.errors),
            "success": self.success,
        }


def _natural_key(repository_full_name: str, workflow_path: str) -> tuple[str, str]:
    return repository_full_name.strip().lower(), workflow_path.strip().lower()


def _parse_timestamp(value: str | None) -> datetime | None:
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


def _db_is_newer(db_updated_at: str | None, imported_updated_at: str | None) -> bool:
    """True when the database row is strictly newer than the imported entry."""
    db_ts = _parse_timestamp(db_updated_at)
    imported_ts = _parse_timestamp(imported_updated_at)
    if db_ts is None or imported_ts is None:
        return False
    return db_ts > imported_ts


class WorkflowRegistryImportService:
    """Import encrypted registry snapshots into ``workflow_registry_entries``."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def import_from_encrypted_store(
        self,
        *,
        encrypted_store: WorkflowRegistryStore | None = None,
    ) -> WorkflowRegistryImportReport:
        source = encrypted_store or WorkflowRegistryStore(self._settings)
        report = WorkflowRegistryImportReport(source_filename=source.path.name)

        try:
            entries = source.load_entries()
        except (CredentialStoreError, CredentialEncryptionError) as exc:
            report.success = False
            report.errors.append(exc.message)
            logger.error("Workflow registry import failed: %s", exc.message)
            return report
        except Exception as exc:  # pragma: no cover - defensive
            report.success = False
            report.errors.append("Unexpected failure reading encrypted registry.")
            logger.exception("Unexpected workflow registry import failure")
            return report

        report.source_entry_count = len(entries)
        if not entries:
            logger.info(
                "Workflow registry import found 0 entries in %s; database unchanged.",
                report.source_filename,
            )
            return report

        try:
            init_db(self._settings)
            session_factory = get_session_factory()
        except Exception as exc:
            report.success = False
            report.errors.append("SQLite database is not available for import.")
            logger.exception("Workflow registry import could not initialise SQLite")
            return report

        session = session_factory()
        try:
            existing_rows = list(session.scalars(select(WorkflowRegistryEntryRow)).all())
            by_id = {row.id: row for row in existing_rows}
            by_natural: dict[tuple[str, str], WorkflowRegistryEntryRow] = {}
            for row in existing_rows:
                by_natural[_natural_key(row.repository_full_name, row.workflow_path)] = row

            now = _utc_now()
            for entry in entries:
                try:
                    WorkflowRegistryEntry.model_validate(entry.model_dump())
                except Exception:
                    report.skipped_invalid += 1
                    continue

                natural = _natural_key(entry.repository_full_name, entry.workflow_path)
                existing = by_id.get(entry.id)
                if existing is None:
                    conflict = by_natural.get(natural)
                    if conflict is not None and conflict.id != entry.id:
                        report.skipped_natural_key_conflict += 1
                        report.errors.append(
                            f"Skipped entry due to natural-key conflict "
                            f"for repository/path (imported id preserved in source only)."
                        )
                        continue
                    row = WorkflowRegistryEntryRow(id=entry.id, row_created_at=now)
                    session.add(row)
                    _apply_entry_to_row(row, entry)
                    by_id[entry.id] = row
                    by_natural[natural] = row
                    report.inserted += 1
                    continue

                if _db_is_newer(existing.updated_at, entry.updated_at):
                    report.skipped_newer_db += 1
                    continue

                # Same natural key owned by a different DB id — do not clobber.
                owner = by_natural.get(natural)
                if owner is not None and owner.id != entry.id:
                    report.skipped_natural_key_conflict += 1
                    report.errors.append(
                        "Skipped update due to natural-key conflict with another "
                        "database entry."
                    )
                    continue

                _apply_entry_to_row(existing, entry)
                by_natural[natural] = existing
                report.updated += 1

            session.commit()
        except Exception:
            session.rollback()
            report.success = False
            report.errors.append("Failed while writing workflow registry rows to SQLite.")
            logger.exception("Workflow registry import write failed")
        finally:
            session.close()

        logger.info(
            "Workflow registry import complete source=%s inserted=%s updated=%s "
            "skipped_newer=%s skipped_conflict=%s skipped_invalid=%s",
            report.source_filename,
            report.inserted,
            report.updated,
            report.skipped_newer_db,
            report.skipped_natural_key_conflict,
            report.skipped_invalid,
        )
        return report
