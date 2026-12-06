# I.06 report provenance and versioning

## Investigator persistence

`InvoiceFinding.attempt_id` identifies the deterministic finding's processing attempt. A checked `AgentRun` has a composite relationship to that same invoice/finding/attempt, plus distinct `recommendation_verified` and `line_verified` flags. Before storing a verified outcome, the persistence service checks client/batch/invoice/finding/attempt scope, the terminal guard event, template and fact references, and re-runs the semantic guard against the trusted finding context. Both deterministic localized renderings and fact roles are retained. AgentToolCall rows retain sequence, tool name, outcome, duration and opaque fact IDs only; arguments and provider/tool content are omitted.

The worker resolves a `ConfiguredInvestigatorRuntime` from settings (`INVESTIGATOR_ENABLED` plus a fully configured provider; never for the demo) and may be overridden through the typed `investigator_runtime` parameter. The EvidenceSource currently reports every tool as `unavailable`; no facts are fabricated. A disabled or unconfigured runtime produces no AgentRun and no verified recommendation.

## Report versions

`ClientReport` uses `(batch_id, language, version)` uniqueness and a PostgreSQL partial unique index allowing one current version per batch/language. The source fingerprint is SHA-256 over canonical, ordered report inputs: batch/client, non-deleted invoice identity/status/current attempt, exact attempt findings and material facts, complete verified recommendations with template and guard versions, and report policy/template versions. Provider output and unrelated metadata are excluded.

Generation locks the batch row. It returns the current report when the fingerprint matches; otherwise it marks that row non-current and inserts the next DRAFT version in the same transaction. Event rows and idempotency records remain attached to the report ID that received the action. GET checks both terminal batch state and the source fingerprint, so it never returns stale report content after Retry. Historical versions remain addressable by internal ID for their event contract but are not returned by the current-report GET.

Findings are retained per processing attempt. Invoice detail and risk rollups project only the invoice's current attempt. Legacy findings with no attempt identity are excluded and counted explicitly in the report summary; they are never assigned to a guessed attempt.

The migration retains old report/event/idempotency rows and assigns old reports version 1/current. Their migration fingerprints are sentinels; current GET requires regeneration against real source facts. Old finding rows stay unattributed; legacy AgentRun finding-attempt links that cannot be proven against a finding are cleared while preserving the run itself. Downgrade stops if historical report or finding versions exist.

## Reporting policy boundary

The final A.05 eligibility policy is unresolved. Investigator `report_treatment` is provisional and is not treated as legal approval. The current server summary uses deterministic counts from persisted, current-attempt data and withholds all SupplierNotes. SupplierNote generation and final tax-report eligibility remain blocked pending an approved policy.

## Decisions still requiring product-owner approval

A.05 is **not complete**; the repository contains no approved policy, so `supplier_notes` stays empty and the policy version remains `i06-safe-subset-a05-pending-v1`.

1. Which finding categories/rules may become supplier notes (templates currently tagged `supplier_note` are candidates only).
2. Whether an R1 extraction gap may be worded as "missing" (the rule does not confirm source absence, so TRN gaps map to `uncertain`).
3. Legal/FTA basis, effective dates and approved wording for R1-R4 notes in English and Arabic.
4. Treatment of multi-candidate R4 duplicates (currently fails closed to manual review).
5. Whether duplicate summaries may name the counterpart invoice.
6. Purchase orders: record source and ingestion path, PO-number extraction, supplier/currency/tolerance policy, and how mismatches map to findings and severities.
7. Evidence-tool backends (supplier lookup, similar invoices, rule source, VAT calculator) and their provenance rules.
