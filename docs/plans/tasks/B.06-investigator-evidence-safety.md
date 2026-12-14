# B.06 — Investigator evidence safety correction

Owner Roxy; P0; baseline 50a262dda271c784634e59b8a06aa3c65764c6f4. Follow-up to [B.06](B.06-investigator-integration-readiness.md).

## Scope
Route persisted runtime context through the existing strict worker bridge; preserve runtime fact IDs. Fail closed on unsupported R1 extraction gaps rather than claiming absence. Independently check R4 retained candidate eligibility before exposing an opaque alias. No changes to deterministic rules, schema, UI or report authorization.

## Acceptance
Regression tests for extraction gaps, malformed evidence and strict runtime mapping. Existing VAT adapter must still receive scoped original facts. Review candidate eligibility against same-client, same-supplier, retained complete invoices. Unsupported cases must not authorize correction.

## Validation
Connector preflight: fork was 119 commits behind and zero ahead; fast-forwarded mirror to canonical baseline. Inspected open PR paths in both repositories; no overlap with planned investigator context/test files. Local merge simulation and pytest unavailable in connector; draft PR required pending CI. No real provider calls.
