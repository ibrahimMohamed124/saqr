"""Run the fixed synthetic evaluation dataset through the actual local Saqr API.

This runner intentionally accepts loopback API URLs only: the current API has no
authentication or tenant isolation and must never receive customer data.
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import mimetypes
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import httpx

_TERMINAL = frozenset({"READY", "NEEDS_MANUAL_REVIEW", "FAILED"})
_DEFAULT_API_BASE_URL = "http://127.0.0.1:8000/api/v1"


class ActualAppEvaluationError(RuntimeError):
    """A sanitized failure while exercising the actual application API."""


def _loopback_base_url(value: str) -> str:
    try:
        parsed = urlparse(value)
        port = parsed.port
    except ValueError:
        raise ActualAppEvaluationError("API base URL is invalid") from None
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or port == 0
    ):
        raise ActualAppEvaluationError("API base URL must be an HTTP(S) loopback URL")
    hostname = parsed.hostname.lower()
    is_loopback = hostname == "localhost"
    if not is_loopback:
        try:
            is_loopback = ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            is_loopback = False
    if not is_loopback:
        raise ActualAppEvaluationError(
            "Refusing a non-loopback API: this application is not authenticated"
        )
    path = parsed.path.rstrip("/")
    if not path.endswith("/api/v1"):
        raise ActualAppEvaluationError("API base URL must end with /api/v1")
    return f"{parsed.scheme}://{parsed.netloc}{path}"


async def _request(
    client: Any,
    method: str,
    path: str,
    **kwargs: Any,
) -> dict[str, object] | list[object]:
    try:
        response = await client.request(method, path, **kwargs)
    except httpx.HTTPError as exc:
        raise ActualAppEvaluationError(
            f"{method} {path} failed ({type(exc).__name__})"
        ) from None
    if response.is_error:
        raise ActualAppEvaluationError(
            f"{method} {path} returned HTTP {response.status_code}"
        )
    try:
        payload = response.json()
    except ValueError:
        raise ActualAppEvaluationError(f"{method} {path} returned invalid JSON") from None
    if not isinstance(payload, (dict, list)):
        raise ActualAppEvaluationError(f"{method} {path} returned an invalid response shape")
    return payload


def _object(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ActualAppEvaluationError(f"Invalid {label} response")
    return value


def _required_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ActualAppEvaluationError(f"Missing {label} in API response")
    return value


def _terminal_status(
    value: object,
) -> Literal["READY", "NEEDS_MANUAL_REVIEW", "FAILED"]:
    if value == "READY":
        return "READY"
    if value == "NEEDS_MANUAL_REVIEW":
        return "NEEDS_MANUAL_REVIEW"
    if value == "FAILED":
        return "FAILED"
    raise ActualAppEvaluationError("Invoice detail returned a non-terminal status")


def _select_cases(selected_ids: tuple[str, ...] | None) -> tuple[Any, ...]:
    from app.services.evaluation_dataset import BY_ID, CASES

    if selected_ids is not None:
        if len(selected_ids) != len(set(selected_ids)):
            raise ActualAppEvaluationError("Duplicate evaluation case selection")
        unknown = set(selected_ids) - BY_ID.keys()
        if unknown:
            raise ActualAppEvaluationError("Unknown evaluation case selection")
    selected = tuple(
        case for case in CASES
        if selected_ids is None or case.id in selected_ids
    )
    if not selected:
        raise ActualAppEvaluationError("No evaluation cases selected")
    selected_ids_set = {case.id for case in selected}
    missing_prerequisites = {
        case.prior_case for case in selected if case.prior_case is not None
    } - selected_ids_set
    if missing_prerequisites:
        raise ActualAppEvaluationError(
            "Selected cases require prerequisite(s): " + ", ".join(sorted(missing_prerequisites))
        )
    return selected


def _observation(
    case: Any,
    invoice_payload: dict[str, object],
    *,
    context_verified: bool,
):
    from app.services.evaluation_harness import Observation, ObservedFinding

    status = _terminal_status(invoice_payload.get("status"))
    raw_findings = invoice_payload.get("findings")
    if not isinstance(raw_findings, list):
        raise ActualAppEvaluationError("Invoice detail omitted findings")
    findings = []
    for raw in raw_findings:
        item = _object(raw, "finding")
        field_value = item.get("field_key")
        field_key = (
            field_value.strip()
            if isinstance(field_value, str) and field_value.strip()
            else "__unknown_field__"
        )
        findings.append(ObservedFinding(
            rule_id=_required_text(item.get("rule_id"), "finding rule ID"),
            field_key=field_key,
        ))
    return Observation(
        case_id=case.id,
        status=status,
        findings=findings,
        context_verified=context_verified,
    )


async def _wait_for_terminal_invoice(
    client: Any,
    batch_id: str,
    invoice_id: str,
    *,
    timeout_seconds: float,
    poll_interval_seconds: float,
) -> str:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        payload = await _request(client, "GET", f"/batches/{batch_id}")
        batch = _object(payload, "batch")
        invoices = batch.get("invoices")
        if not isinstance(invoices, list):
            raise ActualAppEvaluationError("Batch response omitted its invoice list")
        matching = [
            _object(item, "invoice summary")
            for item in invoices
            if isinstance(item, dict) and item.get("id") == invoice_id
        ]
        if len(matching) != 1:
            raise ActualAppEvaluationError("Uploaded invoice was not found exactly once")
        status = _required_text(matching[0].get("status"), "invoice status")
        if status in _TERMINAL:
            return status
        await asyncio.sleep(poll_interval_seconds)
    raise ActualAppEvaluationError(
        f"Invoice processing timed out after {timeout_seconds:g} seconds"
    )


async def run_actual_app_evaluation(
    *,
    api_base_url: str = _DEFAULT_API_BASE_URL,
    output_dir: Path,
    selected_ids: tuple[str, ...] | None = None,
    arabic_font: Path | None = None,
    timeout_seconds: float = 180.0,
    poll_interval_seconds: float = 1.0,
    transport: Any = None,
) -> dict[str, object]:
    """Upload each fixed fixture sequentially, collect sanitized findings and score them."""
    from app.services.evaluation_dataset import (
        DATASET_VERSION,
        RULESET_VERSION,
        render,
        write_fixture,
    )
    from app.services.evaluation_harness import AppObservations, manifest, score_app

    base_url = _loopback_base_url(api_base_url)
    if not 1 <= timeout_seconds <= 1800 or not 0.05 <= poll_interval_seconds <= 30:
        raise ActualAppEvaluationError("Timeout or polling interval is outside safe bounds")
    selected = _select_cases(selected_ids)

    # Render every requested case before creating any application records. A missing Arabic
    # font or unavailable fixture therefore cannot leave a half-created evaluation batch.
    rendered_cases: list[tuple[Any, Any]] = []
    for case in selected:
        try:
            rendered_cases.append((case, render(case, arabic_font)))
        except (OSError, ValueError) as exc:
            raise ActualAppEvaluationError(
                f"{case.id} fixture could not be rendered ({type(exc).__name__})"
            ) from None

    started_at = datetime.now(UTC)
    run_dir = output_dir / f"actual-app-{started_at.strftime('%Y%m%dT%H%M%SZ')}"
    fixture_dir = run_dir / "fixtures"
    fixture_dir.mkdir(parents=True, exist_ok=False)
    prepared: list[tuple[Any, Path, dict[str, object]]] = []
    for case, rendered in rendered_cases:
        filename = write_fixture(case, rendered, fixture_dir)
        prepared.append((case, fixture_dir / filename, manifest(case, rendered, filename)))

    observations = []
    case_runs: list[dict[str, object]] = []
    statuses_by_case: dict[str, str] = {}
    invoice_ids_by_case: dict[str, str] = {}
    client_id = ""
    batch_id = ""

    async with httpx.AsyncClient(
        base_url=base_url,
        timeout=httpx.Timeout(20.0, connect=5.0),
        transport=transport,
    ) as client:
        client_payload = _object(await _request(
            client,
            "POST",
            "/clients",
            json={"display_name": f"Saqr synthetic evaluation {DATASET_VERSION}"},
        ), "client")
        client_id = _required_text(client_payload.get("id"), "client ID")

        batch_payload = _object(await _request(
            client, "POST", "/batches", json={"client_id": client_id},
        ), "batch receipt")
        batch_id = _required_text(batch_payload.get("id"), "batch ID")

        for case, path, _fixture_manifest in prepared:
            case_started = time.monotonic()
            media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            try:
                with path.open("rb") as handle:
                    receipt_payload = _object(await _request(
                        client,
                        "POST",
                        f"/batches/{batch_id}/invoices",
                        files=[("files", (path.name, handle, media_type))],
                    ), "upload receipt")
            except OSError as exc:
                raise ActualAppEvaluationError(
                    f"{case.id} fixture could not be opened ({type(exc).__name__})"
                ) from None

            if (
                receipt_payload.get("batch_id") != batch_id
                or receipt_payload.get("accepted") != 1
            ):
                raise ActualAppEvaluationError(f"{case.id} upload was not accepted exactly once")
            uploaded = receipt_payload.get("invoices")
            if not isinstance(uploaded, list) or len(uploaded) != 1:
                raise ActualAppEvaluationError(
                    f"{case.id} upload returned an invalid invoice receipt"
                )
            invoice_id = _required_text(
                _object(uploaded[0], "uploaded invoice").get("id"), "invoice ID",
            )
            terminal = await _wait_for_terminal_invoice(
                client,
                batch_id,
                invoice_id,
                timeout_seconds=timeout_seconds,
                poll_interval_seconds=poll_interval_seconds,
            )
            detail_payload = _object(
                await _request(client, "GET", f"/invoices/{invoice_id}"),
                "invoice detail",
            )
            if (
                detail_payload.get("id") != invoice_id
                or detail_payload.get("batch_id") != batch_id
            ):
                raise ActualAppEvaluationError(f"{case.id} invoice detail scope did not match")
            detail_status = _required_text(detail_payload.get("status"), "invoice status")
            if terminal != detail_status:
                raise ActualAppEvaluationError(f"{case.id} status changed during evaluation")

            context_verified = False
            if case.prior_case is not None:
                prior_id = invoice_ids_by_case.get(case.prior_case)
                context_verified = (
                    prior_id is not None
                    and statuses_by_case.get(case.prior_case) == "READY"
                    and prior_id != invoice_id
                )
            elif case.id == "TC07":
                # This is a new invoice and the runner never calls the CheckRecord endpoint.
                context_verified = True

            observations.append(_observation(
                case, detail_payload, context_verified=context_verified,
            ))
            statuses_by_case[case.id] = detail_status
            invoice_ids_by_case[case.id] = invoice_id
            case_runs.append({
                "case_id": case.id,
                "status": detail_status,
                "elapsed_ms": int((time.monotonic() - case_started) * 1000),
            })

    payload = AppObservations(
        dataset_version=DATASET_VERSION,
        ruleset_version=RULESET_VERSION,
        source="actual_app",
        cases=observations,
    )
    scoring = score_app(payload, selected)
    scoring["provenance"] = (
        "automatically collected from the local actual-app API; scorer does not verify "
        "legal semantics or model accuracy"
    )
    run_report: dict[str, object] = {
        "mode": "actual_app_api",
        "dataset_version": DATASET_VERSION,
        "ruleset_version": RULESET_VERSION,
        "base_url": base_url,
        "started_at": started_at.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "client_created": bool(client_id),
        "batch_created": bool(batch_id),
        "cases": case_runs,
        "scoring": scoring,
        "output_dir": str(run_dir),
        "limitations": [
            "The API has no authentication or tenant isolation; this runner is loopback-only.",
            "Only synthetic fixtures are uploaded; no customer data is permitted.",
            "The runner measures API observations, not hidden model reasoning or legal compliance.",
            "TC06 is context-scored only after its same-client TC01 prerequisite completed READY.",
            (
                "Supplier CheckRecords are never uploaded; "
                "TC07 context is verified by runner isolation."
            ),
        ],
    }
    (run_dir / "observations.json").write_text(
        payload.model_dump_json(indent=2), encoding="utf-8",
    )
    (run_dir / "scoring-report.json").write_text(
        json.dumps(scoring, indent=2), encoding="utf-8",
    )
    (run_dir / "manifest.json").write_text(
        json.dumps({
            "dataset_version": DATASET_VERSION,
            "ruleset_version": RULESET_VERSION,
            "synthetic": True,
            "source": "actual_app",
            "cases": [item[2] for item in prepared],
        }, indent=2),
        encoding="utf-8",
    )
    (run_dir / "run-report.json").write_text(
        json.dumps(run_report, indent=2), encoding="utf-8",
    )
    return run_report


async def _main() -> int:
    from app.services.evaluation_harness import BY_ID as HARNESS_CASES

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=_DEFAULT_API_BASE_URL)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--arabic-font", type=Path)
    parser.add_argument("--timeout-seconds", type=float, default=180.0)
    parser.add_argument("--poll-interval-seconds", type=float, default=1.0)
    parser.add_argument("--case", choices=tuple(HARNESS_CASES), action="append")
    args = parser.parse_args()
    try:
        report = await run_actual_app_evaluation(
            api_base_url=args.base_url,
            output_dir=args.output_dir,
            selected_ids=tuple(args.case) if args.case else None,
            arabic_font=args.arabic_font,
            timeout_seconds=args.timeout_seconds,
            poll_interval_seconds=args.poll_interval_seconds,
        )
    except (ActualAppEvaluationError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    scoring = _object(report.get("scoring"), "scoring report")
    passed = scoring.get("passed")
    requested = scoring.get("requested")
    return 0 if type(passed) is int and type(requested) is int and passed == requested else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
