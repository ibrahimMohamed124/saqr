# Saqr API

## Local PostgreSQL and API

From the repository root, start PostgreSQL:

```bash
docker compose up -d db
```

Then run the API from `api/`:

```bash
cp .env.example .env
uv sync --locked --group dev
uv run alembic upgrade head
uv run fastapi dev app/main.py --host 127.0.0.1 --port 8000
```

The default `DATABASE_URL` targets the PostgreSQL Compose service. PostgreSQL is required; SQLite is not a supported fallback. The application and Alembic read `DATABASE_URL` through the same Settings model.

## Private invoice uploads

Invoice pages and R3 supporting records are stored outside the frontend public web root under `UPLOAD_DIR` (default: `api/data/uploads` when the API is started from this directory). Storage keys are opaque server-generated values; original upload names are metadata only and are never used as filesystem paths. Do not expose `UPLOAD_DIR` through a static-file mount. Runtime upload data is ignored by Git.

`POST /api/v1/batches/{batch_id}/invoices` accepts repeated multipart `files` parts: PDF, JPEG, PNG or WebP. Current engineering limits are 20 MiB per file, 20 MiB aggregate per multipart request plus bounded encoding overhead, 30 pages per PDF, 20 megapixels per canonical page and 20 invoices per batch. A request can contain multiple smaller files; split larger upload queues across requests. A multipage PDF is one invoice. PDF pages are rendered as canonical PNG at 144 DPI; raster EXIF orientation is applied before dimensions are stored. The canonical dimensions correspond to the page bytes returned by `GET /api/v1/invoices/{invoice_id}/pages/{page_index}`. Page indexes are zero-based.

Supporting R3 records use the separate `POST /api/v1/invoices/{invoice_id}/check-records` endpoint and are stored privately in their original supported format. The page endpoint returns `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`.

This demo API does not yet provide authentication or tenant isolation. A private filesystem path and private API route are not an authorization boundary; use synthetic data only until those controls are designed and implemented. General upload idempotency semantics also remain open; uploads do not currently implement an idempotency key.

## Processing, recovery and demo batch (I.05)

`POST /api/v1/batches/{batch_id}/invoices` now creates a queued `ProcessingAttempt` for every accepted invoice and dispatches in-process background work. Each worker owns its database sessions, records heartbeat/terminal state, runs source reliability and deterministic R1–R4 rules, and persists findings plus batch-level VAT-at-risk totals only while its attempt is still current. `POST /api/v1/invoices/{invoice_id}/retry` accepts only failed invoices with a retryable processing error, preserves the invoice ID and creates a linked attempt. Stale RUNNING attempts are marked retryable; a database-backed lifespan dispatcher redispatches current QUEUED attempts older than `PROCESSING_QUEUE_GRACE_SECONDS` (default 30 seconds) after a restart or lost in-process task. Late output from superseded attempts is discarded.

Attaching a CheckRecord commits the supporting document and queues a replacement processing attempt in the same database transaction. The previous attempt is superseded, so R3 is evaluated against the new persisted document-kind snapshot even when the first worker had already started or completed. The post-extraction R4 candidate read, evaluation and persistence are serialized with a lock on the owning Client row; provider/OCR calls stay outside that transaction.

`POST /api/v1/batches/{batch_id}/demo` seeds eight synthetic PNG invoices from `data/demo/manifest-v1.json`. It uses the same page storage, attempt lifecycle, reliability gate and rule/persistence path. Repeating the same seed returns HTTP 200 and the existing invoice IDs; a non-empty or different-seed batch returns HTTP 409. The synthetic adapters are demo-only and never selected for real uploads.

Real invoice processing requires `LLM_PROVIDER=openai`, a supported `LLM_MODEL`, `LLM_API_KEY`, `OCR_ENGINE=tesseract` and installed Tesseract language data. The example's `LLM_PROVIDER=mock` deliberately fails closed for real invoices with `PROVIDER_UNAVAILABLE`; it is not a silent mock-extraction fallback. Processing budgets and heartbeat/stale thresholds are configurable through the `PROCESSING_*` settings in `.env.example`.

FastAPI `BackgroundTasks` remains an in-process MVP dispatch mechanism, not a durable broker. The lifespan dispatcher recovers stale persisted QUEUED rows while the API is running and resumes them after restart, but production should move dispatch to a durable external queue/worker for stronger availability. The batch VAT-at-risk fields are persisted but not yet exposed through the complete batch DTO/API; that belongs to I.06.

## Checks

```bash
uv run pytest -q -rs
uv run ruff check .
uv run mypy app
uv run alembic check
```

PostgreSQL persistence, private uploads, the I.04 deterministic VAT/risk services and I.05 processing/retry/demo orchestration are implemented on the local feature branch. Run migrations before testing: `uv run alembic upgrade head`. R1–R4 YAML values are provisional engineering fixtures, not approved FTA/legal tax policy. Full-suite and PostgreSQL evidence is tracked in `docs/plans/tasks/I.04-deterministic-vat-rules.md` and `docs/plans/tasks/I.05-processing-recovery-and-demo.md`; the I.06 API/report/frontend contracts remain open. See `docs/26-backend-execution-contract.md` and `docs/plans/PLAN.md`.

## Migrations

```bash
uv run alembic upgrade head      # apply
uv run alembic current           # verify
uv run alembic revision --autogenerate -m "describe change"   # review manually before applying
```

Do not use `Base.metadata.create_all()` for deployed startup. Run Alembic migrations before release.

