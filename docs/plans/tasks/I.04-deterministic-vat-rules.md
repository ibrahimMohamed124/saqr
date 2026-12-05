# I.04 — Deterministic normalization, arithmetic and VAT rules

**Owner:** Ibrahim · P0 · **Status:** Implemented on the I.04 base; I.05 integration is included in PR #18 · **Dependencies:** I.02
**Read:** 26 Backend contract, 04 VAT rules, 05 Trust.

Implement one shared supplier normalizer: TRN-first, conservative Arabic/English fallback, preserve legal suffixes, unknown identity never matches. R3 consumes persisted CheckRecord presence through a pure function. R4 searches same-client invoices across batches, excludes self/replays, records scored candidates. R2 uses integer fils, per-line ROUND_HALF_UP, one-fils provisional tolerance and preserves source values. Risk uses extracted input VAT; null remains unknown and increments the unquantified count. Every finding persists ruleset version/source.

Legal gate: config.yaml is engineering fixture only. Replace fields, threshold, exceptions, source/effective dates and examples only after explicit FTA/product/legal review.

Acceptance: positive/negative R1–R4 fixtures; Arabic digits, suffixes, same-client cross-batch, client isolation and reruns; faithful wrong arithmetic vs unreliable extraction; null never becomes zero/recomputed; no LLM decides rules/severity.

Validation: normalizer/arithmetic/rule/risk tests, synthetic gold fixtures, Ruff, mypy and full API tests.

## Implemented in this worktree

- R2 now requires an explicit A.03 readiness object at both the pure rule and engine boundary. An unavailable or false gate returns `NOT_EVALUABLE`; R1, R3 and R4 still run. R2 evidence retains the reliability-policy version and the three total mismatches use distinct stable field keys/templates.
- R1 treats a null or blank configured field as an extraction gap for human review. Its message says the field is unavailable in extracted data and asks for source verification; evidence explicitly records that source-document absence is unconfirmed and the severity policy is provisional. A.03 conflict/not-observed states do not become source-absence claims.
- Added one extraction-to-rule-facts projection. It maps names/TRNs, invoice identity/date, lines and all extracted totals; quantity and VAT-rate floats pass through `Decimal(str(value))`; nulls remain null. It requires the service to supply persisted CheckRecord document kinds, so R3 does not infer attachment state.
- Arithmetic rejects malformed/negative money and non-finite numeric inputs. Normalization covers Arabic combining marks and final Alef Maqsura before punctuation. The ruleset parser validates provisional status, rounding/tolerance, inclusive R3 configuration, duplicate scope/weights/threshold and severity values, then freezes nested maps.
- R4 remains a pure same-client candidate scorer. The subject must explicitly set `extraction_complete=True`; omitted/false completeness returns `NOT_EVALUABLE`. Retained candidates are eligible only with explicit true completeness. The function still excludes same-resource replays while retaining same-batch sibling and cross-batch resources.
- Risk continues to use extracted input VAT, with null counted as unquantified. `compute_vat_at_risk` expects one `RiskInvoice` per invoice identity, with all that invoice's findings grouped in its `findings` tuple; I.05 now performs that grouping when it recomputes batch totals. I.06 still needs to expose those persisted totals in the batch DTO.
- Persistence inspection confirmed `uq_invoice_findings_rule_field` is `(invoice_id, rule_id, field_key)`. The three R2 field keys therefore persist independently; `message_template_id` is text and accepts the stable `r2.*` IDs. No model or migration change was required.

## I.05 caller integration

Implemented on `feat/i05-processing-recovery-demo`: the worker calls `read_reliably(...)`, reads persisted `CheckRecord.document_kind` values, projects the **final** candidate with `project_rule_facts(...)`, loads completed non-deleted invoices across all batches for the same client, and passes the final `reliable_result.assessment` to `evaluate_invoice(...)`. When `assessment.r2_ready` is false, R2 remains `NOT_EVALUABLE` while R1/R3/R4 still run against their available evidence. Subject and retained-candidate R4 completeness is explicit and stored with the extraction metadata. Each invoice's findings are grouped into one `RiskInvoice` for batch risk recomputation.

