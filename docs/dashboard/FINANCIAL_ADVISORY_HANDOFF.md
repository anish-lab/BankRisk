# Financial advisory API handoff

Phase 5 D2 uses the shared `/api/v1/advisory` namespace. The three advisory types are `deal_structuring`, `counterfactual_credit` and `corporate_financing`. OpenAPI describes each typed configuration and candidate variant. The service runs the existing engines over pinned immutable inputs and publishes results through the PostgreSQL worker.

## Endpoints

| Method and path under `/api/v1/advisory` | Response |
|---|---|
| `POST /configs` | `201` configuration and version 1 |
| `GET /configs` | Paginated headers, optionally filtered by `company_id` and `advisory_type` |
| `GET /configs/{config_id}` | Header and current immutable input snapshot |
| `POST /configs/{config_id}/versions` | `201` appended version |
| `GET /configs/{config_id}/versions` | Paginated history, newest first |
| `GET /configs/{config_id}/versions/{version}` | Specific version, redacted inputs and exact source references |
| `GET /configs/{config_id}/readiness?version=1` | Structured missing-input screen |
| `POST /configs/{config_id}/runs` | `202` pinned processing job |
| `GET /runs` | Paginated run headers filtered by company, configuration, type and candidate feasibility |
| `GET /runs/{run_id}` | Basis, immutable version, engine version, financial headlines, counts and disclosures |
| `GET /runs/{run_id}/diagnostics` | Evaluated and total counts, coverage, truncation, rejection and missing-input counts, and counterfactual diagnostics |
| `GET /runs/{run_id}/candidates` | Short paginated candidate summaries, optionally filtered by feasibility and group |
| `GET /runs/{run_id}/candidates/{ordinal}` | Typed candidate detail, including checks and applicable metric sections |
| `GET /runs/{run_id}/frontier` | Stable candidate ordinals, selection method, and objective directions |
| `GET /runs/{run_id}/alternatives` | Paginated selected alternatives by ordinal and group |
| `GET /runs/{run_id}/evidence` | The exact authorized configuration snapshot and linked source references for this run |

Paginated endpoints use `limit` (1–200), `offset`, and `{items,total,limit,offset}`. Feasibility accepts `feasible`, `infeasible`, `incomplete` and `invalid`. A run-history filter means that the run contains at least one candidate of that status. Candidate filtering occurs before pagination. Ordinals remain stable after filtering. Counterfactual candidates have separate `deal`, `original` (ordinal 1) and `operational` groups. Use `group=deal` for all other types. A counterfactual frontier can be a nondominated set or a weighted rank. The response labels the method.

## Configuration and result contract

Create or append a version with `configuration: {advisory_type, inputs}`. The nested inputs are `DealSearch`, `AdvisorRequest` and `FinancingRequest` respectively. A counterfactual embeds an `assessment`, `original_terms`, and optional locked inputs, permitted grid, change costs, and operational cases. A financing request embeds an `assessment`, `requirement`, `allocation`, and explicit instrument quotes where available.

This example is deliberately incomplete. Use a company UUID from the local workspace.

```json
{
  "company_id": "00000000-0000-0000-0000-000000000001",
  "name": "Illustrative funding screen",
  "scope": "consolidated",
  "standard": "IND AS",
  "currency": "INR",
  "amount_unit": "units",
  "period_end": "2025-03-31",
  "configuration": {
    "advisory_type": "deal_structuring",
    "inputs": {
      "grid": {
        "principal": {"start": "120"},
        "rate": {"start": "0.10"},
        "tenure_months": {"start": "24"}
      },
      "origination_date": "2025-03-31",
      "amount_unit": "units",
      "assumptions": "Illustrative terms awaiting underwriting evidence",
      "borrower": {"minimum_net_funding": "120", "maximum_requested_facility": "150"},
      "bank": {"methodology": "Illustrative screening"},
      "evaluation_limit": 1
    }
  }
}
```

Currency and unit are separate. Copy the exact declared monetary scale into the engine inputs. Disallowed or incompatible source units are rejected. A linked Stage 3 forecast uses normalized `units`. A version may link `analysis_run_id`, `forecast_run_id` and `credit_run_id` through `sources`. When a forecast is linked, the stored response addresses its scenarios by pinned row IDs and hash. An omitted `sources` on append inherits the previous links. An explicit empty object clears them. Preserve omitted private evidence fields in the original local inputs or select an existing source when making a revised version through the API. Public evidence strips private paths and sensitive source fields. A public export is not the canonical unredacted result used to verify SHA-256.

Return and display financial values as exact Decimal strings, including signed values and preserved zeroes. Rates and dilution are fractions. Missing quantities remain `null`. Search-space size is a decimal string because it can exceed JavaScript's safe integer range. Use the fixed reporting currency and unit shown on the run. The typed candidate response has `advisory_type`, `summary` and `result`. Deal details expose terms, affordability, bank profitability, ECL and hard checks. Counterfactual details expose the original or revised candidate, terms changes, operational assumptions and constraint deltas. Financing details expose allocation, proceeds, costs, dilution, projected statements, reconciliation and residual debt.

## Execution, access and errors

Submit `{ "version": 1, "idempotency_key": "analyst-generated-key" }`. The response includes `job_id`, `status`, `config_id`, `config_version_id`, `version`, `config_sha256`, `advisory_type`, `engine_version` and an initially null `advisory_run_id`. Omitting `version` selects the current revision at first submission. Replaying the key on the same config returns the original job and pin, even if the current revision has changed. Explicitly reusing a key for a different version or job returns `409`. Keys are actor-scoped.

