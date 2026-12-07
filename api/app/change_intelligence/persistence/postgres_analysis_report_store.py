"""PostgreSQL Module 12 snapshot store. Insert and read only."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.change_intelligence.core.errors import ChangeIntelligenceConflictError
from app.change_intelligence.persistence.db import (
    ChangeIntelligenceDatabaseError,
    get_ci_session_factory,
)
from app.change_intelligence.persistence.models import CIAnalysisReportSnapshotRow
from app.change_intelligence.schemas.analysis_report import AnalysisReportSnapshot


class PostgresAnalysisReportStore:
    def __init__(self, session_factory: sessionmaker[Session] | None = None) -> None:
        self._session_factory = session_factory

    def _sessions(self) -> sessionmaker[Session]:
        if self._session_factory is not None:
            return self._session_factory
        try:
            return get_ci_session_factory()
        except ChangeIntelligenceDatabaseError as exc:
            raise ChangeIntelligenceDatabaseError(exc.message) from exc

    def get(self, snapshot_id: str) -> AnalysisReportSnapshot | None:
        with self._sessions()() as session:
            row = session.get(CIAnalysisReportSnapshotRow, snapshot_id)
            if row is None:
                return None
            return _from_row(row)

    def get_by_identity(
        self, analysis_id: str, content_hash: str
    ) -> AnalysisReportSnapshot | None:
        with self._sessions()() as session:
            row = session.scalar(
                select(CIAnalysisReportSnapshotRow).where(
                    CIAnalysisReportSnapshotRow.analysis_id == analysis_id,
                    CIAnalysisReportSnapshotRow.content_hash == content_hash,
                )
            )
            if row is None:
                return None
            return _from_row(row)

    def insert(self, snapshot: AnalysisReportSnapshot) -> None:
        row = CIAnalysisReportSnapshotRow(
            snapshot_id=snapshot.snapshot_id,
            analysis_id=snapshot.analysis_id,
            content_hash=snapshot.content_hash,
            schema_version=snapshot.schema_version,
            repository_id=snapshot.repository_id,
            pull_request_id=snapshot.pull_request_id,
            pull_request_number=snapshot.pull_request_number,
            base_revision=snapshot.base_revision,
            head_revision=snapshot.head_revision,
            task_id=snapshot.task_id,
            readiness_status=snapshot.readiness_status,
            report_json=snapshot.model_dump(mode="json"),
            generated_at=snapshot.generated_at,
        )
        with self._sessions()() as session:
            session.add(row)
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise ChangeIntelligenceConflictError(
                    "ci_report_snapshot_exists",
                    "An analysis report snapshot with this identity already exists.",
                ) from exc

    def list_snapshots(
        self,
        *,
        repository_id: str,
        pull_request_number: int | None,
        limit: int,
        offset: int,
    ) -> tuple[int, list[AnalysisReportSnapshot]]:
        filters = [CIAnalysisReportSnapshotRow.repository_id == repository_id]
        if pull_request_number is not None:
            filters.append(
                CIAnalysisReportSnapshotRow.pull_request_number == pull_request_number
            )
        with self._sessions()() as session:
            total = session.scalar(
                select(func.count())
                .select_from(CIAnalysisReportSnapshotRow)
                .where(*filters)
            )
            rows = session.scalars(
                select(CIAnalysisReportSnapshotRow)
                .where(*filters)
                .order_by(
                    CIAnalysisReportSnapshotRow.generated_at.desc(),
                    CIAnalysisReportSnapshotRow.snapshot_id.asc(),
                )
                .limit(limit)
                .offset(offset)
            ).all()
            return int(total or 0), [_from_row(row) for row in rows]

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


def _from_row(row: CIAnalysisReportSnapshotRow) -> AnalysisReportSnapshot:
    return AnalysisReportSnapshot.model_validate(row.report_json)
