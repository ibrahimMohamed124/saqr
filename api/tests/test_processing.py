"""Focused I.05 orchestration tests; PostgreSQL lifecycle tests live beside DB fixtures."""

from __future__ import annotations

import asyncio
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from PIL import Image

from app.integrations.llm_provider import LLMAdapter, VisionPage
from app.models.enums import BatchStatus, InvoiceStatus, ProcessingAttemptStatus
from app.models.invoice import Invoice, ProcessingAttempt
from app.rules.duplicate import InvoiceIdentity
from app.rules.engine import collect_findings, evaluate_invoice
from app.rules.ruleset import load_ruleset
from app.services.canonical_pages import PageLimits
from app.services.demo_fixtures import (
    DEMO_SEED_VERSION,
    DemoExtractionTransport,
    DemoOCRReader,
    get_demo_fixtures,
)
from app.services.extraction import ExtractionService
from app.services.extraction_reliability import ReliabilityBudget, read_reliably
from app.services.normalization import supplier_key as normalize_supplier_key
from app.services.processing import (
    _build_adapters,
    _extraction_complete,
    derive_batch_status,
    is_invoice_retryable,
    is_retryable_error,
)
from app.services.rule_facts import project_rule_facts


def test_try_demo_batch_keeps_deterministic_adapters() -> None:
    extraction, ocr = _build_adapters(is_demo=True)

    assert extraction._adapter.provider == "saqr-demo"
    assert extraction._adapter.model == "saqr-demo-fixture-v1"
    assert isinstance(extraction._adapter._transport, DemoExtractionTransport)
    assert isinstance(ocr, DemoOCRReader)


def test_batch_status_derivation_covers_nonterminal_and_terminal_states() -> None:
    assert derive_batch_status([]) is BatchStatus.CREATED
    assert derive_batch_status([InvoiceStatus.UPLOADED]) is BatchStatus.PROCESSING
    assert (
        derive_batch_status([InvoiceStatus.READY, InvoiceStatus.EXTRACTING])
        is BatchStatus.PROCESSING
    )
    assert derive_batch_status([InvoiceStatus.READY, InvoiceStatus.READY]) is BatchStatus.COMPLETED
    assert derive_batch_status(
        [InvoiceStatus.READY, InvoiceStatus.NEEDS_MANUAL_REVIEW]
    ) is BatchStatus.COMPLETED_WITH_REVIEW
    assert derive_batch_status(
        [InvoiceStatus.READY, InvoiceStatus.FAILED]
    ) is BatchStatus.COMPLETED_WITH_REVIEW
    assert derive_batch_status(
        [InvoiceStatus.FAILED, InvoiceStatus.FAILED]
    ) is BatchStatus.FAILED


def test_retry_policy_only_allows_transient_processing_errors() -> None:
    for code in (
        "PROVIDER_TIMEOUT",
        "PROVIDER_UNAVAILABLE",
        "RATE_LIMITED",
        "EXECUTION_BUDGET_EXHAUSTED",
        "PROCESSING_STALE",
        "SOURCE_FILE_UNAVAILABLE",
    ):
        assert is_retryable_error(code)
    for code in (None, "INVALID_OUTPUT", "PROVIDER_REFUSED", "PROCESSING_INTERNAL_ERROR"):
        assert not is_retryable_error(code)


