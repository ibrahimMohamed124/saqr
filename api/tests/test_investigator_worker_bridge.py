import asyncio
import json
from dataclasses import replace

import pytest

from app.agent.investigator import InvestigatorBudget
from app.agent.state import RunSnapshot
from app.agent.worker_bridge import (
    RULESET_VERSION,
    ScopedRuleEvidence,
    TrustedFinding,
    investigate_finding,
    prepare_context,
)
from app.integrations.execution_budget import ExecutionBudget, ExecutionLimits
from app.integrations.llm_provider import LLMAdapter, LLMReply, LLMRequest, TokenUsage
from app.schemas.agent import FindingScope

SCOPE = FindingScope(
    client_id="client-a", batch_id="batch-a", invoice_id="invoice-a",
    finding_id="finding-a", rule_id="R2_VAT_ARITHMETIC", ruleset_version=RULESET_VERSION,
)


def vat() -> TrustedFinding:
    return TrustedFinding(
        scope=SCOPE, attempt_id="attempt-a", current_attempt_id="attempt-a",
        status="OPEN", invoice_status="READY", field_key="totals.total_vat_fils",
        message_template_id="r2.vat_total_mismatch", authorized=True,
        evidence={
            "mismatch_field": "totals.total_vat_fils",
            "source_reliability_policy_version": "r2-source-gate-v1",
            "extracted_fils": 700, "recomputed_fils": 750, "difference_fils": -50,
            "tolerance_fils": 1, "extracted_total_vat_fils": 700,
            "recomputed_total_vat_fils": 750,
        },
    )


@pytest.mark.parametrize("changes", [
    {"authorized": False}, {"status": "ACCEPTED"}, {"invoice_status": "NEEDS_MANUAL_REVIEW"},
    {"current_attempt_id": "attempt-b"}, {"field_key": "totals.subtotal_fils"},
    {"message_template_id": "r2.grand_total_mismatch"},
    {"scope": SCOPE.model_copy(update={"ruleset_version": "unknown"})},
])
def test_ineligible_findings_are_not_projected(changes):
    assert prepare_context(replace(vat(), **changes)) is None


@pytest.mark.parametrize("patch", [
    {"extracted_fils": True}, {"recomputed_fils": -1}, {"difference_fils": 50},
    {"tolerance_fils": 0}, {"recomputed_total_vat_fils": 751},
    {"source_reliability_policy_version": "unknown"}, {"partial_verified": True},
    {"extracted_fils": 749, "extracted_total_vat_fils": 749, "difference_fils": -1},
])
def test_malformed_or_unsupported_vat_evidence_fails_closed(patch):
    finding = vat()
    assert prepare_context(replace(finding, evidence={**finding.evidence, **patch})) is None


def test_r1_extraction_gap_cannot_become_confirmed_missing():
    finding = replace(
        vat(), scope=SCOPE.model_copy(update={"rule_id": "R1_REQUIRED_DETAILS"}),
        field_key="supplier.trn", message_template_id="r1.tax_identifier_extraction_gap",
        evidence={
            "field_key": "supplier.trn", "field_state": "extraction_gap",
            "source_document_absence_confirmed": False,
        },
    )
    context = prepare_context(finding)
    assert context is not None
    assert [(f.role, f.value) for f in context.facts] == [("supplier_trn_status", "uncertain")]
    assert prepare_context(replace(finding, field_key="buyer.trn")) is None


def test_r3_requires_actual_record_fact_and_provisional_threshold():
    finding = replace(
        vat(), scope=SCOPE.model_copy(update={"rule_id": "R3_CHECK_RECORD"}),
        field_key="check_record", message_template_id="r3.missing_large_purchase_record",
        evidence={
            "grand_total_fils": 1000000, "threshold_fils": 1000000,
            "requires_record": True, "check_record_attached": False,
        },
    )
    context = prepare_context(finding)
    assert context is not None
    assert {f.role: f.value for f in context.facts} == {
        "check_record_attached": False, "purchase_threshold_met": True,
    }
    for patch in ({"check_record_attached": None}, {"grand_total_fils": 999999}):
        assert prepare_context(replace(finding, evidence={**finding.evidence, **patch})) is None


def test_r4_needs_independently_eligible_candidate_and_hides_retained_id():
    finding = replace(
        vat(), scope=SCOPE.model_copy(update={"rule_id": "R4_POSSIBLE_DUPLICATE"}),
        field_key="invoice_number", message_template_id="r4.possible_duplicate",
        evidence={
            "scope": "same_client_all_batches",
            "candidates": [{"candidate_invoice_id": "retained-private-id"}],
        },
    )
    assert prepare_context(finding) is None
    context = prepare_context(replace(finding, eligible_duplicate_ids=("retained-private-id",)))
    assert context is not None
    assert "retained-private-id" not in context.model_dump_json()
    assert prepare_context(replace(finding, eligible_duplicate_ids=("invoice-other",))) is None


