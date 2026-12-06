from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import ForeignKey, ForeignKeyConstraint, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.common import JSONDict, created_at_col, pg_enum, uuid_pk
from app.models.enums import FindingStatus, Severity

if TYPE_CHECKING:
    from app.models.invoice import Invoice


class InvoiceFinding(Base):
    """Deterministic finding retained per processing attempt."""

    __tablename__ = "invoice_findings"
    __table_args__ = (
        UniqueConstraint(
            "invoice_id",
            "rule_id",
            "field_key",
            "attempt_id",
            name="uq_invoice_findings_attempt_rule_field",
        ),
        UniqueConstraint("invoice_id", "id", name="uq_invoice_findings_invoice_id_id"),
        UniqueConstraint(
            "invoice_id", "id", "attempt_id", name="uq_invoice_findings_invoice_id_id_attempt"
        ),
        ForeignKeyConstraint(
            ["invoice_id", "attempt_id"],
            ["processing_attempts.invoice_id", "processing_attempts.id"],
            name="fk_invoice_findings_attempt_same_invoice",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index("ix_invoice_findings_invoice_id", "invoice_id"),
        Index("ix_invoice_findings_attempt_id", "attempt_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False
    )
    # NULL is retained only for pre-I.06 findings whose generating attempt is unknown.
    attempt_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_attempts.id", ondelete="SET NULL")
    )
    rule_id: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[Severity] = mapped_column(
        pg_enum(Severity, "finding_severity"), nullable=False
    )
    status: Mapped[FindingStatus] = mapped_column(
        pg_enum(FindingStatus, "finding_status"), nullable=False, default=FindingStatus.OPEN
    )
    field_key: Mapped[str] = mapped_column(Text, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    message_template_id: Mapped[str] = mapped_column(Text, nullable=False)
    boxes_json: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    evidence_json: Mapped[JSONDict] = mapped_column(JSONB, nullable=False, default=dict)
    source_ref: Mapped[str] = mapped_column(Text, nullable=False)
    ruleset_version: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created_at_col()

    invoice: Mapped[Invoice] = relationship(back_populates="findings")
    audit_events: Mapped[list[FindingAuditEvent]] = relationship(
        back_populates="finding", cascade="all, delete-orphan", passive_deletes=True
    )


class FindingAuditEvent(Base):
    """Append-only audit record for accepted/overridden findings and notes."""

    __tablename__ = "finding_audit_events"
    __table_args__ = (Index("ix_finding_audit_events_finding_id", "finding_id"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    finding_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoice_findings.id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_col()

    finding: Mapped[InvoiceFinding] = relationship(back_populates="audit_events")
