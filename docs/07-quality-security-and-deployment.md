# 07 — Quality, security, evaluation and deployment

> **Design basis:** The current upload, privacy, reliability, testing, and deployment requirements for the Saqr demo and its production-readiness boundaries.

## Upload and file safety

- Allow only explicitly supported image and PDF MIME types.
- Validate file signatures/content; do not trust filename extensions or client-provided MIME type alone.
- Enforce deployment-invariant limits: 20 invoices/batch, 20 MiB/file and aggregate file bytes per upload request, and 30 PDF pages.
- These are fixed cross-stack contract values (not environment overrides), mirrored by the web contract module and backend settings. Change them only through a coordinated, versioned API/UI update. Canonical page rendering remains bounded to 20 megapixels/page for resource safety.
- Generate server-side storage names. Never use untrusted filenames as paths.
- Store uploaded files outside the public web root.
- Resize phone images on-device while preserving orientation and legible text; avoid compression that harms OCR quality.
- Set request/provider timeouts and bounded retries. Avoid duplicate work on repeated requests.
- The preferred demo uses a live `getUserMedia` viewfinder. Camera denial/unsupported browsers must fall back to a visible upload path; do not make camera permission a hard requirement for scanning a PDF or uploaded image.

## Data protection

- Invoice documents may include business identifiers and financial information. Client contact name, WhatsApp number and email are also personal/business contact data and must be protected.
- Use HTTPS, restricted storage access, server-side secrets and sanitized logs.
- Never place LLM, OCR fallback, or TTS API keys in public Next.js environment variables.
- Avoid logging full invoice images, raw OCR text, TRNs, addresses, client contact details, complete client reports, supplier notes, prompts or provider credentials unless controlled redacted debugging explicitly requires it.
- Retention, deletion, data residency and authentication are not specified by the PRD. Decide before real customer use.
- A `client_id` is not a security boundary. Access control and tenant isolation need their own design before real multi-business deployment.
- Never use a supplier's phone/email as the WhatsApp or email recipient. The report destination is the selected client's finance contact only.

## Reliability and fallbacks

| Area | MVP control | Safe fallback |
|---|---|---|
| Photo-to-reaction | Target ≤10 seconds; measure each stage | Show processing state; never fabricate a partial result |
| Camera | Live viewfinder for demo; verify on target phones | Camera-blocked guidance plus image/PDF upload; native camera picker if required |
| LLM extraction | At most one targeted retry within B.04; schema and evidence validation | `NEEDS_MANUAL_REVIEW` if extraction remains unreliable; source arithmetic defects reach R2 under agreed policy |
| OCR alignment | Bound page resolution and OCR time | Show finding without a box |
| Agent | At most five tools per finding; timeout; structured response | Deterministic action/template and visible trace status |
| Client report generation | Deterministic EN/AR templates; normalized supplier grouping; number guard | Do not publish unsafe text; show generation error and keep verified batch results available |
| Client contact | Validate the selected client's configured contact channel | Keep Copy available; explain missing/invalid destination; never guess a recipient |
| TTS | P1; cache by checked text + voice + locale | Text-only checked Saqr line |
| Background processing | FastAPI background tasks for demo; B.05 operation identity and safe failure/retry | Detect stale attempts and safely recover or mark explicit retryable failure; no durable queue guarantee |

## Risk and trust UX

- Use red/amber/green plus HIGH/MEDIUM/CLEAR text labels.
- Show evidence and the exact field/rule behind each finding, with an approved source reference when confirmed.
- State that findings are review flags, not tax advice.
- Treat manual review as a legitimate result and exclude it from client reports.
- API computes VAT at risk; never double-count an invoice with multiple findings.
- Possible duplicates must be mentioned as excluded in the client summary; they must not produce a supplier note.
- Only reissue/correction and supporting-document findings produce forward-ready supplier notes. Bookkeeper-judgment findings remain internal.

## Test invoice generator

Build a Python generator for English and bilingual invoices with known ground truth. Inject controlled defects for each rule and print a representative camera-demo subset. Every generated invoice should include:

- stable fixture ID;
- expected extracted fields;
- expected rule outcomes;
- expected severity;
- expected recommended action.

Keep generated evaluation documents separate from printed/camera tests so OCR/layout failures can be diagnosed independently.

## Test matrix

