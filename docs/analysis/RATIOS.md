# Stage 3C · Financial ratios engine

Stage 3C consumes immutable Stage 3A (`prepared_fields.json`) and Stage 3B (`validation_results.json`) snapshots read-only and computes 24 financial ratios across five categories using dynamic-precision `Decimal` arithmetic. It never modifies source observations, invents missing values, or treats `None` as zero.

## Ratios and accounting conventions

| Category | Metric code | Formula | Unit | Key gating & notes |
|---|---|---|---|---|
| Profitability | `net_profit_margin` | `profit_after_tax / revenue_operations` | `percent` | `IS-001`, `IS-004`; zero rev → `NOT_APPLICABLE` |
| Profitability | `pbt_margin` | `profit_before_tax / revenue_operations` | `percent` | `IS-001`, `IS-002` |
| Profitability | `ebit_proxy_margin` | `(profit_before_tax + finance_costs) / revenue_operations` | `percent` | **`is_proxy=true`**; `finance_costs` may include non-interest items |
| Profitability | `ebitda_proxy_margin` | `(profit_before_tax + finance_costs + depreciation_amortization) / revenue_operations` | `percent` | **`is_proxy=true`**; requires `da_finance_excluded_from_exceptional` |
| Profitability | `gross_margin` | `(revenue_operations - cost_of_sales) / revenue_operations` | `percent` | `INSUFFICIENT_DATA` when `cost_of_sales` absent |
| Profitability | `employee_cost_ratio` | `employee_expense / revenue_operations` | `percent` | Interpret with historical & peer context, not standalone risk |
| Profitability | `effective_tax_rate` | `(tax_expense OR current_tax + deferred_tax) / profit_before_tax` | `percent` | Fallback requires `tax_components_complete`; `PBT <= 0` → `NOT_APPLICABLE` |
| Profitability | `roa` | `profit_after_tax / avg(total_assets)` | `percent` | Average balance default; `avg <= 0` → `NOT_APPLICABLE` |
| Profitability | `roe_total_equity` | `profit_after_tax / avg(total_equity)` | `percent` | Total equity incl. NCI; distinct from `roe_parent` |
| Profitability | `roe_parent` | `profit_attributable_owners / avg(equity_attributable_owners)` | `percent` | Parent shareholders only; `avg <= 0` → `NOT_APPLICABLE` |
| Liquidity | `current_ratio` | `total_current_assets / total_current_liabilities` | `ratio` | `BS-002`, `BS-003` |
| Liquidity | `quick_ratio` | `(total_current_assets - inventories) / total_current_liabilities` | `ratio` | Missing `inventories` stays `INSUFFICIENT_DATA` unless confirmed zero |
| Liquidity | `strict_cash_ratio` | `cash_cash_equivalents / total_current_liabilities` | `ratio` | Excludes `current_investments` |
| Liquidity | `cash_ratio` | `(cash_cash_equivalents + current_investments) / total_current_liabilities` | `ratio` | Requires `current_investments_liquid` confirmation |
| Leverage | `debt_to_equity_excl_leases` | `gross_debt_excl_leases / total_equity` | `ratio` | Guards `current_debt_maturities` double-counting |
| Leverage | `debt_to_equity_incl_leases` | `(gross_debt_excl_leases + lease_liabilities) / total_equity` | `ratio` | Adds current + non-current lease liabilities |
| Leverage | `debt_to_assets` | `gross_debt_incl_leases / total_assets` | `ratio` | `BS-001` |
| Leverage | `total_liabilities_to_equity` | `(total_liabilities OR current + non_current) / total_equity` | `ratio` | Subtotal fallback only when `total_liabilities` is `insufficient_data` |
| Leverage | `equity_ratio` | `total_equity / total_assets` | `ratio` | `BS-001` |
| Leverage | `net_debt` | `gross_debt_incl_leases - (cash_cash_equivalents + current_investments)` | `money` | Negative = net cash; requires `current_investments_liquid` |
| Coverage | `interest_coverage_proxy` | `(profit_before_tax + finance_costs) / finance_costs` | `multiple` | **`is_proxy=true`**; accrual EBIT proxy; `finance_costs <= 0` → `NOT_APPLICABLE` |
| Coverage | `cfo_to_cash_interest_paid` | `cash_flow_operations / abs(interest_paid)` | `multiple` | Cash-flow coverage (distinct from `interest_coverage_proxy`); requires `interest_paid_sign` |
| Coverage | `debt_to_ebitda_proxy` | `gross_debt_incl_leases / ebitda_proxy` | `multiple` | **`is_proxy=true`**; requires `da_finance_excluded_from_exceptional`; `EBITDA <= 0` → `NOT_APPLICABLE` |
| Efficiency | `asset_turnover` | `revenue_operations / avg(total_assets)` | `multiple` | Average balance default; `avg <= 0` → `NOT_APPLICABLE` |

