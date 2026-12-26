# Portfolio Risk Management — Frontend Handoff (Phase 6 D3)

Authenticated, **owner-and-administrator-private** FastAPI + PostgreSQL worker API exposing Phase 6 Blocks A–C engines under `/api/v1/portfolios`. All calculations run deterministically outside publish transactions with exact `Decimal` serialization (`ExactDecimalStr`). **Do not duplicate financial formulas in TypeScript/JavaScript.**

## Ownership, Auth & Privacy

- Reuses HTTP-only JWT session cookies, `X-CSRF-Token` double-submit header on mutations, and RBAC (`analyst` / `admin` write & execute; `viewer` read-only on owned items only).
- **Private portfolios**: non-admin users only list and access portfolios where `owner_id == user.id`. Unauthorized access to another user's portfolio, version, run, evidence, or `/api/v1/jobs/{job_id}` returns **`404`** (existence is never leaked).
- Administrators may inspect and manage all portfolios and jobs.
- Demo bootstrap remains excluded from production builds.

## Endpoint Contracts

| Method | Path | Access | Purpose |
|---|---|---|---|
| `POST` | `/api/v1/portfolios/configs` | Analyst/Admin | Create owned portfolio + immutable `v1` (`201`; 8 MiB limit → `413`) |
| `GET` | `/api/v1/portfolios/configs` | Authenticated | Paginated list (owner-scoped for non-admin) |
| `GET` | `/api/v1/portfolios/configs/{config_id}` | Owner/Admin | Config header + current version detail |
| `GET` | `/api/v1/portfolios/configs/{config_id}/versions` | Owner/Admin | Paginated immutable version history |
| `GET` | `/api/v1/portfolios/configs/{config_id}/versions/{version}` | Owner/Admin | Specific immutable version snapshot |
| `POST` | `/api/v1/portfolios/configs/{config_id}/versions` | Owner Analyst/Admin | Append immutable version (`201`) |
| `GET` | `/api/v1/portfolios/configs/{config_id}/readiness` | Owner/Admin | Readiness & missing-risk diagnostics (`?version=`) |
| `POST` | `/api/v1/portfolios/configs/{config_id}/runs` | Owner Analyst/Admin | Pin version + execution & enqueue `portfolio_run` job (`202`) |
| `GET` | `/api/v1/portfolios/configs/{config_id}/runs` | Owner/Admin | Paginated filtered run history (`?kind=&status=&version=&truncated=&has_feasible=`) |
| `GET` | `/api/v1/portfolios/configs/{config_id}/runs/{run_id}` | Owner/Admin | Run header + execution + result (`?include_result=false` for light summary) |
| `GET` | `/api/v1/portfolios/configs/{config_id}/runs/{run_id}/exposures` | Owner/Admin | Exposure, concentration & breakdown slice (`?scenario=&ordinal=&scope=total\|new`) |
| `GET` | `/api/v1/portfolios/configs/{config_id}/runs/{run_id}/facilities/{facility_id}` | Owner/Admin | Single facility result |
| `GET` | `/api/v1/portfolios/configs/{config_id}/runs/{run_id}/scenarios` | Owner/Admin | Baseline, scenarios & rankings |
| `GET` | `/api/v1/portfolios/configs/{config_id}/runs/{run_id}/scenarios/{name}` | Owner/Admin | Single scenario detail (incl. linked forecast & DSCR) |
| `GET` | `/api/v1/portfolios/configs/{config_id}/runs/{run_id}/candidates` | Owner/Admin | Paginated optimization candidates (`?feasibility=feasible\|infeasible\|incomplete\|invalid`) |
| `GET` | `/api/v1/portfolios/configs/{config_id}/runs/{run_id}/candidates/{ordinal}` | Owner/Admin | Single candidate detail |
| `GET` | `/api/v1/portfolios/configs/{config_id}/runs/{run_id}/pareto` | Owner/Admin | Pareto frontier & selected allocations |
| `GET` | `/api/v1/portfolios/configs/{config_id}/runs/{run_id}/diagnostics` | Owner/Admin | Policy, limit, pruning & missing-data diagnostics |
| `GET` | `/api/v1/portfolios/configs/{config_id}/evidence` | Owner/Admin | Redacted source lineage & SHA-256 envelope (`?version=&run_id=`) |

Job progress, cancellation, retry, and result lookup reuse `/api/v1/jobs/{job_id}`, `/cancel`, `/retry`, and `/result` with owner/admin privacy enforced.

## Configuration Versioning & Job Lifecycle

1. `POST /configs` creates header + immutable `v1` (`config_sha256`).
2. `POST /runs` pins `config_version_id`, `config_sha256`, `engine_version`, `input_sha256`, and execution options into `ProcessingJob.payload_json`. Later `POST /versions` edits **never** mutate queued jobs.
3. Worker (`portfolio_run`) resolves immutable inputs in a short read transaction, computes outside any DB lock with leased progress updates (`15% → 90%`), rechecks lease + cancellation (`owned_job`), publishes `PortfolioRun` + `PortfolioRunKey` + `AuditEvent` atomically (64 MiB limit), and marks job `completed` with `result_json.portfolio_run_id`.
4. Duplicate actor `idempotency_key` with matching payload returns the existing job (`202`); mismatched payload returns **`409`**.
5. Cancelled or stale-lease workers never publish completed results.

