# Phase 3H-2 · FastAPI Backend Foundation & API Reference

Versioned `/api/v1` FastAPI backend reusing the Phase 3H-1 PostgreSQL 16 SQLAlchemy models. **Zero** Stage 2 or Stage `3A–3G` financial calculation logic is duplicated or modified.

## Architecture

- **`backend/app/main.py`:** `create_app(settings=None, engine=None)` factory configuring CORS, security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `X-Request-ID`), structured JSON request logging, centralized exception handlers, and `/api/v1` routes.
- **`backend/app/core/config.py`:** `pydantic-settings` configuration loaded from `.env` (`DATABASE_URL`, `JWT_SECRET_KEY`, `JWT_EXPIRE_MINUTES`, `COOKIE_SECURE`, `CORS_ORIGINS`, `UPLOAD_ROOT`, `MAX_UPLOAD_BYTES`, `LOG_LEVEL`).
- **`backend/app/core/security.py`:** Argon2id password hashing (`pwdlib.PasswordHash.recommended()`) and HS256 JWT access tokens (`sub`, `role`, `iat`, `exp`, `jti`, `typ`).
- **`backend/app/core/logging.py`:** Structured JSON logs redacting passwords, tokens, cookies, API keys, and raw financial values (`reported_value`, `normalized_value`, `raw_text`).
- **`backend/app/core/errors.py`:** Centralized `AppError` hierarchy returning consistent JSON envelopes:
  ```json
  { "error": { "code": "...", "message": "...", "details": null } }
  ```
  Validation (`422`) responses strip raw inputs so passwords/secrets are never echoed.
- **`backend/app/schemas/api.py`:** Strict `extra="forbid"` request models, `PageResponse[T]`, and `ExactDecimalStr` serializing `Decimal` amounts as exact JSON strings (never floats).

## Authentication & RBAC

- Sessions use **HTTP-only** JWT cookies (`bankrisk_session`, `SameSite=Lax`, configurable `Secure`).
- First self-registered user bootstraps `admin`; all subsequent self-registrations receive least-privilege **`viewer`** (`extra="forbid"` prevents role injection).
- Roles:
  - **`viewer`:** Read companies, documents, jobs, and own profile (`/auth/me`).
  - **`analyst`:** `viewer` + create/update companies, upload documents, create/cancel processing jobs.
  - **`admin`:** `analyst` + list users and update roles/activation status.

## Endpoints (`/api/v1`)

| Method & Path | Role | Purpose |
|---|---|---|
| `GET /api/v1/health` | Public | Liveness & DB connectivity (`SELECT 1`) |
| `POST /api/v1/auth/register` | Public | Register account (Argon2id hash; first user = `admin`, others = `viewer`) |
| `POST /api/v1/auth/login` | Public | Authenticate and set HTTP-only JWT cookie |
| `POST /api/v1/auth/logout` | Public | Clear session cookie |
| `GET /api/v1/auth/me` | Authenticated | Return active user profile |
| `GET /api/v1/auth/users` | `admin` | List accounts |
| `PATCH /api/v1/auth/users/{user_id}/role` | `admin` | Update role / `is_active` (audited) |
| `GET /api/v1/companies` | Authenticated | Paginated company list with `?q=` search |
| `POST /api/v1/companies` | `analyst` / `admin` | Create issuer (unique `legal_name` and optional `isin`) |
| `GET /api/v1/companies/{company_id}` | Authenticated | Fetch single company |
| `PATCH /api/v1/companies/{company_id}` | `analyst` / `admin` | Update issuer metadata (audited) |
| `POST /api/v1/companies/{company_id}/documents` | `analyst` / `admin` | Validated multipart PDF/XLSX upload (magic bytes, size limit, sanitized filename, SHA-256 dedup) |
| `GET /api/v1/documents` | Authenticated | Paginated documents (`?company_id=`) |
| `GET /api/v1/documents/{document_id}` | Authenticated | Document metadata |
| `POST /api/v1/jobs` | `analyst` / `admin` | Enqueue persistent DB-backed `ProcessingJob` |
| `GET /api/v1/jobs` | Authenticated | Paginated jobs (`?status=`, `?document_id=`) |
| `GET /api/v1/jobs/{job_id}` | Authenticated | Job status & metadata |
| `POST /api/v1/jobs/{job_id}/cancel` | `analyst` / `admin` | Cancel `pending`/`running` job (audited) |

Interactive docs: `/docs` (Swagger UI), `/redoc`, and `/api/v1/openapi.json`.

## Running Locally

```powershell
docker compose up -d postgres
rtk uv run --locked alembic upgrade head
rtk uv run --locked uvicorn backend.app.main:create_app --factory --reload --port 8000
```

Set a persistent `JWT_SECRET_KEY` and `DATABASE_URL` in `.env` (never commit `.env`).

