# I.07 — Upload, queue and repository hardening

- Task IDs / owner / priority: I.07 / Ibrahim / P0 reliability; production blockers tracked separately.
- Status: In Progress
- Base / working branch / PR: `e56d550d24805a0f75cd3c9b87c4dc56ef7321d0` / `fix/upload-and-runtime-hardening` / pending
- Last verified checkpoint: Clean isolated worktree created from canonical `main`; source ZIP retained unchanged.

## Objective and references

Fix the confirmed multi-file upload failure, enforce bounded in-process invoice processing, and make LF line endings durable on every clone/checkout. Add regression tests for partial uploads, definitive rejections, ambiguous transport failures, and worker concurrency. Reconfirm the existing fail-closed production guard and provisional VAT ruleset metadata rather than weakening either boundary.

References: [`AGENTS.md`](../../../AGENTS.md), [I.03 upload contract](I.03-upload-and-page-contract.md), [I.05 processing recovery](I.05-processing-recovery-and-demo.md), [26 backend execution contract](../../26-backend-execution-contract.md), [02 invoice processing](../../02-invoice-processing.md), [04 VAT rules](../../04-backend-and-vat-rules.md), and [07 quality/security](../../07-quality-security-and-deployment.md).

Dependencies/open decisions: The repo currently has no authentication or tenant model; production data routes already fail closed with `AUTHORIZATION_NOT_CONFIGURED`. Full authenticated multi-tenant access requires an explicit identity/session/account-provisioning design and is not safely inferred from UUIDs. UAE FTA interpretations, threshold, source references and severity mappings are provisional; only the product/legal owner can approve them. This work must not claim either blocker is solved by changing code labels.

## Scope and non-goals

- In scope: sequential client-side upload chunking under the existing 20 MiB request-file budget; exact receipt aggregation; partial-success and retry-safe failure states; LF checkout policy; bounded queue dispatch and configuration; regression coverage; explicit release-gate tests/docs.
- Out of scope: silently changing VAT thresholds, legal wording, R1–R4 semantics or claiming legal approval; inventing an auth provider, user-registration flow, tenant ownership for legacy client data, or production credentials; replacing the in-process MVP dispatcher with an external durable queue.

## Implementation

1. Add `.gitattributes` with `* text=auto eol=lf` and explicit binary extensions. Normalize the active checkout and verify no whitespace-only mass diff remains.
2. Split prepared uploads into sequential requests whose combined file bytes do not exceed 20 MiB. Validate every response and return a combined receipt. Once any chunk is accepted, never replay it. Distinguish an explicit HTTP rejection from an ambiguous network/5xx outcome and expose partial acceptance in a safe user message.
3. Remove one-background-task-per-invoice scheduling. The dispatcher polls for current queued attempts, starts at most `PROCESSING_MAX_CONCURRENCY` tasks, and fetches no more queued work than available slots. Keep PostgreSQL row locking/current-attempt checks as the cross-task guard. Default to a small bounded concurrency and a short poll interval.
4. Test that production continues to fail closed for all data endpoints until authentication/tenant authorization is actually implemented, and that the ruleset remains explicitly provisional. No production release claim is permitted.
5. Update focused docs with the operational semantics and exact remaining release blockers.

## Acceptance and test plan

- A group of two 11 MiB PDFs is submitted as two successful requests, not one rejected 22 MiB request.
- A single file larger than the 20 MiB per-file limit is rejected before network writes; each prepared file is still validated.
- Responses are aggregated only after batch ID, accepted count, and unique invoice IDs validate for each chunk.
- A later definitive rejection reports known partial success without treating accepted chunks as uncertain or replaying them; a transport failure after write start is marked uncertain and never auto-replayed.
- Existing batch cap is checked before upload; the server remains authoritative under concurrent requests.
- Dispatcher never starts more than the configured in-process concurrency, never schedules duplicate tasks already in flight, and eventually drains queued work over successive polling cycles.
- All tracked text files check out with LF; binary assets are not rewritten.
- Production data requests remain unavailable without an auth/tenant system; provisional VAT ruleset remains explicitly unapproved.
- Run focused frontend/backend tests first, then all locally available quality checks. PostgreSQL-only and browser/device checks must be reported separately if unavailable.

## Execution checklist

- [x] Context and plan recorded before functional edits
- [x] Implement and add relevant tests
- [x] Run focused checks and inspect diff; full-suite checks are environment-blocked
- [x] Update owning docs
- [x] Record available validation evidence and remaining environment / product blockers
- [ ] Open scoped PR and reconcile master status from actual GitHub state

## Validation and handoff

Implementation is present in the isolated feature worktree. The focused API suite passed **89 tests** (`test_processing_dispatcher.py`, `test_rules.py`, `test_upload_files.py`, `test_processing.py`, and `test_report_contract.py`); `compileall` passed for `api/app` and `api/tests`; an isolated strict TypeScript check passed for `upload-pipeline.ts`; `git diff --check` passed; and tracked text files were verified as LF with binary assets excluded from conversion.

The full repository gates could not be completed in this container. The installed FastAPI is 0.128.2 while this project requires >=0.165.0 (the app uses the newer `max_body_size` route option); the environment has no psycopg driver or PostgreSQL server, no local `web/node_modules`, and npm offline installation cannot resolve uncached packages. Thus PostgreSQL/API route integration tests, the full frontend Vitest/ESLint/build suite, `ruff`, and `mypy` are **not verified** here. A broader pytest attempt reached environment errors from those missing/mismatched dependencies; those failures are not reported as product-code passes.

The source ZIP remains untouched. The worktree is based on canonical `main` at `e56d550d24805a0f75cd3c9b87c4dc56ef7321d0`. Container Git cannot resolve `github.com`, so remote push and PR creation still require a successful authenticated network path. Production authentication/tenant isolation and FTA/legal ruleset approval remain explicit release blockers; the existing production fail-closed guard is retained and tested, not weakened.
