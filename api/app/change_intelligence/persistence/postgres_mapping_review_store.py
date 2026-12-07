"""PostgreSQL-backed mapping-review store for Change Intelligence."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.change_intelligence.core.errors import (
    ChangeIntelligenceConflictError,
    ChangeIntelligenceNotFoundError,
)
from app.change_intelligence.persistence.db import (
    ChangeIntelligenceDatabaseError,
    get_ci_session_factory,
)
from app.change_intelligence.persistence.models import (
    CIMappingHistoryRow,
    CIMappingOverrideRow,
    CIMappingReviewRow,
)
from app.change_intelligence.schemas.mapping_review import (
    MappingDecision,
    MappingDecisionHistoryEntry,
    MappingOriginalAssociation,
    MappingOverride,
    MappingReviewItem,
)
from app.change_intelligence.storage.mapping_review_store import (
    MappingReviewRecord,
    StorageBackendName,
)


class PostgresMappingReviewStore:
    """Durable CI mapping-review repository. Never touches EP SQLite."""

    backend_name: StorageBackendName = "postgresql"

    def __init__(
        self, session_factory: sessionmaker[Session] | None = None
    ) -> None:
        self._session_factory = session_factory

    def _sessions(self) -> sessionmaker[Session]:
        if self._session_factory is not None:
            return self._session_factory
        try:
            return get_ci_session_factory()
        except ChangeIntelligenceDatabaseError as exc:
            raise ChangeIntelligenceDatabaseError(exc.message) from exc

    def get(self, mapping_id: str) -> MappingReviewRecord | None:
        with self._sessions()() as session:
            row = session.get(CIMappingReviewRow, mapping_id)
            if row is None:
                return None
            return self._to_record(session, row)

    def list_records(self) -> list[MappingReviewRecord]:
        with self._sessions()() as session:
            rows = session.scalars(select(CIMappingReviewRow)).all()
            return [self._to_record(session, row) for row in rows]

    def find_by_idempotency_key(
        self, mapping_id: str, idempotency_key: str
    ) -> MappingReviewRecord | None:
        with self._sessions()() as session:
            history = session.scalar(
                select(CIMappingHistoryRow).where(
                    CIMappingHistoryRow.mapping_id == mapping_id,
                    CIMappingHistoryRow.idempotency_key == idempotency_key,
                )
            )
            if history is None:
                return None
            row = session.get(CIMappingReviewRow, mapping_id)
            if row is None:
                return None
            return self._to_record(session, row)

    def upsert(self, record: MappingReviewRecord) -> MappingReviewRecord:
        with self._sessions()() as session:
            try:
                row = session.get(
                    CIMappingReviewRow, record.item.mapping_id, with_for_update=True
                )
                now = datetime.now(UTC)
                if row is None:
                    row = CIMappingReviewRow(
                        mapping_id=record.item.mapping_id,
                        relationship_type=record.item.relationship_type.value,
                        status=record.item.status.value,
                        subject_json=record.item.subject.model_dump(mode="json"),
                        original_association_json=record.item.original_association.model_dump(
                            mode="json"
                        ),
                        candidates_json=[
                            candidate.model_dump(mode="json")
                            for candidate in record.item.candidates
                        ],
                        current_override_id=(
                            record.current_override.override_id
                            if record.current_override is not None
                            else None
                        ),
                        latest_decision_id=record.item.latest_decision_id,
                        source_fingerprint=record.item.source_fingerprint,
                        source_changed_since_review=record.item.source_changed_since_review,
                        automatic_confirmed=record.item.automatic_confirmed,
                        version=max(record.item.version, 1),
                        created_at=record.item.created_at,
                        updated_at=record.item.updated_at,
                    )
                    session.add(row)
                    self._replace_history(session, record)
                    if record.current_override is not None:
                        self._upsert_override(session, record.current_override)
                    session.commit()
                else:
                    row.relationship_type = record.item.relationship_type.value
                    row.status = record.item.status.value
                    row.subject_json = record.item.subject.model_dump(mode="json")
                    row.original_association_json = (
                        record.item.original_association.model_dump(mode="json")
                    )
                    row.candidates_json = [
                        candidate.model_dump(mode="json")
                        for candidate in record.item.candidates
                    ]
                    row.current_override_id = (
                        record.current_override.override_id
                        if record.current_override is not None
                        else None
                    )
                    row.latest_decision_id = record.item.latest_decision_id
                    row.source_fingerprint = record.item.source_fingerprint
                    row.source_changed_since_review = (
                        record.item.source_changed_since_review
                    )
                    row.automatic_confirmed = record.item.automatic_confirmed
                    # Keep version stable across source sync; decisions bump it.
                    row.updated_at = now
                    if record.current_override is not None:
                        self._upsert_override(session, record.current_override)
                    # Preserve existing history; sync path may append system_seed only for new rows.
                    existing_decision_ids = {
                        entry.decision_id for entry in row.history_entries
                    }
                    for entry in record.history:
                        if entry.decision.decision_id not in existing_decision_ids:
                            session.add(self._history_row(record.item.mapping_id, entry))
                    session.commit()
                session.refresh(row)
                return self._to_record(session, row)
            except Exception:
                session.rollback()
                raise

    def apply_decision(
        self,
        *,
        mapping_id: str,
        expected_version: int | None,
        idempotency_key: str | None,
        updated_item: MappingReviewItem,
        history_entry: MappingDecisionHistoryEntry,
        current_override: MappingOverride | None,
    ) -> MappingReviewRecord:
        key = idempotency_key or f"auto:{uuid4().hex}"
        with self._sessions()() as session:
            try:
                row = session.get(CIMappingReviewRow, mapping_id, with_for_update=True)
                if row is None:
                    raise ChangeIntelligenceNotFoundError(
                        "ci_mapping_not_found",
                        f"Mapping review '{mapping_id}' was not found.",
                    )

                existing_idempotent = session.scalar(
                    select(CIMappingHistoryRow).where(
                        CIMappingHistoryRow.mapping_id == mapping_id,
                        CIMappingHistoryRow.idempotency_key == key,
                    )
                )
                if existing_idempotent is not None:
                    prior = existing_idempotent.decision_json
                    same_decision = (
                        prior.get("action") == history_entry.decision.action.value
                        and prior.get("new_status")
                        == history_entry.decision.new_status.value
                        and prior.get("selected_candidate_id")
                        == history_entry.decision.selected_candidate_id
                        and prior.get("rationale") == history_entry.decision.rationale
                        and prior.get("corrected_target_entity_id")
                        == history_entry.decision.corrected_target_entity_id
                    )
                    if same_decision:
                        session.rollback()
                        refreshed = self.get(mapping_id)
                        assert refreshed is not None
                        return refreshed
                    raise ChangeIntelligenceConflictError(
                        "ci_mapping_idempotency_conflict",
                        "Idempotency key was reused with a different decision payload.",
                    )

                if expected_version is not None and row.version != expected_version:
                    raise ChangeIntelligenceConflictError(
                        "ci_mapping_version_conflict",
                        (
                            f"Mapping version mismatch: expected {expected_version}, "
                            f"current {row.version}."
                        ),
                    )

                now = datetime.now(UTC)
                next_version = row.version + 1
                if current_override is not None:
                    self._upsert_override(session, current_override)
                    row.current_override_id = current_override.override_id
                else:
                    row.current_override_id = None

                row.status = updated_item.status.value
                row.subject_json = updated_item.subject.model_dump(mode="json")
                row.original_association_json = (
                    updated_item.original_association.model_dump(mode="json")
                )
                row.candidates_json = [
                    candidate.model_dump(mode="json")
                    for candidate in updated_item.candidates
                ]
                row.latest_decision_id = updated_item.latest_decision_id
                row.source_fingerprint = updated_item.source_fingerprint
                row.source_changed_since_review = updated_item.source_changed_since_review
                row.automatic_confirmed = updated_item.automatic_confirmed
                row.version = next_version
                row.updated_at = now

                history_row = self._history_row(mapping_id, history_entry, idempotency_key=key)
                session.add(history_row)
                session.commit()
                session.refresh(row)
                return self._to_record(session, row)
            except IntegrityError as exc:
                session.rollback()
                # Concurrent duplicate idempotency insert.
                existing = self.get(mapping_id)
                if existing is not None and any(
                    entry.decision.decision_id == history_entry.decision.decision_id
                    or (
                        idempotency_key is not None
                        and entry.decision.decision_id
                        == existing.item.latest_decision_id
                    )
                    for entry in existing.history
                ):
                    return existing
                raise ChangeIntelligenceConflictError(
                    "ci_mapping_idempotency_conflict",
                    "Concurrent duplicate decision submission was rejected.",
                ) from exc
            except (ChangeIntelligenceConflictError, ChangeIntelligenceNotFoundError):
                session.rollback()
                raise
            except Exception:
                session.rollback()
                raise

    def clear(self) -> None:
        from sqlalchemy import delete

        with self._sessions()() as session:
            session.execute(delete(CIMappingHistoryRow))
            session.execute(delete(CIMappingOverrideRow))
            session.execute(delete(CIMappingReviewRow))
            session.commit()

    def _replace_history(self, session: Session, record: MappingReviewRecord) -> None:
        for entry in record.history:
            session.add(self._history_row(record.item.mapping_id, entry))

    def _upsert_override(self, session: Session, override: MappingOverride) -> None:
        row = session.get(CIMappingOverrideRow, override.override_id)
        payload = {
            "mapping_id": override.mapping_id,
            "relationship_type": override.relationship_type.value,
            "target_entity_type": override.target_entity_type.value,
            "target_entity_id": override.target_entity_id,
            "reviewer_json": override.reviewer.model_dump(mode="json"),
            "rationale": override.rationale,
            "decision_id": override.decision_id,
            "created_at": override.created_at,
        }
        if row is None:
            session.add(CIMappingOverrideRow(override_id=override.override_id, **payload))
        else:
            for key, value in payload.items():
                setattr(row, key, value)

    def _history_row(
        self,
        mapping_id: str,
        entry: MappingDecisionHistoryEntry,
        *,
        idempotency_key: str | None = None,
    ) -> CIMappingHistoryRow:
        decision = entry.decision
        return CIMappingHistoryRow(
            mapping_id=mapping_id,
            decision_id=decision.decision_id,
            action=decision.action.value,
            previous_status=(
                decision.previous_status.value if decision.previous_status else None
            ),
            new_status=decision.new_status.value,
            decision_json=decision.model_dump(mode="json"),
            original_association_json=entry.original_association_snapshot.model_dump(
                mode="json"
            ),
            previous_override_json=(
                entry.previous_override.model_dump(mode="json")
                if entry.previous_override is not None
                else None
            ),
            new_override_json=(
                entry.new_override.model_dump(mode="json")
                if entry.new_override is not None
                else None
            ),
            reviewer_json=(
                decision.reviewer.model_dump(mode="json")
                if decision.reviewer is not None
                else None
            ),
            rationale=decision.rationale,
            source_fingerprint=decision.source_fingerprint,
            idempotency_key=idempotency_key,
            decided_at=decision.decided_at,
        )

    def _to_record(
        self, session: Session, row: CIMappingReviewRow
    ) -> MappingReviewRecord:
        override = None
        if row.current_override_id:
            override_row = session.get(CIMappingOverrideRow, row.current_override_id)
            if override_row is not None:
                override = MappingOverride.model_validate(
                    {
                        "override_id": override_row.override_id,
                        "mapping_id": override_row.mapping_id,
                        "relationship_type": override_row.relationship_type,
                        "target_entity_type": override_row.target_entity_type,
                        "target_entity_id": override_row.target_entity_id,
                        "reviewer": override_row.reviewer_json,
                        "rationale": override_row.rationale,
                        "created_at": override_row.created_at,
                        "decision_id": override_row.decision_id,
                    }
                )

        item = MappingReviewItem.model_validate(
            {
                "mapping_id": row.mapping_id,
                "relationship_type": row.relationship_type,
                "status": row.status,
                "subject": row.subject_json,
                "original_association": row.original_association_json,
                "candidates": row.candidates_json,
                "current_override": (
                    override.model_dump(mode="json") if override is not None else None
                ),
                "latest_decision_id": row.latest_decision_id,
                "source_fingerprint": row.source_fingerprint,
                "source_changed_since_review": row.source_changed_since_review,
                "automatic_confirmed": row.automatic_confirmed,
                "version": row.version,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
            }
        )
        history = [
            MappingDecisionHistoryEntry(
                decision=MappingDecision.model_validate(entry.decision_json),
                original_association_snapshot=MappingOriginalAssociation.model_validate(
                    entry.original_association_json
                ),
                previous_override=(
                    MappingOverride.model_validate(entry.previous_override_json)
                    if entry.previous_override_json is not None
                    else None
                ),
                new_override=(
                    MappingOverride.model_validate(entry.new_override_json)
                    if entry.new_override_json is not None
                    else None
                ),
            )
            for entry in sorted(row.history_entries, key=lambda item: item.id)
        ]
        return MappingReviewRecord(
            item=item, history=history, current_override=override
        )