| Layer | Cases | Pass condition |
|---|---|---|
| Unit — normalization | Arabic-Indic/Eastern Arabic-Indic digits, whitespace, punctuation, null, malformed input | Deterministic normalization; original display preserved |
| Unit — arithmetic | Correct totals, VAT mismatch, line rounding, missing totals, invalid numeric values | Integer-fils calculation matches approved examples; unreliable extraction becomes manual review after retry; reliably extracted arithmetic defects reach R2 under agreed evidence policy |
| Unit — rules | Positive/negative case for R1–R4, AED 10,000 boundary, duplicate near-match | Outcome, severity and evidence match fixture labels |
| Unit — number guard | Allowed, altered, unsupported number, Arabic digits, date, invoice number | Unsupported claim rejected; deterministic fallback is safe |
| Unit — report eligibility | Corrected invoice, missing support record, possible duplicate, judgment-required finding, manual-review invoice, clear invoice | Only supplier-action findings create notes; duplicate is marked excluded; judgment/manual-review/clear are omitted |
| Unit — report language/grouping | EN/AR rendering, normalized supplier identity, repeated supplier findings, one batch with two languages | One report per batch/language; one note per actionable supplier; report facts match source findings |
| Unit — report destinations | Client WhatsApp/email configured or missing; URL encoding; supplier contacts present in fixtures | WhatsApp/mailto target only client contact; Copy remains available; no automatic send |
| Integration — pipeline | Upload → extract → validate → rules → agent → verify → persist → response | Correct terminal state and stage records persisted |
| Integration — report | Batch findings → client summary + supplier notes → WhatsApp/Copy/email handoff | Correct client recipient, correct grouping and exclusions, verified text, no delivery claim |
| Integration — resilience | LLM timeout/invalid JSON, empty OCR, invalid action, tool failure, TTS failure | No fabricated results; explicit fallback state is logged |
| Frontend — mobile | Camera permission granted/denied, live viewfinder, native camera picker, image/PDF upload, polling, overlays, EN/AR | Works on phone viewport; camera denial does not block upload; no broken layout/accessibility issue |
| Frontend — report | Contact preview, grouped suppliers, forward-ready notes, WhatsApp/copy/email, RTL | User can send the client summary manually and copy supplier notes; no supplier is contacted by Saqr |
| Evaluation — 30 invoices | Clean invoices and representative injected defects | Per-rule accuracy and agent-action accuracy reported; demo targets met or gaps disclosed |

## Pipeline observability and evaluation harness

9.05: correlate sanitized structured logs and persisted stage/run records using request/trace, batch, invoice, finding and run IDs as applicable. Record stage durations, outcome, error category, retry/fallback reason, provider/model, prompt/template/harness/config and ruleset versions, usage and cost estimate where available. Keep sensitive content redacted; never emit raw invoices, private prompts or hidden reasoning to logs/UI. Report p50/p95 by stage and total wall-clock; parallel stage durations are not additive. Full replay/branching and external tracing service are optional P1, not prerequisites.

9.08: extend the existing 30-invoice synthetic ground-truth dataset into a repeatable runner (seed, dataset version, model/config, ruleset, prompt/harness version, run ID). Score extraction fields, per-rule positive/negative outcomes, action eligibility, evidence roles and unsupported claims using deterministic ground truth where possible. Include failed/manual-review cases, missing evidence, retries, injection-like source text, swapped valid facts and tool/budget violations. Report fallback/coverage, tool and model calls, input/output tokens, latency and measured/estimated cost (label unavailable metrics). Compare B.01 full-context baseline versus filtered retrieval on representative synthetic cases; optional model/prompt comparisons use identical fixtures and report configuration differences. Do not claim statistical generalization from 30 invoices or a measured improvement without data. Separate deterministic CI fixtures from opt-in live-provider evaluation; no production credentials or customer data in CI. Preserve reproducible sanitized artifacts for demo; no extra eval platform required.

## Evaluation report format

```text
Evaluation run: <timestamp> / ruleset: <version>
Invoices evaluated: 30
R1 required details: accuracy <...> / 30
R2 VAT arithmetic:  accuracy <...> / 30
R3 check record:    accuracy <...> / 30
R4 duplicate:       accuracy <...> / 30
Agent action:       accuracy <...> / findings
Unsupported numbers: 0 (required)
Unsupported/incorrect evidence roles: <...>
Action accuracy / coverage / fallback rate: <...>
Tool/model calls / token usage / cost estimate: <...>
Budget violations / duplicate-processing failures: <...>
Latency p50 / p95: <...> / <...> seconds
Failures by stage: extraction <...>, OCR <...>, agent <...>
Client report: EN/AR generated; eligible supplier notes <...>; exclusions verified
```

