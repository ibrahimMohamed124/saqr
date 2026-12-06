"""Persist checked recommendations and retain immutable report versions.

Revision ID: 5d8a0f3c1e42
Revises: c1a5f9d2e804
Create Date: 2026-12-05
"""

from collections.abc import Sequence
from hashlib import sha256

import sqlalchemy as sa
from alembic import op

revision: str = "5d8a0f3c1e42"
down_revision: str | Sequence[str] | None = "c1a5f9d2e804"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("invoice_findings", sa.Column("attempt_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_invoice_findings_attempt_id_processing_attempts",
        "invoice_findings",
        "processing_attempts",
        ["attempt_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint(
        "uq_invoice_findings_invoice_id_id_attempt",
        "invoice_findings",
        ["invoice_id", "id", "attempt_id"],
    )
    op.create_foreign_key(
        "fk_invoice_findings_attempt_same_invoice",
        "invoice_findings",
        "processing_attempts",
        ["invoice_id", "attempt_id"],
        ["invoice_id", "id"],
        deferrable=True,
        initially="DEFERRED",
    )
    op.create_index("ix_invoice_findings_attempt_id", "invoice_findings", ["attempt_id"])
    op.drop_constraint("uq_invoice_findings_rule_field", "invoice_findings", type_="unique")
    op.create_unique_constraint(
        "uq_invoice_findings_attempt_rule_field",
        "invoice_findings",
        ["invoice_id", "rule_id", "field_key", "attempt_id"],
    )

    op.add_column(
        "agent_runs",
        sa.Column(
            "recommendation_verified",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.alter_column("agent_runs", "recommendation_verified", server_default=None)
    op.add_column("agent_runs", sa.Column("recommendation_en", sa.Text(), nullable=True))
    op.add_column("agent_runs", sa.Column("recommendation_ar", sa.Text(), nullable=True))
    op.add_column("agent_runs", sa.Column("report_treatment", sa.Text(), nullable=True))
    op.add_column("agent_runs", sa.Column("guard_version", sa.Text(), nullable=True))
    # Old findings had no attempt identity. Keep their runs, but remove unprovable links
    # before enforcing the exact finding/attempt relationship below.
    op.execute(
        sa.text(
            "UPDATE agent_runs AS run SET attempt_id = NULL "
            "WHERE run.finding_id IS NOT NULL AND NOT EXISTS ("
            "SELECT 1 FROM invoice_findings AS finding "
            "WHERE finding.invoice_id = run.invoice_id "
            "AND finding.id = run.finding_id "
            "AND finding.attempt_id IS NOT DISTINCT FROM run.attempt_id)"
        )
    )
    op.create_foreign_key(
        "fk_agent_runs_finding_attempt_same_invoice",
        "agent_runs",
        "invoice_findings",
        ["invoice_id", "finding_id", "attempt_id"],
        ["invoice_id", "id", "attempt_id"],
        deferrable=True,
        initially="DEFERRED",
    )
    op.create_check_constraint(
        "ck_agent_runs_verified_recommendation_complete",
        "agent_runs",
        "NOT recommendation_verified OR (finding_id IS NOT NULL AND attempt_id IS NOT NULL "
        "AND status = 'SUCCEEDED' AND action IS NOT NULL AND template_id IS NOT NULL "
        "AND report_treatment IS NOT NULL AND guard_version IS NOT NULL "
        "AND recommendation_en IS NOT NULL AND recommendation_ar IS NOT NULL "
        "AND jsonb_array_length(fact_refs_json) > 0)",
    )
    op.create_check_constraint(
        "ck_agent_runs_report_treatment_allowed",
        "agent_runs",
        "report_treatment IS NULL OR report_treatment IN "
        "('supplier_note', 'duplicate_summary', 'exclude')",
    )
    op.create_index("ix_agent_runs_invoice_attempt", "agent_runs", ["invoice_id", "attempt_id"])

    op.add_column(
        "client_reports",
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    op.alter_column("client_reports", "version", server_default=None)
    op.add_column(
        "client_reports",
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.alter_column("client_reports", "is_current", server_default=None)
    op.add_column("client_reports", sa.Column("source_fingerprint", sa.Text(), nullable=True))

    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id, batch_id, language FROM client_reports ORDER BY id")
    ).all()
    for report_id, batch_id, language in rows:
        legacy_identity = f"legacy-report-v1:{report_id}:{batch_id}:{language}"
        fingerprint = sha256(legacy_identity.encode("utf-8")).hexdigest()
        bind.execute(
            sa.text("UPDATE client_reports SET source_fingerprint = :fingerprint WHERE id = :id"),
            {"fingerprint": fingerprint, "id": report_id},
        )

    op.alter_column("client_reports", "source_fingerprint", nullable=False)
    op.drop_constraint("uq_client_reports_batch_language", "client_reports", type_="unique")
    op.create_unique_constraint(
        "uq_client_reports_batch_language_version",
        "client_reports",
        ["batch_id", "language", "version"],
    )
    op.create_check_constraint(
        "ck_client_reports_report_version_positive", "client_reports", "version >= 1"
    )
    op.create_check_constraint(
        "ck_client_reports_source_fingerprint_sha256",
        "client_reports",
        "source_fingerprint ~ '^[0-9a-f]{64}$'",
    )
    op.create_index(
        "uq_client_reports_current_batch_language",
        "client_reports",
        ["batch_id", "language"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )


def downgrade() -> None:
    bind = op.get_bind()
    duplicate_findings = bind.execute(
        sa.text(
            "SELECT invoice_id, rule_id, field_key FROM invoice_findings "
            "GROUP BY invoice_id, rule_id, field_key HAVING count(*) > 1 LIMIT 1"
        )
    ).first()
    if duplicate_findings is not None:
        raise RuntimeError(
            "Cannot downgrade attempt-scoped findings while prior attempt rows exist"
        )
    duplicate_groups = bind.execute(
        sa.text(
            "SELECT batch_id, language FROM client_reports "
            "GROUP BY batch_id, language HAVING count(*) > 1 LIMIT 1"
        )
    ).first()
    if duplicate_groups is not None:
        raise RuntimeError(
            "Cannot downgrade report versioning while historical report versions exist"
        )

    op.drop_index("uq_client_reports_current_batch_language", table_name="client_reports")
    op.drop_constraint(
        "ck_client_reports_source_fingerprint_sha256", "client_reports", type_="check"
    )
    op.drop_constraint("ck_client_reports_report_version_positive", "client_reports", type_="check")
    op.drop_constraint("uq_client_reports_batch_language_version", "client_reports", type_="unique")
    op.create_unique_constraint(
        "uq_client_reports_batch_language", "client_reports", ["batch_id", "language"]
    )
    op.drop_column("client_reports", "source_fingerprint")
    op.drop_column("client_reports", "is_current")
    op.drop_column("client_reports", "version")

    op.drop_index("ix_agent_runs_invoice_attempt", table_name="agent_runs")
    op.drop_constraint("ck_agent_runs_report_treatment_allowed", "agent_runs", type_="check")
    op.drop_constraint(
        "ck_agent_runs_verified_recommendation_complete", "agent_runs", type_="check"
    )
    op.drop_constraint(
        "fk_agent_runs_finding_attempt_same_invoice", "agent_runs", type_="foreignkey"
    )
    op.drop_column("agent_runs", "guard_version")
    op.drop_column("agent_runs", "report_treatment")
    op.drop_column("agent_runs", "recommendation_ar")
    op.drop_column("agent_runs", "recommendation_en")
    op.drop_column("agent_runs", "recommendation_verified")

    op.drop_index("ix_invoice_findings_attempt_id", table_name="invoice_findings")
    op.drop_constraint("uq_invoice_findings_attempt_rule_field", "invoice_findings", type_="unique")
    op.create_unique_constraint(
        "uq_invoice_findings_rule_field",
        "invoice_findings",
        ["invoice_id", "rule_id", "field_key"],
    )
    op.drop_constraint(
        "fk_invoice_findings_attempt_same_invoice", "invoice_findings", type_="foreignkey"
    )
    op.drop_constraint(
        "uq_invoice_findings_invoice_id_id_attempt", "invoice_findings", type_="unique"
    )
    op.drop_constraint(
        "fk_invoice_findings_attempt_id_processing_attempts",
        "invoice_findings",
        type_="foreignkey",
    )
    op.drop_column("invoice_findings", "attempt_id")
