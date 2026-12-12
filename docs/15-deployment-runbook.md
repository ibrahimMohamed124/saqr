# Deployment and monitoring runbook (proposed)

## Release
Use web/ for Vercel Next.js and api/ for the persistent FastAPI host. Confirm exact host and environment settings before provisioning. Use HTTPS, explicit allowed origins, server-only provider secrets, PostgreSQL with persistent storage, Alembic migrations and a private upload volume. Public demo accepts synthetic invoices only pending access and retention decisions.

Before release: verify all CI checks at the exact release SHA; verify `DATABASE_URL` resolves to the intended PostgreSQL instance and Alembic is at head before serving traffic; record environment, release SHA, owner and smoke-test evidence. PostgreSQL-backed integration tests, a disposable-schema pipeline test, migration upgrade/downgrade checks and Alembic metadata checks are now part of the backend suite. On 2026-12-12, merged `main` at `1654cf1b3c354ade62c1ac5a8d0bc5ec7d431a71` passed the Backend, Frontend, Chromium and WebKit jobs in [CI run #49006738791](https://github.com/ibrahimMohamed124/saqr/actions/runs/49006738791). This proves the repository's CI checks on that SHA, not a deployed environment, production database backup/restore, real-provider quality, public URL or physical-device acceptance. Check API `/api/v1/health` and mobile browser access, rear-camera permission/capture/release and fallback; synthetic demo batch, polling, verified VAT counter, manual review and English/Arabic client report. Do not auto-send. Do not claim physical phone testing from viewport emulation.

## PostgreSQL operational gate

PostgreSQL is the only supported database for local development, CI and deployment. Run one API worker while MVP processing uses the bounded in-process lifespan dispatcher. FastAPI `BackgroundTasks` only wake the dispatcher after the upload transaction commits; the dispatcher admits at most `PROCESSING_MAX_CONCURRENCY` work items (default 2, configurable up to 8) and rediscovers queued work after restart. This is not a durable broker or a distributed worker pool. Use a separate SQLAlchemy Session per request and per worker task; never share request sessions. Apply migrations before deployment, confirm persistent storage/backups, and use the row-lock/idempotency policy in docs/26-backend-execution-contract.md. SQLite file paths, WAL configuration and BEGIN IMMEDIATE are not deployment options.

## Monitoring and triage
Follow 07's 9.05 pipeline observability contract for correlated IDs, stage outcomes, duration, versions, usage and retry/fallback metrics; use B.05 stale-attempt recovery rather than assuming background jobs survive restart. Avoid raw invoices, OCR content, identifiers, messages, secrets and prompts in logs. Use deployment logs and CI logs first; decide external monitoring only when needed.

On failure: establish impact, reproduce with synthetic data, inspect release SHA and sanitized logs, identify first failing stage. Create scoped fix PR and rerun tests. For severe regression, human owner approves rollback to last known-good compatible deployment; do not assume database migrations are reversible. Preserve data and record rollback evidence. Recheck smoke tests.

## Open decisions
Host accounts, deployment secrets, storage/retention, access controls, monitoring provider and rollback strategy need confirmation. This runbook does not provision infrastructure or establish live monitoring.
