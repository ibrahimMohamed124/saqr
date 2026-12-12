# A.08–A.09 — Synthetic invoice evaluation dataset and harness

Owner: Roxy. Status: Implemented on canonical main; fixture/scoring tests are included in the current passing CI. Live-provider execution and actual-app observation scoring remain pending. Base: canonical main. Planned paths independent of active fork PRs #58–63 and Ibrahim I.04/I.05 as checked before edits. No production worker, API, rules, DB, CI or shared master-plan changes.

## Acceptance
- Generate fixed synthetic invoice documents, explicit printed-field oracle, expected provisional rule/field pairs, known amount regions and contextual prerequisites. Cover clear, VAT/subtotal/grand errors, missing TRN, duplicate, large purchase missing record, degraded input, layout, Arabic, multiple pages. Duplicate requires separate same-client prior upload; large purchase requires absence of accepted attached record. Not tax advice or approved legal rules.
- Provide generate-only, real OCR with known-answer candidate (not AI), opt-in real provider mode using existing extraction/reliability, and offline scoring of actual application observations once formal API lands. No arbitrary image input or credentials in output. Real extraction measures exact field fidelity, readiness and geometry; rule metrics only from supplied observed app results, never from oracle. Missing/failed cases visible; no fabricated success. Unknown usage/cost stays unknown. Use bounded calls, no auto sending, no actual customer data.
- Arabic fixture requires a suitable local Arabic font/shaping; multi-page canonical image evaluation is not proof of PDF upload path. Document unsupported layout/Arabic/manual review transparently.
- Unit tests for fixture truth, arithmetic, context, geometry, scoring, missing/extra findings, unavailable metrics, error handling. CI must pass before handoff. Live run and formal upload integration remain separate.
- Provisional rules pinned to Ibrahim I.04/I.05 ruleset demo-provisional-2026-12-03: tolerance 1 fils, threshold 1000000 fils inclusive, R1 extraction gap (not verified absence), R4 same-client possible duplicate, not fraud. Reconcile with final approved contract before actual app scoring.

## Usage from api/

Generate the ten non-Arabic cases with the fixed renderer:
```bash
uv run python -m app.services.evaluation_harness --generate-only --output-dir data/eval \
  --case TC01 --case TC02 --case TC03 --case TC04 --case TC05 \
  --case TC06 --case TC07 --case TC08 --case TC09 --case TC11
```
For all eleven supply `--arabic-font /path/to/Arabic-capable.ttf` and omit the case filters; requires Pillow RAQM and Tesseract eng+ara for real Arabic OCR. TC10 is bilingual (English financial table plus Arabic headings), not full RTL coverage. Unavailable fixture renders are explicit failures. The output manifest includes the printed oracle (null for deliberately obscured TC08), expected rule/field pairs, prerequisites, amount-region ground truth and filenames. Use synthetic samples only. TC06 is identical to TC01; upload as a separate invoice in the same client after TC01 is retained. TC07 must not have an accepted supporting record. Isolate other cases from unrelated prior invoices.

Run `--ocr-oracle` for actual local OCR with known answers (not AI). Run `--live --case TC01 --case TC02 --output-dir data/eval` for real OpenAI and Tesseract, using configured LLM_PROVIDER=openai, LLM_MODEL and LLM_API_KEY. No arbitrary input file. Each case uses existing bounded reliability budget (45s, at most 2 calls, 2048 output tokens per call). Report exact field accuracy only for live readable inputs; compare amount boxes against drawn glyph region and page. Separate R2-not-ready rate from application manual-review rate. Unknown aggregate token usage and cost remain null; no claim of provider pricing. Failed runs and unmeasured cases shown explicitly; metrics apply only to measured subset.

After I.06, collect sanitized actual app results from synthetic uploads (not model output or expected values) in a JSON file:
```json
{"dataset_version":"saqr-eval-v1","ruleset_version":"demo-provisional-2026-12-03","source":"actual_app","cases":[{"case_id":"TC01","status":"READY","findings":[],"context_verified":false}]}
```
Example shape only, not evidence. Each observed finding contains rule_id and field_key; context_verified must be true for duplicate/record tests after checking prerequisites. `uv run python -m app.services.evaluation_harness --score-app observations.json --case TC01` scores supplied observations, not an automated API run. Omit case filter for complete set. Missing cases and unverified context cannot pass; optional-layout review is reported as abstention, not a true negative. Finding precision/recall and false-positive invoice rate apply to observed/evaluable subset; inspect coverage and failure counts. No report/customer data, IDs, recipient or provider payload. Actual PDF canonicalization, full RTL, rules/worker API integration, investigator, and physical device tests remain outstanding.

## Validation
Focused unit tests added; CI pending. No actual provider, OCR or app scoring run performed by this connector. The previous A.06 live smoke is distinct evidence, not results of this new dataset.
