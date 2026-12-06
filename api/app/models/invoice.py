from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlalchemy import (
    text as sql_text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.common import (
    JSONDict,
    created_at_col,
    pg_enum,
    timestamp_col,
    updated_at_col,
    uuid_pk,
)
from app.models.enums import InvoiceStatus, ProcessingAttemptStatus, Severity

if TYPE_CHECKING:
    from app.models.batch import Batch
    from app.models.finding import InvoiceFinding


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (
        CheckConstraint(
            "input_vat_fils IS NULL OR input_vat_fils >= 0", name="input_vat_non_negative"
        ),
        CheckConstraint(
            "grand_total_fils IS NULL OR grand_total_fils >= 0", name="grand_total_non_negative"
        ),
        UniqueConstraint("batch_id", "fixture_id", name="uq_invoices_batch_fixture"),
        ForeignKeyConstraint(
            ["id", "current_attempt_id"],
            ["processing_attempts.invoice_id", "processing_attempts.id"],
            name="fk_invoices_current_attempt_same_invoice",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        Index("ix_invoices_batch_id", "batch_id"),
        Index("ix_invoices_supplier_key", "supplier_key"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("batches.id", ondelete="CASCADE"), nullable=False
    )
    # Upload metadata (the file itself lives in private storage, see InvoicePage.file_key).
    original_filename: Mapped[str | None] = mapped_column(Text)
    mime_type: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[InvoiceStatus] = mapped_column(
        pg_enum(InvoiceStatus, "invoice_status"), nullable=False, default=InvoiceStatus.UPLOADED
    )
    # Derived server-side: HIGH/MEDIUM from OPEN findings, NULL otherwise (never LOW/CLEAR).
    risk_level: Mapped[Severity | None] = mapped_column(pg_enum(Severity, "risk_level"))
    extracted_data_json: Mapped[JSONDict | None] = mapped_column(JSONB)
    # Normalized, queryable copies of extracted facts. NULL means unknown, never zero.
    invoice_number: Mapped[str | None] = mapped_column(Text)
    invoice_date: Mapped[date | None] = mapped_column(Date)
    input_vat_fils: Mapped[int | None] = mapped_column(BigInteger)
    grand_total_fils: Mapped[int | None] = mapped_column(BigInteger)
    supplier_key: Mapped[str | None] = mapped_column(Text)
    # Stable demo fixture identity; unique per batch (NULLs allowed for real uploads).
    fixture_id: Mapped[str | None] = mapped_column(Text)
    # Plain column (no ORM relationship) to avoid a circular FK dependency at create time.
    current_attempt_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "processing_attempts.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_invoices_current_attempt_id_processing_attempts",
        )
    )
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()
    deleted_at: Mapped[datetime | None] = timestamp_col()  # soft delete; R4 ignores these

    batch: Mapped[Batch] = relationship(back_populates="invoices")
    pages: Mapped[list[InvoicePage]] = relationship(
        back_populates="invoice",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="InvoicePage.page_index",
    )
    check_records: Mapped[list[CheckRecord]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan", passive_deletes=True
    )
    attempts: Mapped[list[ProcessingAttempt]] = relationship(
        back_populates="invoice",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="ProcessingAttempt.invoice_id",
    )
    findings: Mapped[list[InvoiceFinding]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan", passive_deletes=True
    )


class InvoicePage(Base):
    """One canonical page image; dimensions match the exact OCR/UI overlay image."""

    __tablename__ = "invoice_pages"
    __table_args__ = (
        UniqueConstraint("invoice_id", "page_index", name="uq_invoice_pages_invoice_page"),
        CheckConstraint("page_index >= 0", name="page_index_non_negative"),
        CheckConstraint("width_px > 0 AND height_px > 0", name="dimensions_positive"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False
    )
    page_index: Mapped[int] = mapped_column(Integer, nullable=False)  # zero-based
    width_px: Mapped[int] = mapped_column(Integer, nullable=False)
    height_px: Mapped[int] = mapped_column(Integer, nullable=False)
    file_key: Mapped[str] = mapped_column(Text, nullable=False)  # opaque private storage key
    mime_type: Mapped[str] = mapped_column(Text, nullable=False)

    invoice: Mapped[Invoice] = relationship(back_populates="pages")


class CheckRecord(Base):
    """Separately uploaded supporting evidence consumed by R3 (presence only)."""

    __tablename__ = "check_records"
    __table_args__ = (Index("ix_check_records_invoice_id", "invoice_id"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False
    )
    file_key: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(Text, nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer)
    document_kind: Mapped[str] = mapped_column(Text, nullable=False)
    # Free text for now (the allowed review states are not yet specified in the contract).
    review_status: Mapped[str] = mapped_column(Text, nullable=False, default="PENDING")
    created_at: Mapped[datetime] = created_at_col()

    invoice: Mapped[Invoice] = relationship(back_populates="check_records")


class ProcessingAttempt(Base):
    """Attempt ownership, heartbeat and retry chain for stale-result rejection (B.05)."""

    __tablename__ = "processing_attempts"
    __table_args__ = (
        UniqueConstraint(
            "invoice_id", "attempt_number", name="uq_processing_attempts_invoice_attempt"
        ),
        UniqueConstraint("invoice_id", "id", name="uq_processing_attempts_invoice_id_id"),
        CheckConstraint("attempt_number >= 1", name="attempt_number_positive"),
        Index("ix_processing_attempts_status_queued_at", "status", "queued_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[ProcessingAttemptStatus] = mapped_column(
        pg_enum(ProcessingAttemptStatus, "processing_attempt_status"),
        nullable=False,
        default=ProcessingAttemptStatus.QUEUED,
    )
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("now()")
    )
    started_at: Mapped[datetime | None] = timestamp_col()
    heartbeat_at: Mapped[datetime | None] = timestamp_col()
    finished_at: Mapped[datetime | None] = timestamp_col()
    retry_of_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_attempts.id", ondelete="SET NULL")
    )
    error_code: Mapped[str | None] = mapped_column(Text)  # sanitized code, never a stack trace

    invoice: Mapped[Invoice] = relationship(
        back_populates="attempts", foreign_keys="ProcessingAttempt.invoice_id"
    )