Do not collapse rule outcomes into one aggregate accuracy. Keep generator seed and ruleset version with each report for reproducibility.

## CI checks

- Backend: `ruff`, `mypy`, `pytest`.
- Frontend: locked install, Vitest unit/component tests, ESLint, production build, then `tsc`; Playwright remains opt-in.
- Fast deterministic tests on every pull request.
- Full 30-invoice evaluation at least before feature freeze/demo.
- CI must use test credentials or mocked integrations; never expose production keys in logs.

## Deployment topology

| Service | Proposed target | Notes |
|---|---|---|
| Web frontend | Vercel | Public HTTPS app; configure backend base URL; expose only public configuration |
| API | Render, Railway or Fly | Persistent FastAPI service; restrict CORS to deployed web origin |
| Database | PostgreSQL | Required in local development, CI and deployment; use persistent storage and Alembic migrations |
| Invoice files | Persistent upload directory for demo | Keep outside source tree; private object storage is production direction |
| LLM/OCR/TTS | External provider APIs/local Tesseract | Backend-only calls with timeouts and usage limits |
| WhatsApp/email handoff | User's local app/browser via `wa.me` and `mailto:` | Destination is the client contact; user reviews/sends; WhatsApp uses verified report body once; server-side composition remains open; no automated delivery API |

## Environment variable names from the design

Placeholders only; never commit secret values.

```dotenv
APP_ENV=production
API_BASE_URL=https://<api-host>
WEB_ORIGIN=https://<web-host>
DATABASE_URL=postgresql+psycopg://<user>:<password>@<host>:5432/<database>
UPLOAD_DIR=/data/uploads
LLM_PROVIDER=<openai-or-anthropic>
LLM_API_KEY=<secret>
LLM_MODEL=<vision-and-tool-capable-model>
OCR_ENGINE=tesseract
TESSERACT_LANGS=eng+ara
TTS_ENABLED=false
ELEVENLABS_API_KEY=<secret>
RULESET_PATH=app/rules/config.yaml
LOG_LEVEL=INFO
```

Do not define `MAX_BATCH_INVOICES`, `MAX_UPLOAD_BYTES` or `MAX_UPLOAD_PAGES` in the deployment environment; these values are fixed in code and mirrored by the frontend contract.

Use platform secret settings or a secret manager. Keep the same Pydantic settings model for local development and deployment. `TTS_ENABLED` is false in the P0 baseline; enable when P1 voice is implemented.

### Local environment-file placement and working directory

- Backend template: `api/.env.example`; local file: `api/.env`. Run the API from `api/`. Start PostgreSQL from the repository root with `docker compose up -d db`; set DATABASE_URL to the PostgreSQL URL. Upload/ruleset paths remain relative to api/.
- Frontend template: `web/.env.local.example`; local file: `web/.env.local`. Run Next.js commands from `web/`.
- Both application folders are top-level repository directories. Do not use the former nested application-directory paths in local commands, deployment configuration, or agent-generated file references.

## Deployment smoke test

1. Open the public HTTPS URL on a real phone; test the live viewfinder and shutter.
2. Deny camera permission; confirm the Camera blocked screen explains how to re-enable it and PDF/image upload remains usable.
3. Load the demo batch; confirm eight invoices and progressive per-invoice states.
4. Confirm completed invoices show findings, evidence, the correct Saqr mood and checked line; verify both unreliable extraction leading to manual review and reliably extracted arithmetic error reaching R2.
5. Confirm the VAT-at-risk counter changes only when the API reports completed results.
6. Generate the English and Arabic client reports; confirm each eligible supplier note is included and duplicates are mentioned as excluded; confirm manual-review and bookkeeper-judgment items are omitted.
7. Test the WhatsApp link to the **client finance contact** and Copy; test email fallback where configured. Review the prefilled message but do not send automatically during the smoke test. Confirm no link opens a supplier chat.
8. Restart the API service; confirm database and uploaded files persist.
9. Run evaluation and capture the report for the demo/video.
