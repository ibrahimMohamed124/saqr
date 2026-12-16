# Invoice date reading — OCR recovery and corroboration

- Task IDs / owner / priority: A.02 follow-up / shared backend / P0
- Status: Validating
- Base / working branch / PR: `5f16769` / `codex/invoice-date-read-reliability` / not opened
- Last verified checkpoint: 2026-12-16; user confirmed the printed UAE receipt date `08/12/2026` means 8 December 2026.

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
- [ ] Open scoped PR and reconcile master status from actual GitHub state

## Validation and handoff
Diagnostics on the user's provided invoice: primary PSM 3 split the Date label and misread the date; prepared PSM 11 returned a unique Date/date pair. The new local real-Tesseract smoke corroborated `2026-12-08` at 85.27 OCR-engine confidence. Candidate extraction now receives explicit UAE day-first guidance and a version bump; no live model request was made. The deployed page correctly remains under review because buyer name/TRN are absent. Try demo remains on `DemoExtractionTransport` and `DemoOCRReader`; an adapter-isolation test plus the existing deterministic demo pipeline passed.

Validation: 99 focused OCR/extraction/reliability/demo/schema tests passed; Ruff check, mypy, and `git diff --check` passed. A full 518-test run stalled in `test_health.py` after entering that module and was interrupted; no full-suite pass is claimed. No receipt image was committed. Independent review and PR checks remain pending.
