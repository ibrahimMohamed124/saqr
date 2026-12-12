"""End-to-end backend pipeline on a throw-away PostgreSQL schema.

Drives the real ``process_invoice_attempt`` worker (OCR/reliability gate, R1-R4, attempt-scoped
persistence), the real Investigator runtime with a deterministic mock provider, and the real
report endpoints. Skipped when PostgreSQL is unreachable. It never touches the configured
database's own schema: the worker's session factory is redirected to a disposable schema.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401
from app.agent.semantic_guard import TEMPLATES
from app.core.config import Settings, get_settings
from app.db.base import Base
from app.db.session import get_session
from app.main import app
from app.models.agent_run import AgentRun
from app.models.batch import Batch
from app.models.client import Client
from app.models.enums import (
    BatchStatus,
    FindingStatus,
    InvoiceStatus,
    ProcessingAttemptStatus,
)
from app.models.finding import InvoiceFinding
from app.models.invoice import Invoice, InvoicePage, ProcessingAttempt
from app.models.report import ClientReport
from app.services import investigator_runtime as runtime_module
from app.services import processing
from app.services.demo_fixtures import DEMO_SEED_VERSION, get_demo_fixtures
from app.services.investigator_runtime import ConfiguredInvestigatorRuntime
from app.services.private_storage import PrivateFileStorage
from tests.support.mock_llm import RuleBasedMockTransport, TimeoutTransport


@dataclass
class Env:
    factory: sessionmaker[Session]
    upload_dir: Path
    settings: Settings


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    url = get_settings().database_url
    admin = create_engine(url, poolclass=NullPool)
    try:
        with admin.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError:
        admin.dispose()
        pytest.skip("PostgreSQL is not reachable")
    schema = f"e2e_{uuid.uuid4().hex[:12]}"
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(
        url, poolclass=NullPool, connect_args={"options": f"-csearch_path={schema}"}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        upload_dir=str(tmp_path),
        llm_provider="mock",
        llm_model="mock-model",
        investigator_max_retries=0,
    )
    monkeypatch.setattr(processing, "get_sessionmaker", lambda: factory)
    monkeypatch.setattr(runtime_module, "get_sessionmaker", lambda: factory)
    monkeypatch.setattr(processing, "get_settings", lambda: settings)

    def override_session() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    try:
        yield Env(factory, tmp_path, settings)
    finally:
        app.dependency_overrides.pop(get_session, None)
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def seed(
    env: Env, *, demo: bool = True, only: tuple[str, ...] | None = None
) -> tuple[uuid.UUID, list[tuple[uuid.UUID, uuid.UUID]]]:
    """Mirror the demo seeding endpoint: ordinary rows, stored pages, queued attempts."""
    storage = PrivateFileStorage(env.settings.upload_dir)
    fixtures = [f for f in get_demo_fixtures() if only is None or f.fixture_id in only]
    attempts: list[tuple[uuid.UUID, uuid.UUID]] = []
    with env.factory() as session, session.begin():
        client = Client(display_name="E2E Client")
        session.add(client)
        session.flush()
        batch = Batch(
            client_id=client.id,
            status=BatchStatus.PROCESSING,
            demo_seed_version=DEMO_SEED_VERSION if demo else None,
        )
        session.add(batch)
        session.flush()
        for fixture in fixtures:
            key = storage.new_key(".png")
            stage = storage.new_stage_path(".png")
            stage.write_bytes(fixture.png_bytes)
            storage.promote(stage, key)
            invoice = Invoice(
                batch_id=batch.id,
                original_filename=fixture.filename,
                mime_type="image/png",
                size_bytes=len(fixture.png_bytes),
                status=InvoiceStatus.UPLOADED,
                fixture_id=fixture.fixture_id if demo else None,
            )
            session.add(invoice)
            session.flush()
            attempt = processing.queue_invoice_attempt(session, invoice)
            session.add(
                InvoicePage(
                    invoice_id=invoice.id, page_index=0, width_px=fixture.width_px,
                    height_px=fixture.height_px, file_key=key, mime_type="image/png",
                )
            )
            attempts.append((invoice.id, attempt.id))
        return batch.id, attempts


def mock_runtime(env: Env, transport: object | None = None) -> ConfiguredInvestigatorRuntime:
    return ConfiguredInvestigatorRuntime(
        env.settings, "openai_compatible", transport or RuleBasedMockTransport()  # type: ignore[arg-type]
    )


def run_worker(
    attempts: list[tuple[uuid.UUID, uuid.UUID]], runtime: ConfiguredInvestigatorRuntime | None
) -> None:
    async def go() -> None:
        for invoice_id, attempt_id in attempts:  # sequential: R4 sees earlier commits
            await processing.process_invoice_attempt(
                invoice_id, attempt_id, investigator_runtime=runtime
            )

    asyncio.run(go())


def open_findings(session: Session, invoice: Invoice) -> list[InvoiceFinding]:
    return list(
        session.scalars(
            select(InvoiceFinding).where(
                InvoiceFinding.invoice_id == invoice.id,
                InvoiceFinding.attempt_id == invoice.current_attempt_id,
                InvoiceFinding.status == FindingStatus.OPEN,
            )
        )
    )


def test_full_pipeline_investigator_and_bilingual_report(env: Env) -> None:
    batch_id, attempts = seed(env)
    transport = RuleBasedMockTransport()
    runtime = mock_runtime(env, transport)
    run_worker(attempts, runtime)

    with env.factory() as session:
        batch = session.get(Batch, batch_id)
        assert batch is not None
        invoices = list(session.scalars(select(Invoice).where(Invoice.batch_id == batch_id)))
        assert len(invoices) == 8
        assert all(i.status in processing.TERMINAL_INVOICE_STATUSES for i in invoices)
        assert batch.status in (BatchStatus.COMPLETED, BatchStatus.COMPLETED_WITH_REVIEW)
        assert batch.completed_at is not None

        total_expected_runs = 0
        for invoice in invoices:
            attempt = session.get(ProcessingAttempt, invoice.current_attempt_id)
            assert attempt is not None and attempt.status is ProcessingAttemptStatus.SUCCEEDED
            assert invoice.extracted_data_json is not None
            processing_data = invoice.extracted_data_json["processing"]
            assert processing_data["attempt_id"] == str(invoice.current_attempt_id)
            source_evidence = processing_data["source_evidence"]
            assert source_evidence["policy_version"] == "r2-source-gate-v1"
            assert source_evidence["final_pass"]["table_status"] in (
                "corroborated", "unsupported", "conflict", "low_confidence",
            )
            assert "table" not in source_evidence["final_pass"]
            assert source_evidence["final_pass"]["r2_ready"] is (
                invoice.status is InvoiceStatus.READY
            )
            assert source_evidence["admitted_model_calls"] in (1, 2)
            assert source_evidence["retry_outcome"] == processing_data["retry_outcome"]
            assert source_evidence["retry_outcome"] in (
                "not_needed_or_unsupported", "budget_exhausted", "completed", "failed",
            )
            assert "raw_ocr_text" not in source_evidence
            assert "provider_response" not in source_evidence
            findings = list(
                session.scalars(
                    select(InvoiceFinding).where(InvoiceFinding.invoice_id == invoice.id)
                )
            )
            assert all(f.attempt_id == invoice.current_attempt_id for f in findings)
            if invoice.status is InvoiceStatus.READY:
                total_expected_runs += len(open_findings(session, invoice))

        runs = list(session.scalars(select(AgentRun)))
        assert len(runs) == total_expected_runs > 0  # one logical run per eligible finding
        verified = [r for r in runs if r.recommendation_verified]
        assert verified, "at least one rule-backed recommendation must verify"
        for run in verified:
            template = TEMPLATES[run.template_id or ""]
            assert run.guard_version and len(run.fact_refs_json) == len(template.roles)
            assert run.line_verified is False  # recommendation != line verification
        # A TRN extraction gap maps to "uncertain": the "missing" template must fail closed.
        trn_runs = session.scalars(
            select(AgentRun)
            .join(InvoiceFinding, InvoiceFinding.id == AgentRun.finding_id)
            .where(InvoiceFinding.field_key == "supplier.trn")
        )
        assert all(not r.recommendation_verified for r in trn_runs)

    # Duplicate execution must not create duplicate logical results.
    ready = [i for i in invoices if i.status is InvoiceStatus.READY]
    for invoice in ready:
        assert invoice.current_attempt_id is not None
        asyncio.run(
            processing._investigate_current_attempt(invoice.id, invoice.current_attempt_id, runtime)
        )
    with env.factory() as session:
        assert session.scalar(select(func.count(AgentRun.id))) == total_expected_runs

    client = TestClient(app)  # no lifespan: the redispatcher would target the real database

    # The invoice API exposes only current-attempt recommendations that passed the semantic
    # guard, plus redacted tool names/outcomes/durations. It never returns fact IDs or raw values.
    verified_run = next(run for run in runs if run.recommendation_verified)
    verified_invoice = next(
        invoice for invoice in invoices if invoice.id == verified_run.invoice_id
    )
    detail_response = client.get(f"/api/v1/invoices/{verified_invoice.id}")
    assert detail_response.status_code == 200
    detail_payload = detail_response.json()
    public_source = detail_payload["source_evidence"]
    assert public_source is not None
    persisted_source = verified_invoice.extracted_data_json["processing"]["source_evidence"]
    assert public_source["retry_outcome"] == persisted_source["retry_outcome"]
    public_run = next(
        row for row in detail_payload["investigations"]
        if row["finding_id"] == str(verified_run.finding_id)
    )
    assert public_run["status"] == "VERIFIED"
    assert public_run["recommendation_verified"] is True
    assert public_run["recommendation_en"] == verified_run.recommendation_en
    assert public_run["recommendation_ar"] == verified_run.recommendation_ar
    serialized_audit = str(detail_payload["investigations"])
    assert "fact_ids" not in serialized_audit
    assert "result_json" not in serialized_audit
    assert "arguments_json" not in serialized_audit

    en = client.post(f"/api/v1/batches/{batch_id}/report/generate", json={"language": "en"})
    ar = client.post(f"/api/v1/batches/{batch_id}/report/generate", json={"language": "ar"})
    assert en.status_code == 201 and ar.status_code == 201
    assert en.json()["source_fingerprint"] == ar.json()["source_fingerprint"]
    assert en.json()["version"] == ar.json()["version"] == 1
    assert en.json()["supplier_notes"] == [] and ar.json()["supplier_notes"] == []
    repeat = client.post(f"/api/v1/batches/{batch_id}/report/generate", json={"language": "en"})
    assert repeat.json()["id"] == en.json()["id"]  # unchanged source: idempotent
    assert client.get(f"/api/v1/batches/{batch_id}/report?language=ar").status_code == 200

    # Retry isolation: reprocessing supersedes the old attempt and stales the report.
    clean = next(i for i in invoices if i.original_filename == "demo-001-clean.png")
    old_attempt_id = clean.current_attempt_id
    with env.factory() as session, session.begin():
        row = session.get(Invoice, clean.id)
        assert row is not None
        new_attempt = processing.queue_invoice_reprocessing(session, row)
        new_attempt_id = new_attempt.id
    assert client.get(f"/api/v1/batches/{batch_id}/report").status_code == 409
    run_worker([(clean.id, new_attempt_id)], runtime)
    regenerated = client.post(
        f"/api/v1/batches/{batch_id}/report/generate", json={"language": "en"}
    )
    assert regenerated.status_code == 201 and regenerated.json()["version"] == 2
    assert regenerated.json()["source_fingerprint"] != en.json()["source_fingerprint"]
    with env.factory() as session:
        old = session.get(ProcessingAttempt, old_attempt_id)
        assert old is not None and old.status is ProcessingAttemptStatus.SUPERSEDED
        current_flags = {
            r.version: r.is_current
            for r in session.scalars(
                select(ClientReport).where(ClientReport.batch_id == batch_id)
            )
            if r.language.value.lower() == "en"
        }
        assert current_flags == {1: False, 2: True}  # prior version retained, immutable


def test_provider_timeout_never_fabricates_a_recommendation(env: Env) -> None:
    batch_id, attempts = seed(env, only=("demo-004-vat-mismatch",))
    transport = TimeoutTransport()
    run_worker(attempts, mock_runtime(env, transport))
    with env.factory() as session:
        invoice = session.scalars(select(Invoice).where(Invoice.batch_id == batch_id)).one()
        assert invoice.status in (InvoiceStatus.READY, InvoiceStatus.NEEDS_MANUAL_REVIEW)
        runs = list(session.scalars(select(AgentRun)))
        assert all(not r.recommendation_verified for r in runs)
        assert all(r.recommendation_en is None or r.template_id == "manual_review" for r in runs)


def test_unconfigured_provider_fails_closed_and_blocks_report(env: Env) -> None:
    # Non-demo batch with LLM_PROVIDER=mock: no silent mock extraction, no success report.
    batch_id, attempts = seed(env, demo=False, only=("demo-001-clean",))
    run_worker(attempts, None)
    with env.factory() as session:
        invoice = session.scalars(select(Invoice).where(Invoice.batch_id == batch_id)).one()
        attempt = session.get(ProcessingAttempt, invoice.current_attempt_id)
        batch = session.get(Batch, batch_id)
        assert invoice.status is InvoiceStatus.FAILED
        assert attempt is not None and attempt.error_code == "PROVIDER_UNAVAILABLE"
        assert batch is not None and batch.status is BatchStatus.FAILED
        assert session.scalar(select(func.count(InvoiceFinding.id))) == 0
        assert session.scalar(select(func.count(AgentRun.id))) == 0
    client = TestClient(app)
    response = client.post(f"/api/v1/batches/{batch_id}/report/generate", json={"language": "en"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "REPORT_NOT_ELIGIBLE"
