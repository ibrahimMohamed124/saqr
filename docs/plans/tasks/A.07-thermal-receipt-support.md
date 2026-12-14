# A.07 — Thermal receipt extraction and evidence

- Owner: Shared (OCR/API), with Ibrahim review for the R2 evidence boundary | P0
- Status: Planning
- Base: canonical `main` at `9f6917a`; branch `codex/thermal-receipt-support`; no PR opened.
- Last verified checkpoint: collaboration preflight passed against canonical main; no upstream or fork open-PR overlaps found.

## Objective and references

Recognize the single-rate thermal receipt summary represented by the user's sample and surface independently corroborated printed totals in the invoice review. Never store or commit the user's invoice image or its OCR text.

References: [A.02 vision OCR](A.02-vision-ocr-alignment.md), [A.03 reliability](A.03-extraction-reliability.md), [invoice lifecycle](../../02-invoice-processing.md), [VAT and R2 boundary](../../04-backend-and-vat-rules.md), [collaboration protocol](../../27-collaboration-protocol.md).

## Scope and non-goals

- In scope: a bounded local reread of the receipt summary; exact, geometry-checked matching of its labels and monetary values to the typed extraction; a separate receipt-totals comparison exposed through the API and review UI; sanitized evidence status and synthetic regression coverage.
- Receipt-summary evidence does not pass the existing line-level R2 gate or change `NEEDS_MANUAL_REVIEW` to `READY`. R2 still requires the independently corroborated line table described in A.03.
- Missing, conflicting, low-confidence, or unmatched values remain unknown and keep the invoice in manual review. PDF/JPG conversion, currency inference, thresholds, rounding/tolerance, VAT law, rule severity, and non-receipt table acceptance stay unchanged.
- The receipt summary alone cannot bypass line-item arithmetic or establish a legal tax result. No real invoice data, provider credentials, raw OCR output, or user-specific values enter fixtures or logs.

## Implementation

1. Inspect the current canonical OCR, alignment, reliability and R2 contracts.
2. Add a bounded thermal-receipt reader with exact token/value checks and normalized page geometry; allow OCR variation only when a localized reread independently confirms identical values and positions.
3. Match the candidate subtotal, VAT, and total only when each printed value is read independently and agrees exactly with the candidate; keep arithmetic comparison separate from source recognition.
4. Expose a verified receipt-summary DTO while preserving the existing R2 gate and manual-review state; do not manufacture values or suppress an unresolved issue.
5. Add synthetic fixtures and focused tests for the receipt layout, malformed/duplicate summary rows, OCR variation, mismatched amounts, unsupported structures, and manual-review fallback.

## Acceptance and validation

- A synthetic thermal receipt with exact independently recognized summary values exposes a verified receipt-totals comparison in invoice review.
- A summary-only receipt remains manual review; it never passes the line-level R2 evidence gate. Conflicting, low-confidence, duplicate, or non-AED evidence is not exposed as verified.
- The ordinary six-column invoice path and its existing conflict/ambiguity protections remain unchanged.
- Run only focused backend checks needed for this change; record exact commands and outcomes below. Do not claim a live-provider or real-invoice evaluation.

## Validation and handoff

- Initial evidence: the user's uploaded receipt is 720×1280; Tesseract recognized words but the exact thermal-summary header matcher did not recognize its header. A synthetic local probe is required; the user's image stays private and uncommitted.
- Product boundary: this task does not change VAT arithmetic rules or their open tolerance/rounding decision. Any claim of legal compliance remains outside scope.
- Validation: pending.
