"""Mapping-review store abstractions used by MappingReviewService.

In-memory store remains available for isolated unit tests.
PostgreSQL-backed implementation lives under
`app/change_intelligence/persistence/` (Phase 3.1).
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from threading import RLock
from typing import Literal, Protocol
from uuid import uuid4

from app.change_intelligence.core.errors import ChangeIntelligenceConflictError
from app.change_intelligence.schemas.mapping_review import (
    MappingDecisionHistoryEntry,
    MappingOverride,
    MappingReviewItem,
)

StorageBackendName = Literal["in_memory_dev", "postgresql"]


@dataclass
class MappingReviewRecord:
    item: MappingReviewItem
    history: list[MappingDecisionHistoryEntry] = field(default_factory=list)
    current_override: MappingOverride | None = None


class MappingReviewStoreProtocol(Protocol):
    backend_name: StorageBackendName

    def get(self, mapping_id: str) -> MappingReviewRecord | None: ...

    def list_records(self) -> list[MappingReviewRecord]: ...

    def upsert(self, record: MappingReviewRecord) -> MappingReviewRecord: ...

    def find_by_idempotency_key(
        self, mapping_id: str, idempotency_key: str
    ) -> MappingReviewRecord | None: ...

    def apply_decision(
        self,
        *,
        mapping_id: str,
        expected_version: int | None,
        idempotency_key: str | None,
        updated_item: MappingReviewItem,
        history_entry: MappingDecisionHistoryEntry,
        current_override: MappingOverride | None,
    ) -> MappingReviewRecord: ...

    def clear(self) -> None: ...


class InMemoryMappingReviewStore:
    """Thread-safe process-local repository for mapping reviews."""

    backend_name: StorageBackendName = "in_memory_dev"

    def __init__(self) -> None:
        self._lock = RLock()
        self._records: dict[str, MappingReviewRecord] = {}
        self._idempotency: dict[tuple[str, str], str] = {}

    def get(self, mapping_id: str) -> MappingReviewRecord | None:
        with self._lock:
            record = self._records.get(mapping_id)
            return deepcopy(record) if record is not None else None

    def list_records(self) -> list[MappingReviewRecord]:
        with self._lock:
            return [deepcopy(record) for record in self._records.values()]

    def upsert(self, record: MappingReviewRecord) -> MappingReviewRecord:
        with self._lock:
            existing = self._records.get(record.item.mapping_id)
            # Source sync must not bump optimistic versions; only apply_decision does.
            version = (
                max(record.item.version, 1)
                if existing is None
                else existing.item.version
            )
            stored_item = record.item.model_copy(deep=True, update={"version": version})
            history = [
                entry.model_copy(deep=True)
                for entry in (existing.history if existing is not None else [])
            ]
            seen = {entry.decision.decision_id for entry in history}
            for entry in record.history:
                if entry.decision.decision_id not in seen:
                    history.append(entry.model_copy(deep=True))
                    seen.add(entry.decision.decision_id)
            override = (
                record.current_override.model_copy(deep=True)
                if record.current_override is not None
                else (
                    stored_item.current_override.model_copy(deep=True)
                    if stored_item.current_override is not None
                    else None
                )
            )
            stored = MappingReviewRecord(
                item=stored_item,
                history=history,
                current_override=override,
            )
            self._records[record.item.mapping_id] = stored
            return deepcopy(stored)

    def find_by_idempotency_key(
        self, mapping_id: str, idempotency_key: str
    ) -> MappingReviewRecord | None:
        with self._lock:
            decision_id = self._idempotency.get((mapping_id, idempotency_key))
            if decision_id is None:
                return None
            record = self._records.get(mapping_id)
            if record is None:
                return None
            if any(entry.decision.decision_id == decision_id for entry in record.history):
                return deepcopy(record)
            return None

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
        with self._lock:
            existing = self._records.get(mapping_id)
            if existing is None:
                raise ChangeIntelligenceConflictError(
                    "ci_mapping_not_found",
                    f"Mapping review '{mapping_id}' was not found.",
                )

            key = idempotency_key or f"auto:{uuid4().hex}"
            idem_lookup = (mapping_id, key)
            prior_decision_id = self._idempotency.get(idem_lookup)
            if prior_decision_id is not None:
                if any(
                    entry.decision.decision_id == prior_decision_id
                    for entry in existing.history
                ):
                    return deepcopy(existing)
                raise ChangeIntelligenceConflictError(
                    "ci_mapping_idempotency_conflict",
                    "Idempotency key was reused with a different decision payload.",
                )

            current_version = existing.item.version
            if expected_version is not None and expected_version != current_version:
                raise ChangeIntelligenceConflictError(
                    "ci_mapping_version_conflict",
                    (
                        f"Mapping version mismatch: expected {expected_version}, "
                        f"current {current_version}."
                    ),
                )

            next_version = current_version + 1
            stored_item = updated_item.model_copy(
                deep=True, update={"version": next_version}
            )
            stored = MappingReviewRecord(
                item=stored_item,
                history=[
                    *[entry.model_copy(deep=True) for entry in existing.history],
                    history_entry.model_copy(deep=True),
                ],
                current_override=(
                    current_override.model_copy(deep=True)
                    if current_override is not None
                    else None
                ),
            )
            self._records[mapping_id] = stored
            self._idempotency[idem_lookup] = history_entry.decision.decision_id
            return deepcopy(stored)

    def clear(self) -> None:
        with self._lock:
            self._records.clear()
            self._idempotency.clear()


def create_in_memory_mapping_review_store() -> InMemoryMappingReviewStore:
    return InMemoryMappingReviewStore()
