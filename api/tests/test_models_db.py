"""PostgreSQL integration tests. Skipped when no PostgreSQL is reachable.

Each test runs in a throw-away schema so it never touches real data. CI provides PostgreSQL;
locally run `docker compose up -d db` from the repository root first.
"""

import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from threading import Event

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401
from app.core.config import get_settings
from app.db.base import Base
from app.models.agent_run import AgentRun
from app.models.batch import Batch
from app.models.client import Client
from app.models.enums import FindingStatus, ReportLanguage, ReportStatus, Severity
from app.models.finding import InvoiceFinding
from app.models.idempotency import IdempotencyRecord
from app.models.invoice import CheckRecord, Invoice, InvoicePage, ProcessingAttempt
from app.models.report import ClientReport, SupplierNote


@pytest.fixture
def session() -> Iterator[Session]:
    url = get_settings().database_url
    admin = create_engine(url, poolclass=NullPool)
    try:
        with admin.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError:
        admin.dispose()
        pytest.skip("PostgreSQL is not reachable")

    schema = f"t_{uuid.uuid4().hex[:12]}"
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(
        url, poolclass=NullPool, connect_args={"options": f"-csearch_path={schema}"}
    )
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as s:
            yield s
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def make_invoice(s: Session, **kw: object) -> Invoice:
    client = Client(display_name="Example Trading LLC")
    batch = Batch(client=client)
    invoice = Invoice(batch=batch, **kw)  # type: ignore[arg-type]
    s.add_all([client, batch, invoice])
    s.flush()
    return invoice


def test_null_input_vat_round_trips_as_null_not_zero(session: Session) -> None:
    invoice = make_invoice(session)
    session.commit()
    session.expire_all()
    assert session.get(Invoice, invoice.id).input_vat_fils is None  # type: ignore[union-attr]


def test_negative_money_is_rejected(session: Session) -> None:
    with pytest.raises(IntegrityError):
        make_invoice(session, input_vat_fils=-1)
        session.flush()


def test_jsonb_and_enum_round_trip(session: Session) -> None:
    invoice = make_invoice(session)
    boxes = [{"page": 0, "x": 0.4, "y": 0.1, "width": 0.2, "height": 0.02}]
    session.add(
        InvoiceFinding(
            invoice_id=invoice.id, rule_id="R1_REQUIRED_DETAILS", severity=Severity.HIGH,
            field_key="supplier.trn", message="m", message_template_id="t",
            boxes_json=boxes, evidence_json={"k": 1}, source_ref="s", ruleset_version="v",
        )
    )  # fmt: skip
    session.commit()
    session.expire_all()
    found = session.scalars(select(InvoiceFinding)).one()
    assert found.boxes_json == boxes and found.severity is Severity.HIGH
    assert found.status is FindingStatus.OPEN


def test_invalid_enum_value_is_rejected(session: Session) -> None:
    invoice = make_invoice(session)
    with pytest.raises(DBAPIError):
        session.execute(
            text("UPDATE invoices SET status = 'BOGUS' WHERE id = :id"), {"id": invoice.id}
        )


def test_duplicate_finding_for_same_rule_and_field_is_rejected(session: Session) -> None:
    invoice = make_invoice(session)
    for _ in range(2):
        session.add(
            InvoiceFinding(
                invoice_id=invoice.id, rule_id="R2_VAT_ARITHMETIC", severity=Severity.HIGH,
                field_key="totals.total_vat_fils", message="m", message_template_id="t",
                source_ref="s", ruleset_version="v",
            )
        )  # fmt: skip
    with pytest.raises(IntegrityError):
        session.flush()


def test_page_index_and_attempt_number_are_unique(session: Session) -> None:
    invoice = make_invoice(session)
    session.add(InvoicePage(invoice_id=invoice.id, page_index=0, width_px=10, height_px=10,
                            file_key="k1", mime_type="image/png"))  # fmt: skip
    session.flush()
    session.add(InvoicePage(invoice_id=invoice.id, page_index=0, width_px=10, height_px=10,
                            file_key="k2", mime_type="image/png"))  # fmt: skip
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()

    invoice = make_invoice(session)
    session.add(ProcessingAttempt(invoice_id=invoice.id, attempt_number=1))
    session.flush()
    session.add(ProcessingAttempt(invoice_id=invoice.id, attempt_number=1))
    with pytest.raises(IntegrityError):
        session.flush()


def test_one_report_per_batch_language_and_one_note_per_supplier(session: Session) -> None:
    invoice = make_invoice(session)
    report = ClientReport(batch_id=invoice.batch_id, language=ReportLanguage.EN, body="b",
                          template_id="t")  # fmt: skip
    session.add(report)
    session.flush()
    assert report.status is ReportStatus.DRAFT
    session.add(SupplierNote(client_report_id=report.id, supplier_key="trn:1",
                             finding_ids=[uuid.uuid4()], body="b", template_id="t"))  # fmt: skip
    session.flush()
    session.add(SupplierNote(client_report_id=report.id, supplier_key="trn:1",
                             finding_ids=[], body="b", template_id="t"))  # fmt: skip
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()

    invoice = make_invoice(session)
    session.add(ClientReport(batch_id=invoice.batch_id, language=ReportLanguage.AR, body="b",
                             template_id="t"))  # fmt: skip
    session.flush()
    session.add(ClientReport(batch_id=invoice.batch_id, language=ReportLanguage.AR, body="b",
                             template_id="t"))  # fmt: skip
    with pytest.raises(IntegrityError):
        session.flush()


def test_idempotency_scope_key_is_unique_but_reusable_across_scopes(session: Session) -> None:
    invoice = make_invoice(session)
    client_id = invoice.batch.client_id

    def record(scope: uuid.UUID) -> IdempotencyRecord:
        return IdempotencyRecord(
            client_id=client_id,
            operation="report_event",
            scope_resource_id=scope,
            key="k",
            request_fingerprint="f",
        )

    scope_a, scope_b = uuid.uuid4(), uuid.uuid4()
    session.add_all([record(scope_a), record(scope_b)])  # same key, different report: fine
    session.flush()
    session.add(record(scope_a))
    with pytest.raises(IntegrityError):
        session.flush()


def test_deleting_client_cascades_to_children(session: Session) -> None:
    invoice = make_invoice(session, invoice_date=date(2026, 12, 1))
    session.add(InvoicePage(invoice_id=invoice.id, page_index=0, width_px=1, height_px=1,
                            file_key="k", mime_type="image/png"))  # fmt: skip
    session.commit()
    client = session.scalars(select(Client)).one()
    session.delete(client)
    session.commit()
    for model in (Batch, Invoice, InvoicePage):
        assert session.scalars(select(model)).first() is None


