# 26 — Backend execution contract

**Baseline:** 3 December 2026 · **Owner:** Ibrahim · **Priority:** P0
This is the normative MVP engineering contract for schema, APIs, services and tests. It does not constitute UAE tax/legal approval. R1–R4 remain provisional until the product/legal owner confirms the applicable FTA source, effective dates, exceptions and examples.

## 1. Decisions
| ID | Decision | Contract |
|---|---|---|
| D1 | Supplier identity | Prefer a valid normalized UAE TRN; otherwise use a conservative normalized supplier name. Null identity never matches. |
| D2 | R4 scope | Same client across all retained batches, including distinct invoices in the current batch. Exclude only the invoice resource under evaluation and idempotent replays of that same invoice resource; distinct invoice resources remain candidates even when created by the same batch or upload request. Never compare across clients. |
| D3 | R3 input | A supporting check-record document is separately uploaded and attached to the invoice. Before R3 runs, the service derives a Boolean `check_record_attached` fact from the persisted records and the active ruleset's accepted document kinds; it is not an extracted invoice field. |
| D4 | Ruleset | api/app/rules/config.yaml contains executable engineering fixtures only and is explicitly provisional. |
| D5 | R2 risk principal | Use extracted input VAT (input_vat_fils), not recomputed VAT. Null remains unknown and increments an unquantified count. |

## 2. Supplier identity
Use one shared normalization service for R4, supplier lookup, report grouping and persistence.
1. Normalize TRN using Unicode NFKC; map Arabic-Indic and Eastern Arabic-Indic digits to ASCII; remove separators/space and optional TRN label; validate exactly 15 digits; preserve leading zeroes. Valid key: trn:<15 digits>.
2. If TRN is absent/invalid, normalize name with NFKC and casefold; remove Arabic tatweel and combining harakat; map Alef variants (أ/إ/آ/ٱ) to ا and final ى to ي; collapse punctuation/symbol runs and whitespace.
3. Preserve legal-form suffixes (LLC, L.L.C., PJSC, ذ.م.م). Do not strip them, translate/transliterate, or equate distinct letters such as ة and ه. Future aliases must be manually reviewed, never inferred by an LLM.
4. A non-empty name becomes name:<normalized name>. If TRN and name are both absent, supplier_key is null. Null keys are not grouped or duplicate candidates.

Preserve source display text. A normalized name is a matching aid, not proof of legal identity.

## 3. R4 duplicate policy
- Candidate invoices must share a non-null supplier_key and client_id.
- Search all retained batches for the client, including distinct invoices created by the same batch or upload request. Exclude the invoice resource under evaluation and any duplicate representation that is only an idempotent replay of that same invoice resource. Do not exclude sibling invoice resources merely because they share a batch, request or idempotency scope. Also exclude soft-deleted/test-reset data and records without completed extraction facts.
- Compare normalized invoice number, invoice date and grand total in integer fils. Require at least two comparable signals.
- Provisional equality weights: invoice number 0.40, date 0.20, grand total 0.40; renormalize over available signals. Score >= 0.90 creates POSSIBLE_DUPLICATE.
- Persist candidate invoice ID, score, compared fields and explanation. Never label confirmed fraud. Possible duplicates are excluded from supplier-action notes.
- Reprocessing upserts/replaces the same invoice/rule finding and never matches the invoice to itself.

Weights/threshold are engineering fixtures; validate against labelled data and obtain product approval for user-facing wording.

## 4. R3 supporting check record
Introduce CheckRecord linked to Invoice with private file_key, filename, MIME, page count, document kind, upload timestamp and review/verification state. Upload via POST /invoices/{invoice_id}/check-records.

`check_record_attached` is a derived fact: it is true only when at least one CheckRecord is attached to the invoice and its `document_kind` is listed in `accepted_document_kinds` for the active ruleset. A generic attachment or unsupported document kind does not qualify. Derive this fact from persisted records before calling R3; the rule function itself remains pure and does not query the database. MVP semantics check accepted-kind presence only, not legal sufficiency, validity, payment or authenticity. Provisional threshold: 1,000,000 fils (AED 10,000), inclusive. Qualifying transaction basis, accepted document types and threshold need legal confirmation.

