# A.07 — Thermal receipt extraction and evidence

- Owner: Shared (OCR/API), with Ibrahim review for the R2 evidence boundary | P0
- Status: Planning
- Base: canonical `main` at `9f6917a`; branch `codex/thermal-receipt-support`; no PR opened.
- Last verified checkpoint: collaboration preflight passed against canonical main; no upstream or fork open-PR overlaps found.

## Objective and references

Recognize the supported single-rate thermal receipt layout represented by the user's sample: separated product/code and quantity rows, plus a printed VAT summary. Improve receipt extraction so the existing live flow can corroborate source values and run the applicable deterministic checks. Never store or commit the user's invoice image or its OCR text.

References: [A.02 vision OCR](A.02-vision-ocr-alignment.md), [A.03 reliability](A.03-extraction-reliability.md), [invoice lifecycle](../../02-invoice-processing.md), [VAT and R2 boundary](../../04-backend-and-vat-rules.md), [collaboration protocol](../../27-collaboration-protocol.md).

## Scope and non-goals

- In scope: a bounded local OCR pass for the receipt layout; exact, geometry-checked matching of the printed VAT summary and item rows to the typed extraction; a receipt-specific evidence path that lets R2 recompute only from independently corroborated line values; sanitized evidence status and synthetic regression coverage.
- Missing, conflicting, low-confidence, or unmatched values remain unknown and keep the invoice in manual review. PDF/JPG conversion, currency inference, thresholds, rounding/tolerance, VAT law, rule severity, and non-receipt table acceptance stay unchanged.
- The receipt summary alone cannot bypass line-item arithmetic or establish a legal tax result. No real invoice data, provider credentials, raw OCR output, or user-specific values enter fixtures or logs.

## Implementation

1. Inspect the current canonical OCR, alignment, reliability and R2 contracts.
2. Add a bounded thermal-receipt reader with exact token/value checks and normalized page geometry; allow OCR variation only when a localized reread independently confirms identical values and positions.
3. Accept a receipt evidence profile only when each line's quantity, unit price, taxable amount, VAT rate, and printed totals match the candidate and the existing integer-fils arithmetic path can recompute it.
4. Keep ambiguous/missing date, supplier, TRN, currency, line, or summary facts in their existing explicit state; do not manufacture values or suppress an unresolved issue relevant to R2.
5. Add synthetic fixtures and focused tests for the receipt layout, malformed/duplicate summary rows, OCR variation, mismatched amounts, unsupported structures, and manual-review fallback.

## Acceptance and validation

- A synthetic thermal receipt with exact independently recognized values reaches the existing R2 arithmetic evaluator using unchanged money rules.
- A summary-only receipt, an unreadable/misaligned item row, a conflicting duplicate value, or a non-AED/ambiguous receipt remains manual review.
- The ordinary six-column invoice path and its existing conflict/ambiguity protections remain unchanged.
- Run only focused backend checks needed for this change; record exact commands and outcomes below. Do not claim a live-provider or real-invoice evaluation.

## Validation and handoff

- Initial evidence: the user's uploaded receipt is 720×1280; Tesseract recognized words but the exact thermal-summary header matcher did not recognize its header. A synthetic local probe is required; the user's image stays private and uncommitted.
- Product boundary: this task does not change VAT arithmetic rules or their open tolerance/rounding decision. Any claim of legal compliance remains outside scope.
- Validation: pending.