## Eligibility, proxy labelling and validation gating

- Every ratio declares specific Stage 3B validation rules (no statement-wide blocking). Any linked Stage 3B `FAIL` marks only dependent ratios `REVIEW_REQUIRED` (`validation_failed:<rule_id>`).
- `data_quality` is `validated` only when all linked validation rules are `PASS` **and** every consumed observation has `source_check="matched"`; otherwise `provisional` (or `unavailable` when not computed).
- Zero denominators emit `NOT_APPLICABLE` (`zero_denominator`); negative denominators on D/E, ROE, ETR, ROA, coverage, `debt_to_ebitda_proxy`, and `asset_turnover` emit `NOT_APPLICABLE` (`negative_denominator`). Negative margins and negative `net_debt` (net cash) are preserved cleanly.
- `ebit_proxy_*`, `ebitda_proxy_*`, `interest_coverage_proxy`, and `debt_to_ebitda_proxy` carry `is_proxy=true` and explicit assumption strings documenting their proxy basis.
- `cfo_to_cash_interest_paid` is explicitly separated from accrual `interest_coverage_proxy` and requires reviewed `interest_paid_sign` confirmation (`outflow_negative` or `outflow_positive`).
- Average balances `(opening + closing) / 2` are required by default for flow-over-stock ratios (`roa`, `roe_total_equity`, `roe_parent`, `asset_turnover`). Missing prior year returns `INSUFFICIENT_DATA` unless `--balance-mode ending_balance` is explicitly requested.
- `RatioPresentation` (`schemas/ratios.py`) is separate from Stage 3B `Presentation` and stores reviewed report-specific confirmations under ignored `data/analysis/stage3c/`.

## Running Stage 3C

```powershell
rtk uv run --locked python -m scripts.compute_ratios --presentation data/analysis/stage3c/infosys_ratio_presentation.json --output data/analysis/stage3c
rtk uv run --locked python -m scripts.compute_ratios --presentation data/analysis/stage3c/infosys_ratio_presentation.json --validation data/analysis/stage3b/infosys/validation_results.json --document a2b9acdfbe79586ffdbe1780c4f14e5b2630743a4c81ee626f812f4c2fff1b44 --scope consolidated --output data/analysis/stage3c/infosys
rtk uv run --locked python -m scripts.benchmark_ratios --results data/analysis/stage3c/infosys/ratios.json --expected data/analysis/stage3c/infosys_expected_ratios.csv --output data/analysis/stage3c/infosys/benchmark.json
```

Outputs (`ratios.json`, `ratios.csv`, `summary.json`, `benchmark.json`) remain local under ignored `data/analysis/stage3c/`. Input checksums (PDFs, extraction exports, Stage 3A snapshot, Stage 3B snapshot) are verified before and after execution.

## Measured results

### Full corpus run (20 PDFs)

| Category | COMPUTED | INSUFFICIENT_DATA | REVIEW_REQUIRED | Total |
|---|---:|---:|---:|---:|
| Profitability | 118 | 148 | 64 | 330 |
| Liquidity | 93 | 27 | 52 | 172 |
| Leverage | 114 | 77 | 67 | 258 |
| Coverage | 18 | 31 | 50 | 99 |
| Efficiency | 25 | 8 | 0 | 33 |
| **Total** | **368** | **291** | **233** | **892** |