## 5. Provisional ruleset and legal gate
The YAML fixture must contain required-field examples, R2 tolerance/rounding, R3 threshold/input fact, R4 scope/weights and severity map. Development values:
- AED; integer fils only.
- Illustrative R1 fields: invoice number/date, supplier name/TRN, buyer name/TRN, VAT total and grand total. This is not a legal mandatory-field opinion.
- R2 absolute tolerance 1 fils; each line VAT uses ROUND_HALF_UP, then rounded lines are summed. Never rewrite extracted source values.
- R3 threshold 1,000,000 fils inclusive; attachment presence is the fixture input.
- R4 same-client/all-batch scope, minimum two comparable signals, threshold 0.90, weights 0.40/0.20/0.40.
- Provisional severity: missing supplier/buyer TRN HIGH; any other missing required detail MEDIUM; VAT mismatch HIGH; missing qualifying record MEDIUM; possible duplicate MEDIUM.

Persist ruleset_version and source reference on each finding. Before customer-facing legal claims, replace provisional values with a reviewed, versioned ruleset citing the primary FTA source and effective date.

## 6. R2 and VAT at risk
input_vat_fils is the extracted VAT claimed on the invoice, nullable integer fils. Recomputed VAT is comparison evidence only. If extracted VAT is null, keep it null: do not coerce to zero or substitute recomputed VAT.

Count a READY invoice once when it has at least one OPEN HIGH/MEDIUM finding. If its amount is unknown, omit it from the numeric sum and increment vat_at_risk_unquantified_invoice_count. Multiple findings never multiply a contribution. Negative/malformed money is invalid. The API owns the calculation.

## 7. Persistence and response model
PostgreSQL is the only supported database for local development, CI and deployment. Use SQLAlchemy 2.x, UUID IDs, UTC timestamps, Alembic migrations and PostgreSQL JSONB for structured snapshots/evidence/boxes/fact refs. Store invoice files privately outside PostgreSQL; rows keep opaque storage keys.

| Entity | Required additions/constraints |
|---|---|
| Batch | Explicit status enum, demo_seed_version, maximum 20 invoices |
| Invoice | Nullable input_vat_fils, normalized supplier_key, current attempt reference |
| InvoicePage | Invoice ID, zero-based page index, canonical width/height in pixels, private file key, MIME; unique invoice/page |
| CheckRecord | Invoice ID, private file metadata, document kind and review state |
| InvoiceFinding | User-facing message, stable message_template_id, boxes_json JSONB, exact processing attempt identity |
| AgentRun | saqr_mood, checked saqr_line, line_verified, semantically verified recommendation fields, template/fact refs, exact finding and attempt identity |
| ProcessingAttempt | Attempt ID/number, status, started/heartbeat/finished timestamps, retry parent, sanitized error |
| IdempotencyRecord | Client ID, operation, scope_resource_id, key, request fingerprint, resource reference, status/expiry; unique (client_id, operation, scope_resource_id, key) |
| ClientReport | Stable template ID, positive version and source fingerprint; unique (batch, language, version), with one partial-unique current version per batch/language |
| SupplierNote | Template ID; unique per report/supplier key |
| ReportStatusEvent | Append-only OPENED/COPIED event with idempotency reference |

Boxes use normalized x/y/width/height in [0,1], zero-based page index, field_key and match confidence, relative to the exact canonical page image shown in the UI. Empty boxes are valid when geometry is uncertain.

Enums:
- Batch: CREATED, PROCESSING, COMPLETED, COMPLETED_WITH_REVIEW, FAILED.
- Invoice: UPLOADED, EXTRACTING, VALIDATING, CHECKING_RULES, INVESTIGATING, READY, NEEDS_MANUAL_REVIEW, FAILED.
- Finding status OPEN/ACCEPTED; severity HIGH/MEDIUM. R1 severity is HIGH for a missing supplier/buyer TRN and MEDIUM for other missing required details; explicit per-rule severity entries override this R1 default.
- Agent run PENDING/RUNNING/SUCCEEDED/FALLBACK/FAILED.
- Processing attempt QUEUED/RUNNING/SUCCEEDED/FAILED/SUPERSEDED.
- Report status DRAFT/OPENED/COPIED; never SENT.

