"""In-memory Module 12 snapshot store. Insert and read only."""

from __future__ import annotations

from app.change_intelligence.core.errors import ChangeIntelligenceConflictError
from app.change_intelligence.schemas.analysis_report import AnalysisReportSnapshot


class InMemoryAnalysisReportStore:
    def __init__(self) -> None:
        self._by_id: dict[str, AnalysisReportSnapshot] = {}
        self._by_identity: dict[tuple[str, str], str] = {}

    def get(self, snapshot_id: str) -> AnalysisReportSnapshot | None:
        return self._by_id.get(snapshot_id)

    def get_by_identity(
        self, analysis_id: str, content_hash: str
    ) -> AnalysisReportSnapshot | None:
        snapshot_id = self._by_identity.get((analysis_id, content_hash))
        if snapshot_id is None:
            return None
        return self._by_id.get(snapshot_id)

    def insert(self, snapshot: AnalysisReportSnapshot) -> None:
        key = (snapshot.analysis_id, snapshot.content_hash)
        if snapshot.snapshot_id in self._by_id or key in self._by_identity:
            raise ChangeIntelligenceConflictError(
                "ci_report_snapshot_exists",
                "An analysis report snapshot with this identity already exists.",
            )
        stored = snapshot.model_copy(deep=True)
        self._by_id[stored.snapshot_id] = stored
        self._by_identity[key] = stored.snapshot_id

    def list_snapshots(
        self,
        *,
        repository_id: str,
        pull_request_number: int | None,
        limit: int,
        offset: int,
    ) -> tuple[int, list[AnalysisReportSnapshot]]:
        rows = [
            row
            for row in self._by_id.values()
            if row.repository_id == repository_id
            and (
                pull_request_number is None
                or row.pull_request_number == pull_request_number
            )
        ]
        rows.sort(key=lambda row: row.snapshot_id)
        rows.sort(key=lambda row: row.generated_at, reverse=True)
        return len(rows), [row.model_copy(deep=True) for row in rows[offset : offset + limit]]

    def update(self, *args: object, **kwargs: object) -> None:
        del args, kwargs
        raise ChangeIntelligenceConflictError(
            "ci_report_snapshot_immutable",
            "Analysis report snapshots are immutable. UPDATE is forbidden.",
        )

    def delete(self, *args: object, **kwargs: object) -> None:
        del args, kwargs
        raise ChangeIntelligenceConflictError(
            "ci_report_snapshot_immutable",
            "Analysis report snapshots are immutable. DELETE is forbidden.",
        )