- `data_qualities`: `7 validated` (Infosys FY2025 single-period metrics with all inputs `reference_matched` and linked rules `PASS`), `361 provisional`, `524 unavailable`. `inputs_unchanged: true`.
- `REVIEW_REQUIRED` breakdown (`233`): `162` presentation confirmation only, `28` unresolved input, `23` mixed-document only, `20` mixed-document + missing presentation. `0` Stage 3B `FAIL` gates triggered.

### Independent Infosys FY2025 benchmark

Built independently from the visually verified Stage 3A/3B reference CSV (`data/analysis/stage3a/infosys_visual_reference.csv`). Report-scoped run (`48` results across FY2024–FY2025: `25 COMPUTED`, `19 INSUFFICIENT_DATA`, `4 REVIEW_REQUIRED`; `17 validated`, `8 provisional`, `inputs_unchanged: true`).

- **Benchmark result:** **`24/24 match`** (`14 COMPUTED` + `8 INSUFFICIENT_DATA` + `2 REVIEW_REQUIRED`; all numeric differences within `1e-26`).
- **FY2025 computed ratios (INR crore base):**
  - `net_profit_margin`: `16.41%` (`validated`) · `pbt_margin`: `23.07%` (`validated`)
  - `ebit_proxy_margin`: `23.33%` (`validated`, proxy) · `ebitda_proxy_margin`: `26.28%` (`validated`, proxy)
  - `employee_cost_ratio`: `52.73%` (`validated`) · `effective_tax_rate`: `28.87%` (`provisional`, `IS-003` unreported)
  - `roa`: `18.66%` (`validated`) · `roe_total_equity`: `28.97%` (`validated`)
  - `current_ratio`: `2.27x` (`provisional`, `BS-003` unreported) · `strict_cash_ratio`: `0.57x` (`provisional`)
  - `total_liabilities_to_equity`: `0.55x` (`provisional`) · `equity_ratio`: `64.61%` (`validated`)
  - `interest_coverage_proxy`: `91.40x` (`validated`, proxy) · `asset_turnover`: `1.14x` (`validated`)
- **Correctly unavailable / gated (FY2025):** `gross_margin`, `roe_parent`, `quick_ratio`, `debt_to_equity_excl_leases`, `debt_to_equity_incl_leases`, `debt_to_assets`, `cfo_to_cash_interest_paid`, `debt_to_ebitda_proxy` (`INSUFFICIENT_DATA`); `cash_ratio`, `net_debt` (`REVIEW_REQUIRED`, `current_investments_liquid` unconfirmed).

*(Initial expectation CSV had `roe_parent` as `REVIEW_REQUIRED`; verified that Stage 3A classifies the unmapped attribution fields as `insufficient_data`, so `INSUFFICIENT_DATA` is consistent with upstream state.)*

## Quality checks & approved refinements for Stages 3D–3G

- **Tests:** `rtk uv run --locked python -m pytest -q` → **`142 passed`** (`126` baseline + `16` new synthetic tests in `tests/unit/test_ratios.py`).
- **Ruff:** `uv run --locked ruff check` passed on all five new Stage 3C Python files (`All checks passed!`).
- **Approved Block 2 refinements queued for later stages (not implemented here):**
  - **Stage 3D:** Evaluate contract assets & contract liabilities as potential IT-services working capital additions only if supported by actual report disclosures and reliable extraction.
  - **Stage 3E:** Do not compute misleading % growth from negative starting values; report absolute change and loss narrowing/expansion instead.
  - **Stage 3F:** Employee cost ratio warnings must incorporate historical deterioration and peer context rather than flagging high ratios automatically.
  - **Stage 3G:** Define and document exact statistical methodology for quartiles, percentiles, and target ranking.

Stage 3D awaits explicit review and approval.
