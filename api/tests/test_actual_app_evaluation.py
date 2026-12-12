import asyncio
import json

import httpx
import pytest

from app.services.actual_app_evaluation import (
    ActualAppEvaluationError,
    _loopback_base_url,
    _select_cases,
    run_actual_app_evaluation,
)


def test_runner_refuses_non_loopback_api_urls():
    for value in (
        "https://example.com/api/v1",
        "http://192.168.1.20:8000/api/v1",
        "http://localhost:8000/api/v1?token=secret",
        "http://user:pass@127.0.0.1:8000/api/v1",
    ):
        with pytest.raises(ActualAppEvaluationError):
            _loopback_base_url(value)


def test_duplicate_cases_and_missing_duplicate_prerequisite_are_rejected():
    with pytest.raises(ActualAppEvaluationError, match="Duplicate"):
        _select_cases(("TC01", "TC01"))
    with pytest.raises(ActualAppEvaluationError, match="prerequisite"):
        _select_cases(("TC06",))


def _mock_api() -> tuple[httpx.MockTransport, list[str], list[str]]:
    uploaded: list[str] = []
    upload_paths: list[str] = []
    invoice_details: dict[str, dict[str, object]] = {}
    statuses: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path.endswith("/clients"):
            return httpx.Response(201, json={"id": "client-1"})
        if request.method == "POST" and path.endswith("/batches"):
            return httpx.Response(201, json={"id": "batch-1"})
        if request.method == "POST" and path.endswith("/batches/batch-1/invoices"):
            index = len(uploaded) + 1
            invoice_id = f"invoice-{index}"
            uploaded.append(invoice_id)
            upload_paths.append(path)
            findings: list[dict[str, str]] = []
            if index == 2:
                findings.append({
                    "rule_id": "R4_POSSIBLE_DUPLICATE",
                    "field_key": "invoice_number",
                })
            statuses.append({"id": invoice_id, "status": "READY"})
            invoice_details[invoice_id] = {
                "id": invoice_id,
                "batch_id": "batch-1",
                "status": "READY",
                "findings": findings,
            }
            return httpx.Response(202, json={
                "batch_id": "batch-1",
                "accepted": 1,
                "invoices": [{"id": invoice_id, "status": "UPLOADED"}],
            })
        if request.method == "GET" and path.endswith("/batches/batch-1"):
            return httpx.Response(200, json={"invoices": statuses})
        if request.method == "GET" and "/invoices/" in path:
            invoice_id = path.rsplit("/", 1)[-1]
            detail = invoice_details.get(invoice_id)
            if detail is not None:
                return httpx.Response(200, json=detail)
        return httpx.Response(404, json={"message": "not found"})

    return httpx.MockTransport(handler), uploaded, upload_paths


def test_runner_uploads_sequentially_and_collects_only_sanitized_findings(tmp_path):
    async def execute():
        transport, uploaded, upload_paths = _mock_api()
        report = await run_actual_app_evaluation(
            api_base_url="http://127.0.0.1:8000/api/v1",
            output_dir=tmp_path,
            selected_ids=("TC01", "TC06"),
            transport=transport,
            poll_interval_seconds=0.05,
        )
        return report, uploaded, upload_paths

    report, uploaded, upload_paths = asyncio.run(execute())
    assert uploaded == ["invoice-1", "invoice-2"]
    assert upload_paths == [
        "/api/v1/batches/batch-1/invoices",
        "/api/v1/batches/batch-1/invoices",
    ]
    scoring = report["scoring"]
    assert scoring["requested"] == 2
    assert scoring["passed"] == 2

    run_dir = tmp_path / report["output_dir"].split("/")[-1]
    observations = json.loads((run_dir / "observations.json").read_text())
    assert observations["cases"][0]["case_id"] == "TC01"
    assert observations["cases"][1]["case_id"] == "TC06"
    assert observations["cases"][1]["context_verified"] is True
    assert observations["cases"][1]["findings"] == [{
        "rule_id": "R4_POSSIBLE_DUPLICATE",
        "field_key": "invoice_number",
    }]
    serialized = (run_dir / "observations.json").read_text()
    assert "invoice-1" not in serialized
    assert "client-1" not in serialized


def test_runner_marks_new_tc07_record_prerequisite_verified_without_uploading_records(tmp_path):
    async def execute():
        transport, _uploaded, upload_paths = _mock_api()
        report = await run_actual_app_evaluation(
            api_base_url="http://localhost:8000/api/v1",
            output_dir=tmp_path,
            selected_ids=("TC07",),
            transport=transport,
            poll_interval_seconds=0.05,
        )
        return report, upload_paths

    report, upload_paths = asyncio.run(execute())
    run_dir = tmp_path / report["output_dir"].split("/")[-1]
    observations = json.loads((run_dir / "observations.json").read_text())
    assert observations["cases"][0]["context_verified"] is True
    assert len(upload_paths) == 1
    assert all("/check-records" not in path for path in upload_paths)
