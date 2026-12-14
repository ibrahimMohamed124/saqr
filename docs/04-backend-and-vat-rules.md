# 04 — Backend design and deterministic VAT rules

> **Design basis:** The current backend contracts and the approved invoice/report behaviour documented across this directory. Implementation decisions that close schema ambiguities are centralized in [26 — Backend execution contract](26-backend-execution-contract.md).

## Backend module proposal

The design proposes logical module boundaries. Adapt names to the actual repository rather than forcing a directory migration. The report-related paths below replace the former supplier-message module names.

```text
api/
  app/
    main.py
    api/v1/
      clients.py
      batches.py
      invoices.py
      findings.py
      reports.py
    core/
      config.py
      errors.py
      logging.py
    schemas/
      client.py
      invoice.py
      batch.py
      finding.py
      agent.py
      client_report.py
      supplier_note.py
    models/
      client.py
      batch.py
      invoice.py
      finding.py
      agent_run.py
      client_report.py
      supplier_note.py
    services/
      processing.py
      extraction.py
      normalization.py
      arithmetic.py
      field_alignment.py
      risk.py
      client_report.py
    rules/
      engine.py
      required_details.py
      vat_arithmetic.py
      check_record.py
      duplicate.py
      config.yaml
    agent/
      investigator.py
      tools.py
      number_guard.py
      prompts/
    integrations/
      llm_provider.py
      ocr_tesseract.py
      tts_elevenlabs.py
    repositories/
  tests/
  migrations/
```

## Extraction contract

The vision model should return strict structured data, not prose. Validate using Pydantic. Unknown/unreadable fields remain `null` and must not be guessed. Raw provider output, if retained for debugging, must be access-restricted and sensitive values redacted.

```text
InvoiceExtraction = {
    "document_label": str | None,
    "supplier": {"name": str | None, "address": str | None, "trn": str | None},
    "buyer": {"name": str | None, "address": str | None, "trn": str | None},
    "invoice_number": str | None,
    "invoice_date": date | None,
    "currency": "AED" | "other" | None,
    "line_items": [
        {
            "description": str | None,
            "quantity": number | None,
            "unit_price_fils": int | None,
            "taxable_amount_fils": int | None,
            "vat_rate": number | None,
            "vat_amount_fils": int | None,
        }
    ],
    "subtotal_fils": int | None,
    "total_vat_fils": int | None,
    "grand_total_fils": int | None,
    "source_language": "en" | "ar" | "mixed" | "unknown",
    "extraction_warnings": [str],
}
```

The schema can be simplified for the demo only if all fields required by enabled rules remain available. Convert both Arabic-Indic and Eastern Arabic-Indic digits to canonical numeric values in backend code before arithmetic.

A.01 implementation: `app/schemas/extraction.py` is the strict unverified candidate DTO; `app/integrations/llm_provider.py` exposes an injected transport and one bounded request; `app/services/extraction.py` composes the versioned invoice-reading prompt and validates JSON. It does not establish source accuracy, legal applicability, OCR geometry, normalized supplier identity, or database projections. Retail receipts and simplified invoices can be read by the same schema; missing fields remain null and rule applicability must be established independently. Provider/model selection remains open; see [A.01](plans/tasks/A.01-extraction-foundation.md). A.02 adds an opt-in Responses reference transport and a local OCR/alignment service. It consumes the exact stored canonical page bytes for any input source, returns unverified extraction plus page-relative field boxes, and never assigns a finding or risk. The alignment keys refer to candidate fields (flat totals); reconcile with the backend's normalized `totals.*` rule keys at the I.04/I.06 integration boundary rather than guessing which finding belongs to which box. See [A.02](plans/tasks/A.02-vision-ocr-alignment.md).

## Normalization and arithmetic validation

