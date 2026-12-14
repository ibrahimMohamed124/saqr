# B.04 — Investigator retry budget
Owner Roxy (agent/runtime); P0. Baseline 50a262d. Independent of #73/#74.
## Scope
Reuse one existing admission ledger and one ordered snapshot per finding. Retry only transient provider errors, mark actual retry requests, preserve prior tool results and count all admissions against original limits. No new settings or DB/API changes. Existing runtime service is a shared ownership path; request backend review before handoff.
## Acceptance
Successful transient retry, exhausted model cap, exhausted retry cap, nontransient refusal, and tool-before-retry trace preservation. All retries reserve input/output and share deadline. No reset or replay of previous tool calls. Existing configured concurrency remains; queue-before-admission, invoice-wide quota and durable recovery remain separate work.
## Validation
Both main refs identical; checked open PR changed paths, no overlap with planned agent/state/runtime/test files. Connector-only, no local merge simulation or pytest; draft pending CI. No real provider calls.
