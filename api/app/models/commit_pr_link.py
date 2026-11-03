from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.core.database import Base


class CommitPrLink(Base):
    __tablename__ = "commit_pr_link"
    __table_args__ = (
        UniqueConstraint("commit_id", "pr_id", name="uq_commit_pr_link_commit_id_pr_id"),
    )

    link_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    commit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("commit.commit_id"), nullable=False
    )
    pr_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("pull_request.pr_id"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    commit: Mapped[Commit] = relationship(back_populates="pull_request_links")
    pull_request: Mapped[PullRequest] = relationship(back_populates="commit_links")
