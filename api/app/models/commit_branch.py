from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.core.database import Base


class CommitBranch(Base):
    """Many branches can contain one commit.

    commit.branch_id remains an optional single pointer. It is not unique and
    it is not this membership.
    """

    __tablename__ = "commit_branch"
    __table_args__ = (
        UniqueConstraint(
            "commit_id",
            "branch_id",
            name="uq_commit_branch_commit_id_branch_id",
        ),
    )

    commit_branch_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    commit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("commit.commit_id"), nullable=False
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("branch.branch_id"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    commit: Mapped[Commit] = relationship(back_populates="branch_memberships")
    branch: Mapped[Branch] = relationship(back_populates="memberships")
