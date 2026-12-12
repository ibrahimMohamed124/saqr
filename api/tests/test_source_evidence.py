from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.api.v1.invoices import _public_source_evidence
from app.models.invoice import Invoice
from app.schemas.source_evidence import SourceEvidenceRead


def valid_payload():
    return {
        "policy_version": "r2-source-gate-v1",
        "first_pass": {
            "policy_version": "r2-source-gate-v1",
            "r2_ready": False,
            "table_status": "unsupported",
            "fields": [{
                "field_key": "invoice_number",
                "status": "corroborated",
                "confidence_pct": 93.0,
                "explicit_aed": False,
                "box": {
                    "field_key": "invoice_number",
                    "page": 0,
                    "x": 0.1,
                    "y": 0.2,
                    "width": 0.3,
                    "height": 0.04,
                    "confidence": 0.93,
                },
            }],
        },
        "final_pass": {
            "policy_version": "r2-source-gate-v1",
            "r2_ready": False,
            "table_status": "unsupported",
            "fields": [{
                "field_key": "invoice_number",
                "status": "corroborated",
                "confidence_pct": 93.0,
                "explicit_aed": False,
                "box": {
                    "field_key": "invoice_number",
                    "page": 0,
                    "x": 0.1,
                    "y": 0.2,
                    "width": 0.3,
                    "height": 0.04,
                    "confidence": 0.93,
                },
            }],
        },
        "ocr_error": None,
        "admitted_model_calls": 1,
        "retry_outcome": "not_needed_or_unsupported",
    }


def stored_invoice(attempt_id, source):
    return cast(
        Invoice,
        SimpleNamespace(
            current_attempt_id=attempt_id,
            extracted_data_json={
                "processing": {
                    "attempt_id": str(attempt_id),
                    "source_evidence": source,
                    "provider": "must-not-be-exposed",
                },
                "candidate": {"invoice_number": "INV-001"},
            },
        ),
    )


def test_public_source_evidence_is_redacted_and_current_attempt_scoped():
    attempt_id = uuid4()
    invoice = stored_invoice(attempt_id, valid_payload())

    result = _public_source_evidence(invoice, page_count=1)

    assert isinstance(result, SourceEvidenceRead)
    assert result.final_pass.fields[0].confidence_pct == 93.0
    assert result.final_pass.fields[0].box is not None
    assert "provider" not in result.model_dump_json()
    assert "raw_ocr_text" not in result.model_dump_json()


def test_public_source_evidence_rejects_stale_attempt_and_out_of_page_geometry():
    attempt_id = uuid4()
    stale = stored_invoice(attempt_id, valid_payload())
    stale.extracted_data_json["processing"]["attempt_id"] = str(uuid4())
    assert _public_source_evidence(stale, page_count=1) is None

    outside = valid_payload()
    outside["final_pass"]["fields"][0]["box"]["page"] = 1
    invoice = stored_invoice(attempt_id, outside)
    assert _public_source_evidence(invoice, page_count=1) is None


@pytest.mark.parametrize("patch", [
    {"raw_ocr_text": "never expose this"},
    {"retry_count": 99},
    {"provider": "model-response"},
])
def test_public_source_evidence_fails_closed_on_unknown_fields(patch):
    attempt_id = uuid4()
    payload = {**valid_payload(), **patch}
    invoice = stored_invoice(attempt_id, payload)

    assert _public_source_evidence(invoice, page_count=1) is None


def test_source_evidence_schema_rejects_box_confidence_mismatch():
    payload = valid_payload()
    payload["final_pass"]["fields"][0]["box"]["confidence"] = 0.4
    with pytest.raises(ValidationError):
        SourceEvidenceRead.model_validate(payload)
