"""Persist queue admission timestamps for lost-task redispatch.

Revision ID: c1a5f9d2e804
Revises: 7b3f0d8a1c42
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c1a5f9d2e804"
down_revision: str | Sequence[str] | None = "7b3f0d8a1c42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "processing_attempts",
        sa.Column(
            "queued_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_processing_attempts_status_queued_at",
        "processing_attempts",
        ["status", "queued_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_processing_attempts_status_queued_at", table_name="processing_attempts")
    op.drop_column("processing_attempts", "queued_at")