risk_level is derived server-side: HIGH if any OPEN HIGH finding; else MEDIUM if any OPEN MEDIUM finding; else null. Frontend may render null as CLEAR, but API risk_level must not return LOW or CLEAR. Batch is PROCESSING while any invoice is nonterminal; COMPLETED when all are READY; COMPLETED_WITH_REVIEW when all terminal and at least one is manual-review/failed while some work completed; FAILED only when all failed technically; empty batch remains CREATED.

## 8. API additions and upload semantics
All paths are relative to /api/v1.

| Method | Path | Contract |
|---|---|---|
| GET | /invoices/{invoice_id}/pages/{page_index} | Private page resource for viewer/overlays; never reveal filesystem paths |
| POST | /invoices/{invoice_id}/check-records | Attach supporting evidence for R3 |
| POST | /invoices/{invoice_id}/retry | Retry only retryable FAILED invoices; same invoice ID, new attempt ID |
| GET | /batches/{batch_id}/report | Read only the current report version whose source fingerprint matches the terminal batch |
| POST | /batches/{batch_id}/report/generate | Return the current version or create a new immutable version when report facts change |
| POST | /reports/{report_id}/events | Persist OPENED or COPIED local action; no delivery claim |

Each report version retains its own ID, status and append-only events. A stale current version returns `REPORT_STALE` (409) and is not shown; generation after processing completes creates the next DRAFT version while keeping prior rows and events. A batch in PROCESSING has no readable report. Report source fingerprints cover canonical current-attempt facts, verified recommendation/template identity, and report policy/template versions.

Report event contract:
- Require an `Idempotency-Key` request header scoped by `(client_id, operation=report_event, report_id)`. Persist the report ID as `scope_resource_id` so the same key may safely be reused for a different report. The JSON body MUST be one of `{"event_type":"OPENED"}` or `{"event_type":"COPIED"}`.
- Return HTTP 201 for a newly recorded event and HTTP 200 for an exact idempotent replay. Example response for a new OPENED event: `{"report_id":"<uuid>","event_id":"<uuid>","event_type":"OPENED","status":"OPENED","recorded_at":"<UTC ISO-8601>","replayed":false}`. For a new COPIED event, `event_type` and `status` are `COPIED`.
- Status transitions are monotonic: DRAFT → OPENED → COPIED, or DRAFT → COPIED. A later OPENED event is still appended but never downgrades COPIED; its response has `event_type: OPENED` and `status: COPIED`.
- For an exact replay, return the original event with the current non-regressing report status and `replayed: true`. Reusing a key with a different event body returns `IDEMPOTENCY_KEY_REUSED` (409). Distinct keys represent distinct local actions and may append distinct events.
- Append the event, update the report's denormalized status, and persist the idempotency result in one database transaction. Neither event implies WhatsApp/email delivery; `SENT` is not a valid status.

Keep existing client/batch/invoice/report/trace endpoints. Stable error catalogue and HTTP mapping:
REQUEST_VALIDATION_FAILED 422; UPLOAD_TYPE_NOT_ALLOWED 415; UPLOAD_INVALID_CONTENT 422; UPLOAD_TOO_LARGE 413; PDF_PAGE_LIMIT_EXCEEDED 422; BATCH_LIMIT_REACHED 409; IDEMPOTENCY_KEY_REUSED 409; DEMO_BATCH_NOT_EMPTY 409; INVOICE_NOT_RETRYABLE 409; RESOURCE_NOT_FOUND 404; REPORT_NOT_FOUND 404; REPORT_EVENT_INVALID 422; REPORT_NOT_ELIGIBLE 409; REPORT_STALE 409; PROVIDER_TIMEOUT 504; PROVIDER_UNAVAILABLE 503; RATE_LIMITED 429; INTERNAL_ERROR 500.
All use { error: { code, message, request_id } }. Never expose stacks, provider output, prompts, credentials or filesystem paths.

