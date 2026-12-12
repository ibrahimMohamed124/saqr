# I.04 — Deterministic normalization, arithmetic and VAT rules

**Owner:** Ibrahim · P0 · **Status:** Implemented on canonical `main` · **Dependencies:** I.02. UAE FTA/product/legal approval remains a separate release blocker.
**Read:** 26 Backend contract, 04 VAT rules, 05 Trust.

Implement one shared supplier normalizer: TRN-first, conservative Arabic/English fallback, preserve legal suffixes, unknown identity never matches. R3 consumes persisted CheckRecord presence through a pure function. R4 searches same-client invoices across batches, excludes self/replays, records scored candidates. R2 uses integer fils, per-line ROUND_HALF_UP, one-fils provisional tolerance and preserves source values. Risk uses extracted input VAT; null remains unknown and increments the unquantified count. Every finding persists ruleset version/source.

Legal gate: config.yaml is engineering fixture only. Replace fields, threshold, exceptions, source/effective dates and examples only after explicit FTA/product/legal review.

Acceptance: positive/negative R1–R4 fixtures; Arabic digits, suffixes, same-client cross-batch, client isolation and reruns; faithful wrong arithmetic vs unreliable extraction; null never becomes zero/recomputed; no LLM decides rules/severity.

Validation: normalizer/arithmetic/rule/risk tests, synthetic gold fixtures, Ruff, mypy and full API tests.