def test_demo_manifest_is_stable_and_runs_through_reliability_and_r1_r4() -> None:
    async def run_pipeline() -> dict[str, tuple[bool, set[str]]]:
        fixtures = get_demo_fixtures()
        assert len(fixtures) == 8
        assert len({fixture.fixture_id for fixture in fixtures}) == 8
        assert len({fixture.content_sha256 for fixture in fixtures}) == 8
        assert DEMO_SEED_VERSION == "saqr-demo-2026-12-05-v1"

        extraction = ExtractionService(
            LLMAdapter("saqr-demo", "saqr-demo-fixture-v1", DemoExtractionTransport())
        )
        ocr = DemoOCRReader()
        ruleset = load_ruleset(Path(__file__).parents[1] / "app" / "rules" / "config.yaml")
        retained: list[InvoiceIdentity] = []
        results: dict[str, tuple[bool, set[str]]] = {}

        for fixture in fixtures:
            # Match upload_files._save_canonical_image: RGB PNG, non-optimized encoding.
            with Image.open(BytesIO(fixture.png_bytes)) as source:
                canonical = source.convert("RGB")
                buffer = BytesIO()
                canonical.save(buffer, format="PNG", optimize=False)
                canonical.close()
            page = VisionPage(
                index=0,
                mime_type="image/png",
                content=buffer.getvalue(),
                width_px=fixture.width_px,
                height_px=fixture.height_px,
            )
            reliable = await read_reliably(
                extraction,
                ocr,
                (page,),
                limits=PageLimits(
                    max_pages=30,
                    max_pixels_per_page=20_000_000,
                    max_total_bytes=20 * 1024 * 1024,
                ),
                budget=ReliabilityBudget(
                    timeout_seconds=60,
                    max_output_tokens_per_call=1600,
                    max_total_output_tokens=3200,
                ),
                min_confidence=75,
            )
            candidate = reliable.extraction.candidate
            supplier = normalize_supplier_key(candidate.supplier.trn, candidate.supplier.name)
            complete = _extraction_complete(candidate, supplier)
            facts = project_rule_facts(candidate, ruleset, check_record_document_kinds=())
            subject = InvoiceIdentity(
                invoice_id=fixture.fixture_id,
                client_id="demo-client",
                supplier_key=supplier,
                invoice_number=candidate.invoice_number,
                invoice_date=candidate.invoice_date,
                grand_total_fils=candidate.grand_total_fils,
                extraction_complete=complete,
                batch_id="demo-batch",
            )
            findings = collect_findings(
                evaluate_invoice(
                    facts,
                    subject,
                    retained,
                    ruleset,
                    r2_readiness=reliable.assessment,
                )
            )
            results[fixture.fixture_id] = (
                reliable.assessment.r2_ready,
                {finding.rule_id for finding in findings},
            )
            retained.append(subject)

        return results

    actual = asyncio.run(run_pipeline())
    assert actual == {
        "demo-001-clean": (True, set()),
        "demo-002-duplicate": (True, {"R4_POSSIBLE_DUPLICATE"}),
        "demo-003-large-purchase": (True, {"R3_CHECK_RECORD"}),
        "demo-004-vat-mismatch": (True, {"R2_VAT_ARITHMETIC"}),
        "demo-005-missing-supplier-trn": (True, {"R1_REQUIRED_DETAILS"}),
        "demo-006-missing-buyer-name": (True, {"R1_REQUIRED_DETAILS"}),
        "demo-007-source-review": (False, set()),
        "demo-008-large-duplicate": (
            True,
            {"R3_CHECK_RECORD", "R4_POSSIBLE_DUPLICATE"},
        ),
    }



def test_invoice_retryable_matches_current_failed_attempt_only() -> None:
    invoice_id = uuid4()
    attempt_id = uuid4()
    invoice = Invoice(
        id=invoice_id,
        status=InvoiceStatus.FAILED,
        current_attempt_id=attempt_id,
    )
    attempt = ProcessingAttempt(
        id=attempt_id,
        invoice_id=invoice_id,
        attempt_number=1,
        status=ProcessingAttemptStatus.FAILED,
        error_code="PROVIDER_UNAVAILABLE",
    )
    assert is_invoice_retryable(invoice, attempt)
    assert not is_invoice_retryable(invoice, None)

    invoice.current_attempt_id = uuid4()
    assert not is_invoice_retryable(invoice, attempt)
    invoice.current_attempt_id = attempt_id

    attempt.status = ProcessingAttemptStatus.QUEUED
    assert not is_invoice_retryable(invoice, attempt)
    attempt.status = ProcessingAttemptStatus.FAILED
    attempt.error_code = "INVALID_OUTPUT"
    assert not is_invoice_retryable(invoice, attempt)
    attempt.error_code = "PROVIDER_TIMEOUT"
    attempt.invoice_id = uuid4()
    assert not is_invoice_retryable(invoice, attempt)
