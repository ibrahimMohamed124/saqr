# 05 — Investigator agent and trust guardrails

> **Design basis:** The bounded investigator contract, numeric integrity requirements, and approved client-report responsibilities defined for Saqr. The client is the recipient; supplier notes are prepared for the client to forward.

## Agent role

The investigator is a bounded reasoning layer that runs **after** deterministic rules create a finding. It helps answer:

- Why did this finding occur?
- What should the bookkeeper do next?

It does not decide whether the finding exists and cannot edit validated invoice facts, rule outcomes, severity, VAT totals or risk.

## Tool set

| Tool | Input | Output and safety boundary |
|---|---|---|
| `supplier_lookup` | Normalized supplier name and/or TRN | Mock supplier record or explicit not-found result; read-only; does not provide an inferred contact recipient |
| `similar_invoices` | Supplier key, invoice number, date and amount | Candidate invoice references and match features; never force a duplicate conclusion |
| `rule_source_lookup` | Rule ID or source reference | Approved source excerpt/metadata only; unavailable source must be explicit |
| `vat_calculator` | Amounts and rates from server fact table | Deterministic result; agent must not perform free-form authoritative arithmetic |

## Hard limits and orchestration rules

- Maximum **five tool calls per finding**.
- Enforce the limit in backend orchestration code, not only in the system prompt.
- Tool schemas must be narrow and typed.
- Tools are read-only.
- Do not expose arbitrary SQL, general filesystem access, arbitrary HTTP requests or shell execution.
- Return a permitted action, approved template and required role-bound fact references per B.03; render the explanation on the server.
- Persist calls/results in their original order with status/duration where available.
- If the agent times out or returns invalid output, use a deterministic action/template derived from the rule ID and finding evidence.

## On-demand Context Retrieval

Task B.01 runtime is integrated with the processing worker. The default per-finding evidence source exposes only the persisted deterministic VAT recomputation for the exact current R2 finding through `vat_calculator`; it does not accept model-supplied operands or run a second arithmetic implementation. Supplier lookup, similar-invoice retrieval and legal-source lookup remain explicitly unavailable until trusted, authorized sources exist. The Investigator remains opt-in and disabled by default. Provider/token measurement and production authorization remain open. See [runtime plan](plans/tasks/A.04-investigator-runtime.md).

- Separate persistent application state and audit trace from model context. Construct a typed, finding-scoped initial context containing the task, relevant verified invoice fields, rule result, allowed fact references and necessary constraints. Do not send the full batch, raw OCR dump or unrelated investigation history by default.
- Retrieve additional evidence only when needed through the existing typed read-only tools. The server binds client/batch scope and checks access; the model cannot expand it. Preserve the existing maximum of five tool calls per finding.
- Return compact, relevant, bounded tool results with provenance/fact IDs, explicit missing-data states and truncation indicators. Treat external text as untrusted data, not instructions. Keep system constraints separate from retrieved content.
- Define explicit model-input and tool-result budgets for the chosen model; reserve output capacity and avoid duplicating stale data. Preserve required facts, constraints and relevant evidence when reducing context; never silently truncate critical evidence. If evidence is insufficient, use the existing safe fallback.
- Maintain the original ordered trace under the existing redaction policy independently of the model-facing context. Any numeric evidence admitted from tools must be server-verified and eligible under the existing number guard; retrieval must not bypass rule outcomes or reporting boundaries.

Acceptance tests: inspect actual model requests using synthetic fixtures; ensure unrelated invoices/history and other-client records are absent; demonstrate a finding requiring an additional lookup, bounded results and explicit missing evidence; test oversized/untrusted tool output, scope violations and the five-call cap; verify the number guard and deterministic fallback still work. Record input token usage (actual where available, otherwise explicitly estimated) and compare against a full-context baseline on representative synthetic cases; do not claim an accuracy or cost improvement without measurements.


## Independent source-evidence display

The invoice detail API exposes a validated, current-attempt projection of the independent OCR/reliability gate. It contains allowlisted field keys, statuses, Tesseract line scores, optional exact-page geometry, table status, first/final pass summaries and bounded retry metadata. It never exposes OCR word text, raw TSV, source images, provider payloads, prompts or filesystem keys. A stale attempt, unknown policy/status, confidence mismatch or out-of-range page geometry suppresses the source-evidence projection.

The Tesseract line score is a bounded OCR engine score, not a calibrated probability that the extracted value is correct. A corroborated source line means only that the independent OCR match agreed with the extraction under the configured provisional threshold. The state "not_observed" is not confirmed document absence, and an extraction gap is not proof that a required invoice detail is legally missing. The UI keeps source-evidence geometry visually distinct from deterministic finding overlays and requires an explicit locate action.

## Proposed fixed action enum

