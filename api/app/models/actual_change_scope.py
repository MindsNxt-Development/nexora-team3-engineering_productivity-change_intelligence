from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Numeric, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.core.database import Base


class ActualChangeScope(Base):
    __tablename__ = "actual_change_scope"

    actual_scope_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    pr_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("pull_request.pr_id"),
        nullable=False,
        index=True,
    )
    components: Mapped[str | None] = mapped_column(Text, nullable=True)
    files: Mapped[str | None] = mapped_column(Text, nullable=True)
    expansion_percentage: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    pull_request: Mapped[PullRequest] = relationship(back_populates="actual_scopes")
    findings: Mapped[list[ScopeFinding]] = relationship(back_populates="actual_scope")
