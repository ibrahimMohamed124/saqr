<p align="center">
  <a href="https://saqr-web.vercel.app/"><strong>🚀 Open Saqr Live Demo</strong></a>
</p>

# Saqr

<p align="center">
  <strong>Evidence-first invoice review for UAE bookkeepers.</strong><br />
  Turn invoice uploads into reviewable VAT flags, source-linked evidence, and clear client summaries.
</p>

<p align="center">
  <img src="docs/assets/saqr-product-overview.webp" alt="Saqr product introduction: mobile invoice review assistant with the Saqr falcon and example invoice checks" width="100%" />
</p>

<p align="center">
  <a href="https://github.com/ibrahimMohamed124/saqr/actions/workflows/ci.yml"><img src="https://github.com/ibrahimMohamed124/saqr/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status" /></a>
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/Node.js-26-339933?logo=nodedotjs&logoColor=white" alt="Node.js 26" />
  <img src="https://img.shields.io/badge/Database-PostgreSQL-4169E1?logo=postgresql&logoColor=white" alt="PostgreSQL" />
  <img src="https://img.shields.io/badge/Status-Development%20prototype-orange" alt="Development prototype" />
</p>

> [!IMPORTANT]
> **Saqr is a development prototype, not a production VAT-compliance service.** Its R1–R4 ruleset contains provisional engineering fixtures and has not been approved as UAE tax or legal policy. Use synthetic invoices only. Authentication and tenant isolation are not implemented.

<p align="center">
  <a href="#what-is-saqr">Overview</a> ·
  <a href="#what-it-does">Capabilities</a> ·
  <a href="#how-it-works">Architecture</a> ·
  <a href="#getting-started">Setup</a> ·
  <a href="#development-checks">Tests</a> ·
  <a href="#documentation">Docs</a>
</p>

## What is Saqr?

Small-business bookkeepers spend time checking invoice details, recalculating VAT, looking for missing supporting records, and spotting possible duplicates. Saqr is a mobile-first assistant that brings those review steps into one workflow.

A user can capture or upload invoices, follow batch processing, inspect findings against the original invoice pages, and prepare a client-facing summary. Saqr combines vision-based document extraction, independent OCR, deterministic checks, and an optional bounded AI Investigator.

**The important boundary:** deterministic backend code owns rule outcomes and financial values. AI-generated explanations must be checked against persisted evidence. Saqr does not rewrite the values printed on an invoice, declare an invoice legally compliant, or send messages automatically.

## What it does

- **Capture invoices on mobile.** Use the camera or select image and PDF files. Each uploaded file represents one invoice; a multi-page PDF remains one invoice.
- **Review batches.** Follow processing progress and open individual invoice details when a batch finishes.
- **Keep findings tied to evidence.** Invoice pages are stored as canonical page images. Confirmed deterministic findings and independently corroborated OCR fields can be highlighted on the exact source page; uncertain geometry is omitted rather than guessed. The review shows per-field OCR status, the Tesseract line score, first/final reliability passes and any targeted reread outcome. OCR scores are not calibrated probabilities, and raw OCR text is not exposed.
- **Run deterministic VAT checks.** The configured R1–R4 rules cover required invoice details, VAT arithmetic, supporting check-record presence, and possible duplicate invoices.
- **Offer an opt-in scan preview.** The live camera preview can send occasional frames to the development API for preliminary OCR/arithmetic hints. It is not a completed invoice audit and does not create persisted findings.
- **Explain verified findings.** The bounded Investigator is optional and disabled by default. For explicitly enabled, non-demo processing, its default read-only VAT tool retrieves only the persisted deterministic VAT recomputation for the current R2 finding. The invoice detail API exposes only current-attempt recommendations after semantic verification, together with redacted tool names, outcomes and durations. Unverified candidates and raw model/tool content remain private. Supplier, similar-invoice and legal-source lookups remain unavailable until trusted adapters exist; the Investigator cannot change deterministic rule outcomes, invoice fields or financial totals.
- **Prepare client summaries.** The report API produces deterministic English and Arabic summaries from current, persisted batch facts. Report versions are tied to a source fingerprint so stale content can be rejected.

The current report implementation is deliberately conservative: supplier notes are withheld until the reporting policy is approved. Report events such as opening or copying a summary are local-action records, not proof that a message was delivered.