The product brief requires a fixed action list but does not define every enum value. The following list is a **proposed implementation contract**; the product owner must approve any changes before user-facing copy is finalized.

| Action | Use when | Report treatment |
|---|---|---|
| `REQUEST_CORRECTED_INVOICE` | Confirmed detail/arithmetic problem the supplier can correct | Include in client summary and create a forward-ready `SupplierNote` |
| `REQUEST_MISSING_RECORD` | Required large-purchase verification/check record is missing, subject to approved interpretation | Include in client summary and create a forward-ready `SupplierNote` |
| `REVIEW_POSSIBLE_DUPLICATE` | Similar invoice candidate exists but duplication is not safe to conclude | Mention in client summary as excluded; do not create a supplier note |
| `VERIFY_SUPPLIER_DETAILS` | Supplier identity/TRN or available supplier information needs confirmation | Bookkeeper-only judgment; do not put in the client report until resolved |
| `MANUAL_REVIEW` | Evidence is incomplete, conflicting or not safely actionable | Exclude from client report and supplier notes |
| `NO_ACTION` | No finding remains after deterministic checks | Exclude from client report and supplier notes |

Do not add arbitrary free-text actions. Keep rule findings and agent recommendations as separate objects in the API and database. The exact enum may be refined, but report eligibility must remain deterministic and explicit.

## Evidence grounding and semantic validation

Task B.03 — provisional runtime implemented in `app/agent/semantic_guard.py` and `number_guard.py` (PR validation and backend integration pending). `investigate_checked` requires shared admission, validates original rule-owned evidence and appends a checked or fallback event. EN/AR deterministic templates and report-treatment classification are provisional; legal/locale review and final report eligibility remain open. Invalid candidates immediately fall back without another model call. Numeric membership alone cannot detect swapped stated/expected VAT, wrong supplier/invoice associations, unsupported assertions or invalid recommendations.

- Require a typed allowed action, approved explanation template and named evidence slots referencing server-owned fact IDs. Validate action compatibility with the finding/rule and each slot's expected role, type, scope, provenance and semantic relationship; reject unknown or mismatched references and unsupported conclusions. The template ID must be compatible with the action and finding. Do not accept arbitrary generated text as verified just because its numbers exist.
- Render customer-visible explanations deterministically from accepted facts and localized templates; keep the number guard as defense in depth. EN/AR renderings must preserve factual roles and meaning. TTS uses only the final checked line. Report generation remains deterministic and eligibility is controlled by existing product policy, not the LLM.
- On validation failure, allow at most one corrective generation within B.04's remaining budget; otherwise use the approved safe deterministic fallback or manual-review state as appropriate. Do not modify facts/rule outcomes to fit an answer.
- Acceptance: synthetic tests swap two valid amounts, substitute another invoice/client's fact, cite missing or incompatible evidence, select an ineligible action/template, and assert rejection or safe fallback. Test valid role-bound references and EN/AR parity. No claim that arbitrary prose can be fully verified by regex or an LLM judge.

## Execution budget and control flow

Task B.04 — in-process shared admission implementation in `app/integrations/execution_budget.py` (PR validation and worker integration pending). Reuse one explicitly configured ledger across extraction/retry and investigator model/tool calls. Estimated input and reserved output are admission bounds, not guaranteed provider billing limits; measured estimator, real cost reporting, distributed quota and durable recovery remain open. Use a server-controlled orchestration loop or explicit framework routing; no framework migration is mandated.

- Maintain a shared budget for admitted tool calls (maximum five per finding), model requests, input/output tokens, elapsed deadline and retry allowance. Bound individual provider timeouts by remaining time. Count failed admitted calls and retries; do not let provider SDK retries multiply outer retry loops. Configure finite caps before enabling live processing; choose measured values with backend owner, not invented defaults. Reserve output capacity; record actual usage or explicitly mark estimates/unavailable.
- Apply a configurable batch/global concurrency limit and bounded scheduling; enforce the existing batch size of 20. Monitor per-invoice/batch model cost where reliable usage/pricing exists; a hard monetary cap is optional until pricing is settled, but model/time/token limits are mandatory. Avoid launching all provider requests without backpressure.
- Validate typed intent/arguments, scope, budget and tool allowlist before execution; correlate admission/result with B.02. Explicitly route invalid actions, timeouts, budget exhaustion and termination to the existing deterministic fallback. Do not skip evidence/number validation when a budget expires. Use B.01 to build bounded context, not raw history.
- Acceptance: test nested retry accounting, malformed outputs, provider timeout, budget exhaustion, concurrency limit, cancellation/late completion and deterministic terminal behavior. No sixth admitted tool call; no uncontrolled model loop. Record measured latency and usage before tuning.

## Number integrity guard

A server-built fact table is the source of truth for every numeric claim. It may contain verified amounts, counts, dates, thresholds, invoice identifiers and VAT results for the current invoice/batch.

