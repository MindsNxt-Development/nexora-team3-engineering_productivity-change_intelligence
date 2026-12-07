from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

from app.change_intelligence.providers.mock import FIXTURE_TIME, TASK_ID
from app.change_intelligence.schemas.context import (
    DataQualityCode,
    OrganizationContext,
    SourceSystem,
    TaskContext,
)
from app.change_intelligence.services.normalization import (
    normalize_source_records,
    stable_unique_ids,
)


def test_naive_and_offset_timestamps_are_normalized_to_utc() -> None:
    naive = OrganizationContext(
        organization_id="team1:org:naive-time",
        name="Naive timestamp",
        created_at=datetime(2026, 1, 15, 12, 0),
    )
    offset = OrganizationContext(
        organization_id="team1:org:offset-time",
        name="Offset timestamp",
        created_at=datetime(2026, 1, 15, 17, 30, tzinfo=timezone(timedelta(hours=5, minutes=30))),
    )

    assert naive.created_at == FIXTURE_TIME
    assert naive.created_at is not None and naive.created_at.tzinfo == UTC
    assert offset.created_at == FIXTURE_TIME
    assert offset.created_at is not None and offset.created_at.tzinfo == UTC


def test_exact_duplicate_records_are_collapsed_and_conflicts_are_preserved() -> None:
    first = TaskContext(
        task_id=TASK_ID,
        project_id="team2:project:ci-fixture",
        title="Original task title",
        status="open",
    )
    exact_duplicate = first.model_copy(deep=True)
    conflicting_variant = first.model_copy(update={"title": "Conflicting title"})

    normalized, issues = normalize_source_records(
        [first, exact_duplicate, conflicting_variant],
        source_id=lambda item: item.task_id,
        entity_type="task",
        source=SourceSystem.TEAM2,
    )

    assert len(normalized) == 2
    assert {record.title for record in normalized} == {
        "Original task title",
        "Conflicting title",
    }
    assert {issue.code for issue in issues} == {
        DataQualityCode.DUPLICATE_SOURCE_RECORD,
        DataQualityCode.CONFLICTING_SOURCE_RECORD,
    }


def test_stable_unique_ids_preserve_original_identifiers_and_order() -> None:
    assert stable_unique_ids(["team2:task:a", "team2:task:b", "team2:task:a"]) == [
        "team2:task:a",
        "team2:task:b",
    ]
