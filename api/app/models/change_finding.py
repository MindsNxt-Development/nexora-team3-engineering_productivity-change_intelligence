from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.core.database import Base


class ChangeFinding(Base):
    __tablename__ = "change_finding"

    finding_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    analysis_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("change_analysis.analysis_id"),
        nullable=False,
        index=True,
    )
    type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    severity: Mapped[str | None] = mapped_column(String(50), nullable=True)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    line_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Optional Team 3 link. The drawn 1-N is analysis to finding, not component to finding.
    component_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("code_component.component_id"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    analysis: Mapped[ChangeAnalysis] = relationship(
        back_populates="findings",
        foreign_keys=[analysis_id],
    )
    component: Mapped[CodeComponent | None] = relationship(
        back_populates="findings",
        foreign_keys=[component_id],
    )
