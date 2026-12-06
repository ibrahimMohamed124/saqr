"""Schema-shape tests that need no database connection."""

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

import app.models  # noqa: F401
from app.db.base import Base
from app.models.enums import ReportStatus, Severity

EXPECTED_TABLES = {
    "clients", "batches", "invoices", "invoice_pages", "check_records",
    "invoice_findings", "agent_runs", "agent_tool_calls", "processing_attempts",
    "idempotency_records", "client_reports", "supplier_notes", "report_status_events",
    "finding_audit_events",
}  # fmt: skip


def unique_column_sets(table: str) -> set[tuple[str, ...]]:
    return {
        tuple(c.name for c in con.columns)
        for con in Base.metadata.tables[table].constraints
        if isinstance(con, UniqueConstraint)
    }


def test_all_documented_tables_exist_and_legacy_message_table_does_not() -> None:
    assert set(Base.metadata.tables) == EXPECTED_TABLES
    assert "supplier_messages" not in Base.metadata.tables


def test_documented_unique_constraints() -> None:
    assert ("invoice_id", "page_index") in unique_column_sets("invoice_pages")
    assert ("batch_id", "language", "version") in unique_column_sets("client_reports")
    assert ("client_report_id", "supplier_key") in unique_column_sets("supplier_notes")
    assert ("invoice_id", "attempt_number") in unique_column_sets("processing_attempts")
    assert ("invoice_id", "id") in unique_column_sets("processing_attempts")
    assert ("invoice_id", "id") in unique_column_sets("invoice_findings")
    assert ("invoice_id", "rule_id", "field_key", "attempt_id") in unique_column_sets(
        "invoice_findings"
    )
    assert ("batch_id", "fixture_id") in unique_column_sets("invoices")
    assert ("client_id", "operation", "scope_resource_id", "key") in unique_column_sets(
        "idempotency_records"
    )


def test_reports_have_one_current_version_and_findings_are_attempt_scoped() -> None:
    reports = Base.metadata.tables["client_reports"]
    current_indexes = [
        index
        for index in reports.indexes
        if index.name == "uq_client_reports_current_batch_language"
    ]
    assert len(current_indexes) == 1
    assert current_indexes[0].unique is True
    assert "is_current" in str(current_indexes[0].dialect_options["postgresql"]["where"])
    assert "attempt_id" in Base.metadata.tables["invoice_findings"].c


def test_structured_columns_are_jsonb_or_array() -> None:
    tables = Base.metadata.tables
    assert isinstance(tables["invoice_findings"].c.boxes_json.type, JSONB)
    assert isinstance(tables["invoice_findings"].c.evidence_json.type, JSONB)
    assert isinstance(tables["invoices"].c.extracted_data_json.type, JSONB)
    assert isinstance(tables["agent_runs"].c.fact_refs_json.type, JSONB)
    assert isinstance(tables["supplier_notes"].c.finding_ids.type, ARRAY)


def test_money_is_nullable_integer_with_non_negative_check() -> None:
    invoices = Base.metadata.tables["invoices"]
    assert invoices.c.input_vat_fils.nullable is True
    assert invoices.c.input_vat_fils.type.python_type is int
    checks = [c for c in invoices.constraints if isinstance(c, CheckConstraint)]
    assert any("input_vat_fils >= 0" in str(c.sqltext) for c in checks)


def test_enums_match_contract() -> None:
    assert {s.value for s in Severity} == {"HIGH", "MEDIUM"}  # never LOW/CLEAR
    assert {s.value for s in ReportStatus} == {"DRAFT", "OPENED", "COPIED"}  # never SENT


def test_cross_invoice_references_use_composite_foreign_keys() -> None:
    expected = {
        "invoices": {
            "fk_invoices_current_attempt_same_invoice": (
                ("id", "current_attempt_id"),
                ("processing_attempts.invoice_id", "processing_attempts.id"),
            ),
        },
        "agent_runs": {
            "fk_agent_runs_finding_same_invoice": (
                ("invoice_id", "finding_id"),
                ("invoice_findings.invoice_id", "invoice_findings.id"),
            ),
            "fk_agent_runs_attempt_same_invoice": (
                ("invoice_id", "attempt_id"),
                ("processing_attempts.invoice_id", "processing_attempts.id"),
            ),
        },
    }
    for table_name, constraints in expected.items():
        actual = {
            constraint.name: constraint
            for constraint in Base.metadata.tables[table_name].constraints
            if isinstance(constraint, ForeignKeyConstraint)
        }
        for name, (local_columns, remote_columns) in constraints.items():
            constraint = actual[name]
            assert tuple(column.name for column in constraint.columns) == local_columns
            assert (
                tuple(element.target_fullname for element in constraint.elements) == remote_columns
            )
            assert constraint.deferrable is True
            assert constraint.initially == "DEFERRED"



def test_batch_risk_rollups_are_non_negative_and_processing_queue_is_indexed() -> None:
    batches = Base.metadata.tables["batches"]
    assert batches.c.vat_at_risk_fils.nullable is False
    assert batches.c.vat_at_risk_unquantified_invoice_count.nullable is False
    batch_checks = [c for c in batches.constraints if isinstance(c, CheckConstraint)]
    assert any(c.name.endswith("vat_at_risk_non_negative") for c in batch_checks)
    assert any(c.name.endswith("vat_at_risk_unquantified_non_negative") for c in batch_checks)

    attempts = Base.metadata.tables["processing_attempts"]
    assert attempts.c.queued_at.nullable is False
    assert any(
        isinstance(index, Index)
        and index.name == "ix_processing_attempts_status_queued_at"
        and tuple(column.name for column in index.columns) == ("status", "queued_at")
        for index in attempts.indexes
    )
