# B.02 — Attempt-scoped Investigator lifecycle

Owner: Roxy (frontend/agent), Ibrahim (worker/persistence/API). Priority P0.
Status: Proposed coordination draft; no runtime implementation or contract approval.
Baseline: 50a262dda271c784634e59b8a06aa3c65764c6f4. Independent of fork PR #73; no changes to evidence eligibility.

## Current defect
`processing._persist_success` commits READY and SUCCEEDED before `_investigate_current_attempt` starts. The worker only persists terminal AgentRun rows. `invoiceQuery` stops polling as soon as invoice status is terminal. A result can arrive after polling stopped. An empty investigations array cannot distinguish pending, disabled, crashed, or no eligible findings. Existing AgentRunStatus already includes PENDING/RUNNING.

## Proposed contract (requires both owners' approval)
- Preserve invoice READY and attempt SUCCEEDED as deterministic results; never make a rule result or risk counter depend on the model.
- Use existing AgentRun PENDING/RUNNING per current OPEN finding, with one row per finding/attempt. Resolve runtime admission before committing READY and create PENDING rows in the same transaction when admitted. No pending rows for disabled/demo/no eligible targets. Keep runtime configuration and provider details private.
- Atomically claim PENDING -> RUNNING with current-attempt and ownership checks. Terminalize the same row as SUCCEEDED/FALLBACK/FAILED; existing terminal rows remain immutable. Never publish unverified text or expose prompts. Preserve idempotence and redacted trace.
- Proposed public InvestigationStatusRead: add PENDING and RUNNING to existing VERIFIED/MANUAL_REVIEW/FAILED. Pending/running have null recommendations, action, guard version and empty tool_calls. Absence means no admitted run, not a fabricated status. Include only current attempt/open scope, consistent with existing API filtering.
- Invoice query polls at one second while invoice nonterminal OR at least one current investigation PENDING/RUNNING; stops on all terminal, absent data or error. No background polling or indefinite guessing from empty arrays. Batch progress stays deterministic; batch status contract unchanged.
- Show clear pending/running copy, without provisional advice or voice. Verified recommendation appears automatically after terminal update; existing manual/failure wording unchanged.
- Interruption handling: use bounded age/recovery policy agreed with Ibrahim; terminalize abandoned pending/running rows safely, never reissue stale work or silently leave polling infinite. Separate budget improvements can follow; no new queue or full event sourcing.

## Planned files (not yet edited)
- Shared backend: api/app/services/processing.py, api/app/services/investigator_persistence.py, api/app/api/v1/invoices.py, api/app/schemas/investigation.py; inspect agent_run model constraints before deciding whether migration needed.
- Shared frontend: web/src/lib/api/contracts.ts, decode.ts, queries.ts; coordinate with Ibrahim.
- Roxy: web/src/components/invoice/InvoiceReview.tsx and query/audit tests. Existing open historical integration PRs #61/#62 touch InvoiceReview and/or processing; review overlap before implementing.
- Tests: runtime/persistence DB and public API tests; query-state and invoice review tests. Update owning contract/query docs after approval.

## Acceptance matrix
1. READY with pending run: deterministic findings immediately visible, polling continues.
2. READY with running run: no unverified advice, polling continues.
3. Multiple findings: poll until every admitted run terminal, including fallback and failure.
4. Disabled/demo/no findings: no pending runs, no extra polling.
5. Crash/retry/supersession: bounded terminalization; stale attempt never visible or able to overwrite current result.
6. Concurrent claim and duplicate completion: one run, immutable terminal result, no duplicate tool trace.
7. Failed/uncertain investigation: deterministic READY stays READY, no fabricated recommendation.
8. Decoder rejects unexpected status or text on nonverified run; existing terminal payloads remain compatible.
9. UI integration with delayed response demonstrates recommendation appearing without manual refresh.
10. Existing report and voice guardrails remain unchanged.

## Validation / handoff
Connector inspected canonical and fork main at same baseline and current open PR paths. No code edits, no local merge simulation, tests or real provider run. This draft is a coordination proposal, not a completed lifecycle feature. Obtain backend-owner agreement on transaction, recovery and DTO semantics before shared edits; then rerun collaboration guard and CI. No auto-merge or upstream handoff.
