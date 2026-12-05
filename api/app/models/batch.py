from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.common import created_at_col, pg_enum, timestamp_col, uuid_pk
from app.models.enums import BatchStatus

if TYPE_CHECKING:
    from app.models.client import Client
    from app.models.invoice import Invoice
    from app.models.report import ClientReport


class Batch(Base):
    """Up to 20 invoices; the cap is enforced transactionally in I.03 (SELECT FOR UPDATE)."""

    __tablename__ = "batches"
    __table_args__ = (
        Index("ix_batches_client_id", "client_id"),
        CheckConstraint("vat_at_risk_fils >= 0", name="vat_at_risk_non_negative"),
        CheckConstraint(
            "vat_at_risk_unquantified_invoice_count >= 0",
            name="vat_at_risk_unquantified_non_negative",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clients.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[BatchStatus] = mapped_column(
        pg_enum(BatchStatus, "batch_status"), nullable=False, default=BatchStatus.CREATED
    )
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="AED")
    demo_seed_version: Mapped[str | None] = mapped_column(Text)
    vat_at_risk_fils: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    vat_at_risk_unquantified_invoice_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    created_at: Mapped[datetime] = created_at_col()
    completed_at: Mapped[datetime | None] = timestamp_col()

    client: Mapped[Client] = relationship(back_populates="batches")
    invoices: Mapped[list[Invoice]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", passive_deletes=True
    )
    reports: Mapped[list[ClientReport]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", passive_deletes=True
    )
