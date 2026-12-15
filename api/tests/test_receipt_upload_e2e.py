"""Real HTTP-upload-to-Tesseract thermal receipt regression.

The provider response is deterministic, but the upload route, private storage, canonical-page
reader, Tesseract OCR (including the receipt PSM 6 reread), reliability gate, VAT rules,
worker persistence and public read APIs are real. Each test owns a disposable PostgreSQL schema.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401
from app.api.v1 import batches as batches_api
from app.api.v1 import invoices as invoices_api
from app.core.config import Settings, get_settings
from app.db.base import Base
from app.db.session import get_session
from app.integrations.llm_provider import LLMAdapter, LLMReply, LLMRequest
from app.integrations.ocr_tesseract import TesseractOCR
from app.main import app
from app.models.enums import InvoiceStatus
from app.models.invoice import Invoice
from app.services import processing
from app.services.extraction import ExtractionService


@dataclass
class ReceiptEnv:
    factory: sessionmaker[Session]
    client: TestClient
    settings: Settings
    transport: FixedExtractionTransport


class FixedExtractionTransport:
    """Return the same typed candidate for each extraction admission; never calls a provider."""

    def __init__(self, *, printed_total_fils: int = 10_550) -> None:
        self.printed_total_fils = printed_total_fils
        self.calls: list[LLMRequest] = []

    async def complete(self, request: LLMRequest) -> LLMReply:
        self.calls.append(request)
        candidate = {
            "document_label": "Receipt",
            "supplier": {
                "name": "FALCON OFFICE SUPPLIES LLC",
                "address": None,
                "trn": "100234567800003",
            },
            "buyer": {"name": None, "address": None, "trn": None},
            "invoice_number": "THERMAL-001",
            "invoice_date": "2026-12-14",
            "currency": "AED",
            "line_items": [
                {
                    "description": "Notebook A4",
                    "quantity": 1.0,
                    "unit_price_fils": 10_000,
                    "taxable_amount_fils": 10_000,
                    "vat_rate": 5.0,
                    "vat_amount_fils": 500,
                }
            ],
            "subtotal_fils": 10_000,
            # The printed receipt says AED 5.50, while its 5% item arithmetic is AED 5.00.
            # This is deliberate: source fidelity must pass and the discrepancy must reach R2.
            "total_vat_fils": 550,
            "grand_total_fils": self.printed_total_fils,
            "source_language": "en",
            "extraction_warnings": [],
        }
        return LLMReply(
            json.dumps(candidate),
            actual_model="synthetic-thermal-receipt-fixture",
        )


def _font_paths() -> tuple[Path, Path] | None:
    candidates = (
        (
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"),
        ),
        (
            Path("/usr/share/fonts/dejavu/DejaVuSansMono.ttf"),
            Path("/usr/share/fonts/dejavu/DejaVuSansMono-Bold.ttf"),
        ),
    )
    return next(
        ((regular, bold) for regular, bold in candidates if regular.is_file() and bold.is_file()),
        None,
    )


def _thermal_receipt_png(*, total_anchor: str = "105.50") -> bytes:
    """Render a phone-sized receipt in code; no real invoice image enters the repository."""
    fonts = _font_paths()
    if fonts is None:
        message = "DejaVu Sans Mono fonts are required for the synthetic OCR fixture"
        if os.environ.get("CI", "").casefold() == "true":
            pytest.fail(f"CI environment is missing a required fixture dependency: {message}")
        pytest.skip(message)

    regular_path, bold_path = fonts
    image = Image.new("RGB", (720, 1280), (246, 243, 234))
    draw = ImageDraw.Draw(image)
    regular = ImageFont.truetype(str(regular_path), 30)
    bold = ImageFont.truetype(str(bold_path), 30)
    small = ImageFont.truetype(str(regular_path), 25)
    bold_small = ImageFont.truetype(str(bold_path), 25)
    summary_values = ImageFont.truetype(str(bold_path), 38)

    lines = [
        ("FALCON OFFICE SUPPLIES LLC", bold),
        ("TRN: 100234567800003", small),
        ("BILL #: THERMAL-001", small),
        ("DATE: 14/12/2026", small),
        ("--------------------------------", small),
        ("ITEMS", bold),
        ("Notebook A4", regular),
        ("1.00 x 100.00 100.00", regular),
        ("--------------------------------", small),
        ("VAT SUMMARY", bold),
        ("VAT Rate W/O VAT VAT Val. WITH VAT", bold_small),
        ("5% 100.00 5.50 105.50", summary_values),
        (f"TOTAL IN AED {total_anchor}", bold),
        ("--------------------------------", small),
        ("THANK YOU", regular),
    ]
    x, y = 88, 55
    for index, (value, font) in enumerate(lines):
        draw.text((x, y), value, font=font, fill=(18, 18, 18), stroke_width=0)
        # Keep the item description/value pair on adjacent OCR lines in one Tesseract block.
        y += 38 if index == 6 else (61 if font in (regular, bold, summary_values) else 56)

    image = image.filter(ImageFilter.GaussianBlur(radius=0.12))
    output = BytesIO()
    image.save(output, format="PNG")
    image.close()
    return output.getvalue()


def _require_tesseract_english() -> None:
    executable = shutil.which("tesseract")
    if executable is None:
        message = "Tesseract is not installed"
        if os.environ.get("CI", "").casefold() == "true":
            pytest.fail(f"CI environment is missing a required OCR dependency: {message}")
        pytest.skip(message)
    result = subprocess.run(
        [executable, "--list-langs"],
        capture_output=True,
        check=False,
        text=True,
        timeout=10,
    )
    if result.returncode != 0 or "eng" not in result.stdout.split():
        message = "Tesseract English language data is unavailable"
        if os.environ.get("CI", "").casefold() == "true":
            pytest.fail(f"CI environment is missing a required OCR dependency: {message}")
        pytest.skip(message)


@pytest.fixture
def receipt_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> Iterator[ReceiptEnv]:
    database_url = get_settings().database_url
    admin_engine = create_engine(database_url, poolclass=NullPool)
    try:
        with admin_engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except OperationalError as exc:
        admin_engine.dispose()
        message = f"PostgreSQL is not reachable: {exc}"
        if os.environ.get("CI", "").casefold() == "true":
            pytest.fail(f"CI environment is missing a required database dependency: {message}")
        pytest.skip(message)

    schema = f"e2e_receipt_{uuid.uuid4().hex[:12]}"
    with admin_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))

    engine = create_engine(
        database_url,
        poolclass=NullPool,
        connect_args={"options": f"-csearch_path={schema}"},
    )
    try:
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        settings = Settings(
            _env_file=None,
            database_url=database_url,
            upload_dir=str(tmp_path / "private-uploads"),
            llm_provider="mock",
            llm_model="synthetic-thermal-receipt-fixture",
            processing_timeout_seconds=90,
            processing_min_ocr_confidence=75,
            investigator_max_retries=0,
        )
        transport = FixedExtractionTransport()
        extraction = ExtractionService(
            LLMAdapter("test", settings.llm_model, transport),
        )

        monkeypatch.setattr(processing, "get_sessionmaker", lambda: factory)
        monkeypatch.setattr(processing, "get_settings", lambda: settings)
        monkeypatch.setattr(
            processing,
            "_build_adapters",
            lambda *, is_demo: (extraction, TesseractOCR("eng")),
        )
        monkeypatch.setattr(batches_api, "get_settings", lambda: settings)
        monkeypatch.setattr(invoices_api, "get_settings", lambda: settings)
        # Keep the queue worker under test control; the real worker is invoked below.
        monkeypatch.setattr(batches_api, "notify_queued_attempts", lambda: None)

        def override_session() -> Iterator[Session]:
            with factory() as session:
                yield session

        app.dependency_overrides[get_session] = override_session
        yield ReceiptEnv(factory, TestClient(app), settings, transport)
    finally:
        app.dependency_overrides.pop(get_session, None)
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()


def _upload_receipt(env: ReceiptEnv, png: bytes) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    client_response = env.client.post(
        "/api/v1/clients",
        json={"display_name": "Thermal Receipt E2E"},
    )
    assert client_response.status_code == 201, client_response.text
    client_id = uuid.UUID(client_response.json()["id"])

    batch_response = env.client.post(
        "/api/v1/batches",
        json={"client_id": str(client_id)},
    )
    assert batch_response.status_code == 201, batch_response.text
    batch_id = uuid.UUID(batch_response.json()["id"])

    upload_response = env.client.post(
        f"/api/v1/batches/{batch_id}/invoices",
        files=[("files", ("thermal-receipt.png", png, "image/png"))],
    )
    assert upload_response.status_code == 202, upload_response.text
    payload = upload_response.json()
    assert payload["accepted"] == 1
    invoice_id = uuid.UUID(payload["invoices"][0]["id"])
    assert payload["invoices"][0]["status"] == "UPLOADED"
    return client_id, batch_id, invoice_id


def _process_uploaded_invoice(env: ReceiptEnv, invoice_id: uuid.UUID) -> None:
    with env.factory() as session:
        invoice = session.get(Invoice, invoice_id)
        assert invoice is not None
        assert invoice.current_attempt_id is not None
        attempt_id = invoice.current_attempt_id

    asyncio.run(
        processing.process_invoice_attempt(
            invoice_id,
            attempt_id,
            investigator_runtime=None,
        )
    )


def test_real_upload_tesseract_receipt_r2_and_page_read(
    receipt_env: ReceiptEnv,
) -> None:
    _require_tesseract_english()
    png = _thermal_receipt_png()
    _client_id, batch_id, invoice_id = _upload_receipt(receipt_env, png)

    # This is the actual queue worker and real Tesseract OCR. Only the LLM extraction
    # response is deterministic so the test has no network/API-key dependency.
    _process_uploaded_invoice(receipt_env, invoice_id)

    detail_response = receipt_env.client.get(f"/api/v1/invoices/{invoice_id}")
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    if detail["status"] != InvoiceStatus.READY.value:
        with receipt_env.factory() as session:
            stored_invoice = session.get(Invoice, invoice_id)
            assert stored_invoice is not None
            processing_state = stored_invoice.extracted_data_json["processing"]
            diagnostics = {
                "public_source_evidence": detail["source_evidence"],
                "receipt_totals": processing_state.get("receipt_totals"),
                "reliability_issues": processing_state.get("reliability_issues"),
                "candidate_warnings": stored_invoice.extracted_data_json["candidate"].get(
                    "extraction_warnings",
                ),
            }
        pytest.fail(f"Valid source fixture was not R2-ready: {diagnostics!r}")
    assert detail["invoice_number"] == "THERMAL-001"
    assert len(detail["pages"]) == 1
    assert detail["pages"][0]["width_px"] == 720
    assert detail["pages"][0]["height_px"] == 1280

    source = detail["source_evidence"]
    assert source is not None
    assert source["ocr_error"] is None
    assert source["final_pass"]["r2_ready"] is True
    assert source["final_pass"]["table_status"] == "corroborated"
    field_status = {item["field_key"]: item["status"] for item in source["final_pass"]["fields"]}
    assert field_status["subtotal_fils"] == "corroborated"
    assert field_status["total_vat_fils"] == "corroborated"
    assert field_status["grand_total_fils"] == "corroborated"

    r2_findings = [
        finding for finding in detail["findings"]
        if finding["rule_id"] == "R2_VAT_ARITHMETIC"
    ]
    r2_by_key = {finding["field_key"]: finding for finding in r2_findings}
    assert set(r2_by_key) >= {
        "totals.total_vat_fils",
        "totals.grand_total_fils",
    }
    vat_evidence = {
        item["label"]: item["value"]
        for item in r2_by_key["totals.total_vat_fils"]["evidence"]
    }
    assert vat_evidence["Difference (fils)"] == "50"

    with receipt_env.factory() as session:
        stored_invoice = session.get(Invoice, invoice_id)
        assert stored_invoice is not None
        receipt_totals = stored_invoice.extracted_data_json["processing"]["receipt_totals"]
        assert receipt_totals == {
            "subtotal_fils": 10_000,
            "vat_fils": 550,
            "total_fils": 10_550,
            "rate_bps": 500,
            "sum_matches": True,
        }

    serialized = json.dumps(detail).casefold()
    assert "raw_ocr_text" not in serialized
    assert "provider_response" not in serialized

    page_response = receipt_env.client.get(
        f"/api/v1/invoices/{invoice_id}/pages/0",
    )
    assert page_response.status_code == 200
    assert page_response.headers["content-type"].startswith("image/png")
    with Image.open(BytesIO(page_response.content)) as stored_page:
        assert stored_page.size == (720, 1280)

    batch_response = receipt_env.client.get(f"/api/v1/batches/{batch_id}")
    assert batch_response.status_code == 200
    batch = batch_response.json()
    assert batch["progress"]["total"] == 1
    assert batch["progress"]["ready"] == 1
    assert batch["progress"]["manual_review"] == 0
    assert batch["status"] == "COMPLETED"


def test_conflicting_total_anchor_stays_manual_review_through_upload(
    receipt_env: ReceiptEnv,
) -> None:
    _require_tesseract_english()
    png = _thermal_receipt_png(total_anchor="106.50")
    _client_id, batch_id, invoice_id = _upload_receipt(receipt_env, png)

    _process_uploaded_invoice(receipt_env, invoice_id)

    detail_response = receipt_env.client.get(f"/api/v1/invoices/{invoice_id}")
    assert detail_response.status_code == 200
    detail = detail_response.json()
    assert detail["status"] == InvoiceStatus.NEEDS_MANUAL_REVIEW.value
    assert detail["source_evidence"] is not None
    assert detail["source_evidence"]["final_pass"]["r2_ready"] is False
    assert not any(
        finding["rule_id"] == "R2_VAT_ARITHMETIC"
        for finding in detail["findings"]
    )
    assert "raw_ocr_text" not in json.dumps(detail).casefold()

    batch_response = receipt_env.client.get(f"/api/v1/batches/{batch_id}")
    assert batch_response.status_code == 200
    batch = batch_response.json()
    assert batch["progress"]["manual_review"] == 1
    assert batch["progress"]["ready"] == 0
    assert batch["status"] == "COMPLETED_WITH_REVIEW"