### Required validation sequence

1. Build allowed facts from validated extraction and deterministic rule results before agent/report generation.
2. Validate action, template and role-bound evidence under B.03 before rendering.
3. Scan generated explanation, Saqr line, client summary and every supplier note for numeric tokens, including currency amounts, percentages, dates and invoice numbers.
4. Canonicalize tokens and compare them with the allowed fact table. Any unsupported or altered number fails validation.
5. Retry generation at most once with the allowed facts and validation failure, only within the remaining B.04 budget.
6. If validation still fails, replace the text with a deterministic template. Never display or speak rejected text.
7. Generate TTS only from the final checked Saqr line. Store the checked-text hash/version with the audio cache record.

### Required agent generation contract (proposed internal schema)

Use structured output with named, role-bound fact references instead of unconstrained prose; the exact internal field names are subject to backend agreement:

```json
{
  "action": "REQUEST_CORRECTED_INVOICE",
  "explanation_template": "supplier_trn_needs_review",
  "evidence": {"supplier_trn_status": "invoice.supplier.trn_status"}
}
```

The backend validates the template/action, named evidence roles and allowed fact IDs under B.03, then renders the final localized sentence. Regex/token validation remains a final defensive check; it is not the only design safeguard.

## Client report generation

- The bookkeeper does **not** contact suppliers directly. Saqr drafts one summary message per batch to the **client's finance contact**, grouping open findings by normalized supplier identity.
- Generate one `ClientReport` per batch and language (`en` and `ar`). Each report contains a client-facing summary. For each supplier whose finding needs supplier action—reissue/correction or a supporting document—attach one short forward-ready `SupplierNote` that the client can pass on.
- Possible duplicates are mentioned in the summary as excluded; they do not get a supplier note.
- Findings marked as needing bookkeeper judgment and invoices in `NEEDS_MANUAL_REVIEW` are left out of the client report and supplier notes. Clear invoices are also omitted.
- Use deterministic templates with placeholders populated only from verified invoice/finding fields. The final client summary and each supplier note must pass the same number guard used for agent/Saqr text.
- Provide English and Arabic variants. Keep meaning and numeric facts equivalent across locales; do not translate or transform verified amounts/identifiers.
- The WhatsApp action opens a `wa.me` link addressed only to the client's finance contact (`Client.contact_whatsapp`). It does **not** address any supplier. Use the verified `ClientReport.body` once without concatenating notes; whether the server includes note text in that body remains an open decision; see [`08-delivery-and-open-decisions.md`](08-delivery-and-open-decisions.md).
- The user reviews and sends the WhatsApp message. Saqr never sends automatically. Copy and `mailto:` to `Client.contact_email` remain fallbacks.
- Supplier notes are displayed as forward-ready text under the client report. The client chooses whether to forward a note to a supplier; Saqr does not open a supplier chat or send a supplier email.
- Do not invent or infer client contact details. Use only the contact fields supplied on the selected `Client` record. If a contact channel is absent/invalid, keep Copy available and explain that the destination is not configured.
- Never expose one client's report, contact details, supplier grouping or invoice facts in another client's batch.

### Client contact fields

`Client` adds:

- `contact_name`
- `contact_whatsapp`
- `contact_email`

These fields identify the **client's finance contact**, not supplier contacts. Validate/normalize them at the API boundary. The exact format, required/optional policy and missing-contact UX are tracked as open decisions; do not guess a phone number or email.

### Report status semantics

`ClientReport.status` is one of:

- `DRAFT` — generated and ready for review.
- `OPENED` — the user opened a WhatsApp or email handoff.
- `COPIED` — the user copied the client summary.

These values record user-initiated local actions only. They do not prove delivery or sending. There is no automated send operation and no `SENT` status. The approved product decisions do not specify the exact API mutation route for persisting these transitions; settle that route with the API contract before implementation.

### Report data boundaries

- One `SupplierNote` per normalized supplier per `ClientReport`, only when at least one eligible finding requires supplier action.
- A note must identify the relevant supplier/invoice(s), requested correction or document, and concise forwardable wording.
- A report summary may reference supplier groups and excluded duplicates; it must not contain raw OCR dumps, internal prompts, hidden chain-of-thought or unrelated client/supplier records.
- Keep `ClientReport` and `SupplierNote` content deterministic and reproducible from the batch findings, template identity and locale.

## Unified Investigator State

