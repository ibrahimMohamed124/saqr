from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, Index, Text, UniqueConstraint, Uuid, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.common import created_at_col, pg_enum, updated_at_col, uuid_pk
from app.models.enums import ReportEventType, ReportLanguage, ReportStatus

if TYPE_CHECKING:
    from app.models.batch import Batch


class ClientReport(Base):
    """Immutable generated report version addressed to the client's finance contact."""

    __tablename__ = "client_reports"
    __table_args__ = (
        UniqueConstraint(
            "batch_id", "language", "version", name="uq_client_reports_batch_language_version"
        ),
        CheckConstraint("version >= 1", name="report_version_positive"),
        CheckConstraint(
            "source_fingerprint ~ '^[0-9a-f]{64}$'",
            name="report_source_fingerprint_sha256",
        ),
        Index(
            "uq_client_reports_current_batch_language",
            "batch_id",
            "language",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("batches.id", ondelete="CASCADE"), nullable=False
    )
    language: Mapped[ReportLanguage] = mapped_column(
        pg_enum(ReportLanguage, "report_language"), nullable=False
    )
    version: Mapped[int] = mapped_column(nullable=False, default=1)
    is_current: Mapped[bool] = mapped_column(nullable=False, default=True)
    source_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[ReportStatus] = mapped_column(
        pg_enum(ReportStatus, "report_status"), nullable=False, default=ReportStatus.DRAFT
    )
    template_id: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()

    batch: Mapped[Batch] = relationship(back_populates="reports")
    supplier_notes: Mapped[list[SupplierNote]] = relationship(
        back_populates="report", cascade="all, delete-orphan", passive_deletes=True
    )
    events: Mapped[list[ReportStatusEvent]] = relationship(
        back_populates="report", cascade="all, delete-orphan", passive_deletes=True
    )


class SupplierNote(Base):
    """Content for the client to forward; one per (report, supplier_key). Never auto-sent."""

    __tablename__ = "supplier_notes"
    __table_args__ = (
        UniqueConstraint(
            "client_report_id", "supplier_key", name="uq_supplier_notes_report_supplier"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    client_report_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("client_reports.id", ondelete="CASCADE"), nullable=False
    )
    supplier_key: Mapped[str] = mapped_column(Text, nullable=False)
    finding_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), nullable=False, default=list)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    template_id: Mapped[str] = mapped_column(Text, nullable=False)

    report: Mapped[ClientReport] = relationship(back_populates="supplier_notes")


class ReportStatusEvent(Base):
    """Append-only OPENED/COPIED local-action telemetry. Never a delivery event."""

    __tablename__ = "report_status_events"
    __table_args__ = (
        UniqueConstraint(
            "client_report_id", "idempotency_key", name="uq_report_status_events_report_key"
        ),
        Index("ix_report_status_events_report_id", "client_report_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    client_report_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("client_reports.id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[ReportEventType] = mapped_column(
        pg_enum(ReportEventType, "report_event_type"), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created_at_col()

    report: Mapped[ClientReport] = relationship(back_populates="events")