class ScriptedTransport:
    def __init__(self, *, swap: bool = False) -> None:
        self.requests: list[LLMRequest] = []
        self.swap = swap

    async def complete(self, request: LLMRequest) -> LLMReply:
        self.requests.append(request)
        assert request.text_context is not None
        projection = json.loads(request.text_context)
        assert "client-a" not in request.text_context
        assert "invoice-a" not in request.text_context
        assert "batch-a" not in request.text_context
        if len(self.requests) == 1:
            assert all(f["source"] == "rule" for f in projection["facts"])
            decision = {
                "kind": "tool", "tool": "vat_calculator",
                "action": None, "template_id": None, "evidence": [],
            }
        else:
            assert projection["lookup_status"]["vat_calculator"] == "found"
            assert any(f["role"] == "recomputed_vat" for f in projection["facts"])
            first = "expected_vat" if self.swap else "stated_vat"
            second = "stated_vat" if self.swap else "expected_vat"
            decision = {
                "kind": "recommendation", "tool": None,
                "action": "REQUEST_CORRECTED_INVOICE", "template_id": "vat_mismatch",
                "evidence": [
                    {"role": "stated_vat", "fact_id": first},
                    {"role": "expected_vat", "fact_id": second},
                ],
            }
        return LLMReply(json.dumps(decision), TokenUsage(50, 10))


@pytest.mark.parametrize("swap", [False, True])
def test_bridge_runs_on_demand_tool_then_guard_with_shared_ledger(swap):
    async def execute():
        ledger = ExecutionBudget(ExecutionLimits(5, 2, 1000, 400, 0, 1, 1), lambda _: 100)
        transport = ScriptedTransport(swap=swap)
        adapter = LLMAdapter("fixture", "fixture", transport, execution_budget=ledger)
        budget = InvestigatorBudget(
            timeout_seconds=4, max_model_calls=2, max_tool_calls=1,
            max_output_tokens_per_call=200, max_total_output_tokens=400,
            max_context_bytes=8192, max_tool_result_bytes=1024, max_facts=16,
        )
        checkpoints: list[RunSnapshot] = []

        async def checkpoint(snapshot: RunSnapshot):
            checkpoints.append(snapshot)

        skipped = await investigate_finding(
            finding=replace(vat(), authorized=False), run_id="skip", adapter=adapter,
            budget=budget, checkpoint=checkpoint,
        )
        assert skipped.disposition == "skipped" and skipped.snapshot is None
        assert not skipped.recommendation.verified and not transport.requests
        assert not checkpoints
        result = await investigate_finding(
            finding=vat(), run_id="run-a", adapter=adapter,
            budget=budget, checkpoint=checkpoint,
        )
        assert result.snapshot is not None
        assert result.snapshot == checkpoints[-1]
        assert result.snapshot.status == ("fallback" if swap else "verified")
        assert result.recommendation.verified is not swap
        assert result.report_authorized is False
        assert ledger.model_calls == 2 and ledger.tool_calls == 1
        assert result.snapshot.model_calls == 2 and result.snapshot.tool_calls == 1
        snapshot_payload = result.snapshot.model_dump(mode="json")

        def scalar_values(value):
            if isinstance(value, dict):
                for nested in value.values():
                    yield from scalar_values(nested)
            elif isinstance(value, (list, tuple)):
                for nested in value:
                    yield from scalar_values(nested)
            else:
                yield value

        public_values = list(scalar_values(snapshot_payload))
        assert "7.00" not in public_values
        assert "7.50" not in public_values
        assert 700 not in public_values
        assert 750 not in public_values
        assert all("value" not in event for event in snapshot_payload["events"])
        if not swap:
            assert "7.00" in result.recommendation.en and "7.50" in result.recommendation.en
            assert "7.00" in result.recommendation.ar and "7.50" in result.recommendation.ar
        exhausted = await investigate_finding(
            finding=vat(), run_id="run-b", adapter=adapter,
            budget=budget, checkpoint=checkpoint,
        )
        assert exhausted.snapshot is not None and exhausted.snapshot.status == "fallback"
        assert len(transport.requests) == 2 and ledger.model_calls == 2

    asyncio.run(execute())


def test_unimplemented_or_foreign_tool_is_explicitly_unavailable():
    async def execute():
        context = prepare_context(vat())
        assert context is not None
        source = ScopedRuleEvidence(context)
        assert (await source.supplier_lookup(context)).status == "unavailable"
        assert (await source.similar_invoices(context)).status == "unavailable"
        assert (await source.rule_source_lookup(context)).status == "unavailable"
        foreign = prepare_context(replace(
            vat(), scope=SCOPE.model_copy(update={"client_id": "other-client"}),
        ))
        assert foreign is not None
        result = await source.vat_calculator(foreign)
        assert result.status == "unavailable" and result.facts == ()

    asyncio.run(execute())
