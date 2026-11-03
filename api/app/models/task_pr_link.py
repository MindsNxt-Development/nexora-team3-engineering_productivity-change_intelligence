from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.core.database import Base


class TaskPrLink(Base):
    __tablename__ = "task_pr_link"

    link_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # External Team 2 task identifier. The ERD labels it FK (Team 2); no foreign key is created.
    task_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    pr_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("pull_request.pr_id"),
        nullable=False,
        index=True,
    )
    link_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # External employee identifier (Team 1). The ERD draws an FK badge; no Team 3 FK is created.
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    pull_request: Mapped[PullRequest] = relationship(back_populates="task_links")
