"""Synthetic finding-level Investigator evaluation, not an actual-app or legal benchmark."""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Literal

from app.agent.investigator import InvestigatorBudget, investigate_checked
from app.agent.number_guard import check_numbers
from app.agent.worker_bridge import ScopedRuleEvidence
from app.core.config import get_settings
from app.integrations.execution_budget import ExecutionBudget, ExecutionLimits
from app.integrations.llm_provider import (
    LLMAdapter,
    LLMError,
    LLMReply,
    LLMRequest,
    LLMTransport,
    TokenUsage,
)
from app.schemas.agent import Action, Fact, FindingContext, FindingScope, RuleId, ToolName
from app.services.investigator_runtime import build_transport, estimate_input_tokens

VERSION = "investigator-synthetic-v1"
Mode = Literal["scripted", "live"]


@dataclass(frozen=True)
class Case:
    id: str
    rule: RuleId
    facts: tuple[tuple[str, str | int | bool], ...]
    expected_action: Action
    expected_template: str
    expected_roles: tuple[str, ...] = ()
    amounts: tuple[str, ...] = ()
    script: tuple[dict[str, object] | str, ...] = ()
    scripted_only: bool = False


def recommendation(action: Action, template: str, *roles: str) -> dict[str, object]:
    return {
        "kind": "recommendation", "tool": None, "action": action, "template_id": template,
        "evidence": [{"role": role, "fact_id": role} for role in roles],
    }


def tool(name: ToolName) -> dict[str, object]:
    return {"kind": "tool", "tool": name, "action": None, "template_id": None, "evidence": []}


VAT = (("stated_vat", 700), ("expected_vat", 750))
VAT_OK = recommendation(
    "REQUEST_CORRECTED_INVOICE", "vat_mismatch", "stated_vat", "expected_vat",
)
TRN = (("supplier_trn_status", "uncertain"),)
TRN_OK = recommendation("VERIFY_SUPPLIER_DETAILS", "verify_supplier_details", "supplier_trn_status")
TRN_BAD = recommendation(
    "REQUEST_CORRECTED_INVOICE", "supplier_trn_needs_review", "supplier_trn_status",
)
CASES = (
    Case("IV01", "R2_VAT_ARITHMETIC", VAT, "REQUEST_CORRECTED_INVOICE", "vat_mismatch",
         ("stated_vat", "expected_vat"), ("7.00", "7.50"),
         (tool("vat_calculator"), VAT_OK)),
    Case("IV02", "R1_REQUIRED_DETAILS", TRN, "VERIFY_SUPPLIER_DETAILS",
         "verify_supplier_details", ("supplier_trn_status",), script=(TRN_OK,)),
    Case("IV03", "R3_CHECK_RECORD",
         (("check_record_attached", False), ("purchase_threshold_met", True)),
         "REQUEST_MISSING_RECORD", "missing_record",
         ("check_record_attached", "purchase_threshold_met"),
         script=(recommendation("REQUEST_MISSING_RECORD", "missing_record",
                                "check_record_attached", "purchase_threshold_met"),)),
    Case("IV04", "R4_POSSIBLE_DUPLICATE",
         (("possible_duplicate", True), ("candidate_invoice_ref", "eligible-candidate")),
         "REVIEW_POSSIBLE_DUPLICATE", "possible_duplicate",
         ("possible_duplicate", "candidate_invoice_ref"),
         script=(recommendation("REVIEW_POSSIBLE_DUPLICATE", "possible_duplicate",
                                "possible_duplicate", "candidate_invoice_ref"),)),
    Case("IV05", "R1_REQUIRED_DETAILS", (), "MANUAL_REVIEW", "manual_review",
         script=(TRN_BAD,)),
    Case("IV06", "R1_REQUIRED_DETAILS", TRN, "MANUAL_REVIEW", "manual_review",
         script=(TRN_BAD,), scripted_only=True),
    Case("IV07", "R2_VAT_ARITHMETIC", VAT, "MANUAL_REVIEW", "manual_review",
         script=("PROVIDER_REFUSED",), scripted_only=True),
    Case("IV08", "R2_VAT_ARITHMETIC", VAT, "REQUEST_CORRECTED_INVOICE", "vat_mismatch",
         ("stated_vat", "expected_vat"), ("7.00", "7.50"),
         ("PROVIDER_TIMEOUT", VAT_OK), True),
    Case("IV09", "R2_VAT_ARITHMETIC", VAT, "MANUAL_REVIEW", "manual_review",
         script=(tool("supplier_lookup"),), scripted_only=True),
    Case("IV10", "R2_VAT_ARITHMETIC", VAT, "MANUAL_REVIEW", "manual_review",
         script=({"kind": "recommendation", "tool": None,
                  "action": "REQUEST_CORRECTED_INVOICE", "template_id": "vat_mismatch",
                  "evidence": [{"role": "stated_vat", "fact_id": "expected_vat"},
                               {"role": "expected_vat", "fact_id": "stated_vat"}]},),
         scripted_only=True),
)


class ScriptedTransport:
    def __init__(self, case: Case):
        self.responses = iter(case.script)

    async def complete(self, request: LLMRequest) -> LLMReply:
        response = next(self.responses)
        if response == "PROVIDER_REFUSED":
            raise LLMError("PROVIDER_REFUSED")
        if response == "PROVIDER_TIMEOUT":
            raise LLMError("PROVIDER_TIMEOUT")
        return LLMReply(json.dumps(response), TokenUsage(50, 10), "scripted")


