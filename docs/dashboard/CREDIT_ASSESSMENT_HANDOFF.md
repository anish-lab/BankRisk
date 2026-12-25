# Corporate Banking Credit Assessment — Frontend Handoff (Phase 4 D3)

Authenticated, versioned FastAPI + PostgreSQL worker integration exposing Phase 4 Blocks A–C engines under `/api/v1/credit-assessments/`. All financial calculations run deterministically on the backend with exact `Decimal` precision serialized as strings (`ExactDecimalStr`). **Do not duplicate financial formulas in TypeScript/JavaScript.**

## Authentication & Permissions

- Reuses HTTP-only JWT session cookie and `X-CSRF-Token` double-submit header (`bankrisk_csrf` cookie).
- **`viewer`**: Read-only (`GET` configs, readiness, runs, and sections). All mutations return `403`.
- **`analyst` / `admin`**: May create configs, append versions, submit jobs, cancel, and retry via `/api/v1/jobs/{job_id}/*`.
- Existing production demo-mode exclusions remain unchanged.

## Endpoint Contracts

| Method | Path | Role | Purpose |
|---|---|---|---|
| `POST` | `/api/v1/credit-assessments/configs` | Analyst/Admin | Create credit configuration + immutable `v1` (`201`) |
| `GET` | `/api/v1/credit-assessments/configs` | Reader | Paginated list (`?company_id=&limit=&offset=`) |
| `GET` | `/api/v1/credit-assessments/configs/{config_id}` | Reader | Retrieve config header + immutable version history |
| `POST` | `/api/v1/credit-assessments/configs/{config_id}/versions` | Analyst/Admin | Append immutable revision (`201`) |
| `GET` | `/api/v1/credit-assessments/configs/{config_id}/readiness` | Reader | Missing-input & provenance diagnostics (`?version=`) |
| `POST` | `/api/v1/credit-assessments/configs/{config_id}/runs` | Analyst/Admin | Enqueue persistent `credit_assessment_run` job (`202`) |
| `GET` | `/api/v1/credit-assessments/runs` | Reader | Paginated run history (`?company_id=&config_id=&limit=&offset=`) |
| `GET` | `/api/v1/credit-assessments/runs/{run_id}` | Reader | Full assessment run + evidence + disclosures |
| `GET` | `/api/v1/credit-assessments/runs/{run_id}/sections/{section}` | Reader | Focused slice: `creditworthiness`, `debt-capacity`, `loan-schedule`, `affordability`, `credit-risk`, `pricing`, `sensitivity`, `recommendation`, `evidence` |
| `GET` | `/api/v1/jobs/{job_id}` | Reader | Poll durable job status & `result_json.credit_assessment_run_id` |
| `POST` | `/api/v1/jobs/{job_id}/cancel` | Analyst/Admin | Cooperative cancellation (zero partial publication) |
| `POST` | `/api/v1/jobs/{job_id}/retry` | Analyst/Admin | Retry failed job under the same `job_id` |

### Compatibility & Immutability

- Referenced `analysis_run_id` and `forecast_run_id` are validated server-side for matching `company_id`, `currency`, `scope`, and `standard` (`400` on mismatch).
- Revisions create new immutable versions (`supersedes_id`). Completed runs never change after config revisions.
- Reusing `idempotency_key` with different parameters returns `409 Conflict`.

## Example Config Creation Payload

```json
{
  "company_id": "<uuid>",
  "name": "FY2025 Credit Review",
  "scope": "consolidated",
  "standard": "IND AS",
  "currency": "INR",
  "period_end": "2025-03-31",
  "forecast_run_id": "<uuid-optional>",
  "existing_debt_schedule": {
    "principal_repayments": {
      "2026-03-31": {
        "value": "5000",
        "methodology": "Contractual maturity table",
        "provenance": "sourced_contractual"
      }
    },
    "interest_payments": {},
    "lease_obligations": {}
  },
  "proposed_loan": {
    "principal": "100000",
    "annual_interest_rate": "0.0828",
    "tenure_months": 60,
    "frequency": "annual",
    "origination_date": "2025-03-31",
    "structure": "equal_principal",
    "upfront_fee": "500",
    "provenance": "hypothetical_assumption"
  },
  "risk_and_collateral": {
    "pd_values": ["0.01", "0.01", "0.01", "0.01", "0.01"],
    "pd_basis": "conditional_hazard",
    "lgd_values": ["0.45", "0.45", "0.45", "0.45", "0.45"],
    "provenance": "hypothetical_assumption"
  },
  "economics": {
    "cost_of_funds_rate": { "value": "0.065", "methodology": "Illustrative CoF", "provenance": "hypothetical_assumption" },
    "annual_operating_cost": { "value": "150", "methodology": "Illustrative OpEx", "provenance": "hypothetical_assumption" },
    "economic_capital_ratio": { "value": "0.08", "methodology": "Non-Basel capital", "provenance": "hypothetical_assumption" },
    "cost_of_capital_rate": { "value": "0.12", "methodology": "Illustrative CoC", "provenance": "hypothetical_assumption" },
    "target_raroc": { "value": "0.15", "methodology": "Target return", "provenance": "hypothetical_assumption" }
  },
  "change_reason": "Initial illustrative credit review"
}
```

