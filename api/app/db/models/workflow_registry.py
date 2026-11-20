"""Phase 3 — deployment workflow registry configuration (SQLite).

Mirrors ``WorkflowRegistryEntry`` field semantics. Does not store GitHub runs,
metrics, PATs, or encryption keys.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WorkflowRegistryEntryRow(Base):
    __tablename__ = "workflow_registry_entries"
    __table_args__ = (
        UniqueConstraint(
            "repository_full_name",
            "workflow_path",
            name="uq_workflow_registry_repo_path",
        ),
        Index("ix_workflow_registry_status", "status"),
        Index("ix_workflow_registry_dora_enabled", "dora_enabled"),
        Index("ix_workflow_registry_stale", "stale"),
        Index("ix_workflow_registry_owner_login", "owner_login"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    repository_full_name: Mapped[str] = mapped_column(
        String(512, collation="NOCASE"),
        nullable=False,
    )
    owner_login: Mapped[str] = mapped_column(String(255), nullable=False)
    repository_name: Mapped[str] = mapped_column(String(255), nullable=False)
    workflow_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    workflow_name: Mapped[str | None] = mapped_column(String(512), nullable=True)
    workflow_path: Mapped[str] = mapped_column(
        String(1024, collation="NOCASE"),
        nullable=False,
    )
    workflow_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    environment: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")
    component: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expected_branch: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="discovered")
    confidence: Mapped[str | None] = mapped_column(String(16), nullable=True)
    confidence_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    classification: Mapped[str | None] = mapped_column(String(64), nullable=True)
    evidence: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    uncertainty_reasons: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    rejection_reasons: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    stale: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_seen_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    confirmed_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rejected_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dora_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Internal bookkeeping only — not part of the public registry API contract.
    row_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    row_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
