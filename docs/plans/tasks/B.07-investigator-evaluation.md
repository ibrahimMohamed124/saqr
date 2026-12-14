# B.07 — Investigator-specific evaluation
Owner Roxy; P0. Canonical 50a262d; stacked on #76 e3e8810 (includes #75). #73 and #74 remain separate.
## Scope
Separate synthetic finding-level benchmark reusing actual guarded Investigator, scoped evidence and shared admission ledger, complementing existing extraction and actual-app evaluators. Fixed independent action/template/fact oracles, scripted regression mode and explicit opt-in configured-provider mode. No customer data, database writes, public API changes, or new dependency. Report action accuracy, safe fallback, evidence/number fidelity, tool usage, latency and reserved/actual tokens; unknown usage remains null. No inference of live app or legal compliance.
## Acceptance
Supported R1/R2/R3/R4, unsupported evidence, wrong action/evidence, provider refusal, transient retry, unavailable tools. Fixed fixtures and sanitized report; failed cases remain in denominator; distinguish scripted adverse cases from model benchmark. CLI exit nonzero on failure. Tests for metrics and no raw prompts/IDs. Do not claim real model accuracy from scripted transport.
## Validation
Canonical/fork main identical; checked active PR paths. Stack needed for #75/#76 runtime behavior; planned new files have no overlap. Connector-only; local pytest/merge simulation and paid provider not run. Draft pending CI and final aggregate validation.

## Usage from api/

```bash
uv run python -m app.services.investigator_evaluation --mode scripted --output data/eval-investigator/scripted.json
uv run python -m app.services.investigator_evaluation --mode live --output data/eval-investigator/live.json
```

Live mode explicitly opts in to configured provider calls (may incur charges). Ten scripted cases, five live-eligible cases; no R4 database retrieval, extraction or actual API execution. Reports include per-case latency, token reservations/usage, model/tool admissions, retry counts and sanitized tool outcomes. Failed cases stay in denominator. No raw recommendation text or prompts. Unknown usage is null. No measured results yet.