Poll `GET /api/v1/jobs/{job_id}` using the shared job contract. Terminal statuses are `completed`, `failed` and `cancelled`. On completion, use `result_json.advisory_run_id` or `GET /api/v1/jobs/{job_id}/result`. The shared `POST /cancel` and `POST /retry` subpaths apply to advisory jobs. Running cancellation is cooperative at candidate or batch boundaries and checked before publication. A failed retry keeps the exact version pin. A stale lease never publishes a completed result. Empty frontiers and incomplete results are successful executions.

All requests send the session cookie. Mutations also copy the CSRF cookie into `X-CSRF-Token`. Viewers can browse workspace configurations and completed advisory results. Analysts and administrators can create, append and execute. Advisory jobs are visible and controllable by their submitting actor or an administrator, subject to role and CSRF checks. Workspace records remain shared among authenticated readers. Company matching protects financial input consistency within that workspace.

Treat `401` as a sign-in prompt, `403` as a role or CSRF issue, `404` as a missing or inaccessible resource, and `409` as a conflict. `400` signals incompatible inputs or source context, and `422` identifies malformed request fields. Errors use `{error:{code,message,details}}`. Worker errors are sanitized. Keep the run's disclosures visible alongside results. Cover illustrative policy and market assumptions, annual cash and unsupported intrayear conclusions, optional tax treatment, issuance-cost simplifications, discrete search and any truncation, and non-autonomous outcomes.

## Local demonstration

Start the authorized local PostgreSQL service, apply migrations through `0006_financial_advisory`, then run API and worker in separate PowerShell sessions.

```powershell
rtk proxy docker compose up -d postgres
rtk uv run --locked alembic upgrade head
rtk uv run --locked uvicorn backend.app.main:create_app --factory --host 127.0.0.1 --port 8000
rtk uv run --locked python -m backend.app.worker
```

`tests/unit/test_advisory_api.py` provides authenticated synthetic examples for a feasible deal search, 24-month counterfactual remediation and a 60/60 financing mix. Use the existing ignored Wipro reference runners and authorized data. Hypothetical Wipro remains incomplete or infeasible where existing debt, credit models, market access, valuation or fees prevent a conclusive result. The API adds no evidence to resolve those gaps.

## Advisory workspace

Start the frontend after starting the API and worker.

```powershell
Set-Location frontend
rtk proxy npm ci
rtk proxy npm run dev
```

Open [the local Advisory workspace](http://localhost:5173/?view=advisory) and sign in. Select the company and advisory view, then choose a configuration and an edit or execution version. The completed run selector is independent. Check readiness before submitting a job. Analyst and administrator controls use the existing authenticated write routes. Viewers can inspect and print completed runs.

The deal scatter uses backend values and reported frontier membership. Its axes support borrower cost, annualized RAROC, expected credit loss and economic profit. DSCR, leverage and constraint headroom are available in candidate comparisons where the engine supplies them. The ledger remains available when points lack an axis value. Reported currency and amount unit are separate, and the frontend only scales recognized units. A memorandum prints one selected run and its supporting sections.

Structured forms handle common inputs. Less common payload fields remain available under advanced JSON. A version that contains redacted private evidence requires the original authorized input snapshot to amend that evidence. The readiness panel and Wipro demo show unresolved inputs at the level supplied by the API. No frontend formula fills those gaps.

### Reproduce the demonstrations

**Synthetic borrower.** Set `TEST_DATABASE_URL` to an empty disposable PostgreSQL 16 database and run `rtk uv run --locked python -m pytest -q tests/unit/test_advisory_api.py::test_all_three_engines_live_postgresql_worker_api_parity`. This checked-in workflow runs each advisory engine through the worker and authenticated API using synthetic fixtures. In the local browser replay, select **Synthetic**, then the **Synthetic ·** configurations. The deal search has six candidates and two feasible 24-month structures. The counterfactual moves the 12-month proposal to 24 months. The financing case compares standalone debt with a 60 debt / 60 equity mix.

**Hypothetical Wipro.** With authorized local Wipro inputs and the ignored reference runners under `data/analysis/d1/`, use the browser replay and select **Wipro Limited**, then the **Hypothetical ·** configurations. The supporting financial context and the hypothetical financing assumptions have separate provenance. Valid allocations appear first. Use **Invalid** to inspect rejected allocations and their reported totals. The pinned configuration allocates INR 100,000 million gross against a required net floor of INR 99,500 million (₹9,950.00 crore). Single-instrument net proceeds meet that floor. Mixed instruments net INR 99,000 million (₹9,900.00 crore) and fall ₹50 crore short. A distinct INR 100,000 million net target would yield ₹50 crore and ₹100 crore gaps, respectively.

The local replay uses ignored `data/frontend-review/p5d4-live.py` and `p5d4-live.mjs`, local Chrome and Playwright, and the authorized Wipro runners. Start PostgreSQL, create the disposable database with `rtk proxy docker compose exec -T postgres createdb -U bankrisk bankrisk_p5d4_live`, and run `rtk uv run --locked python -m data.frontend-review.p5d4-live` from the repository root. The replay migrates and seeds six configurations, starts QA services on ports 8037 and 5197, and writes ignored screenshots and PDFs. Remove the disposable database with `rtk proxy docker compose exec -T postgres dropdb -U bankrisk bankrisk_p5d4_live` after completion.

**Printing.** Choose the completed run, open **Advisory memorandum**, and use **Print / Save as PDF (A4)** when its evidence has loaded. The document retains the run and configuration identifiers and shows sections supported by that run. Multi-run memoranda are deferred.
