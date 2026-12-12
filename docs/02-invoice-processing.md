# 02 — Invoice processing and lifecycle

> **Design basis:** The approved product flow and the current invoice/report contracts in this documentation set. The report recipient is always the client finance contact; supplier notes are content the client may forward.

## User-facing screen sequence

The approved UI order is documented in [`00-product-context.md`](00-product-context.md) and [`03-frontend-and-experience.md`](03-frontend-and-experience.md). The main sequence is:

```mermaid
flowchart TD
  A[1 Welcome] --> B[2 Choose client]
  B --> C[3 Scan]
  C --> D[4 Batch in progress]
  D --> E[5 Invoice detail]
  E --> F[6 Batch results]
  F --> G[7 Report to client]
  G --> H[8 WhatsApp to client]
  C -. camera blocked .-> C2[3b Camera blocked: re-enable or upload]
  E -. extraction or totals uncertain .-> E2[5b Needs review: retake or check manually]
  C2 --> C
  E2 --> D
```

`3b Camera blocked` and `5b Needs review` are recovery/alternate states, not additional mandatory happy-path steps. The approved eight-screen flow is also captured in [`00-product-context.md`](00-product-context.md) and [`03-frontend-and-experience.md`](03-frontend-and-experience.md).

## Six backend processing stages

The processing pipeline preserves the separation between reading, deterministic checking and agent investigation:

