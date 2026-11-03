from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.core.database import Base


class PrChangedFile(Base):
    __tablename__ = "pr_changed_file"
    __table_args__ = (
        Index(
            "uq_pr_changed_file_pr_id_file_path",
            "pr_id",
            "file_path",
            unique=True,
            postgresql_where=text("file_path IS NOT NULL"),
            sqlite_where=text("file_path IS NOT NULL"),
        ),
    )

    pr_file_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    pr_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("pull_request.pr_id"), nullable=False
    )
    file_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    previous_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    patch_availability: Mapped[str | None] = mapped_column(String(50), nullable=True)
    additions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deletions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    changes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_important: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_applied_source_revision: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    pull_request: Mapped[PullRequest] = relationship(back_populates="changed_files")
