# A.06 — Demo extraction smoke (narrow golden slice)

Owner Roxy · P0 demo · Status: Validating

Goal: prove the extraction → independent OCR → reliability gate → confirmed VAT geometry on two generated single-page synthetic invoices (AED 150.00 subtotal, 5% VAT; correct 7.50 vs deliberately printed 7.00). Actual printed amounts must be retained; a faithful wrong amount is eligible for R2, not repaired. The CLI compares only explicit golden expectations, not production tax rules. No DB/API/worker changes, no real invoice upload, no user data, no automatic sharing. Ibrahim owns I.04/I.05 production VAT rules and worker, currently not implemented on canonical main. Do not duplicate or bypass them.

Acceptance: reproducible PNG fixtures, generate-only mode, local Tesseract gate using known fixture values explicitly labelled oracle (not AI), opt-in live OpenAI transport with configured model and credential, bounded reads, strict financial/line comparisons, confirmed VAT box, sanitized JSON and nonzero failure exit. Unit tests use injected fakes; actual model test and final app integration separate. Live mode sends synthetic generated image only; no arbitrary input path. No secret committed or printed. Do not claim actual provider verification from mocked tests.

Preflight: latest canonical/fork main d3d7883; no planned overlaps with upstream #16 and fork #58/#59; independent fork-only PR, no upstream handoff until approved. Local container Tesseract observed same header/data/subtotal paragraph on tuned fixture, exact final implementation CI and live provider run pending.

Implementation: fixed synthetic PNG generator, known-answer local OCR acceptance and explicit live OpenAI extraction acceptance (max two admissions per case), comparison of printed line/total amounts, R2 evidence readiness and VAT-total row geometry, sanitized diagnostics and nonzero failure. No production rule or worker implementation. Run from api/: `uv run python -m app.services.extraction_demo --output-dir ./data/demo-golden` (real OCR + oracle, no LLM); `uv run python -m app.services.extraction_demo --live` with configured provider/model/key for real model extraction; `--generate-only --output-dir ./data/demo-golden` for images only. Unit tests and optional actual Tesseract test added. At initial implementation, the live provider call and CI were pending; see the dated evidence below for the subsequent runs. I.04/I.05 and the worker/API endpoints are now implemented on canonical main. A deterministic-mock PostgreSQL pipeline test exercises the real worker, current-attempt persistence, checked Investigator boundary and bilingual report endpoints. This is not a live-provider end-to-end run: actual upload-to-report processing with a configured vision provider, plus a sanitized reproducible live-provider result, remains outstanding. The API's default mock provider intentionally fails closed for real uploads.

## Dec 6 review response and validation evidence

- User-operated Mac run of `uv run python -m app.services.extraction_demo --live` (not oracle mode) was reported in chat on Dec 6. The following is a sanitized transcription of the reported JSON fields, not a new provider run or a CI artifact. Both rows reported `synthetic: true`, `mode: live`, `passed: true`, `golden_values_match: true`, `r2_ready: true`, `confirmed_vat_box: true`, `issues: []`, `admitted_model_calls: 1`, `retry_outcome: not_needed_or_unsupported`, `ocr_error: null`.

| Case | Observed printed VAT (fils) | Expected arithmetic VAT (fils) | Difference (fils) |
|---|---:|---:|---:|
| correct | 750 | 750 | 0 |
| mismatch | 700 | 750 | -50 |

No credential, source image, customer data or provider response body retained here. This verifies synthetic extraction/geometry only, not production compliance or full upload/worker/report acceptance. Original samples omit TRN/date, so R1 can flag both.

- Prior reviewer-reported backend CI: 178 passed, 2 skipped because Tesseract absent. Backend CI now installs `tesseract-ocr` and `tesseract-ocr-eng`, verifies English data, and the two actual OCR tests fail rather than skip in CI if unavailable. Local optional skipping remains explicit. CI uses oracle mode with real OCR; no CI provider credential required. Latest CI pending.
- Shared workflow file also edited in teammate I.04/I.05 branch; insertion is between unchanged backend steps, no replacement of teammate config. Coordinate/recheck when backend merges. Merge upstream #22 first, sync #21 to resulting canonical main without force push, rerun full checks and both actual OCR cases on the combined code before merge.
