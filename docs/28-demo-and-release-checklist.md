# 28 — Demo and release checklist

Status snapshot, 12 December 2026. Canonical `main` is at `1654cf1b3c354ade62c1ac5a8d0bc5ec7d431a71`; upload chunking and bounded dispatch PR #35 is merged. The merged SHA passed Backend, Frontend, Chromium and WebKit in [CI run #49006738791](https://github.com/ibrahimMohamed124/saqr/actions/runs/49006738791), and CodeQL passed in [run #49006738808](https://github.com/ibrahimMohamed124/saqr/actions/runs/49006738808). This is a code/CI checkpoint, not a deployment or production approval. This checklist is a rehearsal and release evidence record, not a replacement for architecture (01), trust rules (05), deployment (15), API contract (26), or task plans.

## Choose the demo mode

- **Synthetic public/demo candidate:** explicit mock API, fixed sample data, no paid provider or live upload endpoint. Clearly label synthetic sample results during demonstrations. The temporary integrated mock branch (#61) predates some review fixes; refresh and rehearse the exact release candidate before demonstration.
- **Controlled local live candidate:** use canonical `main` with a configured vision-capable provider and Tesseract, and synthetic invoices only. The example `LLM_PROVIDER=mock` deliberately fails closed for real uploads. The PostgreSQL pipeline integration test uses deterministic mock adapters; it is not a live-provider quality run or a browser-to-production smoke test. Do not use old #62 validation code as a release branch.
- **Production live:** only when the formal API, auth, tenant isolation, current-attempt and report authorization gates pass. No real invoice/customer data in public demo. No automatic messages. Keep live sharing disabled until separately approved and validated.

## Physical-device rehearsal (P0)

Record release SHA, device/OS, browser/version, demo mode, locale and pass/fail with sanitized evidence. Browser CI mobile viewport emulation is not physical-device certification.

- [ ] iPhone Safari and Android Chrome: HTTPS camera permissions, rear-camera preference, denial/file-picker fallback, usable photo, repeated capture and track release.
- [ ] Photo and multi-page PDF: limits, queue, start-checking enabled, correct progress and terminal state. On formal live API, verify actual canonical pages and reload recovery.
- [ ] Findings: verified amount overlay on correct page, ambiguity suppresses unsupported box, manual review not falsely clear, no cross-invoice location.
- [ ] Voice (#19): English and Arabic matching local voices, actual audible output, delayed loading, stop/exit, no autoplay, unavailable voice transcript. Arabic verified-line fixture may require separate release integration; record as not tested until available.
- [ ] WhatsApp (#20): synthetic mock only; fixed aggregate summary, correct team-controlled international number, explicit confirmation, change number clears confirmation, inspect wa.me composer. Do not tap Send; verify no automatic send or real customer/supplier data. Live sharing still disabled.
- [ ] Responsive 320–430px, no horizontal overflow, keyboard and accessible controls, Arabic locale/RTL where implemented, reduced motion.
- [ ] Formal live mode: repeated uploads, interruption/retry/recovery, duplicate versus transport replay, current attempt only, separate tenant cannot access data, report authorization.

## Deployment preparation

Use the existing [runbook](15-deployment-runbook.md). Proposed split: Vercel frontend and a persistent FastAPI service plus managed PostgreSQL/private upload storage. This is a candidate architecture, not an approved vendor or provisioned account. Verify selected host limits, region, persistent storage, pricing and runtime support before actual deployment.

**Synthetic preview:** build web/ with NEXT_PUBLIC_API_MODE=mock and no real API secrets. Confirm synthetic data only and review the exact deployed SHA. Do not advertise it as a functioning live VAT service.

**Formal live deployment gates (do not proceed before passing):**

- [x] I.04/I.05/I.06 and I.07 backend implementation are present on canonical `main`; PR #35 is merged. This does not complete independent review/governance or production approval.
- [ ] Implement and test actual authentication and tenant-level access checks for clients, batches, invoices, pages, reports and retry/mutations. CORS is not authorization.
- [ ] No temporary local bridge, debug data, public invoice directory, real customer test documents or credentials in the release.
- [ ] Frontend HTTPS and actual API URL; backend WEB_ORIGIN restricted to intended origin; server-only LLM_PROVIDER, LLM_MODEL and LLM_API_KEY. No secrets in NEXT_PUBLIC_*.
- [ ] PostgreSQL managed/persistent DATABASE_URL, private UPLOAD_DIR with retention/access controls, Alembic upgrade and head check before traffic; backup and recovery plan. Current workflow runs PostgreSQL migration checks; do not confuse that with production deployment evidence.
- [ ] Install Tesseract English/Arabic data; verify languages. Confirm Python/Node lockfiles and approved model-specific execution limits, provider usage/cost bounds and no secret logging.
- [ ] Operate one API worker: the lifespan dispatcher is a bounded in-process pool, while FastAPI BackgroundTasks only wake it after commit. This is not a durable external queue or a distributed worker system. Retain explicit recovery and do not assume queued work is durably dispatched across process loss.
- [ ] Actual health/API, auth/tenant tests, synthetic live upload-to-findings-to-report smoke and error recovery. Verify current attempt and explicit finding_id contract. Keep live sharing off until approval.
- [ ] Record release SHA, CI runs, host URL, deployment owner, known gaps, rollback owner and compatible migration state. Do not claim deployed until verified.

## Evaluation evidence and screenshots

Never present oracle accuracy as model accuracy, or unit-test pass rate as business-detection precision. Retain dataset/ruleset/prompt/model versions, case count, failed/missing/abstained cases, mode, exact metric denominators, latency and usage where known. The maintained synthetic harness currently defines 11 cases (TC01–TC11). CI run [#49008543716](https://github.com/ibrahimMohamed124/saqr/actions/runs/49008543716) completed an OCR-oracle smoke on TC01, TC02 and TC08 using real Tesseract and the configured 75% confidence threshold: 3/3 cases passed; TC01/TC02 each emitted 3/3 expected amount boxes and reached R2 readiness, while TC08 correctly withheld readiness for manual review. This is source-corroboration/geometry evidence only, not live-provider AI accuracy or R1–R4 business-rule precision/recall. No live provider run or actual-app observation scoring is recorded; usage and cost therefore remain unknown. The backend disposable-schema pipeline test exercises the real worker, a deterministic mock Investigator transport and report endpoints, but it does not measure real model quality or prove the full browser upload flow.

Capture after final integration:
- Welcome / scanner: original design assets, no redesign.
- Batch results / invoice detail: actual synthetic or approved synthetic-live results, label mode; avoid hidden test controls and sensitive details.
- Client report / review: preview only, no recipient/phone/account information.
- Evaluation summary: actual measured output with coverage and limitations.

Do not invent screenshots or replace existing art. No public URL, metrics, or voice/WhatsApp rehearsal supplied yet.

## Release sign-off record

| Item | Evidence required | Current status |
|---|---|---|
| Final commit and CI | Exact SHA, links to all jobs | Passed on `1654cf1`; [CI #49006738791](https://github.com/ibrahimMohamed124/saqr/actions/runs/49006738791), [CodeQL #49006738808](https://github.com/ibrahimMohamed124/saqr/actions/runs/49006738808) |
| Physical camera / speech | Device/browser, EN/AR audible tests | Pending |
| WhatsApp rehearsal | Test-only destination/confirmation, no send | Pending |
| Backend pipeline integration | Real worker + PostgreSQL disposable schema + deterministic mock Investigator + report endpoints | Covered by CI; not a real-provider/browser upload smoke |
| Live upload and tenant authorization | Browser upload → configured real provider → findings → report, plus cross-tenant denial tests | Pending; authentication and tenant isolation are not implemented |
| Evaluation | Versioned actual results and failure counts | Pending; 11-case harness exists, no live measurement recorded |
| Public URL | Verified deployed mode and smoke | Pending |
| Screenshots/submission | Actual files and official deadline/requirements | Pending |

Keep #61/#62 as validation branches only; do not merge them wholesale. Final integration and release approval remain human-owned.