1. **Capture:** browser takes a camera photo through the live viewfinder for the demo, or accepts an uploaded image/PDF. Resize raster images on-device, preserve orientation, and upload with batch/client identifiers. The native camera picker is the fallback if live camera support is unreliable.
2. **Create work records:** API validates and stores invoice metadata/file reference, sets `UPLOADED`, and returns invoice IDs.
3. **Extract and validate:** vision model returns typed structured fields. Validate with Pydantic; normalize Arabic digits and whitespace in backend code; recompute line totals, taxable subtotal, VAT and grand total using integer fils. Retry extraction at most once with targeted validation feedback if extraction reliability is uncertain, within the shared budget. Distinguish reliable source arithmetic defects from extraction errors; see the R2 acceptance decision in [04](04-backend-and-vat-rules.md#normalization-and-arithmetic-validation).
4. **Locate and check:** OCR returns word-level coordinates; match extracted fields to OCR spans. Missing/ambiguous matches produce no overlay. Then execute the four deterministic VAT functions and persist findings, severity, evidence, ruleset version and computed facts.
5. **Investigate, verify and react:** for each finding, run the bounded read-only agent. Validate action, template and role-bound evidence before deterministic rendering and number guard; allow one corrective retry within the shared budget, then use a safe deterministic template. API computes risk totals and maps the invoice/batch state to Saqr's mood.
6. **Report to client:** group eligible open findings by normalized supplier identity. Generate one client summary per batch and language for the client's finance contact, with one forward-ready `SupplierNote` per supplier that needs action. The user opens WhatsApp or email to the client contact, or copies the report. The client—not Saqr—passes supplier notes onward. WhatsApp uses the verified `ClientReport.body` once; its server-side composition remains open; see [`08-delivery-and-open-decisions.md`](08-delivery-and-open-decisions.md).

## Client report inclusion policy

Use the eligibility and inclusion policy in [F10 — report inclusion policy](00-product-context.md#f10--report-inclusion-policy). This processing stage generates a report only after invoice review and passes verified, eligible findings to the report generator.

Populate report templates only from verified invoice/finding fields. Report generation must not add or change findings; it consumes the reviewed findings selected by the F10 policy.

## Invoice lifecycle

| State | Entered when | Next behaviour / user experience |
|---|---|---|
| `UPLOADED` | Upload passed validation and an invoice record exists | Show received/waiting state |
| `EXTRACTING` | Vision extraction is running | Valid response moves to `VALIDATING`; provider/file failure moves to `FAILED` |
| `VALIDATING` | Schema, normalization and arithmetic checks run | After at most one retry, unreliable/unusable extraction moves to `NEEDS_MANUAL_REVIEW`; reliably extracted facts (including genuine arithmetic defects) move to `CHECKING_RULES`, subject to the agreed reliability gate |
| `CHECKING_RULES` | Four pure rule functions execute | Persist outcomes. With findings, proceed to `INVESTIGATING`; with no findings, proceed to `READY` |
| `INVESTIGATING` | Agent investigates findings within tool limits | Move to `READY` after valid bounded result or safe deterministic fallback |
| `READY` | Safe result is ready to display | Show evidence, risk, overlays where located, Saqr reaction and checked explanation |
| `NEEDS_MANUAL_REVIEW` | Extraction/evidence cannot be trusted | Explain why no automated conclusion was made; offer retake/manual check; exclude from client report |
| `FAILED` | Technical file/provider processing failure | Show a useful error and retry option where safe |

`NEEDS_MANUAL_REVIEW` is a valid terminal state, not a generic failure. Batch report generation is a separate operation after invoice review; it must not be treated as an invoice lifecycle state.

## Client report lifecycle

- A batch can have one `ClientReport` per language (`en` and `ar`).
- Each report starts as `DRAFT`.
- Opening the WhatsApp/email handoff marks it `OPENED`; copying marks it `COPIED`.
- These states mean the local handoff was opened/copied; they do **not** mean the client received or sent anything.
- There is no `SENT` state and no automated delivery integration.
- Each report owns zero or more `SupplierNote` records, one per normalized supplier that needs supplier action.

## Demo processing strategy

**Proposed baseline:** return HTTP `202 Accepted` once invoice records are created, wake the single bounded lifespan dispatcher, and have the client poll batch/invoice status approximately once per second while items remain active. The dispatcher claims at most `PROCESSING_MAX_CONCURRENCY` attempts (default 2, maximum 8), and fetches no more queued rows than the number of available slots. The route background task only signals the dispatcher; it does not run invoice processing.

Polling stops when each invoice reaches `READY`, `NEEDS_MANUAL_REVIEW`, or `FAILED`. Poll the batch summary rather than polling every invoice independently when the batch summary is sufficient.

**Reliability limitation:** the bounded dispatcher is still in-process and is not a durable external queue. If the API process restarts, in-flight work may be lost; heartbeat recovery marks stale work retryable/failed and queued rows are rediscovered after restart, but this is not exactly-once provider execution. Keep one API worker and do not describe this as production-grade queue durability.

## Idempotency and pipeline recovery

Task B.05 — proposed P0 acceptance, coordinate with backend and frontend owners before live integration. Do not imply durable execution from the in-process dispatcher.

- Define a stable operation identity for retried upload/demo/report mutations (proposed idempotency key scoped to authorized session/client, endpoint and batch as applicable), with a request fingerprint and atomic uniqueness. Same logical request returns/references its original outcome or in-progress state; conflicting reuse with different payload is rejected. Distinct intentional uploads remain distinct even if file contents match, so R4 can detect business duplicates. Agree header/response/retention contract before frontend sends it.
- Enforce the 20-invoice cap atomically under concurrent requests. Use explicit permitted stage transitions and transactional persistence of stage outputs/status where feasible; avoid duplicate findings, risk contributions or report records. A retry after failure must not accidentally create a new invoice. Coordinate report regeneration policy; keep one current report per batch/language.
- Persist enough job/attempt identity and progress to detect stale in-flight work. On restart or interrupted processing, resume only from a verified safe checkpoint or mark a recoverable failure/manual-review state and allow controlled retry. Reconcile partial writes; ignore stale worker results from superseded attempts. Do not promise exactly-once provider execution or full durable queue semantics.
- Acceptance: duplicate request after lost response, conflicting key, concurrent cap, intentional identical invoice upload (R4 preserved), interruption and late completion, repeated report generation and non-duplicated risk. Synthetic tests only until customer-data access controls exist.

## Upload constraints

- Maximum 20 invoices per batch.
- Starting API defaults: 20 MiB per uploaded file and 30 pages per PDF; allow PDF, JPEG, PNG and WebP after MIME and signature/content validation.
- One uploaded file represents one invoice. A multipage PDF is one invoice; a PDF containing multiple invoices must be split by the user.
- R3 supporting check-record documents are uploaded separately through POST /invoices/{invoice_id}/check-records; they are not extracted as a field from the invoice. See [26 — Backend execution contract](26-backend-execution-contract.md).
- Support phone camera images and PDF uploads.
- Live viewfinder is the demo preference; keep PDF upload visible on the scan screen.
- If camera permission is denied or the live camera is unsupported, show the `Camera blocked` recovery screen with re-enable guidance and a working upload alternative.
- Resize raster images on-device while preserving readability and orientation.
- Validate supported MIME types and file signatures on the server.
- The product brief does not define maximum bytes/pages. The current engineering defaults are 20 MiB per file and 30 pages per PDF as recorded in [26](26-backend-execution-contract.md); revisit only through an explicit product decision.
- Store files outside the public web root under server-generated storage names.

## Latency target and measurement

Target: no more than 10 seconds from upload acceptance to the first usable Saqr reaction for one representative invoice. Measure pipeline stages independently; do not fabricate partial results just to meet the target.
