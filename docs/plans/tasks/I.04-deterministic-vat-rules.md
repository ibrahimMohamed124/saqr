# I.04 — Deterministic normalization, arithmetic and VAT rules

**Owner:** Ibrahim · P0 · **Status:** Validating (pure rule/normalizer/arithmetic/risk code + unit tests written; no PR yet) · **Dependencies:** I.02  
**Read:** 26 Backend contract, 04 VAT rules, 05 Trust.

Implement one shared supplier normalizer: TRN-first, conservative Arabic/English fallback, preserve legal suffixes, unknown identity never matches. R3 consumes persisted CheckRecord presence through a pure function. R4 searches same-client invoices across batches, excludes self/replays, records scored candidates. R2 uses integer fils, per-line ROUND_HALF_UP, one-fils provisional tolerance and preserves source values. Risk uses extracted input VAT; null remains unknown and increments the unquantified count. Every finding persists ruleset version/source.

Legal gate: config.yaml is engineering fixture only. Replace fields, threshold, exceptions, source/effective dates and examples only after explicit FTA/product/legal review.

Acceptance: positive/negative R1–R4 fixtures; Arabic digits, suffixes, same-client cross-batch, client isolation and reruns; faithful wrong arithmetic vs unreliable extraction; null never becomes zero/recomputed; no LLM decides rules/severity.

Validation: normalizer/arithmetic/rule/risk tests, synthetic gold fixtures, Ruff, mypy and full API tests.

## Implementation evidence (3 Dec 2026)

Implemented as pure, DB-free modules: `services/normalization.py`, `services/arithmetic.py`, `services/risk.py`, `rules/{ruleset,types,required_details,vat_arithmetic,check_record,duplicate,engine}.py`. Tests: `tests/test_{normalization,arithmetic,rules,risk}.py` (37 tests). Run locally with the stdlib-only runner because pytest/ruff/mypy were unavailable offline; **run `uv run pytest`, Ruff and mypy from `api/` before opening the PR.**

Assumptions to confirm (engineering choices, not legal decisions): `vat_rate` is a percentage (5 = 5%); R3 basis is `grand_total_fils`; invoice-number matching keeps punctuation (only case, whitespace and digit forms are normalized); R2 compares VAT total only (subtotal/grand-total comparisons are evidence, no separate finding); unknown inputs return `NOT_EVALUABLE`, never a guessed value.

Still open for I.04: persistence of findings (needs I.02 models), upsert on rerun, repository query feeding R4's same-client pool, and the extraction-reliability policy for R2.
