# I.06 — API contracts, report actions and integration

**Owner:** Ibrahim · P0 · **Status:** Implemented on canonical `main` · **Dependencies:** I.02–I.05. Frontend DTOs are aligned to the current API shape; the planned automated API contract-drift gate remains pending. Production auth/tenant isolation and final report policy remain open.
**Read:** 26 Backend contract, 06 API, 05 Report eligibility, 19 Frontend API.

Align DTOs for client, batch, invoice, page, finding, Saqr and report. Findings include message/template/boxes and current attempt identity; AgentRun stores semantic recommendation verification separately from `line_verified`. Derive risk_level as HIGH/MEDIUM/null; align batch/invoice enums. Add page retrieval, separate check-record upload, failed-only retry and OPENED/COPIED event endpoint. Reports retain immutable versions while exposing the current batch/language version. WhatsApp recipient remains client finance contact; supplier notes are client-forwarded; never create SENT.

Replace legacy messages.py / supplier_message.py / messaging.py placeholders with reports.py / client_report.py / supplier_note.py modules during report implementation. Verify frontend decoders and OpenAPI.

Acceptance: contract tests cover every field/enum/error mapping; frontend decoders parse fixtures without silent casts; OPENED/COPIED is idempotent and not delivery; full upload → processing → page/viewer → batch → client report → handoff path passes.

Validation: API/frontend contract tests, phone smoke test and full CI.


## Implemented and tested in the current branch

- Finding rows are linked to the exact processing attempt. The worker resolves the default-disabled configured Investigator only for non-demo processing with an enabled and configured provider. It persists only `investigate_checked()` output as an attempt-scoped AgentRun and sanitized AgentToolCall trace, after the existing scope and persistence guards.
- Report summaries use current, persisted batch facts and deterministic EN/AR templates. The summary includes ready invoice, open/accepted finding, possible duplicate, manual-review and failed counts. Supplier notes remain empty; provisional `report_treatment` values do not establish eligibility.
- Report versions use a canonical SHA-256 source fingerprint. Repeated generation for unchanged facts returns the current version; changed facts retain the prior row/events and create a new DRAFT version. GET hides stale content with `REPORT_STALE` (409), and Retry keeps report reads unavailable while the batch is processing.
- The event endpoint remains scoped to the report ID, with append-only events and atomic idempotency. Old-version events only change that version's status.
- The migration backfills existing reports as version 1/current while preserving report events and idempotency rows. It refuses a downgrade that would erase multiple versions.

## Remaining policy and production blockers

- A.05 reporting eligibility is not finalized in the maintained repository policy. In particular, there is no approved rule for which finding categories may appear as client summary actions or become SupplierNotes. The implemented summary is a count-only verified subset; it does not claim final tax-report eligibility. All SupplierNotes are withheld.
- The Investigator defaults to disabled and synthetic demo batches remain excluded. If explicitly enabled with a configured provider, all runtime instances in one API process share the configured concurrency cap and each run receives a fresh bounded `ExecutionBudget`. The real EvidenceSource backends are unavailable, and runtime budgets have not been measured or approved for production; no provider-backed evidence retrieval is available.
- Authentication and tenant authorization remain absent. `APP_ENV=production` now fails closed with `503 AUTHORIZATION_NOT_CONFIGURED` on all data APIs (health endpoints remain available); this is a deployment guard, not authentication. Local development remains unauthenticated and must use synthetic data only. Implement real authentication and tenant scoping before opening data routes in production.

## Validation evidence

- `cd api && uv run ruff check app tests migrations`: passed.
- `cd api && uv run mypy app`: passed, 87 source files.
- `cd api && uv run pytest -q -rs`: passed, 412 tests, including PostgreSQL integration and migration tests. The aggregate Investigator concurrency and PostgreSQL default/Compose alignment tests pass.
- The disposable-schema migration test upgraded from `c1a5f9d2e804`, checked Alembic metadata, preserved a legacy report/event/idempotency row and legacy AgentRun data, and downgraded successfully. Legacy finding/run attempt links without exact provenance remain untrusted and are not promoted.
- Standalone `uv run alembic check` against the configured local database reported that the target database is not at the migration head. The migration test's isolated `command.check()` passed; the local database was not upgraded or otherwise modified.
- OpenAPI generation passed and contained report GET, generate and event paths.
- `cd web && npm test`: passed, 162 tests across 23 files. `npx tsc --noEmit` and `npm run lint -- --no-cache` passed.
- `cd web && npx next build --webpack`: passed.
- Scoped `git diff --check` for the audit files passed. Repository-wide `git diff --check` reports trailing whitespace in the pre-existing added `saqr-i06-repair-fixed.patch`; that artifact was left untouched. A `ruff format --check` across changed Python files found remaining pre-existing formatting differences in `api/app/api/v1/batches.py`, `api/app/api/v1/invoices.py`, and `api/app/services/processing.py`; no broad formatter was applied.

The complete production Investigator adapter, final A.05 policy, full supplier-note generation, production authorization and live handoff remain open.
