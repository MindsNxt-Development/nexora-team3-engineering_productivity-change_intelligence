from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.core.database import Base


class ComponentDependency(Base):
    __tablename__ = "component_dependency"

    dependency_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    component_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("code_component.component_id"),
        nullable=False,
        index=True,
    )
    depends_on_component_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("code_component.component_id"),
        nullable=False,
        index=True,
    )
    dependency_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    component: Mapped[CodeComponent] = relationship(
        back_populates="dependencies",
        foreign_keys=[component_id],
    )
    depends_on_component: Mapped[CodeComponent] = relationship(
        back_populates="dependents",
        foreign_keys=[depends_on_component_id],
    )