## Required vs Optional Inputs & Missing States

- **Required on create**: `company_id`, `name`, `scope`, `currency`, `period_end`, `change_reason`.
- **Optional**: `analysis_run_id`, `forecast_run_id`, `thresholds` (defaults to `config/credit_thresholds.yaml`), `direct_metrics`, `existing_debt_schedule`, `borrowing_input`, `proposed_loan`, `covenants`, `risk_and_collateral` (supply **either** `lgd_values` **or** `collateral`, never both), `economics`, `scenarios`, `lease_accounting_provisional`.
- **Display rules**:
  - `null` numeric values must render as **`Unavailable`** (never `0` or `—`).
  - Distinguish `sourced_contractual` vs `hypothetical_assumption` vs `user_supplied` badges.
  - Display decimal rates (`"0.0828"`) as percentages (`8.28%`) while preserving exact strings on edit/submit.
  - Always surface `disclosures` and `is_autonomous_approval: false`.
  - Keep profitability strictly separate from affordability — a profitable loan cannot override `breaches_identified` or `insufficient_information`.

## Lifecycle & Job Polling

1. `POST /configs` → `config_id` (`v1`).
2. `GET /configs/{config_id}/readiness` → show missing-input checklist and provenance counts.
3. `POST /configs/{config_id}/runs` → `202 { job_id, status: "pending" }`.
4. Poll `GET /jobs/{job_id}` until `completed | failed | cancelled`.
5. On `completed`, read `result_json.credit_assessment_run_id` and fetch `GET /runs/{run_id}` or `/runs/{run_id}/sections/{section}`.

## Error Envelopes

Reuses standard BankRisk error envelope:
- `400`: incompatible company/currency/scope/standard, invalid thresholds, double-count LGD+collateral guard.
- `401` / `403`: unauthenticated, missing CSRF token, or viewer mutation attempt.
- `404`: unknown config, version, analysis/forecast run, or assessment run.
- `409`: duplicate config name or conflicting `idempotency_key`.

## Disclosures & Methodology

Every run response embeds `disclosures` covering: illustrative non-calibrated credit tiers, non-Basel capital allocation, simplified non-IFRS-9 ECL, provisional Ind AS 116 lease accounting, `cfads_proxy` limitations, and non-autonomous recommendation status. Private local filesystem paths (`document_path`, `export_path`, `storage_path`) are stripped server-side.

## Local Development

```powershell
docker compose up -d postgres
uv run --locked alembic upgrade head
uv run --locked uvicorn backend.app.main:create_app --factory --port 8000
uv run --locked python -m backend.app.worker
```

## Phase 4 D3 Frontend Implementation Notes

### D4 verification

Execution uses the version selected in **Edit / execute version**. Results, document sections and currency/unit conversion use the immutable **Completed run**. Known INR amounts display in crore and other currencies in millions. When the run lacks a supported amount unit, the UI displays the source amount unscaled with “unit unknown.” Missing amounts display as unavailable.

The hypothetical Wipro consolidated Ind AS FY2025 reference confirmed exact engine, PostgreSQL and API parity at 8.28% and 9.00%. Chromium verified all tabs at 1440×900 and 1280×800, exact edit/reload and worker execution, historical run selection and viewer access. The existing A4 export for config v2 spans two pages and includes all 11 sections. Private QA artifacts stay under ignored `data/frontend-review/`. Contractual debt, PD, LGD, ratings and collateral still require source evidence. Existing debt schedules use a structured annual editor with an optional advanced JSON override.

Implemented in `frontend/src/credit-api.ts`, `frontend/src/credit.tsx`, `frontend/src/credit-memo.tsx`, and `frontend/src/credit.css` (registered as `Corporate banking` tab in `research.tsx`/`main.tsx`). Note exact `CreditRecommendation` JSON field names: `supporting_reasons`, `binding_constraints`, `failed_affordability_conditions`, `pricing_shortfalls`, `material_missing_inputs`, `potential_mitigations`, and `required_followup` (`is_autonomous_approval` is always `false`). Version saves carry forward `existing_debt_schedule._borrowing_input` and `_direct_metrics` so loan-rate edits never drop borrowing-capacity inputs.
