from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.core.database import Base


class CodeComponent(Base):
    __tablename__ = "code_component"

    component_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repository.repository_id"),
        nullable=False,
        index=True,
    )
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    repository: Mapped[Repository] = relationship(back_populates="components")
    dependencies: Mapped[list[ComponentDependency]] = relationship(
        back_populates="component",
        foreign_keys="ComponentDependency.component_id",
    )
    dependents: Mapped[list[ComponentDependency]] = relationship(
        back_populates="depends_on_component",
        foreign_keys="ComponentDependency.depends_on_component_id",
    )
    findings: Mapped[list[ChangeFinding]] = relationship(back_populates="component")
