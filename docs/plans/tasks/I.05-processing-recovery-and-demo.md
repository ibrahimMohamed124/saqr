# I.05 — Processing attempts, recovery and demo batch

**Owner:** Ibrahim · P0 · **Status:** Implemented on canonical `main` · **Dependencies:** I.01–I.04. Operational hardening is recorded in I.07.
**Read:** 26 Backend contract, 02 Lifecycle/B.05, 07 Reliability.

Persist ProcessingAttempt IDs/numbers/status/heartbeat/terminal state/retry parent/error. Use one API worker for the bounded in-process lifespan dispatcher; FastAPI BackgroundTasks only provide a post-commit wake-up signal. Each dispatched task opens/closes its own SQLAlchemy Session. Never keep a DB transaction during provider calls; verify current attempt before applying late output. Retry only retryable FAILED invoices via /invoices/{id}/retry, preserving invoice ID and creating a new attempt. Mark stale attempts recoverable; discard superseded results.

Ship eight synthetic fixtures with versioned manifest; process through ordinary create/storage/processing/rules/persistence using deterministic mock adapters, never precomputed READY rows. Seed only empty batch; same seed returns existing rows; demo rows count toward 20; conflicting/non-empty returns 409.

Acceptance: duplicate replay, stale heartbeat, late provider response, invalid retry state, per-task session isolation, no duplicated findings/risk/reports and exactly eight stable fixture identities.

Validation: PostgreSQL lifecycle/attempt/replay tests and full backend checks.
