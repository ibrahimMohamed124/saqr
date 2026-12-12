# A.08–A.09 — Synthetic invoice evaluation dataset and harness

Owner: Roxy · Status: Dataset, oracle scorer and actual-app API runner implemented on the `feat/actual-app-evaluation-runner` branch; first operator-run live benchmark remains pending. The CI OCR/reliability smoke uses a known synthetic oracle and is not an AI accuracy benchmark.

## Acceptance

- Generate fixed synthetic invoice documents, explicit printed-field oracle, expected provisional rule/field pairs, known amount regions and contextual prerequisites. Cover clear, VAT/subtotal/grand errors, missing TRN, duplicate, large purchase missing record, degraded input, layout, Arabic, multiple pages. Duplicate requires a separate same-client prior upload; large purchase requires absence of an accepted attached record. Not tax advice or approved legal rules.
- Provide generate-only, real OCR with known-answer candidate (not AI), opt-in real provider extraction mode, offline scoring of sanitized app observations, and an automated runner that submits the fixed fixtures through the actual local HTTP API. No arbitrary image input or credentials in output. Real extraction measures exact field fidelity, readiness and geometry; rule metrics come only from actual app responses, never from the printed oracle. Missing/failed cases remain visible. Unknown usage/cost stays unknown. Use bounded calls, no automatic sending, and no customer data.
- The actual-app runner uses one fresh client and batch, submits one synthetic fixture at a time, and waits for each terminal invoice state before continuing. This ordering is required for TC06 to see TC01 as an earlier same-client invoice. TC07 is a new invoice with no supporting record uploaded by the runner.
- The runner accepts loopback API addresses only. The API currently has no authentication or tenant isolation; do not point it at a public/remote service or use customer data. It leaves its synthetic client, batch, invoices and stored pages in the local database/storage for inspection and manual cleanup.
- Arabic fixture requires a suitable local Arabic font/shaping; multi-page canonical image evaluation is not proof of PDF upload path. Unavailable fixture renders are explicit errors. Document unsupported layout/Arabic/manual review transparently.
- Unit tests cover fixture truth, arithmetic, context, geometry, scoring, missing/extra findings, unavailable metrics, runner ordering, scope validation, non-loopback rejection and error handling. CI must pass before handoff. The first real-provider run and physical-device rehearsal remain operator-owned.
- Provisional rules pinned to the current engineering ruleset version `demo-provisional-2026-12-03`: tolerance 1 fils, threshold 1000000 fils inclusive, R1 extraction gap (not verified absence), R4 same-client possible duplicate, not fraud. Reconcile with approved product/legal policy before any compliance claim.

## Usage from `api/`

Generate the ten non-Arabic cases with the fixed renderer:

```bash
uv run python -m app.services.evaluation_harness --generate-only --output-dir data/eval \
  --case TC01 --case TC02 --case TC03 --case TC04 --case TC05 \
  --case TC06 --case TC07 --case TC08 --case TC09 --case TC11
```

For all eleven fixtures, supply `--arabic-font /path/to/Arabic-capable.ttf` and omit the case filters. This requires Pillow RAQM. TC10 is bilingual (English financial table plus Arabic headings), not full RTL coverage. The output manifest includes the printed oracle (null for deliberately obscured TC08), expected rule/field pairs, prerequisites, amount-region ground truth and filenames. Use synthetic samples only.

Run `--ocr-oracle` for actual local Tesseract OCR with known answers (not AI). Run `--live` for extraction with the configured OpenAI model and Tesseract, using `LLM_PROVIDER=openai`, `LLM_MODEL` and `LLM_API_KEY`. No arbitrary input file is accepted. Each case uses the bounded extraction reliability budget. This mode measures extraction fidelity and geometry only; it does not execute the backend worker or R1–R4. Unknown usage and cost remain null.

### Automated actual-app evaluation

Start the local PostgreSQL database and the API on loopback, run Alembic migrations, and configure the API process with a vision-capable provider, Tesseract English/Arabic data and the desired OCR confidence threshold. Use synthetic fixtures only. Then run:

```bash
uv run python -m app.services.actual_app_evaluation \
  --base-url http://127.0.0.1:8000/api/v1 \
  --output-dir data/eval-actual \
  --arabic-font /path/to/Arabic-capable.ttf
```

The runner creates a fresh synthetic client and batch, uploads the 11 fixtures sequentially, polls each invoice until READY / NEEDS_MANUAL_REVIEW / FAILED, fetches the persisted findings, and automatically scores the actual application observations. It writes:

- `observations.json`: sanitized actual statuses and rule/field findings only; no invoice/client IDs, extraction values or document text.
- `scoring-report.json`: R1–R4 finding precision/recall, false-positive invoice rate, review/failed/abstention counts and coverage.
- `manifest.json`: synthetic printed oracle, expected findings and geometry, kept separate from observations.
- `run-report.json`: case processing times, scoring summary and explicit measurement limitations.

The runner refuses non-loopback hosts because API data routes are unauthenticated. It never uploads a CheckRecord, so TC07's no-record prerequisite is known by construction. TC06 is context-scored only when TC01 completed READY first in the same new client/batch. To run only TC06, include both `--case TC01 --case TC06`. A failed or manual-review outcome is retained rather than fabricated into a success. The created synthetic DB rows and uploaded files are not deleted automatically.

Offline scoring remains available for externally collected sanitized observations:

```bash
uv run python -m app.services.evaluation_harness --score-app observations.json
```

This scorer accepts operator-supplied observations; it is not itself an API runner. Missing cases and unverified context cannot pass. Optional-layout review is reported as abstention, not a true negative. Metrics apply only to measured/evaluable cases; inspect coverage and failed cases alongside every score.

## Validation and evidence boundary

The runner's mocked HTTP tests verify sequential ordering, TC06 prerequisite handling, TC07 context marking, response scoping and sanitized output. They do not prove the vision provider, OCR engine, API worker or database works end-to-end. The first operator-run actual-app evaluation is the required evidence for that claim.

Do not present OCR-oracle accuracy as model accuracy, unit-test pass rate as rule precision/recall, or a local synthetic benchmark as UAE VAT legal compliance. The live-provider run and actual browser upload are separate from the CI Tesseract OCR-oracle smoke. Do not report model usage/cost when the provider does not return it.