## Security & Integration Audit (Phase 3H-2)

Independent takeover review strengthened the original controls. PostgreSQL transaction locks serialize registration, last-admin changes, duplicate uploads and job cancellation. Roles are rechecked for concurrent user management. CSRF tokens are bound to the JWT and logout requires CSRF for a live session. Production registration defaults closed, and the first production administrator requires trusted provisioning. Existing clients must log in again to obtain session-bound CSRF tokens.

Login limiting uses separate bounded IP and account buckets. An ASGI body limit applies before multipart parsing, permitting 64 KiB framing overhead beyond the upload limit. Other requests have a 1 MiB body cap. XLSX validation checks ZIP archive structure, paths, encryption, macro entries and CRC. Duplicate uploads validate the existing file and reject cross-company reuse. Rollback cleanup preserves files if the database outcome is uncertain. Duplicate company uniqueness races and concurrent cancellation return consistent conflict responses.

- **CSRF protection:** Double-submit pattern (`bankrisk_csrf` readable cookie paired with `X-CSRF-Token` header checked via `hmac.compare_digest` on all cookie-authenticated `POST`/`PATCH`/`PUT`/`DELETE` routes; allowed in CORS `allow_headers`).
- **Production settings enforcement (`Settings` validator):** `JWT_SECRET_KEY` must be ≥32 chars; `environment=production` requires explicit `JWT_SECRET_KEY`, `COOKIE_SECURE=true`, and forbids wildcard CORS `*`.
- **Login rate limiting:** Thread-safe single-process sliding-window limiter (`SlidingWindowLimiter`, default `10` attempts / `300s` per `(ip, email)` → `429 rate_limited`). Multi-worker production deployments should back this with Redis or an API gateway.
- **Last-admin protection:** `PATCH /auth/users/{user_id}/role` rejects demoting/deactivating the sole active `admin` (`409`).
- **Upload hardening:** Exact bounded streaming read (never buffers > `max_upload_bytes + 1`), PDF `%PDF-x.y` version header check, XLSX archive validation (corrupt ZIP, missing `[Content_Types].xml`, zip-slip path traversal, entry count & uncompressed size zip-bomb caps), sanitized filenames, content-addressed atomic temp-file write with rollback cleanup (zero orphan files).
- **Remaining documented limitations:**
  - Stateless JWT logout clears cookies; server-side token revocation requires a future Redis/DB denylist if stolen before `exp`.
  - Phase 1 uses workspace-wide RBAC (no multi-tenant org isolation yet).
  - Upstream Starlette deprecation warning (`Using httpx with starlette.testclient is deprecated; install httpx2 instead`): retained `httpx==0.29.0` to avoid unnecessary dependency churn.

## Verification

- **Full test suite (live PostgreSQL 16 on `localhost:5433`):** **`184 passed, 1 warning in 39.58s`** (`0` skipped, `0` failed).
- **Ruff check** (all Phase 3H-2 Python files): **`All checks passed!`**
- **Lockfile check:** `uv lock --check` passed (`Resolved 65 packages in 8ms`).
- **No Alembic migration required** — reuses `0001_initial_schema.py` completely.

## Phase 3H-3 · Analysis API

Authenticated routes below are under `/api/v1/analysis-runs`. Initiation requires analyst/admin and session-bound CSRF. All workspace roles can read completed runs.

| Method and relative path | Purpose |
|---|---|
| POST / | Synchronously execute or retrieve an idempotent analysis run |
| GET / | Paginated run history with status filter |
| GET /{run_id} | Run status, input fingerprint, methodology hashes, stage counts |
| GET /{run_id}/statements | Prepared statement snapshots and evidence |
| GET /{run_id}/validations | Accounting validation results |
| GET /{run_id}/ratios | Financial ratios |
| GET /{run_id}/working-capital | Working capital |
| GET /{run_id}/cash-flow | Cash flow |
| GET /{run_id}/trends | Historical results, optional kind filter |
| GET /{run_id}/financial-risk-warnings | Financial condition warnings |
| GET /{run_id}/data-quality-warnings | Data-quality warnings |
| GET /{run_id}/peer-comparisons | Peer comparisons with explicit basis |
| GET /{run_id}/source-evidence | Source and revision history by observation_id |
| GET /{run_id}/calculations/{result_id} | Typed calculation breakdown |

POST accepts company_ids (optional), scope, balance_mode, peer_period_end, peer_currency, peer_standard, peer_target_id, allow_unconfirmed_standard (default false), and an optional idempotency_key. A key is bound to the requesting actor and request parameters. A successful replay returns the existing snapshot; parameter conflicts return 409. Without a key, matching input fingerprints and parameters reuse a completed run. The service executes all seven stages and stores results atomically; a failed calculation records failed status without partial result rows.