## AI extraction foundation (A.01)
`app.services.extraction.ExtractionService` takes an injected `LLMAdapter(provider, model, transport)`. Call `extract(tuple_of_canonical_VisionPage, timeout_seconds=..., max_output_tokens=...)` with one invoice's ordered image pages. Return value contains a strictly validated unverified candidate plus model/prompt/schema/usage/latency metadata. For future JSONB storage, use `candidate.model_dump(mode="json")` after the A.03 reliability gate. Do not treat `candidate` as a tax verdict. No concrete vendor transport or automatic mock fallback is configured by this task. Offline contract tests: `uv run pytest tests/test_extraction_schema.py tests/test_llm_extraction.py`. Real provider selection, canonical PDF/image pipeline, OCR, normalization and worker persistence are separate tasks.

## A.02 Vision + OCR
A.02 supplies `OpenAIResponsesTransport(api_key)` as an opt-in candidate; no model is selected automatically. A worker must explicitly construct `LLMAdapter("openai", chosen_model, OpenAIResponsesTransport(api_key))`, wrap it with `ExtractionService`, then call `await read_invoice(extraction, TesseractOCR("eng+ara"), pages, limits=PageLimits(...), timeout_seconds=..., max_output_tokens=..., min_confidence=...)` from `app.services.vision_ocr`. Import `PageLimits` from `app.services.canonical_pages`; pages must be validated upright canonical images from I.03, not original PDF bytes. Set measured limits before live use. Install Tesseract with both English and Arabic traineddata and verify `tesseract --list-langs`. Offline tests: `uv run pytest tests/test_vision_transport.py tests/test_ocr_alignment.py tests/test_vision_ocr_pipeline.py`. A successful candidate is not verified extraction or tax advice; the A.03 reliability gate and I.03/I.05 persistence must be integrated before live batch execution. Real provider calls require explicit approval, compatible configured model and authorized synthetic/redacted test images. Never commit keys or real receipts. Phase 6 viewer will display confirmed rule findings on these exact page images across camera, image upload and PDF upload; unconfirmed boxes omitted.

## A.03 Source reliability
Use `app.services.extraction_reliability.read_reliably` instead of calling `read_invoice` directly for the proposed R2 acceptance path. Supply the A.02 canonical pages, `PageLimits`, `ReliabilityBudget(timeout_seconds, max_output_tokens_per_call, max_total_output_tokens)` and measured OCR `min_confidence`. The result retains first/final extraction and assessments, OCR outcome, admitted model calls, reserved output allowances and sanitized retry outcome. `assessment.r2_ready` is only permission under the provisional source gate to hand off R2 arithmetic inputs; it is not a complete invoice approval, tax finding, or confirmation of absent fields. The initial table matcher is deliberately limited to one single-page six-column labelled LTR table; unsupported real layouts require manual review until evidence coverage improves. I.04 owner must approve policy and field-key projection before live integration. Offline tests: `uv run pytest tests/test_extraction_reliability.py` plus existing extraction/OCR tests. No live provider call required. Full B.04 accounting and real-fixture evaluation remain pending.

## A.04 Investigator runtime (B.01/B.02)
Construct a server-owned `FindingContext` with verified `Fact` objects and `FindingScope`, an explicitly configured `LLMAdapter`, authenticated `EvidenceSource`, and `InvestigatorBudget`. Call `await app.agent.investigator.investigate(run_id=..., context=..., adapter=..., source=..., budget=..., checkpoint=...)`. Tool inputs are bound server-side, and tool output must be scoped verified facts with explicit availability. `RunSnapshot` serializes ordered sanitized events; an optional async checkpoint sink must durably record admissions before effects in production. `recover_interrupted` closes unfinished snapshots to fallback, never replays. No database persistence, live evidence source or default model configured. The raw runtime recommendation is internal and unverified; use the checked B.03/B.04 entry point below for downstream validation. I.05/B.05 durability and measured production budget settings remain open. Offline tests: `uv run pytest tests/test_investigator_runtime.py tests/test_investigator_transport.py`.

## B.03/B.04 checked Investigator and shared budget
Create one `ExecutionBudget(ExecutionLimits(...), estimate_input=...)` per bounded pipeline/batch scope and inject it into every `LLMAdapter(..., execution_budget=shared)` used by A.03 extraction and the checked Investigator. Supply finite measured limits and a conservative provider/model-specific estimator covering images, instructions, context and schema. `run_batch(items, work, max_workers=...)` caps active invoice tasks and accepts at most 20 items. Use `investigate_checked` rather than raw `investigate` for recommendations. It verifies original scoped rule facts, rule/action/template compatibility, relationships and exact localized numeric tokens; unsupported evidence falls back to manual review. The returned `CheckedRecommendation` has EN/AR text, action, template/version, fact IDs and provisional report treatment; do not treat this as final tax or report eligibility. Persist checked result and terminal trace atomically in the future worker. Ledger records reservations separately from actual usage (unknown stays unknown), prevents duplicate correlated effects in one process, and stops new calls after measured overrun. No real provider/price/estimator defaults, no distributed quota. Offline tests: `uv run pytest tests/test_semantic_guard.py tests/test_execution_budget.py tests/test_extraction_reliability.py`.

## Integration boundary

The backend upload service produces and stores the canonical PNG pages; the AI canonical-page service validates those same ordered image bytes rather than independently rasterizing the original PDF. Connect stored page metadata and bytes to VisionPage in the processing worker. The live upload request has an aggregate size cap in addition to the per-file limit; reconcile the frontend upload queue with that cap before live acceptance. AI services are implemented as standalone components; the database-backed worker, rules integration, real provider evaluation and report generation remain separate acceptance gates.
