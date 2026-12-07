"""SQLAlchemy models for Change Intelligence mapping-review persistence.

Tables are CI-owned and live only in the nexora_ci PostgreSQL database.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.change_intelligence.persistence.base import CIBase


class CIMappingReviewRow(CIBase):
    __tablename__ = "ci_mapping_reviews"

    mapping_id: Mapped[str] = mapped_column(String(512), primary_key=True)
    relationship_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    subject_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    original_association_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    candidates_json: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    # Soft reference to avoid a circular FK with ci_mapping_overrides.
    current_override_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    latest_decision_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_fingerprint: Mapped[str] = mapped_column(String(128), nullable=False)
    source_changed_since_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    automatic_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    history_entries: Mapped[list[CIMappingHistoryRow]] = relationship(
        "CIMappingHistoryRow",
        back_populates="review",
        cascade="all, delete-orphan",
        order_by="CIMappingHistoryRow.id",
        lazy="selectin",
    )
    overrides: Mapped[list[CIMappingOverrideRow]] = relationship(
        "CIMappingOverrideRow",
        back_populates="review",
        foreign_keys="CIMappingOverrideRow.mapping_id",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    __table_args__ = (
        Index("ix_ci_mapping_reviews_type_status", "relationship_type", "status"),
    )


class CIMappingOverrideRow(CIBase):
    __tablename__ = "ci_mapping_overrides"

    override_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    mapping_id: Mapped[str] = mapped_column(
        String(512),
        ForeignKey("ci_mapping_reviews.mapping_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    relationship_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_entity_id: Mapped[str | None] = mapped_column(String(512), nullable=True)
    reviewer_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    decision_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    review: Mapped[CIMappingReviewRow] = relationship(
        "CIMappingReviewRow",
        back_populates="overrides",
        foreign_keys=[mapping_id],
    )


class CIMappingHistoryRow(CIBase):
    __tablename__ = "ci_mapping_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    mapping_id: Mapped[str] = mapped_column(
        String(512),
        ForeignKey("ci_mapping_reviews.mapping_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    decision_id: Mapped[str] = mapped_column(String(128), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    new_status: Mapped[str] = mapped_column(String(64), nullable=False)
    decision_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    original_association_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    previous_override_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    new_override_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    reviewer_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_fingerprint: Mapped[str] = mapped_column(String(128), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    review: Mapped[CIMappingReviewRow] = relationship(
        "CIMappingReviewRow",
        back_populates="history_entries",
    )

    __table_args__ = (
        UniqueConstraint(
            "mapping_id",
            "idempotency_key",
            name="uq_ci_mapping_history_mapping_idempotency",
        ),
        UniqueConstraint("decision_id", name="uq_ci_mapping_history_decision_id"),
        Index("ix_ci_mapping_history_mapping_decided", "mapping_id", "decided_at"),
    )


class CIAnalysisReportSnapshotRow(CIBase):
    """Immutable Module 12 analysis-report snapshot.

    Application code may insert and read rows. UPDATE and DELETE are rejected
    by SQLAlchemy events here and by the PostgreSQL trigger
    ``ci_m12_snapshots_immutable``.
    """

    __tablename__ = "ci_analysis_report_snapshots"

    snapshot_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    analysis_id: Mapped[str] = mapped_column(String(128), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    repository_id: Mapped[str] = mapped_column(String(512), nullable=False)
    pull_request_id: Mapped[str | None] = mapped_column(String(512), nullable=True)
    pull_request_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    base_revision: Mapped[str] = mapped_column(String(128), nullable=False)
    head_revision: Mapped[str] = mapped_column(String(128), nullable=False)
    task_id: Mapped[str | None] = mapped_column(String(512), nullable=True)
    readiness_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    report_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "analysis_id",
            "content_hash",
            name="uq_ci_m12_snapshots_analysis_content",
        ),
        Index("ix_ci_m12_snapshots_analysis_id", "analysis_id"),
        Index(
            "ix_ci_m12_snapshots_repo_pr_time",
            "repository_id",
            "pull_request_number",
            "generated_at",
            "snapshot_id",
        ),
    )


def _reject_snapshot_mutation(mapper: object, connection: object, target: object) -> None:
    del mapper, connection, target
    from app.change_intelligence.core.errors import ChangeIntelligenceConflictError

    raise ChangeIntelligenceConflictError(
        "ci_report_snapshot_immutable",
        "Analysis report snapshots are immutable. UPDATE and DELETE are forbidden.",
    )


event.listen(CIAnalysisReportSnapshotRow, "before_update", _reject_snapshot_mutation)
event.listen(CIAnalysisReportSnapshotRow, "before_delete", _reject_snapshot_mutation)