## How it works

```mermaid
flowchart TD
    User["Bookkeeper"] --> Web["Next.js mobile web app"]
    Web --> API["FastAPI API"]
    API --> Upload["Private upload handling"]
    Upload --> Pages["Canonical invoice pages"]
    Pages --> Vision["Vision extraction"]
    Pages --> OCR["Tesseract OCR + geometry"]
    Vision --> Gate{"Source reliability gate"}
    OCR --> Gate
    Gate -->|Insufficient evidence| Manual["Manual review"]
    Gate -->|Supported inputs| Rules["Deterministic R1–R4 checks"]
    Rules --> Persist["PostgreSQL findings and processing state"]
    Persist --> Investigator["Optional bounded Investigator"]
    Investigator --> Guard["Evidence and number guards"]
    Guard --> Persist
    Persist --> Reports["Versioned EN / AR client summaries"]
    Reports --> Web
```

This is a high-level view of the repository's processing boundaries. The Investigator is opt-in and disabled in the example configuration; external evidence-source adapters and final supplier-note policy are not complete.

## Implementation status

| Area | Current state |
|---|---|
| Mobile web UI, client setup, camera capture, image/PDF selection, batch and invoice views | Implemented in the frontend; physical-device acceptance is still required |
| Live scan preview | Experimental, explicit opt-in, development/test-oriented OCR hint only |
| PostgreSQL models, migrations, private file storage and canonical pages | Backend implementation present; data APIs are not tenant-authorized |
| Processing attempts, retry/recovery path and eight-invoice synthetic demo batch | Backend MVP implementation present; a bounded lifespan dispatcher runs up to the configured concurrency (default 2, maximum 8). FastAPI BackgroundTasks only wake it. Run one API worker; this is not a durable external queue. |
| R1–R4 checks and risk aggregation | Implemented as provisional, versioned engineering fixtures; not an approved FTA ruleset |
| Source evidence and Investigator audit trail | Current-attempt independently corroborated OCR fields, scores/geometry and reliability passes, plus verified EN/AR recommendations and redacted tool activity. The optional Investigator's VAT tool reads persisted R2 recomputation only; raw OCR/model/tool payloads are withheld and unsupported external lookups remain unavailable |
| Client report API | Current-version, source-fingerprinted EN/AR summaries are implemented; supplier notes remain withheld and final policy/integration validation is pending |
| Production authentication and tenant isolation | Not implemented; production data routes fail closed rather than exposing unauthenticated data |

## Technology stack

| Layer | Technologies |
|---|---|
| Frontend | Next.js, React, TypeScript, Tailwind CSS, Motion, TanStack Query |
| Backend | Python 3.12, FastAPI, Pydantic, SQLAlchemy, Alembic |
| Database | PostgreSQL 17 |
| Document processing | Vision-model adapter, Tesseract OCR (<code>eng</code> + <code>ara</code>), Pillow, pypdfium2 |
| AI runtime | OpenAI Responses and OpenAI-compatible provider adapters; bounded custom Investigator |
| Quality | pytest, Ruff, mypy, Vitest, Playwright, ESLint, TypeScript, GitHub Actions |

Exact dependency versions are defined by the lockfiles and package manifests.

## Getting started

### Prerequisites

- Git
- Node.js **26** (see the repository <code>.nvmrc</code>)
- Python **3.12** and <a href="https://docs.astral.sh/uv/">uv</a>
- Docker Engine with Docker Compose
- Tesseract with English and Arabic language data for OCR-backed processing

### 1. Run the frontend demo

The fastest way to explore the UI is its explicit synthetic mock mode:

    cd web
    npm ci
    cp .env.local.example .env.local

Set the following in <code>web/.env.local</code>:

    NEXT_PUBLIC_API_MODE=mock

Then start the app:

    npm run dev

Open <a href="http://localhost:3000">http://localhost:3000</a> and choose **Try demo batch**.

Mock mode is for interface development only. Its data is synthetic, browser state resets on reload, and uploaded files do not run real OCR or extraction.

### 2. Run PostgreSQL and the API

Return to the repository root and start the local database:

    cd ..
    docker compose up -d db

Then configure and start the API from <code>api/</code>:

    cd api
    cp .env.example .env
    uv sync --locked --group dev
    uv run alembic upgrade head
    uv run fastapi dev app/main.py --host 127.0.0.1 --port 8000