Extraction reliability remains separate from arithmetic validity and invoice lifecycle state. Invoice and batch processing transitions, retry and stale-attempt handling are implemented in I.05. I.06 API/DTO/frontend exposure of `risk_level`, `vat_at_risk` and findings remains pending.

## Validation evidence

- `UV_CACHE_DIR=/tmp/saqr-i04-uv-cache uv lock --check` — passed (84 packages resolved).
- `UV_CACHE_DIR=/tmp/saqr-i04-uv-cache uv sync --locked` — passed (80 packages checked); the existing `types-PyYAML` development dependency remains locked.
- `UV_CACHE_DIR=/tmp/saqr-i04-uv-cache uv run ruff format app/rules/required_details.py app/rules/types.py app/rules/duplicate.py app/services/risk.py tests/test_rules.py` — passed; final run left all five files unchanged.
- `uv run ruff check .` — passed.
- `uv run mypy app` — passed, 71 source files.
- Focused I.04 suite (`test_arithmetic.py`, `test_normalization.py`, `test_risk.py`, `test_rules.py`) — 95 passed in 0.41s, including the R1 uncertainty and R4 completeness cases.
- `git diff --check` — passed.
- Full API pytest did not complete locally. The final bounded rerun, `UV_CACHE_DIR=/tmp/saqr-i04-uv-cache timeout 25s uv run pytest -q -rs -o faulthandler_timeout=10`, stopped at 26% in `tests/test_health.py::test_health_endpoint` (exit 124). The faulthandler stack ends at `starlette.testclient.TestClient.__enter__` waiting through AnyIO `run_sync_from_thread`; the portal's asyncio thread is idle in `selectors.select`. The isolated test shows the same stack. There is no repository `conftest.py`, `app.main` has no custom lifespan or startup/shutdown hooks, and direct ASGI startup/shutdown and `/api/v1/health` request checks completed successfully. A bare FastAPI `TestClient`, a bare AnyIO blocking portal, and `asyncio.call_soon_threadsafe` in both system Python 3.12.3 and project Python 3.12.16 reproduce the thread-wakeup hang under this WSL2 host, so the evidence points to the local runtime's cross-thread event-loop wakeup rather than I.04 or application startup. This was the historical I.04-only validation run; the later combined I.04 + I.05 validation on 2026-12-05 passed 286 API tests and completed the PostgreSQL migration checks, as recorded in the following bullet.
- Current combined validation (2026-12-05): uv run pytest -q — 286 passed in 11.75s; uv run ruff check app tests — passed; uv run mypy app — passed (73 source files); uv run alembic upgrade head — completed against PostgreSQL; uv run alembic check — no new upgrade operations detected.
- Refreshed canonical collaboration preflight passed: branch base equals `main`, merge simulation clean, no open-PR path overlap. Shared service/test paths still need the normal co-review before PR.

## Remaining gates

- R1–R4 values, severity and source reference remain provisional engineering fixtures, not approved FTA policy. Legal/product review is still required.
- I.05 orchestration now wires the typed readiness and persisted CheckRecord inputs into the rules caller. I.06 API/DTO/frontend exposure remains pending.
- The combined backend suite and PostgreSQL migration checks passed on the original I.05 implementation before the PR review fixes. PR #18 targets `feat/i04-vat-rules-clean`; workflow filters have since been updated to run on that stacked base. The review-fix commits add regression tests for CheckRecord-triggered R3 reprocessing, same-client R4 serialization and stale QUEUED dispatch. Their final-head CI result and independent review remain required before merge.
- R1–R4 values, severities and source references remain provisional engineering fixtures pending product/FTA/legal review.
