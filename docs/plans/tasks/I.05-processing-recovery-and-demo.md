# I.05 — Processing attempts, recovery and demo batch

**Owner:** Ibrahim · P0 · **Status:** Implemented and committed in PR #18 (feat/i05-processing-recovery-demo) · **Dependencies:** I.01–I.04
**Read:** 26 Backend contract, 02 Lifecycle/B.05, 07 Reliability.

Persist ProcessingAttempt IDs/numbers/status/heartbeat/terminal state/retry parent/error. Use one API worker for FastAPI BackgroundTasks MVP; each task opens/closes its own SQLAlchemy Session. Never keep a DB transaction during provider calls; verify current attempt before applying late output. Retry only retryable FAILED invoices via /invoices/{id}/retry, preserving invoice ID and creating a new attempt. Mark stale attempts recoverable; discard superseded results.

Ship eight synthetic fixtures with versioned manifest; process through ordinary create/storage/processing/rules/persistence using deterministic mock adapters, never precomputed READY rows. Seed only empty batch; same seed returns existing rows; demo rows count toward 20; conflicting/non-empty returns 409.

Acceptance: duplicate replay, stale heartbeat, late provider response, invalid retry state, per-task session isolation, no duplicated findings/risk/reports and exactly eight stable fixture identities.

Validation: PostgreSQL lifecycle/attempt/replay tests and full backend checks.

## Implementation delivered

- Upload now persists one QUEUED attempt per invoice, marks the batch PROCESSING, and schedules an ID-only FastAPI background task. The worker uses its own short-lived sessions; provider/OCR work runs outside DB transactions.
- Real uploads use the explicitly configured OpenAI transport and Tesseract OCR. The default LLM_PROVIDER=mock fails closed with PROVIDER_UNAVAILABLE; it never fabricates customer extraction data.
- The worker records RUNNING timestamps and heartbeats, recovers stale current attempts as retryable FAILED/PROCESSING_STALE, supersedes non-current attempts, and checks invoice/attempt/batch ownership before persisting extraction/findings/risk. The commit path independently rejects a stale heartbeat even if a recovery sweep has not run yet; stale/late provider output cannot overwrite a replacement attempt.
- Retry is POST /api/v1/invoices/{invoice_id}/retry, restricted to failed invoices whose sanitized error code is in the retry allowlist. It retains the invoice and page IDs, links the next attempt using retry_of_id, and puts the batch back into PROCESSING.
- Batch lifecycle is derived from non-deleted invoice rows. Batch VAT-at-risk and unquantified-invoice totals are recomputed from one RiskInvoice per invoice; their persistence is added by migration 7b3f0d8a1c42.
- POST /api/v1/batches/{batch_id}/demo seeds eight synthetic PNGs from api/data/demo/manifest-v1.json through the ordinary private storage, invoice-page, attempt, reliability, R1–R4 and persistence path. The adapters are deterministic demo-only readers, not precomputed READY/findings rows. Exact replay returns HTTP 200 with existing invoice IDs; non-empty/differently seeded batches return 409.
- The migration 7b3f0d8a1c42 follows 4a7f31d2c9e6, leaving one Alembic head.

## PR review fixes

- CheckRecord attachment now locks the invoice, persists the record, supersedes any current attempt, queues a replacement attempt and schedules it after commit. This prevents an R3 result from remaining stale when supporting evidence arrives after initial processing started or completed.
- R4 candidate loading, rule evaluation and successful persistence now occur inside a short transaction protected by a row lock on the owning Client. Provider/OCR work is completed before acquiring the lock, and the lock is acquired before the invoice/attempt rows so a worker waiting for another same-client commit can continue heartbeating.
- ProcessingAttempt now persists `queued_at`. The FastAPI lifespan starts a bounded polling dispatcher that finds only old, current QUEUED attempts and redispatches them; `_begin_attempt` remains the atomic claim guard against duplicate dispatch.
- Added PostgreSQL regression coverage for CheckRecord-triggered reprocessing, stale queued-attempt discovery and per-client row-lock serialization. The migration adds the queued timestamp and its dispatch index.

## Validation evidence (2026-12-05)

- cd api && uv run alembic upgrade head — completed against the configured PostgreSQL database.
- cd api && uv run pytest -q — **286 passed in 11.75s**. This run included the API and database model tests.
- Focused post-fix I.05 run (test_processing.py, retry endpoint test, demo seed/replay test) — **5 passed in 3.81s**.
- cd api && uv run ruff check app tests — passed after fixing one import-order issue with Ruff.
- cd api && uv run mypy app — passed; no issues in 73 source files.
- cd api && uv run alembic check — no new upgrade operations detected.
- git diff --check and git diff --cached --check — passed.
- Commit e99a82a was pushed on feat/i05-processing-recovery-demo; PR #18 targets feat/i04-vat-rules-clean.

## Remaining gates and limitations

- PR #18 targets `feat/i04-vat-rules-clean`; all three GitHub Actions workflows now include that base branch. The new review-fix commits trigger CI, Collaboration Guard and Dependency Review. Confirm their conclusions on the final head before merge.
- R1–R4 values, severities and source references remain engineering fixtures, not approved FTA policy. Product/FTA/legal review is still required.
- FastAPI BackgroundTasks remains an in-process MVP runner, not a durable broker. The database-backed lifespan dispatcher recovers aged QUEUED attempts while the API process is running and resumes them after restart; production should still adopt an external durable queue/worker for stronger delivery guarantees.
- I.06 still needs to expose persisted risk_level, vat_at_risk and findings through its API/DTO/frontend contracts.

The demo adapters do not precompute extraction results, findings or READY states. They provide synthetic source images and deterministic OCR/model evidence; the normal reliability gate, rule engine and persistence path decide the outcome.
