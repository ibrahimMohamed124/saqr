"""Persist derived batch VAT-at-risk totals for completed processing.

Revision ID: 7b3f0d8a1c42
Revises: 4a7f31d2c9e6
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7b3f0d8a1c42"
down_revision: str | Sequence[str] | None = "4a7f31d2c9e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "batches",
        sa.Column("vat_at_risk_fils", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.add_column(
        "batches",
        sa.Column(
            "vat_at_risk_unquantified_invoice_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "vat_at_risk_non_negative", "batches", "vat_at_risk_fils >= 0"
    )
    op.create_check_constraint(
        "vat_at_risk_unquantified_non_negative",
        "batches",
        "vat_at_risk_unquantified_invoice_count >= 0",
    )


def downgrade() -> None:
    op.drop_constraint("vat_at_risk_unquantified_non_negative", "batches", type_="check")
    op.drop_constraint("vat_at_risk_non_negative", "batches", type_="check")
    op.drop_column("batches", "vat_at_risk_unquantified_invoice_count")
    op.drop_column("batches", "vat_at_risk_fils")