## Financial Semantics & Formatting

- **Exact Decimals**: preserve strings in state and forms; display `INR` scaled to `₹ crore` using each run's declared `reporting_basis.scale`, and non-INR in native/reported scale. Never default missing values (`null`) to zero.
- **Partial loss & coverage**: when any facility lacks compatible PD/LGD/collateral or horizon, `risk.expected_loss` is `null` while `risk.known_loss`, `known_exposure`, `missing_risk_exposure`, and `coverage` (`0.90` / `0.95` in the hypothetical 4-company reference) remain explicit.
- **Stress comparisons**: baseline inputs remain immutable. Report baseline, stressed, absolute, and relative changes; preserve fixed vs floating coupon treatment and reconciled linked forecast statements.
- **Optimization & Pareto**: only fully `feasible` candidates enter the Pareto frontier. Report `total_combinations`, `pruning`, `truncated`, `status_counts`, and ordinal rankings explicitly.

## Representative Synthetic Configurations

- **Assessment**: 4 borrowers (EAD `400/300/200/100`, PD `1%/2%/3%/4%`, LGD `50%/40%/30%/20%`) → total EAD `1,000`, HHI `0.30`, EL `7`; separate pricing benchmark RAROC `25.71%`.
- **Stress**: EL `4 → 18`, forecast-backed DSCR `2.00× → 0.77×`, all 3 statements reconcile.
- **Optimization**: `121` combinations (`110` pruned); baseline optimum `500/500` (profit `20`, EL `7`); adverse IT shock optimum `400/600` (profit `19`, stressed loss `6.8`).

## Resource Limits & Disclosures

- Input payload limit: **8 MiB** (`413 payload_too_large`). Result payload limit: **64 MiB**.
- All public endpoints redact `document_path`, `export_path`, `storage_path`, credentials, tokens, and local filesystem paths.
- Known limitations: no live FX or market data; actual Wipro credit schedules, PD, LGD, ratings, and collateral remain unavailable; single-run A4 memoranda do not combine unrelated runs.

## Frontend Workspace (Phase 6 D3)

- **Route & context:** `?view=portfolio` (`Portfolio` tab in top navigation), kept strictly distinct from individual company research context.
- **Modules:** `frontend/src/portfolio-api.ts`, `frontend/src/portfolio-format.ts`, `frontend/src/portfolio.css`, `frontend/src/portfolio-views.tsx`, `frontend/src/portfolio-form.tsx`, `frontend/src/portfolio-memo.tsx`, `frontend/src/portfolio.tsx`, and `frontend/tests/portfolio.test.mjs`.
- **Views:**
  - `Overview` — ledger KPI strip, contractual/hypothetical/proposed classification, borrower & sector EAD bars, policy breaches, review priorities, partial vs complete loss separation, facility summary & evidence drawer.
  - `Ledger & config` — readiness diagnostics, structured immutable version editor (exact decimal strings; blank for missing fields) + collapsible Advanced JSON editor.
  - `Concentration` — borrower, group, sector, geography, security and maturity buckets, exposure measure selection, policy headroom and scheduled repayments. Secured EAD comes from security classification. Recovery-assessed EAD can include unsecured exposures with known zero recovery.
  - `Stress testing` — direct credit and forecast-backed transmission, borrower/period impact with DSCR, operating profit, cash and covenant breaches, and separate percentage-point and relative percentage deltas. Incomplete scenarios are excluded from ranking.
  - `Optimization` — grid accounting, paginated risk–return plot of complete candidates, backend Pareto membership, grouped alternatives, adverse loss and existing/proposed exposure. Candidate comparisons separate breaches, missing evidence and satisfied binding checks.
  - `Memorandum` — deterministic single-run A4 print-ready PDF (`@media print` hides navigation, toolbar, header, and controls; full single-line SHA-256 lineage).
- **Local startup:** start PostgreSQL 16 (`docker compose up -d`), run `alembic upgrade head`, start FastAPI (`uvicorn backend.app.main:create_app --factory`), run the persistent PostgreSQL worker, and run `npm run dev` in `frontend/`. Sign in as an authorized analyst or admin (private portfolios are never exposed via demo bootstrap).

## Block E verification

- Replay the PostgreSQL API and worker checks with both `BANKRISK_PORTFOLIO_TEST_DATABASE_URL` and `TEST_DATABASE_URL` pointing to the same fresh disposable database, then run `rtk uv run --locked python -m pytest -q tests/unit/test_portfolio_api.py`. Keep the portfolio parity database separate from the shared regression database when running the full suite. The Wipro replay uses the authorized local artifacts in `data/analysis/portfolio/`.
- The assessment, stress and optimization benchmarks agree with direct engine outputs. The stressed borrower forecast reconciles in every year. The four-company hypothetical portfolio has ₹1,100 crore committed, ₹1,000 crore EAD, 100% IT services exposure and ₹5.60 crore known baseline loss. Its stress reference has 90% loss coverage and the conditional allocation has 95% coverage. Complete loss remains unavailable in both.
- Chromium exercised the live API and separate worker process at 1440×900 and 1280×800. The one-page A4 assessment memorandum, screenshots and browser logs are ignored locally under `data/frontend-review/p6e-*`. Production assets exclude the local demo bootstrap.
