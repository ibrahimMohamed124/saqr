# Saqr — Master Development Plan v0.8

Historical schedule baseline: 2026-12-03. Current upstream reconciliation: 2026-12-14 against canonical `main` commit `f017201dbfd40154d758303e52de2ec8303fbda9`. The original Dec 7, 2026 target date has passed; this plan does not record a submission outcome. The phase checklists below preserve the historical schedule and owner allocations; use the current-main reconciliation and task records below for actual backend status. Historical PR numbers may refer to [Roxyh-code/saqr](https://github.com/Roxyh-code/saqr), not upstream. P0 = core, P1 = stretch, P2 = optional. One independently reviewable logical change per PR; no automatic merge. Confirm shared contracts and owner approvals before changing cross-owner work.

## Tracking convention

Use [task-plan template](tasks/TEMPLATE.md) and [execution workflow](../13-agentic-workflow.md). The historical phase checklists below retain stable IDs and merged evidence; the active work-package index links detailed plans and PRs. A missing task-plan link means not yet planned, not implemented. Status vocabulary: Pending, Planning, In Progress, Validating, In Review, Merged, Blocked. Reconcile actual PR/check state on resume and after merge; never mark a feature complete from a design-only PR.

## Canonical upstream reconciliation — 2026-12-14

Current source of truth: `ibrahimMohamed124/saqr:main` at `f017201dbfd40154d758303e52de2ec8303fbda9`.

- Backend work packages I.01–I.07 are implemented on canonical `main`. I.07's upload chunking and bounded in-process dispatcher changes were merged by [PR #35](https://github.com/ibrahimMohamed124/saqr/pull/35).
- The merged SHA passed [CI run #49006738791](https://github.com/ibrahimMohamed124/saqr/actions/runs/49006738791): Backend (Python 3.12), Frontend (Node.js 26), mobile Chromium and mobile WebKit. [CodeQL run #49006738808](https://github.com/ibrahimMohamed124/saqr/actions/runs/49006738808) also passed.
- Backend validation includes PostgreSQL migration checks and a disposable-schema pipeline integration test covering the real invoice worker, deterministic mock Investigator transport and report endpoints. PR #48 additionally merged thermal-receipt OCR preprocessing, receipt summary matching and R2 source-evidence gating; its post-merge backend/frontend/browser CI and CodeQL passed. This does not yet establish a live-provider quality benchmark, HTTP upload-to-real-OCR acceptance or deployed production smoke.
- Production remains blocked by missing authentication and tenant isolation, unapproved UAE VAT/FTA rules, unresolved report/SupplierNote policy and unavailable real Investigator evidence adapters. The 11-case synthetic evaluation harness has not produced a recorded live provider/OCR run or actual-app scoring report. Physical-device tests, actual voice/WhatsApp rehearsal and deployment/public URL evidence remain outstanding.
- The backend worker pool is process-local and bounded; operate one API worker. A durable external queue is not implemented. Use synthetic invoices only; production data routes remain fail-closed.

Rows marked Pending in the historical phase tables below are not automatically current-state declarations. Reconcile the owning task plan and current branch before restarting those tasks.

| Work package / task IDs | Owner | Priority | Status at this planning snapshot | Task plan | PR |
|---|---|---|---|---|---|
| 0.20 Persistent task planning | Roxy | P0 | Merged | [Workflow](../13-agentic-workflow.md) | [#39](https://github.com/Roxyh-code/saqr/pull/39) |
| 3.01 Welcome | Roxy | P0 | Merged | [Welcome plan](tasks/3.01-welcome-screen.md) | [#40](https://github.com/Roxyh-code/saqr/pull/40) |
| 1.10 / 3.01 refinement: UI layout foundation | Roxy | P0 | Merged | [Layout refinement](tasks/1.10-ui-layout-refinement.md) | [#41](https://github.com/Roxyh-code/saqr/pull/41) |
| 1.11 Visual language, component recipes and layout audit | Roxy | P0 | Merged | [Visual language](tasks/1.11-visual-language.md) | [#42](https://github.com/Roxyh-code/saqr/pull/42) |
| 3.01b Welcome rebuilt to the 1.11 hero composition | Roxy | P0 | Merged | [Task plan](tasks/3.01b-welcome-rebuild.md) | [#43](https://github.com/Roxyh-code/saqr/pull/43) |
| 3.02–3.03, 3.05 Client setup | Roxy | P0 | Merged | [Task plan](tasks/3.02-3.03-3.05-client-setup.md) | [#44](https://github.com/Roxyh-code/saqr/pull/44) |
| 3.04 Demo entry | Roxy | P0 | Merged | [Task plan](tasks/3.04-demo-batch-entry.md) | [#46](https://github.com/Roxyh-code/saqr/pull/46) |
| 0.21 Browser regression and CI | Roxy | P0 | Merged | [Task plan](tasks/0.21-browser-regression-ci.md) | [#47](https://github.com/Roxyh-code/saqr/pull/47) |
| 0.22–0.24 Collaboration protocol, sync guard and overlap detection | Roxy + Ibrahim review | P0 | Validating | [Task plan](tasks/0.22-0.24-collaboration-guard.md) | — |
| 0.25 Distributed progress tracking | Shared | P1 | Pending | — | — |
| 0.26 API contract drift detection | Shared | P0 | Pending | I.06 / live integration | — |
| 4.01–4.03 Camera | Roxy | P0 | Merged | [Task plan](tasks/4.01-4.03-live-camera.md) | [#48](https://github.com/Roxyh-code/saqr/pull/48) |
| 4.04–4.06 Upload | Roxy | P0 | Merged | [Task plan](tasks/4.04-4.06-upload-pipeline.md) | [#49](https://github.com/Roxyh-code/saqr/pull/49) |
| A.01 LLM adapter and extraction schema | Roxy | P0 | Merged | [Task plan](tasks/A.01-extraction-foundation.md) | [#50](https://github.com/Roxyh-code/saqr/pull/50) |
| A.02 Vision extraction, OCR and field alignment | Roxy | P0 | Merged | [Task plan](tasks/A.02-vision-ocr-alignment.md) | [#51](https://github.com/Roxyh-code/saqr/pull/51) |
| A.02 follow-up: UAE receipt date OCR recovery | Shared | P0 | In Review | [Task plan](tasks/invoice-date-read-reliability.md) | [#51](https://github.com/ibrahimMohamed124/saqr/pull/51) |
| A.03 Extraction reliability and retry | Roxy | P0 | Merged | [Task plan](tasks/A.03-extraction-reliability.md) | [#52](https://github.com/Roxyh-code/saqr/pull/52) |
| A.04 (runtime), B.01–B.02 Investigator tools/context/state | Roxy | P0 | Merged | [Task plan](tasks/A.04-investigator-runtime.md) | [#53](https://github.com/Roxyh-code/saqr/pull/53) |
| A.04 (guard), B.03–B.04 Semantic guard and shared budget | Roxy | P0 | Merged | [Task plan](tasks/B.03-B.04-trust-and-budget.md) | [#54](https://github.com/Roxyh-code/saqr/pull/54) |
| B.05 Backend and deterministic business logic | Ibrahim | P0 | Implemented in I.01–I.07; production gates remain | [I.01–I.07 plans](#backend-implementation-plans-i01i07) | [#35](https://github.com/ibrahimMohamed124/saqr/pull/35) |
| 5.01–5.05 Batch progress/results | Roxy | P0 | Merged | [Task plan](tasks/5.01-5.05-batch-progress-results.md) | [#55](https://github.com/Roxyh-code/saqr/pull/55) |
| 6.01–6.05 Invoice detail | Roxy | P0 | Merged | [Task plan](tasks/6.01-6.05-invoice-detail.md) | [#56](https://github.com/Roxyh-code/saqr/pull/56) |
| 7.02–7.05 Character runtime | Roxy | P0 | Merged | [Task plan](tasks/7.02-7.05-saqr-character.md) | [#57](https://github.com/Roxyh-code/saqr/pull/57) |
| 8 Client report | Roxy | P0 | Pending | — | — |
| A.05–A.06 Verified content and evaluation | Roxy | P0 | Pending | — | — |
| 9.02 HTTP upload-to-thermal-receipt E2E | Ibrahim (shared boundary) | P0 | In Progress | [Task plan](tasks/9.02-backend-invoice-e2e.md) | [#49](https://github.com/ibrahimMohamed124/saqr/pull/49) |
| 9 Integration and release | Shared | P0 | Pending | — | — |

## Current ownership and delivery windows

- Roxy: frontend; LLM extraction, OCR, reliability, Investigator/Harness, verified text and evaluation; define VAT requirements and expected golden answers.
- Ibrahim: backend, database, deterministic normalization/arithmetic/rules/risk, generator, report data and persistence, job lifecycle and backend recovery. He chooses his own daily schedule.
- Dec 3 Roxy: welcome/client/demo; camera/upload and extraction/OCR. Dec 4 AM: Investigator/Harness/guardrails and interface handoff; PM unavailable (flight). Dec 5 AM unavailable (flight); PM/evening: progress/review/Saqr/report and integration. Dec 6: evaluation, QA, deployment and demo; Dec 7: final checks and submission. Target freeze Dec 5 evening; aggressive, defer stretch before core validation.

## Phase 0 — Engineering Foundation
| ID | Task | Priority | Baseline status |
|---|---|---|---|
| 0.01 | Repository Configuration | P0 | merged #5 |
| 0.02 | CI Workflow fix | P0 | merged #6; current baseline CI passed |
| 0.03 | Dec 2 Design Updates | P0 | merged #8 |
| 0.04 | AI-native Development Guidelines | P0 | merged #2 |
| 0.05 | Frontend Architecture | P0 | merged #3; design only |
| 0.06 | API Contract | P0 | merged #7; team agreement pending |
| 0.07 | Testing Strategy & Definition of Done | P0 | merged #4; design only |
| 0.08 | Persistent Execution Plan | P0 | merged #9 |
| 0.09 | Agentic Build & Validation Loop | P0 | merged #10; documented manual workflow, not autonomous runtime |
| 0.10 | GitHub Issue Templates | P0 | merged #11 |
| 0.11 | Frontend Unit Testing Setup | P0 | merged #29/#33; verified baseline CI |
| 0.12 | Independent AI Code Review Workflow | P0 | merged #12; manual independent review protocol only |
| 0.13 | PR Template & Quality Gates | P0 | merged #13 |
| 0.14 | Agent Context Routing & Documentation Index | P0 | merged #15 |
| 0.15 | Architecture Decision Records | P1 | merged #14/#34; first ADR recorded |
| 0.16 | E2E Testing Setup | P1 | merged #32; browser execution unverified |
| 0.17 | Deployment & Monitoring Runbook | P1 | merged #16; runbook only |
| 0.18 | Branch Protection & Merge Policy | P0 | settings; owner approval |
| 0.19 | Camera feasibility research / acceptance | P0 | research complete; standalone PoC superseded by 4.08 and 9.03 |
| 0.20 | Task-level Persistent Planning | P0 | merged #39; docs only |
| 0.21 | Browser regression and CI integration | P0 | merged #47; both browser jobs passed |
| 0.22 | Multi-agent Collaboration Protocol | P0 | validating; see 27 |
| 0.23 | Upstream Sync and Merge Conflict Checker | P0 | validating |
| 0.24 | File Ownership and Cross-PR Overlap Detection | P0 | validating |
| 0.25 | Distributed Task Tracking and Progress Sync | P1 | pending |
| 0.26 | API Contract Drift Detection | P0 | pending; align with I.06 |

## Cross-workstream AI and backend acceptance

Roxy owns B.01–B.04 AI implementation; Ibrahim owns persisted state/job lifecycle and B.05 backend recovery; coordinate shared interfaces. These remain unchecked until runtime evidence exists.

- [ ] B.01 — On-demand Context Retrieval (P0, Investigator implementation/review). Build a finding-scoped context from verified facts; retrieve additional evidence only through bounded read-only tools; enforce scope, response/token budgets and the existing five-call limit. Review prompt inputs and tool results with synthetic tests before integration (9.01). Backend owner to confirm implementation details; see [agent guardrails](../05-agent-and-trust-guardrails.md#on-demand-context-retrieval).

- [ ] B.02 — Unify Investigator Execution State and Business State (P0, scoped state/trace consistency; coordinate with backend owner). Use a single authoritative ordered run-event record to derive progress and tool-call usage where practical; persist consistent checkpoints and terminal outcomes; test interruption, duplicate events and recovery/fallback. Full event sourcing, arbitrary replay/forking and durable job orchestration are not required for the hackathon. Review with B.01, B.03–B.05, 6.06, 9.01 and 9.05; retain sanitized trace and consistent terminal outcomes; see [agent guardrails](../05-agent-and-trust-guardrails.md#unified-investigator-state).

- [ ] B.03 — Evidence Grounding & Semantic Validation (P0). Require typed action/template/role-bound evidence references; verify provenance, scope, semantic roles and action eligibility before deterministic localized rendering and number guard. Test swapped real values, wrong fact roles, unsupported conclusions and fallback. See [guardrails](../05-agent-and-trust-guardrails.md#evidence-grounding-and-semantic-validation).
- [ ] B.04 — Unified Execution Budget & Retry Policy (P0). Bound model calls, input/output tokens, elapsed time, retries and batch concurrency under shared accounting; retain five admitted tool calls per finding. Track usage/cost when available, establish numeric limits after representative measurements; test exhaustion, nested retries and cancellation. See [guardrails](../05-agent-and-trust-guardrails.md#execution-budget-and-control-flow).
- [ ] B.05 — Idempotency & Pipeline Recovery (P0, demo scope). Coordinate mutation identity, atomic batch cap, safe retry, stale-work recovery/failure and report uniqueness with backend owner. Distinguish transport retries from business duplicate invoices. No durable engine required. See [pipeline](../02-invoice-processing.md#idempotency-and-pipeline-recovery).
- Existing extraction/R2 open decision: resolve extraction fidelity versus business arithmetic validity with backend owner before rule integration; add fixtures proving reliably extracted incorrect arithmetic reaches R2, while unreliable readings remain manual review. No new legal rules or tolerance assumed.

## AI and backend implementation backlog

### Roxy — AI engineering
- [x] A.01 LLM adapter and typed extraction schema (P0).
- [x] A.02 Vision extraction, English/Arabic OCR, confirmed field alignment (P0).
- [x] A.03 Reliability validation, targeted retry/manual review (implementation merged; R2 policy approval/integration pending) (P0).
- [ ] A.04 Investigator loop, typed tools, action/prompt, semantic/number guard, trace and fallback; B.01–B.04 (P0).
- [ ] A.05 Verified EN/AR explanations and report/note templates; coordinate report data with Ibrahim (P0).
- [ ] A.06 Define golden cases/expected answers and evaluate extraction/rules/actions, latency/cost/regression (P0; 9.08).
- [x] A.07 Thermal receipt extraction and evidence (P0; support the observed single-rate receipt layout without weakening independent evidence; [Task plan](tasks/A.07-thermal-receipt-support.md)).

### Ibrahim — Backend and deterministic business logic
- [x] I.01 PostgreSQL foundation, Psycopg dependency/lockfile, settings-driven SQLAlchemy sessions and Alembic (P0; merged PR #12).
- [x] I.02 SQLAlchemy data models, JSONB/enums, relationships, database constraints and migrations (P0; merged PR #12).
- [x] I.03 Upload validation, private file storage, canonical invoice pages and atomic 20-invoice batch cap (P0; upstream PR #13 merged; live frontend integration pending).
- [ ] I.04 Supplier normalization, integer-fils arithmetic, deterministic R1–R4 rules and VAT-at-risk aggregation (P0).
- [ ] I.05 Processing attempts, retry/recovery, concurrency safeguards and idempotent eight-invoice demo seed (P0).
- [ ] I.06 API/DTO/error contracts, report events, frontend integration and end-to-end backend validation (P0).
- [ ] I.07 Upload chunking, bounded processing dispatch and LF repository normalization (P0 reliability; implementation and all PR CI gates passed in [upstream PR #35](https://github.com/ibrahimMohamed124/saqr/pull/35); cross-owner review and merge pending; does not resolve production authentication/tenant isolation or UAE FTA approval).

See the I.01–I.07 task plans below for sequencing, dependencies and acceptance criteria. Do not use the older task boundaries from the historical phase checklist.

## Subsequent phases

Testing sprint baseline: PRs #29–33 merged; see [22](../22-frontend-test-setup.md) for dated CI evidence and [23](../23-e2e-testing.md) for browser evidence and CI integration; 0.21 records the current regression baseline. B.01/B.02 design records merged #36/#37; B.03–B.05 design refinements merged #38. B.01–B.04 runtime PRs #53/#54 are merged; production worker, persistence, provider measurement and evaluation remain open.

### Phase 1 — Design System

Foundation merged in #17–25; component tests #30. Checked means implementation merged in the planning fork, not full physical-device or accessibility certification.
- [x] 1.01 Design Tokens (P0)
- [x] 1.02 Mobile-first App Shell & Layout (P0)
- [x] 1.03 Button & Interactive Controls (P0)
- [x] 1.04 Card & Surface Components (P0)
- [x] 1.05 Risk Badge & Status Components (P0)
- [x] 1.06 Progress & Loading Components (P0)
- [x] 1.07 Component Preview Page (P1)
- [x] 1.08 Accessibility & RTL Foundation (P0)
- [x] 1.09 Mobile Viewport & Safe Area Support (P0)
- [x] 1.10 Shared UI layout and visual quality gate (P0; merged #41; [task plan](tasks/1.10-ui-layout-refinement.md))
- [x] 1.11 Visual language, component recipes and layout audit (P0; merged #42; [task plan](tasks/1.11-visual-language.md))

### Phase 2 — Frontend API Foundation

Foundation merged in #26–28; tests #31 and lockfile repair #33. Checked means provisional implementation merged; live backend reconciliation is still pending.
- [x] 2.01 Typed DTOs & Runtime Validation (P0)
- [x] 2.02 API Client & Error Handling (P0)
- [x] 2.03 TanStack Query Provider (P0)
- [x] 2.04 Mock API Infrastructure (P0)
- [x] 2.05 Synthetic Demo Fixtures (P0)
- [x] 2.06 Invoice Lifecycle & Polling Logic (P0)
- [x] 2.07 Money Formatting & Locale Utilities (P0)

### Phase 3 — Welcome & Client Setup
- [x] 3.01 Welcome Screen (P0; merged #40; visual refinement tracked in 1.10; [task plan](tasks/3.01-welcome-screen.md))
- [x] 3.01b Welcome rebuild to current visual language (P0; merged #43; [task plan](tasks/3.01b-welcome-rebuild.md))
- [x] 3.02 Choose Client Screen (P0; merged #44; visual/runtime validation tracked in task plan)
- [x] 3.03 Recent Clients & Client Creation (P0; merged #44; live integration pending)
- [x] 3.04 Demo Batch Entry Flow (P0; merged #46; live integration pending)
- [x] 3.05 Client list DTO/transport/mock/query and refresh recovery (P0; provisional implementation merged #44; backend contract reconciliation remains open)

### Phase 4 — Invoice Scanner
- [x] 4.01 Live Camera Viewfinder (P0)
- [x] 4.02 Camera Permission Handling (P0)
- [x] 4.03 Native Camera Fallback (P0)
- [x] 4.04 Photo & PDF Upload (P0)
- [x] 4.05 Image Resize & Orientation Handling (P0)
- [x] 4.06 Upload Queue & 20-invoice Limit (P0)
- [ ] 4.07 Animated Scan Frame (P1)
- [ ] 4.08 iOS / Android Camera Compatibility (P0)

### Phase 5 — Batch Processing

[5.01–5.05 work package](tasks/5.01-5.05-batch-progress-results.md) — Merged ([#55](https://github.com/Roxyh-code/saqr/pull/55)). Retry live acceptance, detail/report links and final character assets depend on I.05/I.06, Phase 6/8 and Phase 7.
- [x] 5.01 Batch Progress Screen (P0)
- [x] 5.02 VAT-at-risk Counter (P0)
- [x] 5.03 Invoice Processing Status List (P0)
- [x] 5.04 Failed Upload & Processing Retry (P0)
- [x] 5.05 Batch Results & Risk Filters (P0)

### Phase 6 — Invoice Review

[6.01–6.05 work package](tasks/6.01-6.05-invoice-detail.md) — Merged ([#56](https://github.com/Roxyh-code/saqr/pull/56)). P1 trace visualization and finding override remain separate.
- [x] 6.01 Invoice Detail Screen (P0)
- [x] 6.02 Invoice Image & PDF Viewer (P0)
- [x] 6.03 OCR Field Overlay (P0)
- [x] 6.04 Findings & Rule Evidence (P0)
- [x] 6.05 Manual Review Screen (P0)
- [ ] 6.06 Agent Trace Visualization (P1)
- [ ] 6.07 Finding Override (P1)

### Phase 7 — Saqr Character

[7.02–7.05 runtime work package](tasks/7.02-7.05-saqr-character.md) — Merged ([#57](https://github.com/Roxyh-code/saqr/pull/57)). 7.01 approved final clay artwork and P1 voice/talking remain open.
- [ ] 7.01 Character Artwork & Asset Preparation (P0)
- [x] 7.02 Reusable Saqr Component (P0)
- [x] 7.03 Four Base Moods & Transitions (P0)
- [x] 7.04 Wave, Blink & Celebrate Animations (P0)
- [x] 7.05 Verified Explanation & Speech Bubble (P0)
- [ ] 7.06 ElevenLabs Voice Integration (P1)
- [ ] 7.07 Talking Animation & Audio Sync (P1)

### Phase 8 — Client Report
- [ ] 8.01 Client Report Screen (P0)
- [ ] 8.02 Client Contact Selection (P0)
- [ ] 8.03 Supplier Note Components (P0)
- [ ] 8.04 Message Preview (P0)
- [ ] 8.05 English & Arabic Message Support (P0)
- [ ] 8.06 WhatsApp Integration (P0)
- [ ] 8.07 Copy & Email Fallback (P0)
- [ ] 8.08 CSV Export (P2)

### Phase 9 — Integration, QA & Deployment
- [ ] 9.01 Real API Integration (P0)
- [ ] 9.02 End-to-end Workflow Testing (P0; HTTP upload, real Tesseract receipt reread and R2/manual-review acceptance in progress)
- [ ] 9.03 Physical Mobile Device Testing (P0)
- [ ] 9.04 Accessibility & Responsive QA (P0)
- [ ] 9.05 Performance, Pipeline Observability & Error Handling (P0; correlate stages, usage, versions, retries/fallback and latency)
- [ ] 9.06 Frontend Deployment (P0)
- [ ] 9.07 Production Smoke Test (P0)
- [ ] 9.08 Evaluation Harness & Regression Evaluation (P0; reusable synthetic golden dataset, deterministic scoring, failure/usage metrics; integrate report into demo)
- [ ] 9.09 README & Product Screenshots (P0)
- [ ] 9.10 Demo Video & Submission (P0)
- [ ] 9.11 Forger vs Saqr Experience (P2)
- [ ] 9.12 PWA Manifest & App Icon (P1)
- [ ] 9.13 PWA Standalone Experience Testing (P1)
- [ ] 9.14 Package synthetic demo manifest in Railway image (P0; deployed demo seed fails when Docker build context omits `api/data/demo/manifest-v1.json`)

## Upstream integration checkpoint (Dec 4)

Frontend/AI PRs #50–#57 are merged in the fork; backend I.01–I.03 are merged upstream. Upstream PR #14 merged; the fork main was fast-forwarded to the same canonical commit 3c4a254. Use the canonical upstream as the common baseline from now on. Combined CI, actual API contract reconciliation, shared canonical-page/worker integration and live-device acceptance are still pending. Prioritize integration before Phase 8; do not treat standalone mock/browser or backend unit tests as live end-to-end evidence. PR numbers for I.01–I.03 refer to Ibrahim’s upstream; frontend PR numbers refer to the fork.

## Critical path and acceptance
- Camera feasibility is established by browser documentation; no separate PoC route. Phase 4.01–4.03 implements the scanner; retain real HTTPS iPhone Safari and Android Chrome acceptance (4.08/9.03): permissions, rear camera preference, inline preview, readable repeated captures, denied permission/file fallback, and track release. Do not claim device compatibility until tested. See ADR 0001.
- Implement P0 vertical flow with typed mocks, then integrate verified backend contracts. P1/P2 must not block demo. Public demo uses synthetic invoices only until privacy/access controls are agreed.
- Before each task, confirm actual main, scope, dependencies and acceptance tests; record PR and validation evidence; owner approves merge.

## Backend implementation plans I.01–I.07

The normative backend contract is [26 — Backend execution contract](../26-backend-execution-contract.md). These task plans are mandatory before implementation; update status and acceptance evidence here and in the implementing PR.

| Task | Owner | Priority | Status | Dependencies | Plan |
|---|---|---|---|---|
| I.01 PostgreSQL foundation, sessions and Alembic | Ibrahim | P0 | Merged | — | [Task plan](tasks/I.01-postgresql-foundation.md) |
| I.02 PostgreSQL models, JSONB, enums and constraints | Ibrahim | P0 | Merged | I.01 | [Task plan](tasks/I.02-postgresql-data-model.md) |
| I.03 Upload validation, private storage and page metadata | Ibrahim | P0 | Merged | I.01–I.02 | [Task plan](tasks/I.03-upload-and-page-contract.md) |
| I.04 Supplier normalization, R1–R4, arithmetic and risk | Ibrahim | P0 | Implemented on main; FTA/product/legal approval open | I.02 | [Task plan](tasks/I.04-deterministic-vat-rules.md) |
| I.05 Processing attempts, recovery and idempotent demo batch | Ibrahim | P0 | Implemented on main; bounded in-process dispatcher | I.01–I.04 | [Task plan](tasks/I.05-processing-recovery-and-demo.md) |
| I.06 API/error/report contracts and integration | Ibrahim | P0 | Implemented on main; auth and final report policy open | I.02–I.05 + frontend DTO review | [Task plan](tasks/I.06-api-report-contract-and-integration.md) |
| I.07 Upload chunking, bounded queue dispatch and LF policy | Ibrahim | P0 | Merged on main (PR #35) | I.03 + I.05 | [Task plan](tasks/I.07-platform-hardening.md) · [PR #35](https://github.com/ibrahimMohamed124/saqr/pull/35) |

Historical execution order: I.01–I.06 were sequenced as recorded above; I.01–I.07 are now implemented on canonical main. The task plans remain the detailed record of implementation and evidence. Their merged status does not close the separately listed legal, security, provider, device or deployment gates.
