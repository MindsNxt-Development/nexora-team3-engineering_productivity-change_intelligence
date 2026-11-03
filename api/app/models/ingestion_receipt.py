from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import DateTime, String, Text, UniqueConstraint, select
from sqlalchemy.orm import Mapped, Session, mapped_column, validates
from sqlalchemy.types import Uuid

from app.core.database import Base
from app.models.identifiers import require_uuid
from app.models.provider_time import require_aware_datetime


class IngestionReceipt(Base):
    """One stored delivery.

    Uniqueness is (organization_id, connection_id, delivery_id). A second row
    with that key is rejected by the database. canonical_id is the Team 3
    primary key that was written or matched. It is not a foreign key, because
    the six entities do not share one parent table.
    """

    __tablename__ = "ingestion_receipt"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "connection_id",
            "delivery_id",
            name="uq_ingestion_receipt_org_connection_delivery",
        ),
    )

    receipt_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    connection_id: Mapped[str] = mapped_column(String(255), nullable=False)
    delivery_id: Mapped[str] = mapped_column(String(255), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(255), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    operation: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    canonical_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_revision: Mapped[str | None] = mapped_column(Text, nullable=True)
    observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    @validates("organization_id", "canonical_id")
    def _validate_uuid(self, _key: str, value: uuid.UUID | None) -> uuid.UUID | None:
        return require_uuid(value)

    @validates("observed_at", "sent_at")
    def _validate_provider_timestamp(self, _key: str, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return require_aware_datetime(value)


@dataclass(frozen=True)
class DeliveryDecision:
    """Helper result. These labels are not an HTTP contract."""

    outcome: str
    receipt: IngestionReceipt


def record_delivery(session: Session, receipt: IngestionReceipt) -> DeliveryDecision:
    """Insert a receipt once for its organization, connection, and delivery id.

    The same fingerprint returns the stored receipt and does not insert.
    A different fingerprint returns conflict and does not change the stored
    receipt or any canonical row.
    """
    existing = session.scalar(
        select(IngestionReceipt).where(
            IngestionReceipt.organization_id == receipt.organization_id,
            IngestionReceipt.connection_id == receipt.connection_id,
            IngestionReceipt.delivery_id == receipt.delivery_id,
        )
    )
    if existing is None:
        session.add(receipt)
        session.flush()
        return DeliveryDecision("inserted", receipt)
    if existing.fingerprint == receipt.fingerprint:
        return DeliveryDecision("duplicate", existing)
    return DeliveryDecision("conflict", existing)
