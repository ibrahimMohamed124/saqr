"""Integration boundary for server-owned findings; not a worker or authorization layer."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from app.agent.investigator import InvestigatorBudget, investigate_checked
from app.agent.semantic_guard import CheckedRecommendation, manual_review
from app.agent.state import Checkpoint, RunSnapshot
from app.agent.tools import ToolResult
from app.integrations.llm_provider import LLMAdapter
from app.schemas.agent import Fact, FindingContext, FindingScope, ToolName, safe_id

RULESET_VERSION = "demo-provisional-2026-12-03"
TOLERANCE_FILS = 1
RECORD_THRESHOLD_FILS = 1000000
MAX_FILS = 10**18
Value = str | int | bool


@dataclass(frozen=True, slots=True)
class TrustedFinding:
    """Construct only from authenticated, current persisted rows, never request JSON.

    The backend must check tenant membership, current attempt, finding ownership,
    source evidence and duplicate eligibility in its transaction. This bridge
    checks the supplied bindings; it cannot independently authenticate them.
    """

    scope: FindingScope
    attempt_id: str
    current_attempt_id: str
    status: str
    invoice_status: str
    field_key: str
    message_template_id: str
    evidence: Mapping[str, object]
    authorized: bool
    # IDs of eligible retained candidates independently checked by the backend.
    eligible_duplicate_ids: tuple[str, ...] = ()


def _money(value: object) -> int | None:
    if type(value) is int and 0 <= value <= MAX_FILS:
        return value
    return None


def _vat_facts(finding: TrustedFinding) -> dict[str, Value] | None:
    e = finding.evidence
    stated = _money(e.get("extracted_fils"))
    expected = _money(e.get("recomputed_fils"))
    difference = e.get("difference_fils")
    policy = e.get("source_reliability_policy_version")
    if (
        finding.field_key != "totals.total_vat_fils"
        or finding.message_template_id != "r2.vat_total_mismatch"
        or e.get("mismatch_field") != finding.field_key
        or stated is None or expected is None
        or type(difference) is not int or difference != stated - expected
        or type(e.get("tolerance_fils")) is not int
        or e["tolerance_fils"] != TOLERANCE_FILS
        or abs(stated - expected) <= TOLERANCE_FILS
        or not isinstance(policy, str) or policy != "r2-source-gate-v1"
        or e.get("partial_verified") is True
        or _money(e.get("extracted_total_vat_fils")) != stated
        or _money(e.get("recomputed_total_vat_fils")) != expected
    ):
        return None
    return {"stated_vat": stated, "expected_vat": expected}


def _record_facts(finding: TrustedFinding) -> dict[str, Value] | None:
    e = finding.evidence
    total = _money(e.get("grand_total_fils"))
    threshold = _money(e.get("threshold_fils"))
    if (
        finding.field_key != "check_record"
        or finding.message_template_id != "r3.missing_large_purchase_record"
        or total is None or threshold != RECORD_THRESHOLD_FILS
        or total < RECORD_THRESHOLD_FILS
        or e.get("requires_record") is not True
        or e.get("check_record_attached") is not False
    ):
        return None
    return {"check_record_attached": False, "purchase_threshold_met": True}


def _duplicate_facts(finding: TrustedFinding) -> dict[str, Value] | None:
    e = finding.evidence
    candidates = e.get("candidates")
    if (
        finding.field_key != "invoice_number"
        or finding.message_template_id != "r4.possible_duplicate"
        or e.get("scope") != "same_client_all_batches"
        or not isinstance(candidates, list) or not 1 <= len(candidates) <= 128
    ):
        return None
    # Never select a candidate solely because the persisted payload names it:
    # the backend must establish the actual same-client eligible retained set.
    for candidate in candidates:
        if not isinstance(candidate, dict):
            return None
        ref = candidate.get("candidate_invoice_id")
        if (
            isinstance(ref, str) and safe_id(ref) and ref != finding.scope.invoice_id
            and ref in finding.eligible_duplicate_ids
        ):
            # No retained invoice ID is sent to the model. This opaque local alias
            # only indicates an independently authorized distinct candidate exists.
            alias = "eligible-candidate"
            if alias == finding.scope.invoice_id:
                return None
            return {"possible_duplicate": True, "candidate_invoice_ref": alias}
    return None


def prepare_context(finding: TrustedFinding) -> FindingContext | None:
    """No model calls, no inferred missing fields, no legal or report approval."""
    if (
        finding.authorized is not True
        or finding.status != "OPEN" or finding.invoice_status != "READY"
        or not safe_id(finding.attempt_id)
        or finding.attempt_id != finding.current_attempt_id
        or finding.scope.ruleset_version != RULESET_VERSION
    ):
        return None
    values: dict[str, Value] | None = None
    rule = finding.scope.rule_id
    if rule == "R2_VAT_ARITHMETIC":
        values = _vat_facts(finding)
    elif rule == "R3_CHECK_RECORD":
        values = _record_facts(finding)
    elif rule == "R4_POSSIBLE_DUPLICATE":
        values = _duplicate_facts(finding)
    elif rule == "R1_REQUIRED_DETAILS":
        e = finding.evidence
        if (
            finding.field_key == "supplier.trn"
            and finding.message_template_id == "r1.tax_identifier_extraction_gap"
            and e.get("field_key") == finding.field_key
            and e.get("field_state") == "extraction_gap"
            and e.get("source_document_absence_confirmed") is False
        ):
            # Existing verify_supplier_details template is safe; "missing" would
            # authorize an unsupported corrected-invoice request.
            values = {"supplier_trn_status": "uncertain"}
    if values is None:
        return None
    return FindingContext(
        scope=finding.scope,
        facts=tuple(
            Fact(id=role, role=role, value=value, scope=finding.scope, source="rule")
            for role, value in values.items()
        ),
    )


@dataclass(frozen=True, slots=True)
class ScopedRuleEvidence:
    """Minimal read-only source; authenticated lookup implementations remain I.06."""

    context: FindingContext

    def available_tools(self, context: FindingContext) -> tuple[ToolName, ...]:
        if context == self.context and context.scope.rule_id == "R2_VAT_ARITHMETIC":
            if any(f.role == "expected_vat" and f.source == "rule" for f in context.facts):
                return ("vat_calculator",)
        return ()

    async def supplier_lookup(self, context: FindingContext) -> ToolResult:
        return ToolResult(scope=context.scope, status="unavailable", facts=())

    async def similar_invoices(self, context: FindingContext) -> ToolResult:
        return ToolResult(scope=context.scope, status="unavailable", facts=())

    async def rule_source_lookup(self, context: FindingContext) -> ToolResult:
        # Provisional rules do not establish approved legal sources.
        return ToolResult(scope=context.scope, status="unavailable", facts=())

    async def vat_calculator(self, context: FindingContext) -> ToolResult:
        # Read existing deterministic recomputation only. No model-supplied
        # operands, no duplicate arithmetic engine and no cross-finding access.
        if context != self.context or context.scope.rule_id != "R2_VAT_ARITHMETIC":
            return ToolResult(scope=context.scope, status="unavailable", facts=())
        facts = tuple(
            Fact(
                id="calc:" + fact.id, role="recomputed_vat", value=fact.value,
                scope=context.scope, source="vat_calculator",
            )
            for fact in context.facts if fact.role == "expected_vat"
        )
        return ToolResult(
            scope=context.scope, status="found" if facts else "unavailable", facts=facts,
        )


@dataclass(frozen=True, slots=True)
class BridgeResult:
    snapshot: RunSnapshot | None
    recommendation: CheckedRecommendation
    disposition: Literal["skipped", "investigated"]

    @property
    def report_authorized(self) -> Literal[False]:
        # Guard verification is not legal approval, recipient authorization or
        # proof that the attempt is still current at publication.
        return False


async def investigate_finding(
    *,
    finding: TrustedFinding,
    run_id: str,
    adapter: LLMAdapter,
    budget: InvestigatorBudget,
    checkpoint: Checkpoint,
) -> BridgeResult:
    """Reuse the worker's existing ledger; caller owns checkpoint/commit atomicity."""
    context = prepare_context(finding)
    if context is None:
        return BridgeResult(None, manual_review(), "skipped")
    result = await investigate_checked(
        run_id=run_id, context=context, adapter=adapter,
        source=ScopedRuleEvidence(context), budget=budget, checkpoint=checkpoint,
    )
    return BridgeResult(result.snapshot, result.recommendation, "investigated")
