# Phase 4 Block A · Corporate creditworthiness & debt capacity

`backend.app.analysis.credit` is a deterministic, read-only corporate-banking decision-support engine configured via `config/credit_thresholds.yaml`. All arithmetic uses a 60-digit `Decimal` context (`ROUND_HALF_EVEN`). Outputs are **NOT** validated credit ratings, calibrated PDs, LGD/ECL estimates, JPMorgan credit policies, or lending approvals.

## Creditworthiness dimensions

| Dimension | Default weight | Metrics / source |
|---|---:|---|
| `liquidity` | `0.12` | `current_ratio`, `quick_ratio` |
| `leverage` *(required)* | `0.18` | `debt_to_equity_incl_leases`, `debt_to_ebitda_proxy`, `net_debt_to_ebitda_proxy` |
| `profitability` | `0.12` | `net_profit_margin`, `ebit_proxy_margin` |
| `cash_generation` *(required)* | `0.14` | `cfo_to_pat`, `cfo_to_debt` |
| `debt_servicing` *(required)* | `0.18` | `interest_coverage_proxy`, `dscr` |
| `historical_stability` | `0.08` | Eligible revenue CAGR (`TrendReport`) |
| `forecast_resilience` | `0.10` | Adverse-scenario cash shortfall across complete scenarios |
| `risk_warnings` | `0.08` | Triggered Stage 3F `financial_risk` warnings only |
| `data_quality` *(separate)* | — | Completeness, `data_quality` warnings, unconfirmed standard, provisional lease accounting |

- Dimension weights must sum to exactly `1.00`. Each metric maps configurable `[s5, s4, s3, s2]` thresholds to score `1–5`.
- Aggregate financial score is **withheld (`null`, `aggregate_status="incomplete"`)** if incompatible bases appear, weighted coverage is `< 0.70`, or any required core solvency pillar (`leverage`, `debt_servicing`, `cash_generation`) is missing.
- `is_calibrated_rating` and `is_pd_estimate` are permanently `False`. `data_quality` warnings never distort the financial-risk score.

## Debt servicing (`assess_debt_servicing`)

- Requires explicit `ExistingDebtSchedule` inputs (`principal_repayments`, `interest_payments`, `lease_obligations`) per fiscal period — **never** inferred from closing debt balances or net debt movements.
- `total_existing_debt_service = existing_principal + existing_interest + lease_obligations`.
- `DSCR = CFADS / total_debt_service` (`null` with `not_applicable_zero_debt_service` when `total_debt_service == 0`; `missing_debt_schedule` when any component is absent).
- When confirmed cash-tax/maintenance-capex CFADS is not supplied, falls back to `cfads_proxy` with `cfads_is_proxy=True` (retaining the interest tax shield when `tax_rate > 0`).

## Sustainable borrowing capacity (`assess_borrowing_capacity`)

Illustrative Block A repayment conventions (full amortization schedules belong to Block B):
- `straight_line_annual`: Year-1 peak factor `1 / tenure_years + annual_interest_rate`.
- `interest_only_bullet`: factor `annual_interest_rate` (flags `bullet_refinancing_risk_excluded`).

Closed-form, non-circular constraint limits (clamped `>= 0`; raw negative limits retained):
1. **Min DSCR:** `((CFADS / min_dscr) − existing_total_ds) / factor`
2. **Min interest coverage:** `((EBIT / min_ic) − existing_interest) / rate` (`unconstrained` when `rate == 0`)
3. **Max leverage (`Debt / EBITDA`):** `max_debt_to_ebitda × EBITDA − existing_debt` (`0` when `EBITDA <= 0`)
4. **Operating cash buffer:** `closing_cash_before_new_debt − min_operating_cash` (diagnostic; flags deficit).

When optional adverse-scenario inputs are supplied, adverse limits are evaluated alongside base limits and compete for `binding_constraint`. If any material constraint is `unavailable`, `status = "conditional_incomplete"` and `max_affordable_borrowing = None` (never presents a remaining minimum as an unconditional recommendation). `financing_requirement` is compared separately (`funding_exceeds_capacity`).

## Worked benchmark

For `CFADS=100`, `EBITDA=150`, `EBIT=120`, `existing_debt=100`, `existing_ds=20+10+0=30`, `min_dscr=1.25`, `min_ic=2.50`, `max_lev=3.50`, `rate=5%`, `tenure=5y` (`factor=0.25`):
- DSCR limit = `(100/1.25 − 30) / 0.25 = 200` *(binding)*
- IC limit = `(120/2.50 − 10) / 0.05 = 760`
- Leverage limit = `3.50 × 150 − 100 = 425`
- Under adverse `CFADS=60`, `adverse:min_dscr = (60/1.25 − 30) / 0.25 = 72`. If `financing_requirement=120`, `funding_exceeds_capacity=True`.

## Limitations

No calibrated PD, LGD, ECL, collateral valuation, loan amortization, pricing, deal optimization, DB migrations, API, or frontend UI in Block A. Real-corpus debt maturity schedules and lease-principal schedules remain unavailable, leaving real-company borrowing capacity `conditional_incomplete`.