Result lists support limit (1–100), offset, company_id, period_end, scope, standard (UNCONFIRMED selects null), currency, status and metric_code (rule ID for validations and warnings; peer quality for status). Peer company_id filters the target. Financial fields remain exact Decimal strings or null. Source responses retain original page/cell and hash; absolute host paths are removed. Run metadata excludes bulk source snapshots. Calculation response payloads conform to existing engine models.

Historical results remain linked to the exact captured inputs and correction chain. Formula/configuration hashes identify the version used. Original source reports and generated snapshots remain local. The synchronous request may take several seconds on the current corpus.

## Verification

Reviewed foundation committed locally as 7d471ce after 184 tests passed on its staged snapshot against isolated PostgreSQL 16.16. Phase 3H-3 real-corpus checks matched all 2,612 prepared fields and all 3,218 analytical rows against direct engines through authenticated paginated API results. Phase 3H-3 was committed locally as `3e4e58dbf68004b764d9fb011736b91d7f2b50ad`.

## Phase 3H-4 · Background processing

All routes are under `/api/v1/jobs`. Existing workspace RBAC applies. Mutations require analyst/admin and CSRF; all authenticated roles may read.

| Method and path | Purpose |
|---|---|
| POST / | Enqueue work; optional actor-scoped `idempotency_key` |
| GET / | Paginated jobs, status and document filters |
| GET /{job_id} | Status, progress, attempts, timestamps, error and result IDs |
| POST /{job_id}/cancel | Cancel pending work or request cooperative running cancellation |
| POST /{job_id}/retry | Reset failed work with three further attempts |
| GET /{job_id}/result | Completed snapshot/document/run IDs; 409 until available |

Submit `{"job_type":"pipeline","document_id":"<uploaded UUID>"}` to extract and analyze the document's company. Omit the document and supply analysis options in `payload_json` to analyze imported data. `extract` requires a document and returns its snapshot. `prepare`, `validate` and `peer_compare` run the same complete analytical pipeline. The payload accepts the analysis request parameters, `ocr` and optional `workbook_context` (sheet, scope, currency, evidence). The job idempotency key belongs on the outer request. Reusing it with a different payload returns 409.

`completed` is the successful terminal state retained for API compatibility. Progress records completed stages (0, 10, 50, 60, 100); cancellation of running work is acknowledged at a safe boundary. Analysis results are retrieved using the analysis-run endpoints. Workers reuse an existing immutable extraction snapshot, including reviewed reference context. New documents without reviewed context may produce provisional or unavailable values. Worker exports remain in ignored `data/worker/` and original filenames are retained even when uploads use content-addressed storage.

Start the worker after migration with `rtk uv run --locked python -m backend.app.worker`. Run alongside the existing API process. See [database commands](DATABASE_SCHEMA.md).

Verification on isolated PostgreSQL 16 matched 2,612 prepared fields and 3,218 analytical results through the background pipeline. A separate fresh real PDF upload matched 274 direct extraction observations and 140 prepared fields, generating 189 analytical results. The final regression suite passed all 199 tests (one existing upstream warning). These are parity results, and the original extraction accuracy limitations continue to apply.

## Phase 3H-5 · Frontend readiness

The live OpenAPI schema declares session-cookie and CSRF security, the shared error envelope and typed job options. See the [frontend handoff](../../FRONTEND_HANDOFF.md) for integration, local login, startup, job polling and source-evidence handling. The development API and worker successfully processed the existing four-company corpus and returned representative responses for every financial endpoint. The 199-test regression suite remains passing.

## Forecasting & Valuation APIs (Block D3)

Added `/api/v1/forecasts/*` and `/api/v1/valuations/*` routes (`backend/app/api/v1/forecasts.py`, `backend/app/schemas/forecast_api.py`, `backend/app/services/forecast_valuation.py`) backed by migration `0004_forecast_valuation` and the existing PostgreSQL `ProcessingJob` worker (`job_type` values `"forecast_run"` and `"valuation_run"`).

- **Auth/CSRF/RBAC:** `viewer` may read configurations, versions, readiness, runs, statements, scenarios, funding, sensitivity, reconciliation, valuation readiness and valuation outputs; `analyst`/`admin` may create configs, append versions and submit persistent `forecast_run`/`valuation_run` jobs (`202 Accepted` with `idempotency_key` conflict protection `409`).
- **Disclosures & sanitization:** every response strips private local filesystem paths (`document_path`, `export_path`, `storage_path`), preserves `null` and exact decimal strings, and includes explicit disclosures for `cfads_proxy`, high-water funding exclusions, lease simplifications and illustrative vs market-calibrated valuations.
- **Full endpoint table & workflow:** see [FORECAST_VALUATION_HANDOFF.md](FORECAST_VALUATION_HANDOFF.md).
