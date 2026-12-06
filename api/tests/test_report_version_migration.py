"""Upgrade the current head in a disposable PostgreSQL schema and preserve report history."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

from app.core.config import get_settings


def test_report_migration_backfills_versions_and_preserves_events() -> None:
    base_url = get_settings().database_url
    admin = create_engine(base_url, poolclass=NullPool)
    try:
        with admin.connect() as connection:
            connection.execute(text("SELECT 1"))
    except OperationalError:
        admin.dispose()
        pytest.skip("PostgreSQL is not reachable")

    schema = f"i06_migration_{uuid.uuid4().hex[:12]}"
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))

    scoped_url = (
        make_url(base_url)
        .update_query_dict({"options": f"-csearch_path={schema}"})
        .render_as_string(hide_password=False)
    )
    previous_database_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = scoped_url
    get_settings.cache_clear()
    scoped_engine = create_engine(scoped_url, poolclass=NullPool)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))

    (
        client_id,
        batch_id,
        report_id,
        event_id,
        idempotency_id,
        invoice_id,
        attempt_id,
        finding_id,
        agent_run_id,
    ) = (uuid.uuid4() for _ in range(9))
    try:
        command.upgrade(config, "c1a5f9d2e804")
        with scoped_engine.begin() as connection:
            connection.execute(
                text("INSERT INTO clients (id, display_name) VALUES (:id, :name)"),
                {"id": client_id, "name": "Synthetic migration client"},
            )
            connection.execute(
                text(
                    "INSERT INTO batches (id, client_id, status, currency, "
                    "vat_at_risk_fils, vat_at_risk_unquantified_invoice_count) "
                    "VALUES (:id, :client_id, 'COMPLETED', 'AED', 0, 0)"
                ),
                {"id": batch_id, "client_id": client_id},
            )
            connection.execute(
                text(
                    "INSERT INTO invoices (id, batch_id, status) VALUES (:id, :batch_id, 'READY')"
                ),
                {"id": invoice_id, "batch_id": batch_id},
            )
            connection.execute(
                text(
                    "INSERT INTO processing_attempts (id, invoice_id, attempt_number, status) "
                    "VALUES (:id, :invoice_id, 1, 'SUCCEEDED')"
                ),
                {"id": attempt_id, "invoice_id": invoice_id},
            )
            connection.execute(
                text("UPDATE invoices SET current_attempt_id = :attempt_id WHERE id = :id"),
                {"attempt_id": attempt_id, "id": invoice_id},
            )
            connection.execute(
                text(
                    "INSERT INTO invoice_findings "
                    "(id, invoice_id, rule_id, severity, status, field_key, message, "
                    "message_template_id, boxes_json, evidence_json, source_ref, ruleset_version) "
                    "VALUES (:id, :invoice_id, 'R2_VAT_ARITHMETIC', 'MEDIUM', 'OPEN', "
                    "'totals.total_vat_fils', 'legacy finding', 'r2.vat_total_mismatch', "
                    "'[]'::jsonb, '{}'::jsonb, 'legacy-source', 'legacy-rules')"
                ),
                {"id": finding_id, "invoice_id": invoice_id},
            )
            connection.execute(
                text(
                    "INSERT INTO agent_runs "
                    "(id, invoice_id, finding_id, attempt_id, status, saqr_line, "
                    "line_verified, fact_refs_json) "
                    "VALUES (:id, :invoice_id, :finding_id, :attempt_id, 'SUCCEEDED', "
                    "'Legacy verified line', true, '[]'::jsonb)"
                ),
                {
                    "id": agent_run_id,
                    "invoice_id": invoice_id,
                    "finding_id": finding_id,
                    "attempt_id": attempt_id,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO client_reports "
                    "(id, batch_id, language, body, status, template_id) "
                    "VALUES (:id, :batch_id, 'EN', 'legacy report', 'COPIED', 'legacy-v1')"
                ),
                {"id": report_id, "batch_id": batch_id},
            )
            connection.execute(
                text(
                    "INSERT INTO report_status_events (id, client_report_id, event_type, "
                    "idempotency_key) VALUES (:id, :report_id, 'COPIED', 'copy-legacy')"
                ),
                {"id": event_id, "report_id": report_id},
            )
            connection.execute(
                text(
                    "INSERT INTO idempotency_records (id, client_id, operation, "
                    "scope_resource_id, key, request_fingerprint, resource_id, status) "
                    "VALUES (:id, :client_id, 'report_event', :scope_id, 'copy-legacy', "
                    "'legacy-fingerprint', :resource_id, 'COMPLETED')"
                ),
                {
                    "id": idempotency_id,
                    "client_id": client_id,
                    "scope_id": report_id,
                    "resource_id": event_id,
                },
            )

        command.upgrade(config, "head")
        command.check(config)
        with scoped_engine.connect() as connection:
            report = connection.execute(
                text(
                    "SELECT version, is_current, source_fingerprint, body, status "
                    "FROM client_reports WHERE id = :id"
                ),
                {"id": report_id},
            ).one()
            assert report.version == 1
            assert report.is_current is True
            assert len(report.source_fingerprint) == 64
            assert report.body == "legacy report"
            assert report.status == "COPIED"
            assert (
                connection.scalar(
                    text("SELECT count(*) FROM report_status_events WHERE id = :id"),
                    {"id": event_id},
                )
                == 1
            )
            assert (
                connection.scalar(
                    text("SELECT resource_id FROM idempotency_records WHERE id = :id"),
                    {"id": idempotency_id},
                )
                == event_id
            )
            finding = connection.execute(
                text("SELECT attempt_id FROM invoice_findings WHERE id = :id"),
                {"id": finding_id},
            ).one()
            assert finding.attempt_id is None
            legacy_run = connection.execute(
                text(
                    "SELECT attempt_id, line_verified, saqr_line, recommendation_verified "
                    "FROM agent_runs WHERE id = :id"
                ),
                {"id": agent_run_id},
            ).one()
            assert legacy_run.attempt_id is None
            assert legacy_run.line_verified is True
            assert legacy_run.saqr_line == "Legacy verified line"
            assert legacy_run.recommendation_verified is False

        command.downgrade(config, "c1a5f9d2e804")
        with scoped_engine.connect() as connection:
            assert (
                connection.scalar(
                    text("SELECT body FROM client_reports WHERE id = :id"),
                    {"id": report_id},
                )
                == "legacy report"
            )
            assert (
                connection.scalar(
                    text("SELECT count(*) FROM report_status_events WHERE id = :id"),
                    {"id": event_id},
                )
                == 1
            )
            assert (
                connection.scalar(
                    text("SELECT resource_id FROM idempotency_records WHERE id = :id"),
                    {"id": idempotency_id},
                )
                == event_id
            )
    finally:
        scoped_engine.dispose()
        if previous_database_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_database_url
        get_settings.cache_clear()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()
