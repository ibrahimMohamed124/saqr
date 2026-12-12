# Deployment and monitoring runbook (proposed)

## Release

Use web/ for the Next.js frontend and api/ for the persistent FastAPI service. Confirm the exact host and environment settings before provisioning. Use HTTPS, explicit allowed origins, server-only provider secrets, PostgreSQL with persistent storage, Alembic migrations and a private upload volume. Public demos accept synthetic invoices only until access, retention and operational controls are approved.

Before release, verify the exact release SHA and all required CI jobs. The current backend CI job starts PostgreSQL 17, runs Alembic upgrade/check/downgrade/upgrade verification, and executes the API test suite against PostgreSQL. The suite includes persistence, migration, processing-recovery and pipeline integration coverage; this is stronger than a health-only smoke, but it is not evidence of a deployed production database, backups, restore drills or a production-host smoke test.

Record the environment, release SHA, owner, CI run URLs and smoke-test evidence. Confirm that DATABASE_URL resolves to the selected managed PostgreSQL instance, Alembic is at head before serving traffic, private upload storage is durable and access-controlled, and recovery/retention/backup procedures have an owner. Check /api/v1/health and the actual HTTPS frontend-to-API connection. Verify batch upload, processing, canonical page retrieval, finding review, report generation and the allowed handoff actions using synthetic data only. Do not auto-send messages. Do not claim physical phone testing from browser viewport emulation.

## PostgreSQL and processing operations

PostgreSQL is the only supported database for local development, CI and deployment. The current MVP uses a lifespan-managed, bounded in-process dispatcher. FastAPI BackgroundTasks is only a post-commit wake-up signal; the dispatcher owns the worker pool and limits active processing according to PROCESSING_MAX_CONCURRENCY (default 2, maximum 8).

**Run exactly one API worker/replica while this in-process dispatcher is used.** Multiple API workers or replicas each create their own process-local concurrency pool and are not a distributed queue. The database row locks and current-attempt checks protect important state transitions, but they do not turn the dispatcher into a durable external broker. A durable queue/worker, cross-process admission control and operational recovery design are required before horizontal scaling or production workloads.

Use a separate SQLAlchemy Session per request and per processing task; never share request sessions. Apply Alembic migrations before deployment, confirm persistent storage/backups and use the row-lock/current-attempt/idempotency policy in docs/26-backend-execution-contract.md. SQLite paths, WAL configuration and BEGIN IMMEDIATE are not deployment options.

## Monitoring and triage

Follow the observability contract in docs/07-quality-security-and-deployment.md for correlated IDs, stage outcomes, duration, ruleset/model versions, usage and retry/fallback metrics. Use stale-attempt recovery rather than assuming in-memory tasks survive a process restart. Avoid raw invoices, OCR content, tax identifiers, messages, secrets and prompts in logs. Use deployment logs and CI logs first; choose external monitoring only when the deployment owner and alert requirements are known.

On failure, establish impact, reproduce with synthetic data, inspect the release SHA and sanitized logs, and identify the first failing stage. Create a scoped fix branch and rerun the required checks. For a severe regression, the human owner approves rollback to the last known-good compatible deployment; do not assume database migrations are reversible. Preserve data and record rollback evidence, then rerun the smoke tests.

## Open decisions

Host accounts, deployment secrets, storage/retention, authentication and tenant access controls, monitoring provider, backup/restore ownership and rollback strategy still need explicit confirmation. This runbook does not provision infrastructure, establish live monitoring or authorize production use. The application remains a development prototype until authentication/tenant isolation and the VAT policy gate are resolved.