Task B.02 — initial in-memory/serializable event runtime and injectable checkpoint sink implemented (pending PR validation and I.05/B.05 durable persistence). Interrupted runs close to fallback; counters derive from ordered admissions. Inspired by Factor 5 (Unify Execution State and Business State) of [12-Factor Agents](https://github.com/humanlayer/12-factor-agents). Coordinate the persistence contract with the backend owner.

- Scope this pattern to each Investigator run/finding, not the whole relational invoice/client/batch domain. Maintain an authoritative, ordered, serializable record of meaningful run events (start, admitted tool request, tool result/error, output validation, fallback, completion/failure); event names/schema are proposed until implemented.
- Use stable run and tool-call identifiers, event order and appropriate uniqueness constraints. Derive execution progress and admitted call count from the same record where practical; if a materialized status/counter is needed, update it transactionally with its authoritative event or reconcile explicitly. Do not maintain two independently mutable sources of truth.
- Enforce the five-call limit in the orchestrator before execution, including admitted calls that fail. Persist call admission before invocation and correlate the outcome; handle incomplete calls explicitly. Duplicate event delivery or restart must not silently reset the budget or count the same admission twice.
- Persist serializable checkpoints and terminal/fallback outcomes with the existing redaction and scope rules. On interruption, recover from the last reliable state when safe, or terminate/fall back deterministically; do not assume exact-once execution or blindly replay external effects. A full durable pause/resume engine or branching/replay UI is optional, not P0.
- Build the B.01 model-facing context and the 6.06 user-facing trace as separate, filtered projections of verified facts and actual events. Do not send the whole trace to the model or expose private prompts, sensitive data or hidden reasoning in the UI. The event record does not supersede deterministic VAT rules, authoritative amounts or report eligibility.

Acceptance: synthetic tests demonstrate consistent status and tool count after successful/failed calls, duplicate event admission, interruption between call and result, serialization/restoration and safe terminal/fallback handling; verify no sixth admitted call, no fabricated trace, no cross-client access, and no change to number guard or rule results. Document actual persistence and recovery limitations. Do not introduce a new event-store service or redesign the domain database solely for this task.

## Trace and observability

B.02 and 9.05 share correlated, sanitized run/stage evidence; see the pipeline observability contract in [07](07-quality-security-and-deployment.md#pipeline-observability-and-evaluation-harness). Keep UI traces filtered and separate from model context.

Persist:
- provider and model metadata;
- prompt and model-configuration identity;
- action and explanation/fallback status;
- ordered tool calls with arguments/result/status/duration, with sensitive fields redacted;
- run start/completion times;
- rule-set identifier and fact references needed to reproduce the result;
- client-report template identity, language, and generation timestamp where report reproducibility is required.

The invoice detail read model now returns a bounded audit projection for the current processing attempt. It exposes recommendation text only when the stored run is SUCCEEDED and `recommendation_verified` is true, with the EN/AR templates and guard version. For unverified/fallback/failed runs it suppresses candidate text and action. Tool activity is limited to the tool name, allowlisted outcome and duration; prompts, raw arguments/results, fact IDs and provider payloads remain private. The frontend displays this projection beside the matching finding. The verified Investigator audit trail is similarly read-only and exposes only checked recommendations plus allowlisted tool metadata. Neither projection grants report eligibility or supplier-note permission. The Investigator remains disabled by default; supplier, similar-invoice and legal-source adapters and a live-provider demonstration remain pending.

## Voice safety (P1)

Audio must be generated from the exact final checked line displayed in the UI. Cache by checked text/version, voice and locale. If TTS fails, keep the checked line visible and provide text-only behaviour; never synthesize rejected model text.

## Test expectations

At minimum, test valid/invalid actions, more than five requested tool calls, tool timeout/error, unavailable supplier/source results, similar-invoice ambiguity, allowed numbers, altered numbers, unsupported numbers, dates/invoice identifiers, Arabic digit normalization, retry and deterministic fallback. For report generation also test EN/AR parity, one report per batch/language, normalized supplier grouping, inclusion/exclusion rules, missing client contact, URL encoding, copy/email fallbacks, and that WhatsApp/email destinations always point to the client contact—not a supplier.

### A.04 runtime handoff
The raw `investigate` decision remains an internal candidate (`verified=False`, `public_action=MANUAL_REVIEW`). The opt-in `investigate_checked` entry point applies B.03 and shared B.04 admission; the processing worker wires it to current-attempt findings and persists only checked recommendations. The default read-only VAT adapter exposes the persisted deterministic recomputation for the exact current R2 finding; supplier, similar-invoice and legal-source adapters remain unavailable pending trusted authorization. Provider-cost measurement, tenant authorization and durable/distributed accounting remain open. No raw candidate prose is accepted. Source adapters must preserve server-owned facts; `EvidenceSource` is an injection boundary, not a substitute for authorization. See [task plan](plans/tasks/A.04-investigator-runtime.md).

### B.03/B.04 implementation handoff
See [trust and budget task](plans/tasks/B.03-B.04-trust-and-budget.md) for provisional template roles, explicit caps and evidence. No invented legal findings or automatic sending. The same numeric guard is intended for later A.05 report/note renderers; those are not implemented by this PR.
