"""PostgreSQL integration tests. Skipped when no PostgreSQL is reachable.

Each test runs in a throw-away schema so it never touches real data. CI provides PostgreSQL;
locally run `docker compose up -d db` from the repository root first.
"""

import time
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


def wait_for_attempts_to_finish(
    session: Session, attempt_ids: list[uuid.UUID], *, timeout_seconds: float = 60
) -> list[ProcessingAttempt]:
    """Wait for dispatcher-owned workers without assuming response-time completion."""
    from app.models.enums import ProcessingAttemptStatus

    expected_ids = set(attempt_ids)
    deadline = time.monotonic() + timeout_seconds
    terminal = {
        ProcessingAttemptStatus.SUCCEEDED,
        ProcessingAttemptStatus.FAILED,
        ProcessingAttemptStatus.SUPERSEDED,
    }
    while True:
        session.expire_all()
        attempts = list(
            session.scalars(
                select(ProcessingAttempt)
                .where(ProcessingAttempt.id.in_(expected_ids))
                .order_by(ProcessingAttempt.queued_at, ProcessingAttempt.id)
            )
        ) if expected_ids else []
        if len(attempts) == len(expected_ids) and all(
            attempt.status in terminal for attempt in attempts
        ):
            return attempts
        if time.monotonic() >= deadline:
            states = {str(attempt.id): attempt.status.value for attempt in attempts}
            raise AssertionError(
                f"Dispatcher did not finish queued attempts within {timeout_seconds}s: {states}"
            )
        time.sleep(0.05)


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
    from app.models.enums import ProcessingAttemptStatus

    invoice = make_invoice(session)
    attempt = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.SUCCEEDED,
    )
    session.add(attempt)
    session.flush()
    invoice.current_attempt_id = attempt.id
    for _ in range(2):
        session.add(
            InvoiceFinding(
                invoice_id=invoice.id, attempt_id=attempt.id,
                rule_id="R2_VAT_ARITHMETIC", severity=Severity.HIGH,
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


def test_report_versions_keep_one_current_and_one_note_per_supplier(session: Session) -> None:
    invoice = make_invoice(session)
    historical = ClientReport(
        batch_id=invoice.batch_id,
        language=ReportLanguage.EN,
        version=1,
        is_current=False,
        source_fingerprint="a" * 64,
        body="old",
        template_id="t",
    )
    report = ClientReport(
        batch_id=invoice.batch_id,
        language=ReportLanguage.EN,
        version=2,
        is_current=True,
        source_fingerprint="b" * 64,
        body="b",
        template_id="t",
    )
    session.add_all([historical, report])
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

    session.add(
        ClientReport(
            batch_id=invoice.batch_id,
            language=ReportLanguage.EN,
            version=2,
            is_current=False,
            source_fingerprint="c" * 64,
            body="duplicate version",
            template_id="t",
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()

    invoice = make_invoice(session)
    session.add(
        ClientReport(
            batch_id=invoice.batch_id,
            language=ReportLanguage.AR,
            version=1,
            is_current=True,
            source_fingerprint="d" * 64,
            body="b",
            template_id="t",
        )
    )
    session.flush()
    session.add(
        ClientReport(
            batch_id=invoice.batch_id,
            language=ReportLanguage.AR,
            version=2,
            is_current=True,
            source_fingerprint="e" * 64,
            body="second current",
            template_id="t",
        )
    )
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
    from datetime import UTC, datetime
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

            stored_invoice = session.get(Invoice, uuid.UUID(invoice_id))
            assert stored_invoice is not None
            stored_invoice.deleted_at = datetime.now(UTC)
            session.commit()
            deleted_page = http.get(f"/api/v1/invoices/{invoice_id}/pages/0")
            assert deleted_page.status_code == 404
            assert deleted_page.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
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
        assert (
            session.scalar(
                select(func.count(CheckRecord.id)).where(CheckRecord.invoice_id == invoice_id)
            )
            == 0
        )
        assert not [path for path in tmp_path.iterdir() if path.name != ".staging"]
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


def test_dispatcher_recovery_sweep_marks_only_current_attempt_retryable(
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
        lambda: SimpleNamespace(
            processing_stale_after_seconds=60,
            processing_queue_grace_seconds=30,
        ),
    )

    queued = processing.recover_and_find_stale_attempts()

    session.expire_all()
    assert queued == []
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
            wait_for_attempts_to_finish(session, [uuid.UUID(payload["attempt_id"])])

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
            seeded_attempt_ids = list(
                session.scalars(
                    select(ProcessingAttempt.id)
                    .join(Invoice, Invoice.id == ProcessingAttempt.invoice_id)
                    .where(Invoice.batch_id == batch_id)
                )
            )
            wait_for_attempts_to_finish(session, seeded_attempt_ids)

            session.expire_all()
            assert (
                session.scalar(select(func.count(Invoice.id)).where(Invoice.batch_id == batch_id))
                == 8
            )
            assert (
                session.scalar(
                    select(func.count(ProcessingAttempt.id))
                    .join(Invoice, Invoice.id == ProcessingAttempt.invoice_id)
                    .where(Invoice.batch_id == batch_id)
                )
                == 8
            )
            attempts = list(
                session.scalars(
                    select(ProcessingAttempt)
                    .join(Invoice, Invoice.id == ProcessingAttempt.invoice_id)
                    .where(Invoice.batch_id == batch_id)
                )
            )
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
            assert (
                session.scalar(
                    select(func.count(ProcessingAttempt.id))
                    .join(Invoice, Invoice.id == ProcessingAttempt.invoice_id)
                    .where(Invoice.batch_id == batch_id)
                )
                == 8
            )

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

    second_old_invoice = make_invoice(session)
    second_old_attempt = ProcessingAttempt(
        invoice_id=second_old_invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.QUEUED,
        queued_at=now - timedelta(minutes=1),
    )
    session.add(second_old_attempt)
    session.flush()
    second_old_invoice.current_attempt_id = second_old_attempt.id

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
    assert found == [
        (old_invoice.id, old_attempt.id),
        (second_old_invoice.id, second_old_attempt.id),
    ]
    # The dispatcher can fetch only as much work as there are free execution slots.
    assert processing.find_stale_queued_attempts(now=now, limit=1) == found[:1]
    assert processing.find_stale_queued_attempts(now=now, limit=0) == []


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
            initial_attempt_ids = list(
                session.scalars(
                    select(ProcessingAttempt.id)
                    .join(Invoice, Invoice.id == ProcessingAttempt.invoice_id)
                    .where(Invoice.batch_id == batch_id)
                )
            )
            wait_for_attempts_to_finish(session, initial_attempt_ids)
            session.expire_all()
            invoices = list(session.scalars(select(Invoice).where(Invoice.batch_id == batch_id)))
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
                attempt.status is ProcessingAttemptStatus.SUCCEEDED for attempt in initial_attempts
            )
            assert (
                session.scalar(
                    select(func.count(AgentRun.id))
                    .join(Invoice, Invoice.id == AgentRun.invoice_id)
                    .where(Invoice.batch_id == batch_id)
                )
                == 0
            )

            # Concurrent workers can finish either member first. R4 must flag exactly one
            # member of each identical pair on the initial pass, with evidence pointing to
            # its counterpart, regardless of worker completion order.
            duplicate_pairs = (
                ("demo-001-clean", "demo-002-duplicate"),
                ("demo-003-large-purchase", "demo-008-large-duplicate"),
            )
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
            initial_r4_fixture_ids: set[str] = set()
            for finding in initial_r4:
                subject = session.get(Invoice, finding.invoice_id)
                assert subject is not None and subject.fixture_id is not None
                candidates = finding.evidence_json["candidates"]
                assert len(candidates) == 1
                candidate = session.get(Invoice, uuid.UUID(candidates[0]["candidate_invoice_id"]))
                assert candidate is not None and candidate.fixture_id is not None
                assert any(
                    {subject.fixture_id, candidate.fixture_id} == set(pair)
                    for pair in duplicate_pairs
                )
                initial_r4_fixture_ids.add(subject.fixture_id)

            assert len(initial_r4_fixture_ids) == 2
            assert all(
                len(initial_r4_fixture_ids.intersection(pair)) == 1
                for pair in duplicate_pairs
            )

            replay = http.post(f"/api/v1/batches/{batch_id}/demo")
            assert replay.status_code == 200
            assert replay.json()["replayed"] is True
            assert {item["id"] for item in replay.json()["invoices"]} == invoice_ids
            session.expire_all()
            assert (
                session.scalar(
                    select(func.count(ProcessingAttempt.id))
                    .join(Invoice, Invoice.id == ProcessingAttempt.invoice_id)
                    .where(Invoice.batch_id == batch_id)
                )
                == 8
            )

            # 2. Add a persisted R3 supporting record to the unflagged member of the large
            # duplicate pair. Whichever member finished first, this reprocessing should now
            # discover its counterpart and leave both invoices with R4 evidence.
            large_pair = duplicate_pairs[1]
            large_fixture_id = next(
                fixture_id for fixture_id in large_pair
                if fixture_id not in initial_r4_fixture_ids
            )
            large_invoice = by_fixture[large_fixture_id]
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
            assert large_invoice is not None and large_invoice.current_attempt_id is not None
            wait_for_attempts_to_finish(session, [large_invoice.current_attempt_id])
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
            assert (
                session.scalar(
                    select(func.count(CheckRecord.id)).where(
                        CheckRecord.invoice_id == large_invoice.id
                    )
                )
                == 1
            )
            assert (
                session.scalar(
                    select(func.count(InvoiceFinding.id)).where(
                        InvoiceFinding.invoice_id == large_invoice.id,
                        InvoiceFinding.attempt_id == large_attempts[1].id,
                        InvoiceFinding.rule_id == "R3_CHECK_RECORD",
                        InvoiceFinding.status == FindingStatus.OPEN,
                    )
                )
                == 0
            )
            assert (
                session.scalar(
                    select(func.count(InvoiceFinding.id)).where(
                        InvoiceFinding.invoice_id == large_invoice.id,
                        InvoiceFinding.attempt_id == large_attempts[0].id,
                        InvoiceFinding.rule_id == "R3_CHECK_RECORD",
                        InvoiceFinding.status == FindingStatus.OPEN,
                    )
                )
                == 1
            )

            # 3. Simulate a retryable provider failure on an existing demo invoice and use the
            # actual retry endpoint. The worker should succeed on the same source/page IDs.
            retry_invoice = by_fixture["demo-006-missing-buyer-name"]
            previous_retry = session.get(ProcessingAttempt, retry_invoice.current_attempt_id)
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
            wait_for_attempts_to_finish(
                session, [uuid.UUID(retry_response.json()["attempt_id"])]
            )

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

            # 4. Persist a stale QUEUED attempt for the unflagged member of the small duplicate
            # pair. The lifespan dispatcher must rediscover it, and the rerun must record the
            # reciprocal R4 relationship.
            small_pair = duplicate_pairs[0]
            small_fixture_id = next(
                fixture_id for fixture_id in small_pair
                if fixture_id not in initial_r4_fixture_ids
            )
            duplicate_invoice = by_fixture[small_fixture_id]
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

            # 5. Each pair now has both sides processed after its counterpart was retained:
            # one initial finding plus one reciprocal finding from the targeted reprocessing.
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
                assert candidate_invoice is not None and candidate_invoice.fixture_id is not None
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
            assert (
                sum(attempt.status is ProcessingAttemptStatus.SUCCEEDED for attempt in all_attempts)
                == 8
            )
            assert (
                sum(
                    attempt.status is ProcessingAttemptStatus.SUPERSEDED for attempt in all_attempts
                )
                == 3
            )
            for invoice in final_invoices:
                assert invoice.current_attempt_id is not None
                current_attempt = session.get(ProcessingAttempt, invoice.current_attempt_id)
                assert current_attempt is not None
                assert current_attempt.status is ProcessingAttemptStatus.SUCCEEDED

    finally:
        app.dependency_overrides.pop(get_session, None)


def test_i06_clients_and_batches_api_contract(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise the client selector, batch creation and persisted batch summary DTOs."""
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app.db.session import get_session
    from app.main import app
    from app.models.enums import BatchStatus, InvoiceStatus, ProcessingAttemptStatus
    from app.services import processing

    engine = session.get_bind()
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(processing, "get_sessionmaker", lambda: maker)

    def override_session() -> Iterator[Session]:
        with Session(engine) as request_session:
            yield request_session

    app.dependency_overrides[get_session] = override_session
    try:
        with TestClient(app) as http:
            created = http.post(
                "/api/v1/clients",
                json={
                    "display_name": "  Example Trading LLC  ",
                    "contact_name": "  Finance Manager  ",
                    "contact_whatsapp": "  +971500000000  ",
                    "contact_email": "  finance@example.invalid  ",
                },
            )
            assert created.status_code == 201
            client_payload = created.json()
            assert client_payload["display_name"] == "Example Trading LLC"
            assert client_payload["contact_name"] == "Finance Manager"
            assert client_payload["contact_whatsapp"] == "+971500000000"
            assert client_payload["contact_email"] == "finance@example.invalid"

            listed = http.get("/api/v1/clients")
            assert listed.status_code == 200
            assert isinstance(listed.json(), list)
            assert [row["id"] for row in listed.json()] == [client_payload["id"]]

            invalid = http.post("/api/v1/clients", json={"display_name": "   "})
            assert invalid.status_code == 422
            assert invalid.json()["error"]["code"] == "REQUEST_VALIDATION_FAILED"
            assert invalid.json()["error"]["request_id"]

            missing_client = http.post("/api/v1/batches", json={"client_id": str(uuid.uuid4())})
            assert missing_client.status_code == 404
            assert missing_client.json()["error"]["code"] == "RESOURCE_NOT_FOUND"

            created_batch = http.post("/api/v1/batches", json={"client_id": client_payload["id"]})
            assert created_batch.status_code == 201
            batch_id = uuid.UUID(created_batch.json()["id"])

            empty = http.get(f"/api/v1/batches/{batch_id}")
            assert empty.status_code == 200
            assert empty.json() == {
                "id": str(batch_id),
                "client_id": client_payload["id"],
                "status": "CREATED",
                "currency": "AED",
                "progress": {"total": 0, "ready": 0, "manual_review": 0, "failed": 0},
                "vat_at_risk_fils": 0,
                "vat_at_risk_unquantified_invoice_count": 0,
                "invoices": [],
            }

            batch = session.get(Batch, batch_id)
            assert batch is not None
            batch.status = BatchStatus.COMPLETED_WITH_REVIEW
            batch.vat_at_risk_fils = 125_000
            batch.vat_at_risk_unquantified_invoice_count = 0
            ready = Invoice(
                batch_id=batch_id,
                status=InvoiceStatus.READY,
                risk_level=Severity.HIGH,
                invoice_number="INV-READY",
                input_vat_fils=125_000,
            )
            manual = Invoice(
                batch_id=batch_id,
                status=InvoiceStatus.NEEDS_MANUAL_REVIEW,
                risk_level=Severity.MEDIUM,
                invoice_number="INV-REVIEW",
            )
            failed = Invoice(
                batch_id=batch_id,
                status=InvoiceStatus.FAILED,
                invoice_number="INV-FAILED",
            )
            session.add_all([ready, manual, failed])
            session.flush()
            failed_attempt = ProcessingAttempt(
                invoice_id=failed.id,
                attempt_number=1,
                status=ProcessingAttemptStatus.FAILED,
                error_code="PROVIDER_UNAVAILABLE",
            )
            session.add(failed_attempt)
            session.flush()
            failed.current_attempt_id = failed_attempt.id
            session.commit()

            detail = http.get(f"/api/v1/batches/{batch_id}")
            assert detail.status_code == 200
            payload = detail.json()
            assert payload["client_id"] == client_payload["id"]
            assert payload["status"] == "COMPLETED_WITH_REVIEW"
            assert payload["progress"] == {
                "total": 3,
                "ready": 1,
                "manual_review": 1,
                "failed": 1,
            }
            assert payload["vat_at_risk_fils"] == 125_000
            assert payload["vat_at_risk_unquantified_invoice_count"] == 0
            by_number = {item["invoice_number"]: item for item in payload["invoices"]}
            assert by_number["INV-READY"]["risk_level"] == "HIGH"
            assert by_number["INV-READY"]["input_vat_fils"] == 125_000
            assert by_number["INV-READY"]["retryable"] is False
            assert by_number["INV-REVIEW"]["risk_level"] is None
            assert by_number["INV-REVIEW"]["retryable"] is False
            assert by_number["INV-FAILED"]["risk_level"] is None
            assert by_number["INV-FAILED"]["retryable"] is True

            missing_batch = http.get(f"/api/v1/batches/{uuid.uuid4()}")
            assert missing_batch.status_code == 404
            assert missing_batch.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_i06_invoice_detail_contract(session: Session) -> None:
    """Expose candidate data, valid boxes and verified Saqr only; omit internals."""
    from fastapi.testclient import TestClient

    from app.db.session import get_session
    from app.main import app
    from app.models.agent_run import AgentRun
    from app.models.enums import AgentRunStatus, InvoiceStatus, ProcessingAttemptStatus

    client_row = Client(display_name="Invoice detail client")
    batch = Batch(client=client_row)
    invoice = Invoice(
        batch=batch,
        status=InvoiceStatus.NEEDS_MANUAL_REVIEW,
        invoice_number="INV-DETAIL-01",
        extracted_data_json={
            "candidate": {
                "invoice_number": "INV-DETAIL-01",
                "supplier": {"name": "Example Trading", "trn": None},
                "buyer": {"name": "Buyer LLC", "trn": None},
                "total_vat_fils": 12500,
            },
            "processing": {"provider": "must-not-be-exposed", "prompt_version": "internal"},
        },
    )
    session.add_all([client_row, batch, invoice])
    session.flush()
    session.add(
        InvoicePage(
            invoice_id=invoice.id,
            page_index=0,
            width_px=1200,
            height_px=1600,
            file_key="private-internal-file-key",
            mime_type="image/png",
        )
    )
    finding = InvoiceFinding(
        invoice_id=invoice.id,
        rule_id="R1_REQUIRED_DETAILS",
        severity=Severity.HIGH,
        status=FindingStatus.OPEN,
        field_key="supplier.trn",
        message="Supplier TRN requires review.",
        message_template_id="r1.tax_identifier_extraction_gap",
        boxes_json=[
            {
                "field_key": "supplier.trn",
                "page": 0,
                "x": 0.1,
                "y": 0.2,
                "width": 0.25,
                "height": 0.04,
                "confidence": 0.96,
            },
            {
                "field_key": "buyer.trn",
                "page": 0,
                "x": 0.1,
                "y": 0.2,
                "width": 0.25,
                "height": 0.04,
                "confidence": 0.96,
            },
            {
                "field_key": "supplier.trn",
                "page": 2,
                "x": 0.1,
                "y": 0.2,
                "width": 0.25,
                "height": 0.04,
                "confidence": 0.96,
            },
            {
                "field_key": "supplier.trn",
                "page": 0,
                "x": 0.9,
                "y": 0.2,
                "width": 0.25,
                "height": 0.04,
                "confidence": 0.96,
            },
        ],
        evidence_json={
            "field_key": "supplier.trn",
            "field_state": "extraction_gap",
            "provider_trace": "must-not-be-exposed",
        },
        source_ref="ruleset:r1-required-fields",
        ruleset_version="test-rules-v1",
    )
    initial_attempt = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.SUCCEEDED,
    )
    session.add(initial_attempt)
    session.flush()
    invoice.current_attempt_id = initial_attempt.id
    assert invoice.extracted_data_json is not None
    stored_extraction = dict(invoice.extracted_data_json)
    stored_processing = dict(stored_extraction["processing"])
    stored_processing.update({
        "attempt_id": str(initial_attempt.id),
        "source_evidence": {
            "policy_version": "r2-source-gate-v1",
            "first_pass": {
                "policy_version": "r2-source-gate-v1",
                "r2_ready": False,
                "table_status": "low_confidence",
                "fields": [
                    {
                        "field_key": "invoice_number",
                        "status": "corroborated",
                        "confidence_pct": 96.0,
                        "explicit_aed": False,
                        "box": {
                            "field_key": "invoice_number", "page": 0, "x": 0.1,
                            "y": 0.1, "width": 0.2, "height": 0.03,
                            "confidence": 0.96,
                        },
                    },
                    {
                        "field_key": "supplier.trn", "status": "not_observed",
                        "confidence_pct": None, "explicit_aed": False, "box": None,
                    },
                ],
            },
            "final_pass": {
                "policy_version": "r2-source-gate-v1",
                "r2_ready": False,
                "table_status": "corroborated",
                "fields": [
                    {
                        "field_key": "invoice_number",
                        "status": "corroborated",
                        "confidence_pct": 96.0,
                        "explicit_aed": False,
                        "box": {
                            "field_key": "invoice_number", "page": 0, "x": 0.1,
                            "y": 0.1, "width": 0.2, "height": 0.03,
                            "confidence": 0.96,
                        },
                    },
                    {
                        "field_key": "supplier.trn", "status": "not_observed",
                        "confidence_pct": None, "explicit_aed": False, "box": None,
                    },
                ],
            },
            "ocr_error": None,
            "admitted_model_calls": 2,
            "retry_outcome": "completed",
        },
        "raw_ocr_text": "PRIVATE OCR TRANSCRIPT MUST NOT BE RETURNED",
    })
    stored_extraction["processing"] = stored_processing
    invoice.extracted_data_json = stored_extraction
    finding.attempt_id = initial_attempt.id
    session.add(finding)
    session.flush()

    unverified_run = AgentRun(
        invoice_id=invoice.id,
        finding_id=finding.id,
        attempt_id=initial_attempt.id,
        status=AgentRunStatus.FALLBACK,
        saqr_mood="alarmed",
        saqr_line="Unverified line must never be returned.",
        line_verified=False,
    )
    session.add(unverified_run)
    session.commit()

    engine = session.get_bind()

    def override_session() -> Iterator[Session]:
        with Session(engine) as request_session:
            yield request_session

    app.dependency_overrides[get_session] = override_session
    try:
        with TestClient(app) as http:
            response = http.get(f"/api/v1/invoices/{invoice.id}")
            assert response.status_code == 200
            payload = response.json()
            assert payload["id"] == str(invoice.id)
            assert payload["batch_id"] == str(batch.id)
            assert payload["invoice_number"] == "INV-DETAIL-01"
            assert payload["status"] == "NEEDS_MANUAL_REVIEW"
            assert payload["extraction"]["invoice_number"] == "INV-DETAIL-01"
            assert "processing" not in payload["extraction"]
            assert payload["pages"] == [
                {
                    "page_index": 0,
                    "width_px": 1200,
                    "height_px": 1600,
                    "mime_type": "image/png",
                }
            ]
            assert "file_key" not in payload["pages"][0]
            assert "private-internal-file-key" not in response.text
            assert payload["saqr"] is None
            source_evidence = payload["source_evidence"]
            assert source_evidence["policy_version"] == "r2-source-gate-v1"
            assert source_evidence["first_pass"]["table_status"] == "low_confidence"
            assert source_evidence["final_pass"]["table_status"] == "corroborated"
            source_fields = {
                item["field_key"]: item for item in source_evidence["final_pass"]["fields"]
            }
            assert source_fields["invoice_number"]["status"] == "corroborated"
            assert source_fields["invoice_number"]["confidence_pct"] == 96.0
            assert source_fields["invoice_number"]["box"]["confidence"] == 0.96
            assert source_fields["supplier.trn"]["status"] == "not_observed"
            assert source_fields["supplier.trn"]["box"] is None
            assert source_evidence["retry_outcome"] == "completed"
            assert source_evidence["admitted_model_calls"] == 2
            assert "raw_ocr_text" not in response.text
            assert "PRIVATE OCR TRANSCRIPT" not in response.text
            assert "provider_trace" not in response.text
            assert "prompt_version" not in response.text

            finding_payload = payload["findings"][0]
            assert finding_payload["id"] == str(finding.id)
            assert finding_payload["severity"] == "HIGH"
            assert finding_payload["status"] == "OPEN"
            assert finding_payload["boxes"] == [
                {
                    "field_key": "supplier.trn",
                    "page": 0,
                    "x": 0.1,
                    "y": 0.2,
                    "width": 0.25,
                    "height": 0.04,
                    "confidence": 0.96,
                }
            ]
            assert finding_payload["evidence"] == [
                {"label": "Field", "value": "supplier.trn"},
                {"label": "Extraction state", "value": "extraction_gap"},
            ]
            assert "must-not-be-exposed" not in response.text

            # An unverified newest run must not expose its line even when mood and text exist.
            run = session.get(AgentRun, unverified_run.id)
            assert run is not None
            run.status = AgentRunStatus.SUCCEEDED
            run.saqr_mood = "suspicious"
            run.saqr_line = "Review the invoice evidence."
            run.line_verified = True
            session.commit()

            # A verified line without a finding association must never be exposed.
            unlinked_run = AgentRun(
                invoice_id=invoice.id,
                attempt_id=initial_attempt.id,
                status=AgentRunStatus.SUCCEEDED,
                saqr_mood="alarmed",
                saqr_line="Unlinked line must never be returned.",
                line_verified=True,
            )
            session.add(unlinked_run)
            session.commit()

            verified = http.get(f"/api/v1/invoices/{invoice.id}")
            assert verified.status_code == 200
            assert verified.json()["saqr"] == {
                "mood": "suspicious",
                "line": "Review the invoice evidence.",
                "line_verified": True,
                "finding_id": str(finding.id),
            }
            assert "Unlinked line must never be returned." not in verified.text

            # A new attempt supersedes the old one; its verified line must disappear.
            old_attempt = session.get(ProcessingAttempt, initial_attempt.id)
            assert old_attempt is not None
            old_attempt.status = ProcessingAttemptStatus.SUPERSEDED

            replacement_attempt = ProcessingAttempt(
                invoice_id=invoice.id,
                attempt_number=2,
                status=ProcessingAttemptStatus.QUEUED,
            )
            session.add(replacement_attempt)
            session.flush()

            invoice_row = session.get(Invoice, invoice.id)
            assert invoice_row is not None
            invoice_row.current_attempt_id = replacement_attempt.id
            invoice_row.status = InvoiceStatus.EXTRACTING
            session.commit()

            retried = http.get(f"/api/v1/invoices/{invoice.id}")
            assert retried.status_code == 200
            assert retried.json()["saqr"] is None
            assert retried.json()["source_evidence"] is None

            missing = http.get(f"/api/v1/invoices/{uuid.uuid4()}")
            assert missing.status_code == 404
            assert missing.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_i06_reports_and_events_api_contract(session: Session) -> None:
    from fastapi import Response

    from app.api.v1.reports import (
        generate_client_report,
        get_client_report,
        record_report_event,
    )
    from app.core.errors import ApiError
    from app.models.enums import (
        BatchStatus,
        InvoiceStatus,
        ProcessingAttemptStatus,
        ReportEventType,
    )
    from app.schemas.client_report import ReportEventCreate, ReportGenerateRequest, ReportLocale

    invoice = make_invoice(
        session,
        extracted_data_json={
            "candidate": {"supplier": {"name": "Source Display Name"}},
        },
    )
    invoice.status = InvoiceStatus.READY
    invoice.risk_level = Severity.HIGH
    invoice.batch.status = BatchStatus.COMPLETED_WITH_REVIEW
    batch_id = invoice.batch_id
    client_id = invoice.batch.client_id
    attempt = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.SUCCEEDED,
    )
    session.add(attempt)
    session.flush()
    invoice.current_attempt_id = attempt.id
    session.add_all(
        [
            InvoiceFinding(
                invoice_id=invoice.id,
                attempt_id=attempt.id,
                rule_id="R1_REQUIRED_DETAILS",
                severity=Severity.HIGH,
                field_key="supplier.trn",
                message="review",
                message_template_id="r1.required_detail_extraction_gap",
                boxes_json=[],
                evidence_json={"field_key": "supplier.trn"},
                source_ref="fixture",
                ruleset_version="fixture-v1",
            ),
            InvoiceFinding(
                invoice_id=invoice.id,
                attempt_id=attempt.id,
                rule_id="R2_VAT_ARITHMETIC",
                severity=Severity.MEDIUM,
                status=FindingStatus.ACCEPTED,
                field_key="totals.total_vat_fils",
                message="accepted",
                message_template_id="r2.vat_total_mismatch",
                boxes_json=[],
                evidence_json={"extracted_fils": 100},
                source_ref="fixture",
                ruleset_version="fixture-v1",
            ),
            InvoiceFinding(
                invoice_id=invoice.id,
                attempt_id=attempt.id,
                rule_id="R4_POSSIBLE_DUPLICATE",
                severity=Severity.MEDIUM,
                field_key="invoice_number",
                message="duplicate candidate",
                message_template_id="r4.possible_duplicate",
                boxes_json=[],
                evidence_json={"candidates": [{"candidate_invoice_id": str(uuid.uuid4())}]},
                source_ref="fixture",
                ruleset_version="fixture-v1",
            ),
            InvoiceFinding(
                invoice_id=invoice.id,
                rule_id="R1_REQUIRED_DETAILS",
                severity=Severity.HIGH,
                field_key="legacy.unattributed",
                message="legacy finding without attempt provenance",
                message_template_id="r1.required_detail_extraction_gap",
                boxes_json=[],
                evidence_json={},
                source_ref="legacy-fixture",
                ruleset_version="legacy-v1",
            ),
        ]
    )
    session.add_all(
        [
            Invoice(batch_id=batch_id, status=InvoiceStatus.NEEDS_MANUAL_REVIEW),
            Invoice(batch_id=batch_id, status=InvoiceStatus.FAILED),
        ]
    )
    session.commit()

    generated = generate_client_report(
        batch_id, ReportGenerateRequest(language=ReportLocale.EN), session
    )
    assert generated.client_id == client_id
    assert generated.batch_id == batch_id
    assert generated.language is ReportLocale.EN
    assert generated.is_demo is False
    assert generated.status is ReportStatus.DRAFT
    assert generated.version == 1 and generated.is_current is True
    assert len(generated.source_fingerprint) == 64
    assert "Ready invoices included: 1" in generated.body
    assert "Open findings on ready invoices: 2" in generated.body
    assert "Accepted findings excluded: 1" in generated.body
    assert "Potential duplicate findings excluded from supplier follow-up: 1" in generated.body
    assert "Findings without attempt provenance excluded: 1" in generated.body
    assert "Manual-review invoices excluded: 1" in generated.body
    assert "Failed invoices excluded: 1" in generated.body
    # Provisional report-treatment values and findings alone never create forward-ready notes.
    assert generated.supplier_notes == []

    invoice.status = InvoiceStatus.EXTRACTING
    invoice.batch.status = BatchStatus.PROCESSING
    invoice.batch.completed_at = None
    session.commit()

    with pytest.raises(ApiError) as get_during_retry:
        get_client_report(
            batch_id=batch_id,
            language=ReportLocale.EN,
            session=session,
        )
    assert get_during_retry.value.code == "REPORT_NOT_ELIGIBLE"
    assert get_during_retry.value.status_code == 409
    session.rollback()

    with pytest.raises(ApiError) as generate_during_retry:
        generate_client_report(
            batch_id,
            ReportGenerateRequest(language=ReportLocale.EN),
            session,
        )
    assert generate_during_retry.value.code == "REPORT_NOT_ELIGIBLE"
    assert generate_during_retry.value.status_code == 409

    invoice.status = InvoiceStatus.READY
    invoice.batch.status = BatchStatus.COMPLETED_WITH_REVIEW
    session.commit()

    session.add(
        SupplierNote(
            client_report_id=generated.id,
            supplier_key="name:unverified supplier",
            finding_ids=[uuid.uuid4()],
            body="Unverified supplier instruction",
            template_id="legacy-unverified",
        )
    )
    session.commit()

    repeated = generate_client_report(
        batch_id, ReportGenerateRequest(language=ReportLocale.EN), session
    )
    assert repeated.id == generated.id
    assert repeated.supplier_notes == []
    fetched = get_client_report(batch_id=batch_id, language=ReportLocale.EN, session=session)
    assert fetched.id == generated.id
    assert fetched.client_id == client_id
    assert fetched.source_fingerprint == generated.source_fingerprint
    assert fetched.supplier_notes == []
    session.rollback()

    opened_response = Response()
    opened = record_report_event(
        generated.id,
        ReportEventCreate(event_type="OPENED"),
        opened_response,
        session,
        "open-1",
    )
    assert opened_response.status_code == 201
    assert opened.event_type is ReportEventType.OPENED
    assert opened.status == "OPENED" and opened.replayed is False

    replay_response = Response()
    replayed = record_report_event(
        generated.id,
        ReportEventCreate(event_type="OPENED"),
        replay_response,
        session,
        "open-1",
    )
    assert replay_response.status_code == 200
    assert replayed.event_id == opened.event_id
    assert replayed.replayed is True

    with pytest.raises(ApiError) as reused_key:
        record_report_event(
            generated.id,
            ReportEventCreate(event_type="COPIED"),
            Response(),
            session,
            "open-1",
        )
    assert reused_key.value.code == "IDEMPOTENCY_KEY_REUSED"
    assert reused_key.value.status_code == 409

    copied = record_report_event(
        generated.id,
        ReportEventCreate(event_type="COPIED"),
        Response(),
        session,
        "copy-1",
    )
    assert copied.status == "COPIED" and copied.replayed is False

    later_open = record_report_event(
        generated.id,
        ReportEventCreate(event_type="OPENED"),
        Response(),
        session,
        "open-2",
    )
    assert later_open.event_type is ReportEventType.OPENED
    assert later_open.status == "COPIED"

    stored_report = session.get(ClientReport, generated.id)
    assert stored_report is not None
    stored_report.status = ReportStatus.OPENED
    session.commit()

    old_open_replay = record_report_event(
        generated.id,
        ReportEventCreate(event_type="OPENED"),
        Response(),
        session,
        "open-1",
    )
    assert old_open_replay.event_id == opened.event_id
    assert old_open_replay.status == "COPIED"
    assert old_open_replay.replayed is True

    refreshed_report = session.get(ClientReport, generated.id)
    assert refreshed_report is not None
    assert refreshed_report.status is ReportStatus.COPIED
    session.commit()

    arabic = generate_client_report(
        batch_id, ReportGenerateRequest(language=ReportLocale.AR), session
    )
    assert arabic.id != generated.id
    assert arabic.language is ReportLocale.AR
    assert arabic.version == 1 and arabic.is_current is True
    assert arabic.source_fingerprint == generated.source_fingerprint
    for fact in ("1", "2"):
        assert fact in arabic.body
    assert "الفواتير الجاهزة المشمولة: 1" in arabic.body
    assert "الملاحظات المفتوحة على الفواتير الجاهزة: 2" in arabic.body
    assert "الملاحظات المقبولة المستبعدة: 1" in arabic.body
    assert "ملاحظات التكرار المحتمل المستبعدة من متابعة الموردين: 1" in arabic.body
    assert "الملاحظات المستبعدة لعدم توفر محاولة المعالجة: 1" in arabic.body
    assert "فواتير المراجعة اليدوية المستبعدة: 1" in arabic.body
    assert "الفواتير التي تعذر إكمال معالجتها والمستبعدة: 1" in arabic.body
    # The same client-level key is reusable for another report because report_id is in scope.
    another_scope = record_report_event(
        arabic.id,
        ReportEventCreate(event_type="OPENED"),
        Response(),
        session,
        "open-1",
    )
    assert another_scope.status == "OPENED"

    from app.models.report import ReportStatusEvent

    replacement_attempt = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=2,
        status=ProcessingAttemptStatus.SUCCEEDED,
    )
    session.add(replacement_attempt)
    session.flush()
    invoice.current_attempt_id = replacement_attempt.id
    session.commit()

    with pytest.raises(ApiError) as stale_read:
        get_client_report(
            batch_id=batch_id,
            language=ReportLocale.EN,
            session=session,
        )
    assert stale_read.value.code == "REPORT_STALE"
    assert stale_read.value.status_code == 409
    session.rollback()

    next_version = generate_client_report(
        batch_id, ReportGenerateRequest(language=ReportLocale.EN), session
    )
    assert next_version.id != generated.id
    assert next_version.version == 2
    assert next_version.is_current is True
    assert next_version.source_fingerprint != generated.source_fingerprint
    assert next_version.status is ReportStatus.DRAFT
    assert "Open findings on ready invoices: 0" in next_version.body
    assert "Accepted findings excluded: 0" in next_version.body
    previous = session.get(ClientReport, generated.id)
    assert previous is not None
    assert previous.is_current is False
    assert previous.status is ReportStatus.COPIED
    assert (
        session.scalar(
            select(func.count(ReportStatusEvent.id)).where(
                ReportStatusEvent.client_report_id == generated.id
            )
        )
        == 3
    )
    session.commit()

    old_version_event = record_report_event(
        generated.id,
        ReportEventCreate(event_type="OPENED"),
        Response(),
        session,
        "open-after-v2",
    )
    assert old_version_event.status == "COPIED"
    current = get_client_report(
        batch_id=batch_id,
        language=ReportLocale.EN,
        session=session,
    )
    assert current.id == next_version.id and current.status is ReportStatus.DRAFT
    session.commit()
    repeated_version = generate_client_report(
        batch_id, ReportGenerateRequest(language=ReportLocale.EN), session
    )
    assert repeated_version.id == next_version.id
    assert repeated_version.version == 2


def test_i06_report_generation_rejects_ineligible_batch(session: Session) -> None:
    from app.api.v1.reports import generate_client_report
    from app.core.errors import ApiError
    from app.models.enums import BatchStatus, InvoiceStatus
    from app.schemas.client_report import ReportGenerateRequest, ReportLocale

    invoice = make_invoice(session)
    invoice.status = InvoiceStatus.UPLOADED
    invoice.batch.status = BatchStatus.PROCESSING
    batch_id = invoice.batch_id
    session.commit()

    with pytest.raises(ApiError) as rejected:
        generate_client_report(batch_id, ReportGenerateRequest(language=ReportLocale.EN), session)
    assert rejected.value.code == "REPORT_NOT_ELIGIBLE"
    assert rejected.value.status_code == 409


def test_i06_current_report_missing_has_distinct_not_found_code(session: Session) -> None:
    from app.api.v1.reports import get_client_report
    from app.core.errors import ApiError
    from app.models.enums import BatchStatus, InvoiceStatus, ProcessingAttemptStatus
    from app.schemas.client_report import ReportLocale

    invoice = make_invoice(session)
    invoice.status = InvoiceStatus.READY
    invoice.batch.status = BatchStatus.COMPLETED
    attempt = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.SUCCEEDED,
    )
    session.add(attempt)
    session.flush()
    invoice.current_attempt_id = attempt.id
    session.commit()

    with pytest.raises(ApiError) as missing:
        get_client_report(batch_id=invoice.batch_id, language=ReportLocale.EN, session=session)
    assert missing.value.code == "REPORT_NOT_FOUND"
    assert missing.value.status_code == 404


def test_checked_investigator_persistence_is_attempt_scoped_and_guarded(
    session: Session,
) -> None:
    import asyncio
    import json

    from app.agent.investigator import CheckedInvestigation, InvestigatorBudget, investigate_checked
    from app.agent.semantic_guard import manual_review
    from app.agent.state import RunEvent, RunSnapshot
    from app.agent.tools import ToolResult
    from app.integrations.execution_budget import ExecutionBudget, ExecutionLimits
    from app.integrations.llm_provider import LLMAdapter, LLMReply, TokenUsage
    from app.models.agent_run import AgentToolCall
    from app.models.enums import (
        AgentRunStatus,
        BatchStatus,
        InvoiceStatus,
        ProcessingAttemptStatus,
    )
    from app.schemas.agent import Fact, FindingContext, FindingScope
    from app.services.investigator_persistence import (
        current_investigation_targets,
        persist_checked_investigation,
    )

    invoice = make_invoice(session)
    batch_id = invoice.batch_id
    invoice.status = InvoiceStatus.READY
    invoice.batch.status = BatchStatus.COMPLETED
    attempt = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.SUCCEEDED,
    )
    session.add(attempt)
    session.flush()
    invoice.current_attempt_id = attempt.id
    vat_finding = InvoiceFinding(
        invoice_id=invoice.id,
        attempt_id=attempt.id,
        rule_id="R2_VAT_ARITHMETIC",
        severity=Severity.MEDIUM,
        field_key="totals.total_vat_fils",
        message="mismatch",
        message_template_id="r2.vat_total_mismatch",
        boxes_json=[],
        evidence_json={"extracted_fils": 24000, "recomputed_fils": 25000},
        source_ref="fixture",
        ruleset_version="fixture-v1",
    )
    fallback_finding = InvoiceFinding(
        invoice_id=invoice.id,
        attempt_id=attempt.id,
        rule_id="R1_REQUIRED_DETAILS",
        severity=Severity.HIGH,
        field_key="invoice_date",
        message="missing extraction",
        message_template_id="r1.required_detail_extraction_gap",
        boxes_json=[],
        evidence_json={"field_key": "invoice_date"},
        source_ref="fixture",
        ruleset_version="fixture-v1",
    )
    session.add_all([vat_finding, fallback_finding])
    session.commit()

    vat_scope = FindingScope(
        client_id=str(invoice.batch.client_id),
        batch_id=str(invoice.batch_id),
        invoice_id=str(invoice.id),
        finding_id=str(vat_finding.id),
        rule_id="R2_VAT_ARITHMETIC",
        ruleset_version="fixture-v1",
    )
    vat_context = FindingContext(
        scope=vat_scope,
        facts=(
            Fact(id="stated-fact", role="stated_vat", value=24000, scope=vat_scope, source="rule"),
            Fact(
                id="expected-fact", role="expected_vat", value=25000, scope=vat_scope, source="rule"
            ),
        ),
    )
    decision_text = json.dumps(
        {
            "kind": "recommendation",
            "tool": None,
            "action": "REQUEST_CORRECTED_INVOICE",
            "template_id": "vat_mismatch",
            "evidence": [
                {"role": "stated_vat", "fact_id": "stated-fact"},
                {"role": "expected_vat", "fact_id": "expected-fact"},
            ],
        }
    )

    tool_decision_text = json.dumps(
        {
            "kind": "tool",
            "tool": "supplier_lookup",
            "action": None,
            "template_id": None,
            "evidence": [],
        }
    )

    class FixtureModel:
        def __init__(self) -> None:
            self.calls = 0

        async def complete(self, _request: object) -> LLMReply:
            self.calls += 1
            text = tool_decision_text if self.calls == 1 else decision_text
            return LLMReply(text, TokenUsage(50, 10))

    class FixtureSource:
        async def supplier_lookup(self, context: FindingContext) -> ToolResult:
            return ToolResult(
                scope=context.scope,
                status="found",
                facts=(
                    Fact(
                        id="lookup-fact",
                        role="verified_supplier_name",
                        value="Example Supplier",
                        scope=context.scope,
                        source="supplier_lookup",
                    ),
                ),
            )

    async def run_checked() -> CheckedInvestigation:
        shared = ExecutionBudget(ExecutionLimits(3, 2, 1000, 400, 1, 5, 1), lambda _request: 100)
        model = FixtureModel()
        return await investigate_checked(
            run_id="fixture-run",
            context=vat_context,
            adapter=LLMAdapter("offline-fixture", "fixture-model", model, execution_budget=shared),
            source=FixtureSource(),
            budget=InvestigatorBudget(
                timeout_seconds=2,
                max_model_calls=2,
                max_tool_calls=1,
                max_output_tokens_per_call=200,
                max_total_output_tokens=400,
                max_context_bytes=8192,
                max_tool_result_bytes=1024,
                max_facts=16,
            ),
        )

    checked = asyncio.run(run_checked())
    assert checked.snapshot.status == "verified", checked.snapshot.model_dump_json()
    assert checked.recommendation.verified is True
    assert checked.recommendation.en and checked.recommendation.ar

    targets = current_investigation_targets(session, invoice_id=invoice.id, attempt_id=attempt.id)
    assert {item.scope.finding_id for item in targets} == {
        str(vat_finding.id),
        str(fallback_finding.id),
    }
    session.commit()
    with pytest.raises(ValueError, match="scope"):
        persist_checked_investigation(
            session,
            invoice_id=invoice.id,
            attempt_id=attempt.id,
            finding_id=vat_finding.id,
            context=vat_context.model_copy(
                update={"scope": vat_scope.model_copy(update={"client_id": "other-client"})}
            ),
            checked=checked,
        )
    session.rollback()

    from dataclasses import replace

    forged_text = CheckedInvestigation(
        snapshot=checked.snapshot,
        recommendation=replace(checked.recommendation, en="Unverified provider prose"),
    )
    with pytest.raises(ValueError, match="verification"):
        persist_checked_investigation(
            session,
            invoice_id=invoice.id,
            attempt_id=attempt.id,
            finding_id=vat_finding.id,
            context=vat_context,
            checked=forged_text,
        )
    session.rollback()

    persisted = persist_checked_investigation(
        session,
        invoice_id=invoice.id,
        attempt_id=attempt.id,
        finding_id=vat_finding.id,
        context=vat_context,
        checked=checked,
    )
    assert persisted is not None
    assert persisted.invoice_id == invoice.id
    assert persisted.finding_id == vat_finding.id
    assert persisted.attempt_id == attempt.id
    assert persisted.status is AgentRunStatus.SUCCEEDED
    assert persisted.recommendation_verified is True
    assert persisted.line_verified is False
    assert persisted.action == "REQUEST_CORRECTED_INVOICE"
    assert persisted.template_id == "vat_mismatch"
    assert persisted.guard_version == checked.recommendation.guard_version
    assert persisted.report_treatment == "supplier_note"
    assert persisted.recommendation_en == checked.recommendation.en
    assert persisted.recommendation_ar == checked.recommendation.ar
    assert persisted.action == checked.recommendation.action
    assert persisted.template_id == checked.recommendation.template_id
    assert persisted.fact_refs_json == [
        {"fact_id": "stated-fact", "role": "stated_vat"},
        {"fact_id": "expected-fact", "role": "expected_vat"},
    ]
    assert persisted.provider == "offline-fixture"
    assert persisted.model == "fixture-model"
    assert persisted.explanation is None
    session.commit()

    tool_calls = list(
        session.scalars(select(AgentToolCall).where(AgentToolCall.agent_run_id == persisted.id))
    )
    assert len(tool_calls) == 1
    assert tool_calls[0].sequence == 1
    assert tool_calls[0].tool_name == "supplier_lookup"
    assert tool_calls[0].status == "found"
    assert tool_calls[0].arguments_json == {}
    assert tool_calls[0].result_json == {
        "outcome": "found",
        "fact_ids": ["lookup-fact"],
    }
    safe_trace = json.dumps([call.result_json for call in tool_calls])
    assert "Example Supplier" not in safe_trace
    assert "private" not in safe_trace.lower()
    repeated = persist_checked_investigation(
        session,
        invoice_id=invoice.id,
        attempt_id=attempt.id,
        finding_id=vat_finding.id,
        context=vat_context,
        checked=checked,
    )
    assert repeated is not None and repeated.id == persisted.id
    session.commit()

    fallback_scope = FindingScope(
        client_id=str(invoice.batch.client_id),
        batch_id=str(invoice.batch_id),
        invoice_id=str(invoice.id),
        finding_id=str(fallback_finding.id),
        rule_id="R1_REQUIRED_DETAILS",
        ruleset_version="fixture-v1",
    )
    fallback_context = FindingContext(
        scope=fallback_scope,
        facts=(
            Fact(
                id="missing-field-fact",
                role="missing_field",
                value="invoice_date",
                scope=fallback_scope,
                source="rule",
            ),
        ),
    )
    fallback = CheckedInvestigation(
        RunSnapshot(
            run_id="fallback-run",
            scope=fallback_scope,
            events=(
                RunEvent(sequence=1, kind="started"),
                RunEvent(sequence=2, kind="fallback", outcome="manual_review"),
            ),
        ),
        manual_review(),
    )
    fallback_run = persist_checked_investigation(
        session,
        invoice_id=invoice.id,
        attempt_id=attempt.id,
        finding_id=fallback_finding.id,
        context=fallback_context,
        checked=fallback,
    )
    assert fallback_run is not None
    assert fallback_run.status is AgentRunStatus.FALLBACK
    assert fallback_run.recommendation_verified is False
    assert fallback_run.line_verified is False
    session.commit()

    missing_attempt = persist_checked_investigation(
        session,
        invoice_id=invoice.id,
        attempt_id=uuid.uuid4(),
        finding_id=vat_finding.id,
        context=vat_context,
        checked=checked,
    )
    assert missing_attempt is None
    session.rollback()

    replacement = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=2,
        status=ProcessingAttemptStatus.SUCCEEDED,
    )
    attempt.status = ProcessingAttemptStatus.SUPERSEDED
    session.add(replacement)
    session.flush()
    invoice.current_attempt_id = replacement.id
    replacement_finding = InvoiceFinding(
        invoice_id=invoice.id,
        attempt_id=replacement.id,
        rule_id=vat_finding.rule_id,
        severity=Severity.MEDIUM,
        field_key=vat_finding.field_key,
        message="current attempt finding",
        message_template_id=vat_finding.message_template_id,
        boxes_json=[],
        evidence_json={"extracted_fils": 24000, "recomputed_fils": 25000},
        source_ref="current-fixture",
        ruleset_version="fixture-v1",
    )
    session.add(replacement_finding)
    session.commit()

    stale_target_result = persist_checked_investigation(
        session,
        invoice_id=invoice.id,
        attempt_id=attempt.id,
        finding_id=vat_finding.id,
        context=vat_context,
        checked=checked,
    )
    assert stale_target_result is None
    session.rollback()

    assert session.get(AgentRun, persisted.id) is not None
    new_targets = current_investigation_targets(
        session, invoice_id=invoice.id, attempt_id=replacement.id
    )
    assert {item.scope.finding_id for item in new_targets} == {str(replacement_finding.id)}

    vat_finding.severity = Severity.HIGH
    from app.services.processing import _recompute_batch_rollup

    _recompute_batch_rollup(session, batch_id)
    assert invoice.risk_level is Severity.MEDIUM

    from app.api.v1.invoices import get_invoice_detail

    detail = get_invoice_detail(invoice.id, session)
    assert [finding.id for finding in detail.findings] == [str(replacement_finding.id)]
    invoice.current_attempt_id = None
    session.flush()
    assert get_invoice_detail(invoice.id, session).findings == []
    invoice.current_attempt_id = replacement.id
    session.commit()

    from app.api.v1.reports import generate_client_report
    from app.schemas.client_report import ReportGenerateRequest, ReportLocale

    report = generate_client_report(
        batch_id,
        ReportGenerateRequest(language=ReportLocale.EN),
        session,
    )
    assert "Open findings on ready invoices: 1" in report.body
    assert report.supplier_notes == []


def test_i06_concurrent_report_generation_has_one_current_version(session: Session) -> None:
    from app.api.v1.reports import generate_client_report
    from app.models.enums import BatchStatus, InvoiceStatus, ProcessingAttemptStatus
    from app.schemas.client_report import ReportGenerateRequest, ReportLocale

    invoice = make_invoice(session)
    invoice.status = InvoiceStatus.READY
    invoice.batch.status = BatchStatus.COMPLETED
    attempt = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.SUCCEEDED,
    )
    session.add(attempt)
    session.flush()
    invoice.current_attempt_id = attempt.id
    batch_id = invoice.batch_id
    session.commit()
    engine = session.get_bind()

    def generate() -> tuple[str, int, bool]:
        with Session(engine) as concurrent_session:
            report = generate_client_report(
                batch_id,
                ReportGenerateRequest(language=ReportLocale.EN),
                concurrent_session,
            )
            return str(report.id), report.version, report.is_current

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(lambda _: generate(), range(2)))

    assert first == second
    assert first[1:] == (1, True)
    assert (
        len(
            list(
                session.scalars(
                    select(ClientReport).where(
                        ClientReport.batch_id == batch_id,
                        ClientReport.language == ReportLanguage.EN,
                        ClientReport.is_current.is_(True),
                    )
                )
            )
        )
        == 1
    )


def test_i06_concurrent_duplicate_report_events_are_idempotent(session: Session) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from fastapi import Response
    from sqlalchemy.orm import Session as DbSession

    from app.api.v1.reports import generate_client_report, record_report_event
    from app.models.enums import BatchStatus, InvoiceStatus, ProcessingAttemptStatus
    from app.models.report import ReportStatusEvent
    from app.schemas.client_report import (
        ReportEventCreate,
        ReportGenerateRequest,
        ReportLocale,
    )

    invoice = make_invoice(session)
    invoice.status = InvoiceStatus.READY
    invoice.batch.status = BatchStatus.COMPLETED
    attempt = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=1,
        status=ProcessingAttemptStatus.SUCCEEDED,
    )
    session.add(attempt)
    session.flush()
    invoice.current_attempt_id = attempt.id
    batch_id = invoice.batch_id
    session.commit()
    report = generate_client_report(
        batch_id, ReportGenerateRequest(language=ReportLocale.EN), session
    )
    engine = session.get_bind()

    def record() -> tuple[int, str, bool]:
        with DbSession(engine) as concurrent_session:
            response = Response()
            event = record_report_event(
                report.id,
                ReportEventCreate(event_type="COPIED"),
                response,
                concurrent_session,
                "concurrent-copy",
            )
            return response.status_code, str(event.event_id), event.replayed

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(lambda _: record(), range(2)))

    assert sorted((first[0], second[0])) == [200, 201]
    assert first[1] == second[1]
    assert sorted((first[2], second[2])) == [False, True]
    assert (
        session.scalar(
            select(func.count(ReportStatusEvent.id)).where(
                ReportStatusEvent.client_report_id == report.id
            )
        )
        == 1
    )
