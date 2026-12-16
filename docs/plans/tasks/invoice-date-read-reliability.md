# Invoice date reading — OCR recovery and corroboration

- Task IDs / owner / priority: A.02 follow-up / shared backend / P0
- Status: In Review
- Base / working branch / PR: `5f16769` / `codex/invoice-date-read-reliability` / [upstream PR #51](https://github.com/ibrahimMohamed124/saqr/pull/51)
- Last verified checkpoint: `9b2cd81`; local live-provider invoice and isolated demo batch passed on 2026-12-16.

## Objective and references
Read the date and timestamp printed on the supplied thermal receipt when the full-page OCR segmentation misses it, and corroborate the normalized date without changing the deterministic Try demo batch. Preserve the manual-review outcome when buyer fields are absent. Follow [A.02](A.02-vision-ocr-alignment.md), [A.03](A.03-extraction-reliability.md), [invoice processing](../../02-invoice-processing.md), and the root `AGENTS.md`. The user approved day/month/year interpretation for this receipt; never apply that interpretation to an ambiguous non-UAE source without explicit UAE context.

## Scope and non-goals
- In scope: bounded date-focused OCR fallback, exact date-label/value matching with a trailing time, extraction guidance for UAE day-first dates, and offline regression coverage.
- Out of scope: VAT findings, buyer identity inference, changing the Try demo fixtures/adapters, altering manual-review rules, live provider calls, or committing the user's receipt image.

## Implementation
1. Add the focused task plan before functional changes.
2. Keep the existing full-page OCR used by receipt totals; add a conservative sparse-text fallback only when the primary pass cannot form a date label/value pair.
3. Match only a unique physical date label/value pair; parse explicit ISO or user-approved UAE day-first numeric dates and ignore a trailing time. Reject ambiguous, conflicting, low-confidence, or spatially unpaired readings.
4. Clarify the extraction prompt and version, gated on explicit UAE evidence, while retaining null for unreadable values.
5. Add fixture-based tests for both OCR passes, date/time parsing, ambiguity rejection, and demo-adapter isolation.

## Acceptance and test plan
- Synthetic OCR contract: recover `08/12/2026 01:13:13` as `2026-12-08` only when UAE context is present and label/value geometry is unique.
- Boundary cases: ISO dates, unsupported locale, split slash tokens, competing Date labels, low-confidence words, and no trailing time.
- Existing deterministic demo fixture pipeline remains byte/answer stable and does not call Tesseract or a live model.
- Run focused OCR/extraction/demo tests, lint/type checks available to the API package, and inspect the complete diff. No live model request or receipt asset committed.

## Execution checklist
- [x] Context and plan recorded before functional edits
- [x] Implement and add relevant tests
- [x] Run applicable checks and inspect diff
- [x] Verify demo isolation and update owning docs
- [x] Record evidence and independent review or gap
- [x] Open scoped PR and reconcile master status from actual GitHub state

## Validation and handoff
Diagnostics on the user's provided invoice: primary PSM 3 split the Date label and misread the date; prepared PSM 11 returned a unique Date/date pair. A local end-to-end live-provider run on the PR branch extracted `2026-12-08` and corroborated it at 85.27 OCR-engine confidence. Buyer name/TRN remain absent and the item table is unsupported, so `NEEDS_MANUAL_REVIEW` is expected. The local invoice detail page returned HTTP 200.

Try demo was exercised against an isolated temporary PostgreSQL test database using the PR branch: eight fixtures completed (7 READY, 1 NEEDS_MANUAL_REVIEW, 0 FAILED), with no live provider calls in the demo path. An initial contaminated run shared the existing `saqr` database with another API process on port 8002, which used a different upload directory and caused four source-file failures; it was discarded and not used as demo evidence.

Validation: 99 focused OCR/extraction/reliability/demo/schema tests passed; Ruff check, mypy, and `git diff --check` passed. The full local 518-test run stalled in `test_health.py` and was interrupted. PR #51 CI at code head `9b2cd81` passed backend Python 3.12, frontend Node.js 26, mobile Chromium/WebKit, CodeQL (Python and JavaScript/TypeScript), dependency review, and upstream freshness/merge simulation. No receipt image or credentials were committed. Independent human review remains pending.
