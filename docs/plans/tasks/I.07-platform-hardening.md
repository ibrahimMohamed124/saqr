# I.07 — Upload, queue and repository hardening

- Task IDs / owner / priority: I.07 / Ibrahim / P0 reliability; production blockers tracked separately.
- **Status: Merged to canonical main on 2026-12-12** in [PR #35](https://github.com/ibrahimMohamed124/saqr/pull/35).
- Base / working branch / PR: `e56d550d24805a0f75cd3c9b87c4dc56ef7321d0` / `fix/upload-and-runtime-hardening` / [upstream PR #35](https://github.com/ibrahimMohamed124/saqr/pull/35).
- Merge commit / current main: `1654cf1b3c354ade62c1ac5a8d0bc5ec7d431a71`.
- Canonical post-merge CI: [CI run #49006738791](https://github.com/ibrahimMohamed124/saqr/actions/runs/49006738791) and [CodeQL run #49006738808](https://github.com/ibrahimMohamed124/saqr/actions/runs/49006738808) both completed successfully on the merge commit.

## Objective and references

Fix the confirmed multi-file upload failure, enforce bounded in-process invoice processing, and make LF line endings durable on every clone/checkout. Add regression tests for partial uploads, definitive rejections, ambiguous transport failures, and worker concurrency. Reconfirm the existing fail-closed production guard and provisional VAT ruleset metadata rather than weakening either boundary.

References: [I.03 upload contract](I.03-upload-and-page-contract.md), [I.05 processing recovery](I.05-processing-recovery-and-demo.md), [26 backend execution contract](../../26-backend-execution-contract.md), [02 invoice processing](../../02-invoice-processing.md), [04 VAT rules](../../04-backend-and-vat-rules.md), and [07 quality/security](../../07-quality-security-and-deployment.md).

## Implementation now on main

1. `.gitattributes` enforces LF for text files and preserves explicit binary extensions.
2. The frontend splits prepared uploads into sequential requests within the backend aggregate request budget while preserving the per-file limit. Confirmed receipts are retained across later chunk failures; accepted or ambiguous requests are never blindly replayed. Definitive rejection and uncertain transport outcomes are distinguished.
3. Per-invoice scheduling is replaced by a lifespan-managed, bounded in-process dispatcher. It schedules no more than the configured free slots, uses a default concurrency of 2 (maximum 8), and recovers queued attempts after restart. FastAPI BackgroundTasks is only a post-commit wake-up signal.
4. Regression tests cover partial upload, rejected and ambiguous outcomes, bounded concurrency, queue recovery, and the concurrent R4 completion-order issue.
5. Operational documentation retains the explicit single-API-worker requirement and does not describe the dispatcher as a durable broker.

## Acceptance and validation

The merged implementation covers the confirmed upload budgets, per-file validation, response receipt validation, partial acceptance and retry-safe failure states, atomic batch cap enforcement, bounded dispatcher concurrency, and LF checkout policy.

The first full backend CI run exposed an order-dependent R4 integration-test assertion under concurrent workers. The test was corrected to assert one initial finding per duplicate pair without assuming completion order, then reprocess the unflagged partner and verify reciprocal evidence. Production R4 logic was not changed.

All required checks passed on PR implementation/test head `41a9d3e3c531a223c621bad3e764010239acd475` in [CI run #49002215916](https://github.com/ibrahimMohamed124/saqr/actions/runs/49002215916): backend Python 3.12 with PostgreSQL/Alembic, Ruff and mypy; frontend Vitest, ESLint, production build and TypeScript; Chromium and WebKit browser regressions and live-preview tests; Dependency Review and Collaboration Guard. The final merge commit then passed the canonical push CI and CodeQL runs linked above.

## Post-merge review and production gates

PR #35 was merged, but GitHub records **no submitted human review** and no inline review threads. The repository's merge action therefore must not be treated as independent code-review evidence. The shared `web/src/components/camera/BatchScanner.tsx` behavior should still receive a retrospective cross-owner review against the camera/live-preview changes. A future production-bound branch should require independent review, required CI and resolved conversations through branch protection/rulesets.

The following blockers remain unchanged and must not be hidden by changing configuration or labels:

- Authentication and tenant isolation are not implemented; production data routes must continue to fail closed.
- UAE FTA/VAT policy approval remains a product/legal decision; the configured ruleset is provisional engineering logic, not legal advice or certification.
- The dispatcher is a bounded in-process MVP pool, not a durable external queue. Operate one API worker.
- General upload idempotency remains an open product/API contract.
- Retention, backup/restore, deployed infrastructure and real-device acceptance remain release work.

This task is implemented and merged, but it does not claim production readiness.
