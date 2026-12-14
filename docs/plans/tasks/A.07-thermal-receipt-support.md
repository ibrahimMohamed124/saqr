# A.07 — Thermal receipt extraction and evidence

- Owner: Shared (OCR/API), with Ibrahim review for the R2 evidence boundary | P0
- Status: Initial receipt-summary implementation merged in PR #46; this branch adds the separately gated R2 item-evidence follow-up.
- Base: canonical `main` at `9f6917a`; branch `codex/thermal-receipt-only`; [PR #46](https://github.com/ibrahimMohamed124/saqr/pull/46).
- Last verified checkpoint: PR preflight passed against canonical main; no open-PR overlaps found. The Roxy fork rejected mirror synchronization and branch push for lack of write permission, so the requested draft PR targets canonical main.

## Objective and references

Recognize the single-rate thermal receipt summary represented by the user's sample and surface independently corroborated printed totals in the invoice review. Never store or commit the user's invoice image or its OCR text.

References: [A.02 vision OCR](A.02-vision-ocr-alignment.md), [A.03 reliability](A.03-extraction-reliability.md), [invoice lifecycle](../../02-invoice-processing.md), [VAT and R2 boundary](../../04-backend-and-vat-rules.md), [collaboration protocol](../../27-collaboration-protocol.md).

## Scope and non-goals

- In scope: a bounded local reread of the receipt summary; exact, geometry-checked matching of its labels and monetary values to the typed extraction; a separate receipt-totals comparison exposed through the API and review UI; sanitized evidence status and synthetic regression coverage.
- Receipt-summary evidence alone never passes R2 or changes invoice lifecycle state. A receipt may become R2-eligible only when the independently reread single-rate header/values and `TOTAL IN AED` match the candidate, every item is matched from its two-line description and `quantity x unit price taxable amount` pattern, item taxable amounts sum exactly to the printed `W/O VAT` subtotal, and each item's extracted rate matches the one printed rate. This is a source-evidence gate, not an invoice READY decision.
- Missing, conflicting, low-confidence, or unmatched values remain unknown and keep the invoice in manual review. PDF/JPG conversion, currency inference, thresholds, rounding/tolerance, VAT law, rule severity, and non-receipt table acceptance stay unchanged.
- The receipt summary alone cannot bypass line-item arithmetic or establish a legal tax result. No real invoice data, provider credentials, raw OCR output, or user-specific values enter fixtures or logs.

## Implementation

1. Inspect the current canonical OCR, alignment, reliability and R2 contracts.
2. Add a bounded thermal-receipt reader with exact token/value checks and normalized page geometry; allow OCR variation only when a localized reread independently confirms identical values and positions.
3. Match the candidate subtotal, VAT, and total only when each printed value is read independently and agrees exactly with the candidate; keep arithmetic comparison separate from source recognition.
4. Expose a verified receipt-summary DTO while preserving the existing R2 gate and manual-review state; do not manufacture values or suppress an unresolved issue.
5. Add synthetic regression coverage for a recognized receipt summary while preserving manual-review fallback.

## Acceptance and validation

- A synthetic thermal receipt with exact independently recognized summary values and matching OCR item rows can pass `r2_ready`; a summary-only receipt remains manual review.
- Conflicting or low-confidence values, mismatched candidate totals, incomplete items, item/subtotal differences, missing rate evidence, or non-AED input remain manual review.
- A printed arithmetic discrepancy is preserved for R2 evaluation; source extraction does not adjust the printed subtotal, VAT, or total.
- The ordinary six-column invoice path and its existing conflict/ambiguity protections remain unchanged. A corroborated `Bill #` may satisfy invoice-number source alignment; only the exact associated missing-number warning is ignored, never unrelated extraction warnings.
- Focused validation: `uv run pytest tests/test_extraction_reliability.py -q` (36 passed); `uv run ruff check` over changed API files (passed); `npm test -- --run tests/unit/decode.test.ts` (19 passed); `npx eslint` over changed frontend files (passed); `npx tsc --noEmit` (passed).
- Visual review: product screen remains the existing invoice-detail route; no new route. Full mobile layout/screenshot audit was not run because its configured browser run uses mock mode, which is outside the user's live-mode preference. Human visual review remains pending.

## Validation and handoff

- Initial evidence: the user's uploaded receipt is 720×1280; standard OCR recognized words but missed the thermal-summary header. A bounded PSM 6 reread plus a localized crop was confirmed against the supplied receipt in a sanitized local OCR smoke; raw OCR and the image stay private and uncommitted.
- Product boundary: this task does not change VAT arithmetic rules or their open tolerance/rounding decision. Any claim of legal compliance remains outside scope.
- Validation: The synthetic reliability case confirms summary totals can be surfaced while line-table readiness stays false. Live-provider extraction and end-to-end runtime with the user's configured database were not run. The existing dirty checkout was preserved; changes are isolated in this linked worktree and branch.