The Compose configuration exposes PostgreSQL on <code>localhost:5433</code>. The API reads its environment and relative storage paths from the <code>api/</code> working directory.

- API documentation: <a href="http://127.0.0.1:8000/docs">http://127.0.0.1:8000/docs</a>
- Health check: <a href="http://127.0.0.1:8000/api/v1/health">http://127.0.0.1:8000/api/v1/health</a>

### 3. Connect the frontend to the local API

In <code>web/.env.local</code>, use:

    NEXT_PUBLIC_API_MODE=live
    NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000/api/v1

Start the frontend from <code>web/</code> with <code>npm run dev</code>.

The example backend configuration uses <code>LLM_PROVIDER=mock</code>, which intentionally fails closed for real invoice processing. A configured vision-capable provider and working Tesseract installation are required to exercise non-demo processing. Keep provider credentials in <code>api/.env</code> only—never in <code>NEXT_PUBLIC_*</code> variables.

**Use synthetic test documents only.** Local API data routes are not protected by authentication or tenant isolation.

## Development checks

Run API checks from <code>api/</code>:

    uv run pytest -q -rs
    uv run ruff check .
    uv run mypy app
    uv run alembic check

Run frontend checks from <code>web/</code>:

    npm test
    npm run lint
    npm run build
    npx tsc --noEmit
    npx playwright install chromium webkit
    npm run test:e2e

The browser suite uses Playwright. Camera behaviour, speech output, and responsive layouts still require a real-device rehearsal; browser viewport emulation is not physical-device certification.

## Security and production limitations

Saqr is not ready for customer or production data.

- **No authentication or tenant authorization:** the current API does not isolate one business's records from another. With <code>APP_ENV=production</code>, data routes return <code>503 AUTHORIZATION_NOT_CONFIGURED</code>; this is a fail-closed deployment guard, not an authentication implementation.
- **Synthetic data only:** do not upload real invoices, customer records, tax identifiers, contact details, or other confidential business documents.
- **Provisional VAT rules:** R1–R4 thresholds, matching weights, and examples are engineering fixtures. They require review against authoritative FTA material, effective dates, exceptions, and approved product/legal policy.
- **AI remains advisory:** the Investigator is disabled by default. Its `vat_calculator` reads only the persisted deterministic R2 recomputation; supplier, similar-invoice and legal-source lookups remain unavailable. All generated text must remain grounded in server-owned facts.
- **No automatic communications:** reports are prepared for the client's finance contact. Saqr does not send messages, and supplier notes are not currently generated.
- **Operational limits:** invoice work uses a bounded, process-local lifespan dispatcher; FastAPI BackgroundTasks only provide a post-commit wake-up signal. Operate one API worker. A durable external queue/worker, retention policy, production storage controls, authentication/tenant isolation and deployment sign-off remain release work.

Do not disable the production authorization guard to make a deployment appear functional.

## Documentation

The maintained product and engineering references live in <a href="docs/README.md">docs/</a>.

- [Documentation map](docs/README.md) — source of truth, document index and task routing.
- [System architecture](docs/01-system-architecture.md) — service boundaries and integrations.
- [Invoice processing](docs/02-invoice-processing.md) — capture, extraction, reliability and processing lifecycle.
- [Backend and VAT rules](docs/04-backend-and-vat-rules.md) — deterministic checks and financial calculations.
- [Agent trust guardrails](docs/05-agent-and-trust-guardrails.md) — Investigator scope, evidence and output validation.
- [Data model and API](docs/06-data-model-and-api.md) — persistence and API contracts.
- [Backend execution contract](docs/26-backend-execution-contract.md) — upload, rules, processing and report contracts.
- [Demo and release checklist](docs/28-demo-and-release-checklist.md) — rehearsal and production gates.
- [Contribution guide](CONTRIBUTING.md) and [agent instructions](AGENTS.md).

## Contributing

Contributions should be focused and reviewable. Read <a href="CONTRIBUTING.md">CONTRIBUTING.md</a> and the relevant document in <code>docs/</code> before changing a subsystem. Keep VAT decisions deterministic, add tests for behaviour changes, and never commit secrets or real invoice data.

## License

No <code>LICENSE</code> file is currently included in this repository. An explicit open-source license has not yet been selected.