def test_invoice_current_attempt_must_belong_to_same_invoice(session: Session) -> None:
    owner_invoice = make_invoice(session)
    other_invoice = make_invoice(session)
    attempt = ProcessingAttempt(invoice_id=other_invoice.id, attempt_number=1)
    session.add(attempt)
    session.flush()

    owner_invoice.current_attempt_id = attempt.id
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_agent_run_finding_must_belong_to_same_invoice(session: Session) -> None:
    owner_invoice = make_invoice(session)
    other_invoice = make_invoice(session)
    finding = InvoiceFinding(
        invoice_id=other_invoice.id,
        rule_id="R1_REQUIRED_DETAILS",
        severity=Severity.HIGH,
        field_key="supplier.trn",
        message="m",
        message_template_id="t",
        source_ref="s",
        ruleset_version="v",
    )
    session.add(finding)
    session.flush()
    session.add(AgentRun(invoice_id=owner_invoice.id, finding_id=finding.id))

    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_agent_run_attempt_must_belong_to_same_invoice(session: Session) -> None:
    owner_invoice = make_invoice(session)
    other_invoice = make_invoice(session)
    attempt = ProcessingAttempt(invoice_id=other_invoice.id, attempt_number=1)
    session.add(attempt)
    session.flush()
    session.add(AgentRun(invoice_id=owner_invoice.id, attempt_id=attempt.id))

    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_deleting_current_attempt_preserves_set_null_behavior(session: Session) -> None:
    invoice = make_invoice(session)
    attempt = ProcessingAttempt(invoice_id=invoice.id, attempt_number=1)
    session.add(attempt)
    session.flush()
    invoice.current_attempt_id = attempt.id
    session.commit()

    session.delete(attempt)
    session.commit()
    session.refresh(invoice)
    assert invoice.current_attempt_id is None


def test_agent_run_attempt_set_null_survives_composite_ownership_fk(
    session: Session,
) -> None:
    invoice = make_invoice(session)
    attempt = ProcessingAttempt(invoice_id=invoice.id, attempt_number=1)
    session.add(attempt)
    session.flush()
    run = AgentRun(invoice_id=invoice.id, attempt_id=attempt.id)
    session.add(run)
    session.commit()

    session.delete(attempt)
    session.commit()
    session.refresh(run)
    assert run.attempt_id is None


