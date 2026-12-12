# I.07 — Upload, queue and repository hardening

- Task IDs / owner / priority: I.07 / Ibrahim / P0 reliability; production blockers tracked separately.
- Status: Merged into canonical `main` on 2026-12-12. The merge commit is `1654cf1b3c354ade62c1ac5a8d0bc5ec7d431a71`; PR [#35](https://github.com/ibrahimMohamed124/saqr/pull/35) is closed and merged.
- Base / working branch / PR: `e56d550d24805a0f75cd3c9b87c4dc56ef7321d0` / `fix/upload-and-runtime-hardening` / [upstream PR #35](https://github.com/ibrahimMohamed124/saqr/pull/35).
- Final merged-main verification: CI run [#49006738791](https://github.com/ibrahimMohamed124/saqr/actions/runs/49006738791) completed successfully on the merge commit. Backend, Frontend, Chromium and WebKit jobs all passed; CodeQL run [#49006738808](https://github.com/ibrahimMohamed124/saqr/actions/runs/49006738808) also passed. The earlier feature-head CI run is historical implementation evidence, not the final merged-head check.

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
- [x] Run focused checks and inspect diff; local full-suite execution was environment-constrained, then canonical GitHub CI completed all required suites
- [x] Update owning docs
- [x] Record available validation evidence and remaining environment / product blockers
- [x] Open scoped upstream PR #35 and reconcile the actual branch/base/head state
- [x] Merge PR #35 into canonical `main` (merge commit `1654cf1b3c354ade62c1ac5a8d0bc5ec7d431a71`).
- [ ] Record a separate post-merge review of the shared `BatchScanner.tsx` upload/camera integration and verify repository branch-protection settings; the PR merge itself is not evidence that those governance controls were completed.

## Validation and handoff

**Local isolated-worktree checks:** 89 focused API tests passed; Python `compileall`, isolated strict TypeScript check for `upload-pipeline.ts`, `git diff --check`, and LF line-ending verification passed. The local container did not have the repository-pinned FastAPI version, PostgreSQL/psycopg, or locked frontend dependencies, so its full local suite was not available.

**Concurrency-test correction:** the first canonical full-suite run exposed one non-deterministic assertion in `test_demo_processing_recovery_retry_check_record_and_rollup_integration`: it assumed a fixed invoice completion order when two dispatcher workers process identical R4 pairs concurrently. The production rule and client-level persistence lock were unchanged. The integration test now verifies one initial finding per duplicate pair independent of completion order, then selects the unflagged partner for CheckRecord and stale-queue reprocessing and verifies reciprocal R4 evidence. This removes dependence on worker scheduling rather than weakening the expected R4 result.

**Canonical GitHub CI:** all required jobs passed on PR head `41a9d3e3c531a223c621bad3e764010239acd475` (2026-12-12, [CI run](https://github.com/ibrahimMohamed124/saqr/actions/runs/49002215916)):
- Backend Python 3.12: locked dependency install, OCR setup, Alembic migration verification, Ruff, Python type-check and all API/PostgreSQL tests passed.
- Frontend Node.js 26: locked dependency install, Vitest/component tests, ESLint, production build and TypeScript check all passed.
- Mobile Chromium and WebKit browser regression/layout audits and dedicated live-preview browser tests passed, with browser evidence uploaded.
- Dependency Review and Collaboration Guard passed. The dependency job found no newly introduced dependency; fallback lockfile audits were skipped, not failed. Collaboration Guard verifies canonical upstream freshness and merge simulation; it does not inspect fork-only PRs.

**Post-merge integration and governance follow-up:**
- Fork PR [#72](https://github.com/Roxyh-code/saqr/pull/72) also changes `web/src/components/camera/BatchScanner.tsx`. Its inspected hunks are separate from PR #35's partial-upload recovery handler, so this is a same-file integration dependency rather than a confirmed textual conflict. Before any later merge that incorporates PR #72's capture/live-preview changes, an independent reviewer should validate the combined behavior against the then-current upstream baseline. This follow-up does not block the documentation/CI scope of PR #36.
- Fork PR [#62](https://github.com/Roxyh-code/saqr/pull/62) overlaps backend files but its own description explicitly says **temporary, do not merge** and it is based on a stale fork baseline. It is not a merge dependency and must not be merged or cherry-picked. Fork PR [#61](https://github.com/Roxyh-code/saqr/pull/61) is also an older draft with a documentation overlap; reconcile only if it is later promoted for handoff.
- An independent human approval was not captured in PR #35 metadata, and CodeRabbit's check was skipped. The current GitHub branch endpoint reports `main` as `protected: false`, and the repository-level rulesets endpoint returns an empty list; organization-level rules could not be verified. A repository administrator should enable and verify rules requiring independent review, required CI, conversation resolution and an up-to-date branch.

**Release blockers unchanged:** authentication/tenant isolation is not implemented; production data routes remain fail-closed. UAE FTA/VAT approval remains a product/legal decision. The dispatcher remains an in-process MVP pool and must run as one API worker; it is not a durable external queue. This PR does not claim production readiness.

The source changes remain scoped to upload chunking, bounded dispatch, line-ending policy, tests and operational docs. No production VAT rules or authentication semantics were changed. The merge completed; the outstanding work is post-merge shared-file review and repository governance, not I.07 implementation.