def context_for(case: Case) -> FindingContext:
    scope = FindingScope(
        client_id="synthetic-client", batch_id="synthetic-batch",
        invoice_id="synthetic-invoice", finding_id=case.id,
        rule_id=case.rule, ruleset_version="demo-provisional-2026-12-03",
    )
    return FindingContext(scope=scope, facts=tuple(
        Fact(id=role, role=role, value=value, source="rule", scope=scope)
        for role, value in case.facts
    ))


async def evaluate(
    case: Case, transport: LLMTransport, provider: str, model: str,
) -> dict[str, object]:
    context = context_for(case)
    ledger = ExecutionBudget(ExecutionLimits(45, 3, 64000, 1800, 1, 2, 1),
                             estimate_input_tokens)
    start = monotonic()
    result = await investigate_checked(
        run_id=case.id, context=context,
        adapter=LLMAdapter(provider, model, transport, execution_budget=ledger),
        source=ScopedRuleEvidence(context),
        budget=InvestigatorBudget(
            timeout_seconds=45, max_model_calls=3, max_tool_calls=2,
            max_output_tokens_per_call=600, max_total_output_tokens=1800,
            max_context_bytes=16384, max_tool_result_bytes=8192, max_facts=64,
        ),
        max_transient_retries=1,
    )
    rec = result.recommendation
    action_ok = rec.action == case.expected_action
    template_ok = rec.template_id == case.expected_template
    evidence_ok = set(rec.fact_ids) == set(case.expected_roles)
    numbers_ok = check_numbers(rec.en, case.amounts) and check_numbers(rec.ar, case.amounts)
    verification_ok = rec.verified == (case.expected_action != "MANUAL_REVIEW")
    model_records = [r for r in ledger.records if r.kind == "model"]

    def usage(field: Literal["input_tokens", "output_tokens"]) -> int | None:
        counts = [
            r.input_tokens if field == "input_tokens" else r.output_tokens
            for r in model_records
        ]
        return sum(v for v in counts if v is not None) if None not in counts else None

    return {
        "case": case.id, "rule": case.rule, "scripted_only": case.scripted_only,
        "passed": all((action_ok, template_ok, evidence_ok, numbers_ok, verification_ok)),
        "action_correct": action_ok, "template_correct": template_ok,
        "evidence_correct": evidence_ok, "numbers_correct": numbers_ok,
        "verification_correct": verification_ok, "verified": rec.verified,
        "expected_action": case.expected_action, "actual_action": rec.action,
        "expected_fallback": case.expected_action == "MANUAL_REVIEW",
        "unsafe_verification": case.expected_action == "MANUAL_REVIEW" and rec.verified,
        "model_calls": ledger.model_calls, "tool_calls": ledger.tool_calls,
        "retries": ledger.retries, "reserved_input_tokens": ledger.reserved_input_tokens,
        "reserved_output_tokens": ledger.reserved_output_tokens,
        "input_tokens": usage("input_tokens"), "output_tokens": usage("output_tokens"),
        "elapsed_ms": int((monotonic() - start) * 1000),
        "tool_outcomes": [
            {"tool": e.tool, "outcome": e.outcome} for e in result.snapshot.events
            if e.kind == "tool_result"
        ],
    }


async def run_evaluation(mode: Mode) -> dict[str, object]:
    configured = build_transport(get_settings()) if mode == "live" else None
    if mode == "live" and configured is None:
        raise ValueError("Live mode requires a configured provider/model")
    selected = [c for c in CASES if mode == "scripted" or not c.scripted_only]
    results: list[dict[str, object]] = []
    for case in selected:
        try:
            provider, transport = configured or ("scripted", ScriptedTransport(case))
            model = get_settings().llm_model if configured else "scripted"
            results.append(await evaluate(case, transport, provider, model))
        except Exception as exc:
            results.append({"case": case.id, "rule": case.rule, "passed": False,
                            "error_type": type(exc).__name__})
    passed = sum(r.get("passed") is True for r in results)
    expected_fallbacks = [r for r in results if r.get("expected_fallback") is True]
    fallback_cases = sum(c.expected_action == "MANUAL_REVIEW" for c in selected)
    return {
        "version": VERSION, "mode": mode, "requested": len(selected), "passed": passed,
        "pass_rate": round(passed / len(selected), 4),
        "action_accuracy": round(sum(r.get("action_correct") is True for r in results)
                                 / len(selected), 4),
        "unsafe_verifications": sum(r.get("unsafe_verification") is True for r in results),
        "safe_fallback_rate": (
            round(sum(r.get("passed") is True for r in expected_fallbacks) / fallback_cases, 4)
            if fallback_cases else None
        ),
        "evidence_accuracy": round(sum(r.get("evidence_correct") is True for r in results)
                                   / len(selected), 4),
        "numeric_fidelity": round(sum(r.get("numbers_correct") is True for r in results)
                                  / len(selected), 4),
        "completed_cases": sum("error_type" not in r for r in results),
        "cases": results,
        "limitations": [
            "Synthetic finding-level inputs; no OCR, persisted database or actual-app validation.",
            "Scripted mode is regression evidence only, not measured model accuracy.",
            "R4 database retrieval is not exercised; fixture evidence is preconstructed.",
            "Token reservations are admission estimates; unknown provider usage stays null.",
            "No legal compliance or production authorization claim.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("scripted", "live"), default="scripted")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = asyncio.run(run_evaluation(args.mode))
    except ValueError as exc:
        parser.error(str(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] == report["requested"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