1. Preserve original source/display text.
2. Normalize Unicode, Arabic digit forms, whitespace and punctuation in a separate canonical value.
3. Recompute each line's taxable amount and VAT using extracted quantity, unit price and the configured VAT rate/rounding policy.
4. Compare recomputed subtotal, VAT total and grand total with extracted totals.
5. Keep tolerance and rounding policy explicit in configuration. Do not silently mutate extracted values to make totals match.
6. Distinguish extraction reliability (whether observed values faithfully reflect the document) from business validity (whether the document's arithmetic is correct). An arithmetic mismatch is a reason to inspect evidence, not proof of extraction failure.
7. If source values are uncertain, retry extraction at most once with targeted feedback within B.04. If still unreliable, transition to `NEEDS_MANUAL_REVIEW`. If values are reliably extracted under an agreed evidence policy, preserve them and allow R2 to evaluate the mismatch.

A.03 implements a provisional, scoped source-evidence gate in `app/services/extraction_reliability.py`. The gate exposes field-level observations and a specifically named `r2_ready`, not invoice READY. A uniquely role-anchored OCR match must survive conflicting occurrences; unknown fields are not confirmed absent. The ordinary invoice path requires explicit AED evidence, corroborated nonnegative subtotal/VAT/grand total, and a complete independently matched single-page six-column line table with role/column geometry. A bounded thermal-receipt path additionally supports the single-rate `VAT / W/O VAT / VAT Val. / WITH VAT` summary only when its header and `TOTAL IN AED` anchor are independently reread at the confidence threshold and all four summary values match the model extraction. Receipt items must each be independently matched in order from their description row and `quantity x unit price taxable amount` row; the item taxable amounts must sum exactly to the corroborated `W/O VAT` subtotal, and each item rate must match the printed single rate. The printed summary's own subtotal+VAT arithmetic result is retained for R2; the gate never repairs totals. Only an exact missing-invoice-number warning is ignored when `Bill #` itself is corroborated; every other warning still requires review. Unsupported/multi-page layouts, summary-only receipts, missing item evidence or conflicting values remain review; do not treat a missing box as missing legal detail. One targeted reread may use the original independent OCR and a controlled field-key prompt under an explicit stage budget, not repeated-model agreement. Full B.04, live accuracy and backend owner approval remain open; see [A.03](plans/tasks/A.03-extraction-reliability.md).

**Required acceptance / open implementation decision:** backend and product owners must agree how source reliability is established (e.g. corroborating OCR or targeted reread with uncertainty handled explicitly). Repeated model agreement alone is not proof of accuracy. Add paired synthetic fixtures: faithfully extracted wrong VAT reaches R2; unreadable/conflicting evidence goes to manual review. No new rounding, threshold, legal or severity policy is approved by this engineering change.

**Money representation:** 1 AED = 100 fils. Use integer fils through extraction DTOs, persistence, calculation, API values and risk aggregation. Format AED only at the presentation edge. Never use floating-point storage for money.

**Open decision:** the applicable VAT rounding behaviour and tolerated arithmetic difference must be confirmed and encoded once.

## Four deterministic rules

The LLM does not determine whether any rule passes. Each rule should be a pure function over validated invoice facts plus a versioned rule configuration.

| Rule | Design intent | Output |
|---|---|---|
| `R1_REQUIRED_DETAILS` | Check required invoice details, including required supplier/buyer identification fields such as TRN where applicable. Exact mandatory field list comes from approved configuration. | Finding or pass; field key; evidence; severity |
| `R2_VAT_ARITHMETIC` | Compare recomputed taxable amounts, VAT and totals with invoice values. | Arithmetic mismatch finding with computed-vs-extracted facts |
| `R3_CHECK_RECORD` | For purchases at or above AED 10,000, check whether the required verification/check record exists. | Missing-record finding or pass, subject to confirmed legal source |
| `R4_POSSIBLE_DUPLICATE` | Compare supplier identity, invoice number/date, amount and configured signals against known invoices. | Possible-duplicate finding with candidate references and confidence |

### Regulatory validation gate — do not bypass

The source PRD refers to FTA Decision No. 13 of 2026, but the current engineering design does **not** provide every mandatory field, exception, effective date, required record format, threshold interpretation or severity mapping. Before treating R1–R4 as legal checks, the team must:

- confirm the exact applicable authority text and relevant effective dates;
- decide the exact rule cases and exceptions with the product/legal owner;
- cite the authoritative source in configuration;
- version the approved rule configuration; and
- build tests from approved examples.

Do not infer missing legal requirements from this file. This is an engineering design, not tax advice.

## Provisional configuration example (engineering fixtures only)

The API configuration contains runnable, explicitly provisional values for deterministic engineering tests. They are **not approved legal/product decisions**; do not present them as approved UAE tax requirements.

```yaml
ruleset_version: "demo-provisional-2026-12-03"
status: "provisional"
currency: "AED"
money:
  minor_unit: "fils"
  rounding: "ROUND_HALF_UP"
  arithmetic_tolerance_fils: 1
thresholds:
  large_purchase_fils: 1000000
checks:
  required_details:
    enabled: true
    required_fields:
      - invoice_number
      - invoice_date
      - supplier.name
      - supplier.trn
      - buyer.name
      - buyer.trn
      - totals.total_vat_fils
      - totals.grand_total_fils
    source_ref: "PENDING_FTA_LEGAL_REVIEW"
  vat_arithmetic:
    enabled: true
    tolerance_fils: 1
    rounding: "ROUND_HALF_UP"
  check_record:
    enabled: true
    input_fact: "check_record_attached"
    threshold_fils: 1000000
    comparison: "greater_than_or_equal"
    accepted_document_kinds: ["purchase_verification_record"]
    source_ref: "PENDING_FTA_LEGAL_REVIEW"
  possible_duplicate:
    enabled: true
    scope: "same_client_all_batches"
    match_threshold: 0.90
    minimum_comparable_signals: 2
    weights:
      invoice_number: 0.40
      invoice_date: 0.20
      grand_total_fils: 0.40
severity_map:
  missing_required_tax_identifier: "HIGH"
  missing_required_detail: "MEDIUM"
  vat_total_mismatch: "HIGH"
  missing_large_purchase_record: "MEDIUM"
  possible_duplicate: "MEDIUM"
```

Before customer-facing legal claims, confirm the threshold boundary, arithmetic tolerance, duplicate match threshold, mandatory fields, accepted record types and severity mapping with the product/legal owner. Each result must store rule ID, outcome, severity, evidence, source reference, ruleset version and computed facts. The provisional fixture assigns HIGH to a missing supplier/buyer TRN and MEDIUM to other missing required details. See [26](26-backend-execution-contract.md) for supplier identity, R4 scope, R3 input and R2 risk semantics.

## Risk aggregation

The product counter represents input VAT on HIGH and MEDIUM invoices. Proposed aggregation: count an invoice **once**, not once per finding, when it has at least one open HIGH/MEDIUM finding. If P1 finding acceptance is enabled, recompute against the remaining open findings; remove the invoice's contribution only when no qualifying open finding remains. Keep accepted findings and notes in the audit trail.

Illustrative pseudocode (the API owns this calculation):

```python
qualifying_invoices = [
    invoice
    for invoice in batch.invoices
    if invoice.status == "READY"
    and any(
        finding.status == "OPEN"
        and finding.severity in {"HIGH", "MEDIUM"}
        for finding in invoice.findings
    )
]

# Each qualifying invoice contributes at most once, regardless of finding count.
batch_vat_at_risk_fils = sum(
    invoice.input_vat_fils
    for invoice in qualifying_invoices
    if invoice.input_vat_fils is not None
)
vat_at_risk_unquantified_invoice_count = sum(
    1 for invoice in qualifying_invoices if invoice.input_vat_fils is None
)
```

A null extracted VAT amount remains unknown: it contributes nothing to the numeric sum and increments the unquantified invoice count. Never replace it with zero or recomputed VAT.

The API owns this calculation; the client only displays the returned amount.

## Separation requirements

- The rule engine owns rule outcome and severity.
- The agent owns only permitted action selection and concise explanation.
- The number guard owns acceptance/rejection of generated numeric text, including the final client report and supplier notes.
- The client-report service owns batch/supplier grouping, deterministic English/Arabic templates and report eligibility; it must not decide legal rule outcomes.
- The risk service owns the API-computed batch total.
- The frontend owns presentation/animation only.
- Supplier notes are content for the client to forward. No backend service sends them to suppliers.
