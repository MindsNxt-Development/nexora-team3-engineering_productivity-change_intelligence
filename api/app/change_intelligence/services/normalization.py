"""Deterministic normalization helpers that preserve source IDs and conflicts."""

from __future__ import annotations

from typing import Any, Callable, TypeVar

from pydantic import BaseModel

from app.change_intelligence.schemas.context import (
    DataQualityCode,
    DataQualityIssue,
    SourceSystem,
)

T = TypeVar("T", bound=BaseModel)


def normalize_source_records(
    records: list[T],
    *,
    source_id: Callable[[T], str],
    entity_type: str,
    source: SourceSystem,
) -> tuple[list[T], list[DataQualityIssue]]:
    """Collapse exact duplicate records while retaining contradictory records.

    Exact duplicates are represented once and reported. Records sharing an ID but
    carrying different values are both retained and reported as a source conflict.
    No replacement IDs or field precedence rules are invented here.
    """
    normalized: list[T] = []
    issues: list[DataQualityIssue] = []
    seen: dict[str, dict[str, dict[str, Any]]] = {}

    for record in records:
        record_id = source_id(record)
        fingerprint = record.model_dump_json()
        previous = seen.setdefault(record_id, {})
        if fingerprint in previous:
            issues.append(
                DataQualityIssue(
                    code=DataQualityCode.DUPLICATE_SOURCE_RECORD,
                    entity_type=entity_type,
                    source_id=record_id,
                    message=f"An identical duplicate {entity_type} record was collapsed.",
                    candidate_source_ids=[record_id],
                    source=source,
                )
            )
            continue

        if previous:
            issues.append(
                DataQualityIssue(
                    code=DataQualityCode.CONFLICTING_SOURCE_RECORD,
                    entity_type=entity_type,
                    source_id=record_id,
                    message=(
                        f"Multiple non-identical {entity_type} records share this source ID; "
                        "all variants were retained."
                    ),
                    candidate_source_ids=[record_id],
                    source_variants=[
                        *previous.values(),
                        record.model_dump(mode="json"),
                    ],
                    source=source,
                )
            )
        previous[fingerprint] = record.model_dump(mode="json")
        normalized.append(record)

    return normalized, issues


def stable_unique_ids(values: list[str]) -> list[str]:
    """Remove exact repeated references without changing source identifier values."""
    return list(dict.fromkeys(value for value in values if value))


def source_record_id(record: Any, field: str) -> str:
    """Read an already source-owned ID from a Pydantic record."""
    value = getattr(record, field)
    return str(value)