Deployment-invariant upload limits: 20 invoices/batch, 20 MiB/file, 20 MiB aggregate file bytes per multipart request plus bounded encoding overhead, and 30 pages/PDF. These values are fixed in `api/app/core/config.py`, mirrored in `web/src/lib/api/contracts.ts`, and are not environment-overridable; changing them requires a coordinated, versioned backend/frontend contract update. The aggregate request limit bounds Starlette temporary-file spooling before per-file validation; the web client sends sequential chunks whose combined file bytes do not exceed 20 MiB. Each request commits atomically; the browser aggregates only validated receipts and never replays previously confirmed chunks. A later explicit rejection reports known partial success; a lost response remains uncertain and requires batch review before retry. Allow PDF/JPEG/PNG/WebP only; validate signatures/content as well as MIME. One file is one invoice; a multipage PDF is one invoice with one InvoicePage per page. A PDF containing multiple invoices must be split before upload. Raster EXIF orientation is normalized; PDF pages are rendered to canonical PNG at 144 DPI. Dimensions must refer to the exact canonical page image used by OCR and UI overlays. Canonical rendering is currently bounded to 20 megapixels per page as a resource-safety limit, not a tax/product rule. Store the pages and original R3 supporting records outside the public web root under server-generated opaque keys; a private storage path does not itself provide authentication or tenant authorization.

## 9. Demo batch
Ship eight synthetic invoices with versioned manifest and expected outcomes. Seed via ordinary create/store/process/rules/persist path with deterministic mock adapters, never precomputed READY rows. Seed only an empty batch; persist seed version and stable fixture IDs. Same-seed replay returns existing rows. Conflicting seed or unrelated non-empty batch returns DEMO_BATCH_NOT_EMPTY (409). Demo rows count toward 20. Fixtures do not validate legal logic.

## 10. PostgreSQL runtime, concurrency and Alembic
Do not use SQLite, WAL mode or BEGIN IMMEDIATE.
- Use postgresql+psycopg:// through DATABASE_URL. Never hard-code deployed credentials.
- Run one API worker for MVP. The lifespan dispatcher owns a bounded in-process pool (`PROCESSING_MAX_CONCURRENCY`, default 2, maximum 8); it reads no more queued rows than free worker slots and starts no per-invoice task backlog. This remains process-local and is not a durable external queue; multiple API workers are unsupported.
- Each HTTP request owns its request-scoped SQLAlchemy Session. Each processing worker creates/closes its own Session; never pass the request Session to a worker. Request BackgroundTasks only wake the dispatcher after committed queue writes.
- Enforce 20-invoice cap in one PostgreSQL transaction: lock parent Batch with SELECT FOR UPDATE, count rows, reject if adding exceeds 20, then insert. Upload and demo seed share this protocol.
- Keep DB transactions short; never hold one during LLM/OCR/TTS. Persist attempt state, call provider outside transaction, then reopen a short transaction and confirm current attempt before committing.
- Heartbeat running attempts. Mark stale attempts retryable/failed; discard superseded results. Unique constraints protect idempotency, reports, notes, attempts and fixture IDs.
- Use pool_pre_ping and finite pool. Run migrations before release; never rely on create_all() at deployed startup.
- One DeclarativeBase lives in api/app/db/base.py. Alembic target_metadata must be Base.metadata; import all models before autogenerate; read URL from same Settings as the app. Review PostgreSQL JSONB/enums/indexes/constraints manually.
- Current model files are empty placeholders; metadata is empty until I.02 implements and imports models.

## 11. Repository reconciliation and acceptance
The reviewed c6be24b50afb524fa40a84f2e5f54f57fce683d8 snapshot has empty legacy placeholders messages.py, supplier_message.py, messaging.py. Replace/remove them in the report-model PR; targets are reports.py, client_report.py, supplier_note.py and matching schemas/services. Do not build on SupplierMessage.

Tests must cover supplier normalization and null identity; R4 same-batch/cross-batch/client/self/rerun; R3 presence/boundary; R2 faithful-but-wrong vs unreliable extraction, null amount, tolerance/rounding; all schema fields/enums; upload signatures/pages/private files; failed-only retry; OPENED/COPIED; demo replay; error mapping; PostgreSQL concurrent cap, idempotency conflict, rollback and stale-attempt rejection.

This contract describes target behaviour, not shipped functionality. Re-scan code and tests before every implementation task.