def test_invoice_upload_stores_canonical_private_page_and_check_record(
    session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from io import BytesIO

    from fastapi.testclient import TestClient
    from PIL import Image

    from app.db.session import get_session
    from app.main import app

    client_row = Client(display_name="Upload client")
    batch = Batch(client=client_row)
    session.add_all([client_row, batch])
    session.commit()

    settings = get_settings()
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))

    engine = session.get_bind()

    def override_session() -> Iterator[Session]:
        with Session(engine) as request_session:
            yield request_session

    app.dependency_overrides[get_session] = override_session
    try:
        image = Image.new("RGB", (128, 72), "white")
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        image.close()
        png = buffer.getvalue()

        with TestClient(app) as http:
            response = http.post(
                f"/api/v1/batches/{batch.id}/invoices",
                files=[("files", ("../../sample.png", png, "image/png"))],
            )
            assert response.status_code == 202
            payload = response.json()
            assert payload["accepted"] == 1
            invoice_id = payload["invoices"][0]["id"]

            page = http.get(f"/api/v1/invoices/{invoice_id}/pages/0")
            assert page.status_code == 200
            assert page.headers["content-type"] == "image/png"
            assert page.headers["cache-control"] == "private, no-store"
            assert page.headers["x-content-type-options"] == "nosniff"
            assert page.content.startswith(b"\x89PNG\r\n\x1a\n")
            stored_page = session.scalar(
                select(InvoicePage).where(
                    InvoicePage.invoice_id == uuid.UUID(invoice_id),
                    InvoicePage.page_index == 0,
                )
            )
            assert stored_page is not None
            with Image.open(BytesIO(page.content)) as canonical:
                assert canonical.size == (stored_page.width_px, stored_page.height_px)

            missing = http.get(f"/api/v1/invoices/{invoice_id}/pages/1")
            assert missing.status_code == 404
            assert missing.json()["error"]["code"] == "RESOURCE_NOT_FOUND"

            check = http.post(
                f"/api/v1/invoices/{invoice_id}/check-records",
                data={"document_kind": "purchase_verification_record"},
                files={"file": ("proof.png", png, "image/png")},
            )
            assert check.status_code == 201
            record = check.json()
            assert record["invoice_id"] == invoice_id
            assert record["document_kind"] == "purchase_verification_record"
            assert record["page_count"] == 1
            assert "file_key" not in record
            assert "file_path" not in record
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_invoice_upload_batch_cap_rejects_whole_request(
    session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from io import BytesIO

    from fastapi.testclient import TestClient
    from PIL import Image

    from app.db.session import get_session
    from app.main import app

    client_row = Client(display_name="Batch limit client")
    batch = Batch(client=client_row)
    session.add_all([client_row, batch])
    session.flush()
    session.add_all([Invoice(batch_id=batch.id) for _ in range(19)])
    session.commit()

    settings = get_settings()
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))

    engine = session.get_bind()

    def override_session() -> Iterator[Session]:
        with Session(engine) as request_session:
            yield request_session

    app.dependency_overrides[get_session] = override_session
    try:
        image = Image.new("RGB", (16, 16), "white")
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        image.close()
        png = buffer.getvalue()
        with TestClient(app) as http:
            response = http.post(
                f"/api/v1/batches/{batch.id}/invoices",
                files=[
                    ("files", ("one.png", png, "image/png")),
                    ("files", ("two.png", png, "image/png")),
                ],
            )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "BATCH_LIMIT_REACHED"
        assert (
            session.scalar(select(func.count(Invoice.id)).where(Invoice.batch_id == batch.id)) == 19
        )
        assert not list(tmp_path.glob("*.png"))
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_concurrent_uploads_cannot_exceed_batch_cap(
    session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from io import BytesIO

    from fastapi.testclient import TestClient
    from PIL import Image

    from app.db.session import get_session
    from app.main import app

    client_row = Client(display_name="Concurrent upload client")
    batch = Batch(client=client_row)
    session.add_all([client_row, batch])
    session.flush()
    batch_id = batch.id  # Snapshot before commit/worker threads.
    session.add_all([Invoice(batch_id=batch_id) for _ in range(19)])
    session.commit()

    engine = session.get_bind()
    settings = get_settings()
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))

    def override_session() -> Iterator[Session]:
        with Session(engine) as request_session:
            yield request_session

    app.dependency_overrides[get_session] = override_session
    image = Image.new("RGB", (24, 24), "white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    image.close()
    png = buffer.getvalue()

    def upload_one(filename: str) -> tuple[int, dict[str, object]]:
        with TestClient(app) as http:
            response = http.post(
                f"/api/v1/batches/{batch_id}/invoices",
                files={"files": (filename, png, "image/png")},
            )
            return response.status_code, response.json()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(upload_one, ["first.png", "second.png"]))

        assert sorted(status for status, _ in results) == [202, 409]
        rejected = next(payload for status, payload in results if status == 409)
        error_payload = rejected.get("error")
        assert isinstance(error_payload, dict)
        assert error_payload.get("code") == "BATCH_LIMIT_REACHED"
        assert (
            session.scalar(select(func.count(Invoice.id)).where(Invoice.batch_id == batch_id)) == 20
        )
        assert len(list(tmp_path.glob("*.png"))) == 1
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_upload_rejects_unsupported_content_with_stable_error_envelope(
    session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from app.db.session import get_session
    from app.main import app

    client_row = Client(display_name="Invalid upload client")
    batch = Batch(client=client_row)
    session.add_all([client_row, batch])
    session.commit()

    settings = get_settings()
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))

    engine = session.get_bind()

    def override_session() -> Iterator[Session]:
        with Session(engine) as request_session:
            yield request_session

    app.dependency_overrides[get_session] = override_session
    try:
        with TestClient(app) as http:
            response = http.post(
                f"/api/v1/batches/{batch.id}/invoices",
                files={"files": ("not-an-invoice.txt", b"not a supported document", "text/plain")},
            )

        assert response.status_code == 415
        payload = response.json()["error"]
        assert payload["code"] == "UPLOAD_TYPE_NOT_ALLOWED"
        assert payload["request_id"]
        assert response.headers["x-request-id"] == payload["request_id"]
        assert (
            session.scalar(select(func.count(Invoice.id)).where(Invoice.batch_id == batch.id)) == 0
        )
        assert not list((tmp_path / ".staging").glob("*"))
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_invoice_upload_rolls_back_rows_and_promoted_files_on_storage_failure(
    session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from io import BytesIO

    from fastapi.testclient import TestClient
    from PIL import Image

    from app.db.session import get_session
    from app.main import app
    from app.services.private_storage import PrivateFileStorage

    client_row = Client(display_name="Upload rollback client")
    batch = Batch(client=client_row)
    session.add_all([client_row, batch])
    session.commit()

    settings = get_settings()
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    engine = session.get_bind()

    def override_session() -> Iterator[Session]:
        with Session(engine) as request_session:
            yield request_session

    app.dependency_overrides[get_session] = override_session
    original_promote = PrivateFileStorage.promote
    promote_calls = 0

    def fail_on_second_page(storage: PrivateFileStorage, staged_path: Path, key: str) -> Path:
        nonlocal promote_calls
        promote_calls += 1
        if promote_calls == 2:
            raise OSError("simulated storage failure")
        return original_promote(storage, staged_path, key)

    monkeypatch.setattr(PrivateFileStorage, "promote", fail_on_second_page)

    first = Image.new("RGB", (24, 24), "white")
    second = Image.new("RGB", (32, 24), "black")
    buffer = BytesIO()
    first.save(buffer, format="PDF", save_all=True, append_images=[second], resolution=72)
    first.close()
    second.close()

    try:
        with TestClient(app) as http:
            response = http.post(
                f"/api/v1/batches/{batch.id}/invoices",
                files={"files": ("two-pages.pdf", buffer.getvalue(), "application/pdf")},
            )

        assert response.status_code == 500
        assert response.json()["error"]["code"] == "INTERNAL_ERROR"
        assert (
            session.scalar(select(func.count(Invoice.id)).where(Invoice.batch_id == batch.id)) == 0
        )
        assert not list(tmp_path.glob("*.png"))
        assert not list((tmp_path / ".staging").iterdir())
    finally:
        app.dependency_overrides.pop(get_session, None)

def test_invoice_upload_multipart_file_count_is_bounded() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    files = [
        ("files", (f"invoice-{index}.png", b"x", "image/png"))
        for index in range(get_settings().max_batch_invoices + 2)
    ]
    with TestClient(app) as http:
        response = http.post(f"/api/v1/batches/{uuid.uuid4()}/invoices", files=files)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "REQUEST_VALIDATION_FAILED"
    assert response.json()["error"]["request_id"]
    assert response.headers["x-request-id"] == response.json()["error"]["request_id"]


def test_invoice_upload_at_batch_cap_plus_one_returns_domain_conflict() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    files = [
        ("files", (f"invoice-{index}.png", b"x", "image/png"))
        for index in range(get_settings().max_batch_invoices + 1)
    ]
    with TestClient(app) as http:
        response = http.post(f"/api/v1/batches/{uuid.uuid4()}/invoices", files=files)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "BATCH_LIMIT_REACHED"
    assert response.json()["error"]["request_id"]


def test_check_record_upload_multipart_file_count_is_bounded() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as http:
        response = http.post(
            f"/api/v1/invoices/{uuid.uuid4()}/check-records",
            data={"document_kind": "purchase_verification_record"},
            files=[
                ("file", ("one.png", b"x", "image/png")),
                ("file", ("two.png", b"x", "image/png")),
            ],
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "REQUEST_VALIDATION_FAILED"
    assert response.json()["error"]["request_id"]


def test_check_record_upload_rejects_extra_text_fields() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as http:
        response = http.post(
            f"/api/v1/invoices/{uuid.uuid4()}/check-records",
            data={
                "document_kind": "purchase_verification_record",
                "unexpected": "not-allowed",
            },
            files={"file": ("proof.png", b"x", "image/png")},
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "REQUEST_VALIDATION_FAILED"


def test_upload_routes_declare_total_body_and_multipart_limits() -> None:
    from fastapi.routing import APIRoute

    from app.api.v1.batches import router as batches_router
    from app.api.v1.invoices import router as invoices_router
    from app.main import app

    openapi_paths = app.openapi()["paths"]
    assert "/api/v1/batches/{batch_id}/invoices" in openapi_paths
    assert "/api/v1/invoices/{invoice_id}/check-records" in openapi_paths

    routes = {
        route.path: route
        for router in (batches_router, invoices_router)
        for route in router.routes
        if isinstance(route, APIRoute)
    }

    settings = get_settings()
    overhead = 64 * 1024

    invoice_route = routes["/{batch_id}/invoices"]
    assert invoice_route.max_body_size == (
        settings.max_upload_bytes + (settings.max_batch_invoices + 1) * overhead
    )
    assert invoice_route.form_limits == {
        "max_files": settings.max_batch_invoices + 1,
        "max_fields": 0,
        "max_part_size": 1024,
    }

    check_record_route = routes["/{invoice_id}/check-records"]
    assert check_record_route.max_body_size == settings.max_upload_bytes + 128 * 1024
    assert check_record_route.form_limits == {
        "max_files": 1,
        "max_fields": 1,
        "max_part_size": 1024,
    }


def test_check_record_refresh_failure_rolls_back_row_and_promoted_file(
    session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from io import BytesIO

    from fastapi.testclient import TestClient
    from PIL import Image

    from app.db.session import get_session
    from app.main import app

    client_row = Client(display_name="Check-record rollback client")
    batch = Batch(client=client_row)
    invoice = Invoice(batch=batch)
    session.add_all([client_row, batch, invoice])
    session.commit()
    invoice_id = invoice.id

    settings = get_settings()
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    engine = session.get_bind()

    def override_session() -> Iterator[Session]:
        with Session(engine) as request_session:
            yield request_session

    app.dependency_overrides[get_session] = override_session
    original_refresh = Session.refresh

    def fail_check_record_refresh(
        request_session: Session, instance: object, *args: object, **kwargs: object
    ) -> None:
        if isinstance(instance, CheckRecord):
            raise RuntimeError("simulated CheckRecord refresh failure")
        original_refresh(request_session, instance, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Session, "refresh", fail_check_record_refresh)

    image = Image.new("RGB", (24, 24), "white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    image.close()

    try:
        with TestClient(app) as http:
            response = http.post(
                f"/api/v1/invoices/{invoice_id}/check-records",
                data={"document_kind": "purchase_verification_record"},
                files={"file": ("proof.png", buffer.getvalue(), "image/png")},
            )

        assert response.status_code == 500
        assert response.json()["error"]["code"] == "INTERNAL_ERROR"
        assert session.scalar(
            select(func.count(CheckRecord.id)).where(CheckRecord.invoice_id == invoice_id)
        ) == 0
        assert not [
            path for path in tmp_path.iterdir() if path.name != ".staging"
        ]
        assert not list((tmp_path / ".staging").glob("*"))
    finally:
        app.dependency_overrides.pop(get_session, None)

def test_total_upload_body_limit_returns_stable_error_envelope() -> None:
    from typing import Annotated

    from fastapi import FastAPI, File, UploadFile
    from fastapi.testclient import TestClient
    from starlette.exceptions import HTTPException as StarletteHTTPException

    from app.main import app as saqr_app
    from app.main import request_id_middleware

    bounded_app = FastAPI()
    bounded_app.add_exception_handler(
        StarletteHTTPException,
        saqr_app.exception_handlers[StarletteHTTPException],
    )
    bounded_app.middleware("http")(request_id_middleware)

    @bounded_app.post(
        "/upload",
        max_body_size=256,
        form_limits={"max_files": 1, "max_fields": 0, "max_part_size": 1024},
    )
    async def receive_upload(
        file: Annotated[UploadFile, File()],
    ) -> dict[str, str]:
        return {"filename": file.filename or ""}

    with TestClient(bounded_app) as http:
        response = http.post(
            "/upload",
            files={"file": ("large.bin", b"x" * 2048, "application/octet-stream")},
        )

    assert response.status_code == 413
    payload = response.json()["error"]
    assert payload["code"] == "UPLOAD_TOO_LARGE"
    assert payload["request_id"]
    assert response.headers["x-request-id"] == payload["request_id"]


def test_stale_attempt_recovery_marks_only_current_attempt_retryable(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from sqlalchemy.orm import sessionmaker

    from app.models.enums import BatchStatus, InvoiceStatus, ProcessingAttemptStatus
    from app.services import processing

    invoice = make_invoice(session, status=InvoiceStatus.EXTRACTING)
    stale_at = datetime.now(UTC) - timedelta(minutes=5)
    attempt = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.RUNNING,
        started_at=stale_at,
        heartbeat_at=stale_at,
    )
    session.add(attempt)
    session.flush()
    invoice.current_attempt_id = attempt.id
    invoice.batch.status = BatchStatus.PROCESSING
    session.commit()

    maker = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    monkeypatch.setattr(processing, "get_sessionmaker", lambda: maker)
    monkeypatch.setattr(
        processing,
        "get_settings",
        lambda: SimpleNamespace(processing_stale_after_seconds=60),
    )

    recovered = processing.recover_stale_attempts(
        invoice_id=invoice.id, now=datetime.now(UTC)
    )

    session.expire_all()
    assert recovered == 1
    recovered_invoice = session.get(Invoice, invoice.id)
    assert recovered_invoice is not None
    assert recovered_invoice.status is InvoiceStatus.FAILED
    stored_attempt = session.get(ProcessingAttempt, attempt.id)
    assert stored_attempt is not None
    assert stored_attempt.status is ProcessingAttemptStatus.FAILED
    assert stored_attempt.error_code == "PROCESSING_STALE"
    assert stored_attempt.finished_at is not None
    assert processing.is_retryable_error(stored_attempt.error_code)
    recovered_batch = session.get(Batch, invoice.batch_id)
    assert recovered_batch is not None
    assert recovered_batch.status is BatchStatus.FAILED


def test_retry_queue_preserves_invoice_and_links_a_new_attempt(
    session: Session,
) -> None:
    from app.models.enums import InvoiceStatus, ProcessingAttemptStatus
    from app.services.processing import queue_invoice_attempt

    invoice = make_invoice(session, status=InvoiceStatus.FAILED)
    previous = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.SUPERSEDED,
        error_code="PROCESSING_STALE",
    )
    session.add(previous)
    session.flush()
    invoice.current_attempt_id = previous.id

    retry = queue_invoice_attempt(session, invoice, retry_of=previous)
    session.flush()

    assert retry.attempt_number == 2
    assert retry.retry_of_id == previous.id
    assert retry.status is ProcessingAttemptStatus.QUEUED
    assert invoice.current_attempt_id == retry.id
    assert invoice.status is InvoiceStatus.UPLOADED
    assert session.scalars(select(Invoice)).all() == [invoice]


def test_superseded_attempt_cannot_commit_late_provider_result(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typing import cast

    from sqlalchemy.orm import sessionmaker

    from app.models.enums import InvoiceStatus, ProcessingAttemptStatus
    from app.rules.duplicate import InvoiceIdentity
    from app.rules.ruleset import Ruleset
    from app.rules.types import InvoiceFacts
    from app.services import processing
    from app.services.extraction import ExtractionResult
    from app.services.extraction_reliability import ReliabilityAssessment, RetryOutcome

    invoice = make_invoice(session, status=InvoiceStatus.EXTRACTING)
    old = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.SUPERSEDED,
    )
    session.add(old)
    session.flush()
    current = processing.queue_invoice_attempt(session, invoice)
    session.commit()

    maker = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    monkeypatch.setattr(processing, "get_sessionmaker", lambda: maker)

    accepted = processing._persist_success(
        invoice_id=invoice.id,
        attempt_id=old.id,
        batch_id=invoice.batch_id,
        extraction=cast(ExtractionResult, None),
        assessment=cast(ReliabilityAssessment, None),
        retry_outcome=cast(RetryOutcome, "not_needed_or_unsupported"),
        ruleset=cast(Ruleset, None),
        facts=cast(InvoiceFacts, None),
        subject=cast(InvoiceIdentity, None),
        client_id=invoice.batch.client_id,
        extraction_complete=True,
    )

    session.expire_all()
    assert accepted is False
    stored_invoice = session.get(Invoice, invoice.id)
    assert stored_invoice is not None
    assert stored_invoice.current_attempt_id == current.id
    assert stored_invoice.extracted_data_json is None



def test_retry_endpoint_reuses_invoice_and_links_next_attempt(
    session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app.core.config import get_settings
    from app.db.session import get_session
    from app.main import app
    from app.models.enums import BatchStatus, InvoiceStatus, ProcessingAttemptStatus
    from app.services import processing

    invoice = make_invoice(session, status=InvoiceStatus.FAILED)
    previous = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.FAILED,
        error_code="PROVIDER_TIMEOUT",
    )
    session.add(previous)
    session.flush()
    invoice.current_attempt_id = previous.id
    invoice.batch.status = BatchStatus.FAILED
    session.commit()
    invoice_id = invoice.id
    batch_id = invoice.batch_id

    engine = session.get_bind()
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    settings = get_settings()
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(processing, "get_settings", lambda: settings)
    monkeypatch.setattr(processing, "get_sessionmaker", lambda: maker)

    def override_session() -> Iterator[Session]:
        with Session(engine) as request_session:
            yield request_session

    app.dependency_overrides[get_session] = override_session
    try:
        with TestClient(app) as http:
            response = http.post(f"/api/v1/invoices/{invoice_id}/retry")
        assert response.status_code == 202
        payload = response.json()
        assert payload["id"] == str(invoice_id)
        assert payload["attempt_number"] == 2

        session.expire_all()
        stored_invoice = session.get(Invoice, invoice_id)
        assert stored_invoice is not None
        assert stored_invoice.batch_id == batch_id
        assert str(stored_invoice.current_attempt_id) == payload["attempt_id"]
        assert stored_invoice.status is InvoiceStatus.FAILED
        attempts = list(
            session.scalars(
                select(ProcessingAttempt)
                .where(ProcessingAttempt.invoice_id == invoice_id)
                .order_by(ProcessingAttempt.attempt_number)
            )
        )
        assert [item.status for item in attempts] == [
            ProcessingAttemptStatus.SUPERSEDED,
            ProcessingAttemptStatus.FAILED,
        ]
        assert attempts[1].retry_of_id == attempts[0].id
        assert attempts[1].error_code == "SOURCE_FILE_UNAVAILABLE"
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_demo_seed_runs_pipeline_once_and_replays_stable_invoice_ids(
    session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app.api.v1 import batches as batches_api
    from app.core.config import get_settings
    from app.db.session import get_session
    from app.main import app
    from app.models.enums import BatchStatus, ProcessingAttemptStatus
    from app.services import processing

    client_row = Client(display_name="Demo Client LLC")
    batch = Batch(client=client_row)
    session.add(batch)
    session.commit()
    batch_id = batch.id
    engine = session.get_bind()
    maker = sessionmaker(bind=engine, expire_on_commit=False)

    settings = get_settings()
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(
        settings,
        "ruleset_path",
        str(Path(__file__).parents[1] / "app" / "rules" / "config.yaml"),
    )
    monkeypatch.setattr(processing, "get_settings", lambda: settings)
    monkeypatch.setattr(processing, "get_sessionmaker", lambda: maker)
    monkeypatch.setattr(batches_api, "get_settings", lambda: settings)

    def override_session() -> Iterator[Session]:
        with Session(engine) as request_session:
            yield request_session

    app.dependency_overrides[get_session] = override_session
    try:
        with TestClient(app) as http:
            first = http.post(f"/api/v1/batches/{batch_id}/demo")
            assert first.status_code == 202
            first_payload = first.json()
            assert first_payload["accepted"] == 8
            assert first_payload["replayed"] is False
            ids_before = {item["id"] for item in first_payload["invoices"]}

            session.expire_all()
            assert session.scalar(
                select(func.count(Invoice.id)).where(Invoice.batch_id == batch_id)
            ) == 8
            assert session.scalar(
                select(func.count(ProcessingAttempt.id)).join(
                    Invoice, Invoice.id == ProcessingAttempt.invoice_id
                ).where(Invoice.batch_id == batch_id)
            ) == 8
            attempts = list(session.scalars(
                select(ProcessingAttempt).join(Invoice, Invoice.id == ProcessingAttempt.invoice_id)
                .where(Invoice.batch_id == batch_id)
            ))
            assert all(item.status is ProcessingAttemptStatus.SUCCEEDED for item in attempts)
            seeded_batch = session.get(Batch, batch_id)
            assert seeded_batch is not None
            assert seeded_batch.status is BatchStatus.COMPLETED_WITH_REVIEW
            assert seeded_batch.vat_at_risk_fils == 145_500

            replay = http.post(f"/api/v1/batches/{batch_id}/demo")
            assert replay.status_code == 200
            replay_payload = replay.json()
            assert replay_payload["replayed"] is True
            assert {item["id"] for item in replay_payload["invoices"]} == ids_before
            session.expire_all()
            assert session.scalar(
                select(func.count(ProcessingAttempt.id)).join(
                    Invoice, Invoice.id == ProcessingAttempt.invoice_id
                ).where(Invoice.batch_id == batch_id)
            ) == 8

            nonempty_invoice = make_invoice(session)
            nonempty_batch_id = nonempty_invoice.batch_id
            session.commit()
            conflict = http.post(f"/api/v1/batches/{nonempty_batch_id}/demo")
            assert conflict.status_code == 409
            assert conflict.json()["error"]["code"] == "DEMO_BATCH_NOT_EMPTY"
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_stale_running_attempt_cannot_commit_even_before_recovery_sweep(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace
    from typing import cast

    from sqlalchemy.orm import sessionmaker

    from app.models.enums import BatchStatus, InvoiceStatus, ProcessingAttemptStatus
    from app.rules.duplicate import InvoiceIdentity
    from app.rules.ruleset import Ruleset
    from app.rules.types import InvoiceFacts
    from app.services import processing
    from app.services.extraction import ExtractionResult
    from app.services.extraction_reliability import ReliabilityAssessment, RetryOutcome

    invoice = make_invoice(session, status=InvoiceStatus.CHECKING_RULES)
    stale_at = datetime.now(UTC) - timedelta(minutes=5)
    attempt = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.RUNNING,
        started_at=stale_at,
        heartbeat_at=stale_at,
    )
    session.add(attempt)
    session.flush()
    invoice.current_attempt_id = attempt.id
    invoice.batch.status = BatchStatus.PROCESSING
    session.commit()

    maker = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    monkeypatch.setattr(processing, "get_sessionmaker", lambda: maker)
    monkeypatch.setattr(
        processing,
        "get_settings",
        lambda: SimpleNamespace(processing_stale_after_seconds=60),
    )

    accepted = processing._persist_success(
        invoice_id=invoice.id,
        attempt_id=attempt.id,
        batch_id=invoice.batch_id,
        extraction=cast(ExtractionResult, None),
        assessment=cast(ReliabilityAssessment, None),
        retry_outcome=cast(RetryOutcome, "not_needed_or_unsupported"),
        ruleset=cast(Ruleset, None),
        facts=cast(InvoiceFacts, None),
        subject=cast(InvoiceIdentity, None),
        client_id=invoice.batch.client_id,
        extraction_complete=True,
    )

    session.expire_all()
    assert accepted is False
    stored_invoice = session.get(Invoice, invoice.id)
    assert stored_invoice is not None
    assert stored_invoice.status is InvoiceStatus.FAILED
    assert stored_invoice.extracted_data_json is None
    stored_attempt = session.get(ProcessingAttempt, attempt.id)
    assert stored_attempt is not None
    assert stored_attempt.status is ProcessingAttemptStatus.FAILED
    assert stored_attempt.error_code == "PROCESSING_STALE"
    stored_batch = session.get(Batch, invoice.batch_id)
    assert stored_batch is not None
    assert stored_batch.status is BatchStatus.FAILED


def test_check_record_reprocessing_supersedes_current_attempt_and_queues_next(
    session: Session,
) -> None:
    from app.models.enums import BatchStatus, InvoiceStatus, ProcessingAttemptStatus
    from app.services.processing import queue_invoice_reprocessing

    invoice = make_invoice(session, status=InvoiceStatus.READY)
    previous = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.SUCCEEDED,
    )
    session.add(previous)
    session.flush()
    invoice.current_attempt_id = previous.id
    session.commit()

    attempt = queue_invoice_reprocessing(session, invoice)
    session.commit()
    session.expire_all()

    stored_invoice = session.get(Invoice, invoice.id)
    assert stored_invoice is not None
    assert stored_invoice.current_attempt_id == attempt.id
    assert stored_invoice.status is InvoiceStatus.UPLOADED
    stored_previous = session.get(ProcessingAttempt, previous.id)
    assert stored_previous is not None
    assert stored_previous.status is ProcessingAttemptStatus.SUPERSEDED
    stored_attempt = session.get(ProcessingAttempt, attempt.id)
    assert stored_attempt is not None
    assert stored_attempt.status is ProcessingAttemptStatus.QUEUED
    assert stored_attempt.retry_of_id == previous.id
    assert stored_attempt.queued_at is not None
    stored_batch = session.get(Batch, invoice.batch_id)
    assert stored_batch is not None
    assert stored_batch.status is BatchStatus.PROCESSING


def test_stale_queued_attempt_discovery_selects_only_current_old_attempts(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from sqlalchemy.orm import sessionmaker

    from app.models.enums import ProcessingAttemptStatus
    from app.services import processing

    now = datetime.now(UTC)
    old_invoice = make_invoice(session)
    old_attempt = ProcessingAttempt(
        invoice_id=old_invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.QUEUED,
        queued_at=now - timedelta(minutes=2),
    )
    session.add(old_attempt)
    session.flush()
    old_invoice.current_attempt_id = old_attempt.id

    fresh_invoice = make_invoice(session)
    fresh_attempt = ProcessingAttempt(
        invoice_id=fresh_invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.QUEUED,
        queued_at=now - timedelta(seconds=5),
    )
    session.add(fresh_attempt)
    session.flush()
    fresh_invoice.current_attempt_id = fresh_attempt.id

    superseded_invoice = make_invoice(session)
    superseded_attempt = ProcessingAttempt(
        invoice_id=superseded_invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.SUPERSEDED,
        queued_at=now - timedelta(minutes=2),
    )
    session.add(superseded_attempt)
    session.flush()
    superseded_invoice.current_attempt_id = superseded_attempt.id
    session.commit()

    maker = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    monkeypatch.setattr(processing, "get_sessionmaker", lambda: maker)
    monkeypatch.setattr(
        processing,
        "get_settings",
        lambda: SimpleNamespace(processing_queue_grace_seconds=30),
    )

    found = processing.find_stale_queued_attempts(now=now)
    assert found == [(old_invoice.id, old_attempt.id)]


def test_client_processing_lock_serializes_r4_candidate_windows(session: Session) -> None:
    from sqlalchemy.orm import sessionmaker

    from app.services.processing import _lock_client_processing

    invoice = make_invoice(session)
    client_id = invoice.batch.client_id
    session.commit()
    maker = sessionmaker(bind=session.get_bind(), expire_on_commit=False)

    first_locked = Event()
    release_first = Event()
    second_started = Event()
    second_locked = Event()

    def first_worker() -> None:
        with maker() as local, local.begin():
            _lock_client_processing(local, client_id)
            first_locked.set()
            if not release_first.wait(timeout=5):
                raise TimeoutError("test did not release the first client lock")

    def second_worker() -> None:
        if not first_locked.wait(timeout=5):
            raise TimeoutError("first worker did not acquire the client lock")
        second_started.set()
        with maker() as local, local.begin():
            _lock_client_processing(local, client_id)
            second_locked.set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(first_worker)
        assert first_locked.wait(timeout=5)
        second = executor.submit(second_worker)
        assert second_started.wait(timeout=5)
        assert not second_locked.wait(timeout=0.2)
        release_first.set()
        first.result(timeout=5)
        second.result(timeout=5)

    assert second_locked.is_set()


def test_demo_processing_recovery_retry_check_record_and_rollup_integration(
    session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Exercise the same durable processing paths as the local backend smoke run.

    The API and worker use a disposable PostgreSQL schema. The queued attempt is inserted
    without a BackgroundTask so the FastAPI lifespan dispatcher must recover it itself.
    """
    import time
    from collections import defaultdict
    from datetime import UTC, datetime, timedelta
    from io import BytesIO

    from fastapi.testclient import TestClient
    from PIL import Image, ImageDraw
    from sqlalchemy.orm import sessionmaker

    from app.api.v1 import batches as batches_api
    from app.core.config import get_settings
    from app.db.session import get_session
    from app.main import app
    from app.models.enums import (
        BatchStatus,
        FindingStatus,
        InvoiceStatus,
        ProcessingAttemptStatus,
    )
    from app.services import processing
    from app.services.risk import FindingState, RiskInvoice, compute_vat_at_risk

    client_row = Client(display_name="Processing workflow integration client")
    batch = Batch(client=client_row)
    session.add(batch)
    session.commit()
    batch_id = batch.id
    engine = session.get_bind()
    maker = sessionmaker(bind=engine, expire_on_commit=False)

    settings = get_settings()
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(
        settings,
        "ruleset_path",
        str(Path(__file__).parents[1] / "app" / "rules" / "config.yaml"),
    )
    monkeypatch.setattr(processing, "get_settings", lambda: settings)
    monkeypatch.setattr(processing, "get_sessionmaker", lambda: maker)
    monkeypatch.setattr(batches_api, "get_settings", lambda: settings)

    def override_session() -> Iterator[Session]:
        with Session(engine) as request_session:
            yield request_session

    app.dependency_overrides[get_session] = override_session
    try:
        with TestClient(app) as http:
            # 1. Seed and process all eight real synthetic fixture images through the API worker.
            seeded = http.post(f"/api/v1/batches/{batch_id}/demo")
            assert seeded.status_code == 202
            seeded_payload = seeded.json()
            assert seeded_payload["accepted"] == 8
            assert seeded_payload["replayed"] is False
            invoice_ids = {item["id"] for item in seeded_payload["invoices"]}

            session.expire_all()
            invoices = list(
                session.scalars(select(Invoice).where(Invoice.batch_id == batch_id))
            )
            assert len(invoices) == 8
            by_fixture = {invoice.fixture_id: invoice for invoice in invoices}
            assert len(by_fixture) == 8

            initial_attempts = list(
                session.scalars(
                    select(ProcessingAttempt)
                    .join(Invoice, Invoice.id == ProcessingAttempt.invoice_id)
                    .where(Invoice.batch_id == batch_id)
                )
            )
            assert len(initial_attempts) == 8
            assert all(
                attempt.status is ProcessingAttemptStatus.SUCCEEDED
                for attempt in initial_attempts
            )

            # Initial deterministic processing discovers the later duplicate in each pair.
            initial_r4 = list(
                session.scalars(
                    select(InvoiceFinding)
                    .join(Invoice, Invoice.id == InvoiceFinding.invoice_id)
                    .where(
                        Invoice.batch_id == batch_id,
                        InvoiceFinding.rule_id == "R4_POSSIBLE_DUPLICATE",
                        InvoiceFinding.status == FindingStatus.OPEN,
                    )
                )
            )
            assert len(initial_r4) == 2
            assert {
                session.get(Invoice, finding.invoice_id).fixture_id  # type: ignore[union-attr]
                for finding in initial_r4
            } == {"demo-002-duplicate", "demo-008-large-duplicate"}

            replay = http.post(f"/api/v1/batches/{batch_id}/demo")
            assert replay.status_code == 200
            assert replay.json()["replayed"] is True
            assert {item["id"] for item in replay.json()["invoices"]} == invoice_ids
            session.expire_all()
            assert session.scalar(
                select(func.count(ProcessingAttempt.id))
                .join(Invoice, Invoice.id == ProcessingAttempt.invoice_id)
                .where(Invoice.batch_id == batch_id)
            ) == 8

            # 2. Add a persisted R3 supporting record. The endpoint must supersede attempt 1,
            # queue attempt 2 and execute it after the CheckRecord transaction commits.
            large_invoice = by_fixture["demo-003-large-purchase"]
            support_image = Image.new("RGB", (600, 400), "white")
            support_draw = ImageDraw.Draw(support_image)
            support_draw.text((40, 40), "SYNTHETIC R3 CHECK RECORD", fill="black")
            support_draw.text((40, 100), "Backend integration test only", fill="black")
            support_buffer = BytesIO()
            support_image.save(support_buffer, format="PNG")
            support_image.close()

            check_response = http.post(
                f"/api/v1/invoices/{large_invoice.id}/check-records",
                data={"document_kind": "purchase_verification_record"},
                files={
                    "file": (
                        "synthetic-r3-support.png",
                        support_buffer.getvalue(),
                        "image/png",
                    )
                },
            )
            assert check_response.status_code == 201
            assert check_response.json()["document_kind"] == "purchase_verification_record"

            session.expire_all()
            large_invoice = session.get(Invoice, large_invoice.id)
            assert large_invoice is not None
            large_attempts = list(
                session.scalars(
                    select(ProcessingAttempt)
                    .where(ProcessingAttempt.invoice_id == large_invoice.id)
                    .order_by(ProcessingAttempt.attempt_number)
                )
            )
            assert [attempt.status for attempt in large_attempts] == [
                ProcessingAttemptStatus.SUPERSEDED,
                ProcessingAttemptStatus.SUCCEEDED,
            ]
            assert large_attempts[1].retry_of_id == large_attempts[0].id
            assert large_invoice.status is InvoiceStatus.READY
            assert session.scalar(
                select(func.count(CheckRecord.id)).where(
                    CheckRecord.invoice_id == large_invoice.id
                )
            ) == 1
            assert session.scalar(
                select(func.count(InvoiceFinding.id)).where(
                    InvoiceFinding.invoice_id == large_invoice.id,
                    InvoiceFinding.rule_id == "R3_CHECK_RECORD",
                    InvoiceFinding.status == FindingStatus.OPEN,
                )
            ) == 0

            # 3. Simulate a retryable provider failure on an existing demo invoice and use the
            # actual retry endpoint. The worker should succeed on the same source/page IDs.
            retry_invoice = by_fixture["demo-006-missing-buyer-name"]
            previous_retry = session.get(
                ProcessingAttempt, retry_invoice.current_attempt_id
            )
            assert previous_retry is not None
            assert previous_retry.status is ProcessingAttemptStatus.SUCCEEDED
            previous_retry.status = ProcessingAttemptStatus.FAILED
            previous_retry.error_code = "PROVIDER_UNAVAILABLE"
            previous_retry.finished_at = datetime.now(UTC)
            retry_invoice.status = InvoiceStatus.FAILED
            session.commit()

            retry_response = http.post(f"/api/v1/invoices/{retry_invoice.id}/retry")
            assert retry_response.status_code == 202
            assert retry_response.json()["id"] == str(retry_invoice.id)
            assert retry_response.json()["attempt_number"] == 2

            session.expire_all()
            retry_invoice = session.get(Invoice, retry_invoice.id)
            assert retry_invoice is not None
            retry_attempts = list(
                session.scalars(
                    select(ProcessingAttempt)
                    .where(ProcessingAttempt.invoice_id == retry_invoice.id)
                    .order_by(ProcessingAttempt.attempt_number)
                )
            )
            assert [attempt.status for attempt in retry_attempts] == [
                ProcessingAttemptStatus.SUPERSEDED,
                ProcessingAttemptStatus.SUCCEEDED,
            ]
            assert retry_attempts[1].retry_of_id == retry_attempts[0].id
            assert retry_invoice.status is InvoiceStatus.READY

            # 4. Persist a stale QUEUED attempt without scheduling any request BackgroundTask.
            # The already-running FastAPI lifespan dispatcher must discover and execute it.
            duplicate_invoice = by_fixture["demo-001-clean"]
            queued_attempt = processing.queue_invoice_reprocessing(session, duplicate_invoice)
            queued_attempt.queued_at = datetime.now(UTC) - timedelta(minutes=5)
            queued_attempt_id = queued_attempt.id
            duplicate_invoice_id = duplicate_invoice.id
            session.commit()

            deadline = time.monotonic() + 30
            while True:
                session.expire_all()
                dispatched_attempt = session.get(ProcessingAttempt, queued_attempt_id)
                assert dispatched_attempt is not None
                if dispatched_attempt.status in {
                    ProcessingAttemptStatus.SUCCEEDED,
                    ProcessingAttemptStatus.FAILED,
                }:
                    break
                if time.monotonic() >= deadline:
                    pytest.fail("lifespan dispatcher did not redispatch the stale QUEUED attempt")
                time.sleep(0.2)

            assert dispatched_attempt.status is ProcessingAttemptStatus.SUCCEEDED
            duplicate_invoice = session.get(Invoice, duplicate_invoice_id)
            assert duplicate_invoice is not None
            assert duplicate_invoice.status is InvoiceStatus.READY
            duplicate_attempts = list(
                session.scalars(
                    select(ProcessingAttempt)
                    .where(ProcessingAttempt.invoice_id == duplicate_invoice_id)
                    .order_by(ProcessingAttempt.attempt_number)
                )
            )
            assert [attempt.status for attempt in duplicate_attempts] == [
                ProcessingAttemptStatus.SUPERSEDED,
                ProcessingAttemptStatus.SUCCEEDED,
            ]

            # 5. The reprocessed first member of each duplicate pair now sees its retained
            # counterpart. Both sides of both pairs must have persisted evidence and findings.
            session.expire_all()
            final_invoices = list(
                session.scalars(select(Invoice).where(Invoice.batch_id == batch_id))
            )
            final_r4 = list(
                session.scalars(
                    select(InvoiceFinding)
                    .join(Invoice, Invoice.id == InvoiceFinding.invoice_id)
                    .where(
                        Invoice.batch_id == batch_id,
                        InvoiceFinding.rule_id == "R4_POSSIBLE_DUPLICATE",
                        InvoiceFinding.status == FindingStatus.OPEN,
                    )
                )
            )
            assert len(final_r4) == 4
            actual_pairs: dict[str, str] = {}
            for finding in final_r4:
                subject = session.get(Invoice, finding.invoice_id)
                assert subject is not None and subject.fixture_id is not None
                candidates = finding.evidence_json["candidates"]
                assert len(candidates) == 1
                candidate_invoice = session.get(
                    Invoice, uuid.UUID(candidates[0]["candidate_invoice_id"])
                )
                assert (
                    candidate_invoice is not None
                    and candidate_invoice.fixture_id is not None
                )
                actual_pairs[subject.fixture_id] = candidate_invoice.fixture_id
            assert actual_pairs == {
                "demo-001-clean": "demo-002-duplicate",
                "demo-002-duplicate": "demo-001-clean",
                "demo-003-large-purchase": "demo-008-large-duplicate",
                "demo-008-large-duplicate": "demo-003-large-purchase",
            }

            # 6. Recalculate VAT-at-risk independently from persisted Invoice/Findings rows
            # and compare it to the Batch rollup written by the processing workers.
            all_findings = list(
                session.scalars(
                    select(InvoiceFinding)
                    .join(Invoice, Invoice.id == InvoiceFinding.invoice_id)
                    .where(Invoice.batch_id == batch_id)
                )
            )
            findings_by_invoice: dict[uuid.UUID, list[FindingState]] = defaultdict(list)
            for finding in all_findings:
                findings_by_invoice[finding.invoice_id].append(
                    FindingState(
                        severity=str(finding.severity),
                        status=str(finding.status),
                    )
                )
            calculated = compute_vat_at_risk(
                RiskInvoice(
                    status=str(invoice.status),
                    input_vat_fils=invoice.input_vat_fils,
                    findings=tuple(findings_by_invoice[invoice.id]),
                )
                for invoice in final_invoices
                if invoice.deleted_at is None
            )
            final_batch = session.get(Batch, batch_id)
            assert final_batch is not None
            assert final_batch.status is BatchStatus.COMPLETED_WITH_REVIEW
            assert final_batch.vat_at_risk_fils == calculated.vat_at_risk_fils == 150_500
            assert (
                final_batch.vat_at_risk_unquantified_invoice_count
                == calculated.unquantified_invoice_count
                == 0
            )

            # All eight current attempts succeeded; three previous attempts were superseded
            # by CheckRecord reprocessing, retry, and lost-queue recovery respectively.
            all_attempts = list(
                session.scalars(
                    select(ProcessingAttempt)
                    .join(Invoice, Invoice.id == ProcessingAttempt.invoice_id)
                    .where(Invoice.batch_id == batch_id)
                )
            )
            assert len(final_invoices) == 8
            assert len(all_attempts) == 11
            assert sum(
                attempt.status is ProcessingAttemptStatus.SUCCEEDED
                for attempt in all_attempts
            ) == 8
            assert sum(
                attempt.status is ProcessingAttemptStatus.SUPERSEDED
                for attempt in all_attempts
            ) == 3
            for invoice in final_invoices:
                assert invoice.current_attempt_id is not None
                current_attempt = session.get(ProcessingAttempt, invoice.current_attempt_id)
                assert current_attempt is not None
                assert current_attempt.status is ProcessingAttemptStatus.SUCCEEDED

    finally:
        app.dependency_overrides.pop(get_session, None)
