# Follow one calculation

1. **React and TypeScript** send a credentialed request to FastAPI under `/api/v1`. The browser carries an HttpOnly session cookie. Mutations include the CSRF token. The API checks role and resource access, including owner/admin restrictions for portfolios.
2. **Upload** validates the file, records a digest and stores bytes privately. An extraction snapshot preserves raw observations. Corrections have separate lineage. Importing reviewed local exports also brings in period and presentation context where available.
3. **PostgreSQL** stores companies, documents, observations, configuration versions, jobs and results. SQLAlchemy handles transactions. Alembic applies schema changes. A queued model run pins the chosen version so later edits cannot change it.
4. **Worker** claims a job atomically under a lease. Expensive work happens outside the publication transaction. The worker verifies its lease and checks cancellation before publishing results. Reclaimed jobs reject stale completion attempts.
5. **Python engines** calculate with Decimal. Preparation separates company, period, scope, standard and currency. Reconciliation checks feed metric-specific eligibility. Forecasting, valuation, credit, advisory and portfolio workflows retain their own inputs, assumptions and run identifiers.
6. **Review** uses exact decimal strings over the API. The browser formats display amounts and shows statuses. Follow a ratio to its formula, contributing observations and source pages. For a private portfolio inspect the completed run’s version, redacted evidence and memorandum.

## If the demo stalls

Check [health](http://localhost:8000/api/v1/health), the job status and the newest API/worker logs in ignored `data/runtime/`. A pending job needs a running worker. A completed job can still have incomplete financial evidence. Check the selected company, scope, period and run before changing any data.

[API contracts](../dashboard/API.md) · [Database](../dashboard/DATABASE_SCHEMA.md) · [Portfolio handoff](../dashboard/PORTFOLIO_RISK_HANDOFF.md)
