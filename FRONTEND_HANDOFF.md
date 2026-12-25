# BankRisk frontend handoff

Phase 3H-5 prepares the React/TypeScript dashboard. The PostgreSQL API and the independent worker own financial calculations and persisted results. Use [API contracts](docs/dashboard/API.md), [database/setup commands](docs/dashboard/DATABASE_SCHEMA.md), and the live [OpenAPI schema](http://localhost:8000/api/v1/openapi.json) as the authoritative contract.

## API integration

Base URL `http://localhost:8000/api/v1`. The interactive documentation is at [http://localhost:8000/docs](http://localhost:8000/docs).

| Dashboard workflow | API |
|---|---|
| Sign in, session, roles | `/auth/register`, `/auth/login`, `/auth/me`, `/auth/logout`; admin `/auth/users` and `/auth/users/{user_id}/role` |
| Select company | `GET /companies`, `GET /companies/{company_id}` |
| Upload and select report | `POST /companies/{company_id}/documents` (multipart `file`, optional `fiscal_year_label`); `GET /documents`, `GET /documents/{document_id}` |
| Process and monitor | `POST /jobs`, `GET /jobs`, `GET /jobs/{job_id}`, `POST /jobs/{job_id}/cancel`, `POST /jobs/{job_id}/retry`, `GET /jobs/{job_id}/result` |
| Choose a saved analysis | `GET /analysis-runs`, `GET /analysis-runs/{run_id}` |
| Financial dashboard | Under `/analysis-runs/{run_id}`: `statements`, `validations`, `ratios`, `working-capital`, `cash-flow`, `trends`, `financial-risk-warnings`, `data-quality-warnings`, `peer-comparisons` |
| Drill into results | `GET /analysis-runs/{run_id}/calculations/{result_id}` and `GET /analysis-runs/{run_id}/source-evidence?observation_id=…` |

Responses use JSON and UUID identifiers. Page responses expose `items`, `total`, `limit`, and `offset`. Use the selected run ID for every financial request. Analysis filters include `company_id`, `period_end`, `scope`, `currency`, `standard`, `status`, and `metric_code`. The frontend reads basis-filtered trends and selects the existing result `kind` locally because the current endpoint rejects the `kind` query parameter. Use `standard=UNCONFIRMED` for unknown accounting standards.

### Authentication and errors

Use `credentials: 'include'` (or `withCredentials: true`) on cross-origin requests. Serve the dashboard at `http://localhost:5173` and consistently use the `localhost` hostname for the API and browser. The login response sets the HttpOnly `bankrisk_session` cookie and readable `bankrisk_csrf` cookie. For authenticated mutations, copy the latter into `X-CSRF-Token`. Never put the session credential in localStorage. Confirm the signed-in identity using `/auth/me`; handle 401 with a sign-in flow and 403 with role/CSRF feedback. Viewers read, analysts and admins can upload and submit/cancel/retry jobs, and admins manage roles. Workspace access is shared across roles.

Expected API errors use `{"error":{"code":"…","message":"…","details":null}}`. The schema describes this envelope and cookie/CSRF security requirements. Parse the envelope defensively and handle transport errors, 409 state conflicts, 413 upload limits, 422 validation failures, and 429 rate limiting.

## Financial presentation

- Financial amounts and ratios are exact decimal strings or `null`. Preserve the string throughout data handling and use a decimal-aware formatter; convert to numbers only for explicitly display-only chart coordinates. Format according to currency and unit and retain negative/zero values. Dates are ISO `YYYY-MM-DD`, timestamps include time-zone information, and reporting periods and accounting bases must remain visible.
- Statement fields use `provisional`, `insufficient_data`, or `review_required`. Validation uses `PASS`, `FAIL`, `INSUFFICIENT_DATA`, and `REVIEW_REQUIRED`. Calculations use `COMPUTED`, `INSUFFICIENT_DATA`, `REVIEW_REQUIRED`, or `NOT_APPLICABLE`, with separate `validated`, `provisional`, or `unavailable` data quality. Show the reason, proxy and assumptions when provided. Warnings separate financial risk and data quality; review `TRIGGERED`, `CLEAR`, `INSUFFICIENT_DATA`, and `REVIEW_REQUIRED` status. Peer results expose their own comparison quality, eligible companies and exclusions.
- Retain scope (consolidated/standalone), reporting period, currency and standard in table and chart queries. Ratios, reconciliations and risk thresholds are calculated on the server. A null value must remain visibly unavailable.

### Background job flow

Upload a supported PDF/XLSX, then submit `{"job_type":"pipeline","document_id":"<UUID>","idempotency_key":"<unique client key>"}`. An existing imported company or group can be analyzed using `payload_json.company_ids` and optionally `peer_period_end`, without a document ID. Poll `/jobs/{id}` every 1–2 seconds while `pending` or `running`; use `progress`, `attempt_count`, `next_attempt_at`, and `cancel_requested_at` for feedback. Back off during retry delays and stop polling at `completed`, `failed`, or `cancelled`. `completed` permits fetching `/result`, whose `analysis_run_id` selects the dashboard. Cancellation takes effect at a safe processing boundary; only failed jobs are eligible for retry.

### Source evidence

Use the result envelope's `id` to fetch a calculated result and its formula, input values, method version and observation IDs. Look up those observation IDs in `/source-evidence`. Display original reported label, amount, PDF page or spreadsheet cell, document name and hash, reporting basis, source check and correction history. Match document hashes to the document listing. The current API returns evidence metadata and keeps the underlying PDF/XLSX files local; an embedded source-file viewer would require a separately authorized file-serving endpoint.

## Frontend workspace

The React/TypeScript workspace keeps view, company, period, basis and run in the URL. `financial-views.tsx` contains the statement, ratio, working capital/cash flow and trend views. `review-views.tsx` contains validation, risk/data quality and peer reviews. `operations.tsx` contains documents, processing, company coverage and run history. The panes reuse the typed client, Decimal formatting and evidence drawer. Report workflows use the existing backend permission checks and client-side role visibility. The frontend has no registration form.

Known limitations include uncertain and missing extraction fields, unconfirmed standards, the small four-company peer set, OCR/presentation confirmation needs, and cooperative cancellation. Imported historical reference figures are independent of extraction. Financial warnings are configurable screening signals. Fresh uploads may yield provisional results until reviewed. Production multi-tenant isolation, server-side JWT revocation and distributed login rate limiting remain future deployment work.

## Windows local startup

From the repository root, configure the intended development connection (the default local Docker database is `bankrisk` on port 5433). Keep connection settings private. Before migrating, follow the [backup commands](docs/dashboard/DATABASE_SCHEMA.md).

```powershell
rtk uv sync --locked
rtk proxy docker compose up -d --wait postgres
$env:DATABASE_URL = (rtk uv run --locked python -c "from backend.app.core.config import Settings; print(Settings().database_url)")
rtk uv run --locked alembic upgrade head
rtk uv run --locked python -m scripts.import_local_corpus --root data/processed
& .\scripts\start_local.ps1
```

The startup script checks PostgreSQL, starts the API and worker in the background, and stores process IDs and logs under ignored `data/runtime/`. For foreground development use separate terminals:

```powershell
rtk uv run --locked uvicorn backend.app.main:create_app --factory --host 127.0.0.1 --port 8000
rtk uv run --locked python -m backend.app.worker
```

The local development administrator created for integration verification is stored in the current Windows user's encrypted credential file `data/runtime/local-admin.clixml`. Retrieve it locally when needed:

```powershell
$admin = Import-Clixml -LiteralPath data/runtime/local-admin.clixml
$admin.UserName
$admin.GetNetworkCredential().Password
```

This account is for local development. User sessions expire and should be renewed at sign-in after API restart when a persistent JWT secret has not been configured.

For an empty, trusted development database, provision the first administrator through the existing local registration API before starting the demo. Use a strong password and store the credential under the current Windows user:

```powershell
$admin = Get-Credential -Message 'BankRisk local administrator email and password'
$body = @{ email = $admin.UserName; password = $admin.GetNetworkCredential().Password } | ConvertTo-Json -Compress
try {
    $identity = Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/auth/register' -Method Post -ContentType 'application/json' -Body $body
    if ($identity.role -ne 'admin') { throw 'This database already has an administrator.' }
    $admin | Export-Clixml -LiteralPath data/runtime/local-admin.clixml
} finally { Remove-Variable body }
```

For an already provisioned workspace, use an existing authorized account. Production first-admin provisioning is out of band.

### Optional local demo session

With the local development API running and port 5173 free, explicitly start the demo from the repository root:

```powershell
& .\scripts\start_frontend_demo.ps1 -Provision
```

First-time provisioning uses the existing local administrator and backend registration to create an active viewer. The randomly generated credential is stored in a Windows user-encrypted file under ignored `data/runtime/`. On later starts, omit `-Provision`. Keep this account in the viewer role.

Open `http://localhost:5173`. The opt-in Vite development server signs in a fresh browser session through the local API and forwards its normal session and CSRF cookies only for an active viewer. It accepts the exact localhost origin and loopback connections. Existing sessions can continue as usual. Normal `rtk proxy npm --prefix frontend run dev` starts with demo disabled. Production builds and preview have no demo endpoint.
