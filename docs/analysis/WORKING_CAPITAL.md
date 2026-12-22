# Stage 3D · Working capital and cash flow analysis

Stage 3D consumes immutable Stage 3A (`prepared_fields.json`) and Stage 3B (`validation_results.json`) snapshots read-only and computes 16 working capital and cash flow metrics using dynamic-precision `Decimal` arithmetic. Exact period length is computed as `(end - start).days + 1` (e.g., `366` for leap year FY2024, `365` for FY2025), and day metrics multiply before dividing to preserve precision.

## Metrics and conventions

| Group | Metric code | Formula | Unit | Key gating & notes |
|---|---|---|---|---|
| Working capital | `net_working_capital` | `total_current_assets - total_current_liabilities` | `money` | `BS-002`, `BS-003` |
| Working capital | `operating_working_capital` | `trade_receivables + inventories - trade_payables` | `money` | Missing `inventories` stays `INSUFFICIENT_DATA` unless confirmed zero; notes excluded contract balances |
| Working capital | `nwc_to_revenue` | `avg(net_working_capital) / revenue_operations` | `ratio` | Average balance default; `BS-002`, `BS-003`, `IS-001` |
| Working capital | `dso` | `(avg(trade_receivables) * period_days) / revenue_operations` | `days` | Exact leap-year day count; `IS-001` |
| Working capital | `dio` | `(avg(inventories) * period_days) / cost_of_sales` | `days` | `INSUFFICIENT_DATA` when `cost_of_sales` absent |
| Working capital | `dpo` | `(avg(trade_payables) * period_days) / cost_of_sales` | `days` | `INSUFFICIENT_DATA` when `cost_of_sales` absent |
| Working capital | `cash_conversion_cycle` | `dso + dio - dpo` | `days` | Strictly `INSUFFICIENT_DATA` if any component missing |
| Cash flow | `free_cash_flow` | `cash_flow_operations - capex_outflow` | `money` | Requires `capital_expenditure_sign` confirmation |
| Cash flow | `fcf_margin` | `free_cash_flow / revenue_operations` | `percent` | `CF-001`, `IS-001`; sign-gated |
| Cash flow | `cfo_to_pat` | `cash_flow_operations / profit_after_tax` | `ratio` | `CF-001`, `IS-004`; `PAT <= 0` → `NOT_APPLICABLE` |
| Cash flow | `cfo_to_ebitda_proxy` | `cash_flow_operations / ebitda_proxy` | `ratio` | **`is_proxy=true`**; requires `da_finance_excluded_from_exceptional` |
| Cash flow | `capex_to_da` | `capex_outflow / depreciation_amortization` | `ratio` | Sign-gated; `D&A <= 0` → `NOT_APPLICABLE` |
| Cash flow | `accruals_to_assets` | `(profit_after_tax - cash_flow_operations) / avg(total_assets)` | `ratio` | Positive = earnings exceed operating cash flow |
| Cash flow | `dividend_payout_to_cfo` | `dividend_outflow / cash_flow_operations` | `ratio` | Requires `dividends_paid_sign`; `CFO <= 0` → `NOT_APPLICABLE` |
| Cash flow | `dividend_payout_to_fcf` | `dividend_outflow / free_cash_flow` | `ratio` | Requires both sign confirmations; `FCF <= 0` → `NOT_APPLICABLE` |
| Cash flow | `cash_flow_pattern` | `sign(CFO, CFI, CFF)` | `pattern` | Descriptive classification only (not a credit score) |

## Evaluation of contract assets and contract liabilities

Reviewed `data/analysis/stage3a/quarantine.json` across all four companies: **`272`** quarantined rows mention contract assets, unbilled revenue, contract liabilities, or unearned/deferred revenue:

- **TCS:** `Unearned and deferred revenue` (`44`), `Unbilled` (`32`), corrupted variants `nearned and deferred revenue` (`12`) and `പUnbilled` (`4`).
- **HCLTech:** `(b) Contract liabilities` (`32`), `Unbilled` (`16`), `Unbilled and accruals` (`12`), `(ii) Trade receivables - unbilled` (`12`), combined label `Other financial liabilities, contract liabilities, provisions...` (`16`).
- **Wipro:** `Unbilled receivables` (`22`), `Contract liabilities` (`20`), `Contract assets` (`18`), `Unbilled receivables and contract assets` (`6`).
- **Infosys (FY2024–FY2025):** `Trade receivables and unbilled revenue` appears on cash-flow lines (no standalone balance-sheet `contract_assets` line inside current extraction).

**Decision:** Do **not** add `contract_assets` or `contract_liabilities` to `config/financial_fields.yaml` yet. Disclosures are real and material for IT services working capital, but current extraction labels are inconsistent, sometimes combined with other lines, or corrupted by PDF font issues. Adding them before targeted extraction updates and independent visual benchmarking would introduce unreliable figures. Stage 3D explicitly records `contract_assets_and_liabilities_not_in_catalog_pending_reliable_extraction` on `operating_working_capital`, `dso`, and `cash_conversion_cycle` so future catalog extensions plug in cleanly.

## Running Stage 3D

```powershell
rtk uv run --locked python -m scripts.analyze_working_capital --presentation data/analysis/stage3d/infosys_wc_presentation.json --output data/analysis/stage3d
rtk uv run --locked python -m scripts.analyze_working_capital --presentation data/analysis/stage3d/infosys_wc_presentation.json --validation data/analysis/stage3b/infosys/validation_results.json --document a2b9acdfbe79586ffdbe1780c4f14e5b2630743a4c81ee626f812f4c2fff1b44 --scope consolidated --output data/analysis/stage3d/infosys
rtk uv run --locked python -m scripts.benchmark_working_capital --results data/analysis/stage3d/infosys/working_capital.json --expected data/analysis/stage3d/infosys_expected_wc.csv --output data/analysis/stage3d/infosys/benchmark.json
```

All outputs (`working_capital.json`, `working_capital.csv`, `summary.json`, `benchmark.json`) remain local under ignored `data/analysis/stage3d/`.

## Measured results

### Full corpus run (20 PDFs)

| Group | COMPUTED | INSUFFICIENT_DATA | REVIEW_REQUIRED | Total |
|---|---:|---:|---:|---:|
| Working capital | 65 | 158 | 28 | 251 |
| Cash flow | 41 | 196 | 60 | 297 |
| **Total** | **106** | **354** | **88** | **548** |

- `data_qualities`: `6 validated` (Infosys FY2025 single-period cash-flow metrics), `100 provisional`, `442 unavailable`. `inputs_unchanged: true`.
- `REVIEW_REQUIRED` (`88`): `47` presentation-only (sign conventions / D&A confirmation), `25` unresolved input, `9` mixed-document only, `7` mixed-document + missing presentation. `0` Stage 3B `FAIL` gates triggered.

### Independent Infosys FY2025 benchmark

Built independently from `data/analysis/stage3a/infosys_visual_reference.csv` (INR crore base). Report-scoped run: `32` results across FY2024–FY2025 (`21 COMPUTED`: `14 validated`, `7 provisional`; `11 INSUFFICIENT_DATA`; `inputs_unchanged: true`).

- **Benchmark match:** **`14/14 match`** (`10 COMPUTED` + `4 INSUFFICIENT_DATA`; exact `diff=0` on `net_working_capital` and `free_cash_flow`, all ratios within `1e-26`).
- **FY2025 computed values:**
  - `net_working_capital`: INR `54,249` cr (`provisional`, `BS-003` unreported) · `nwc_to_revenue`: `32.18%` (`provisional`)
  - `dso` (avg AR, 365 days): `68.69 days` (`validated`)
  - `free_cash_flow`: INR `33,457` cr (`validated`) · `fcf_margin`: `20.53%` (`validated`)
  - `cfo_to_pat`: `1.33x` (`validated`) · `cfo_to_ebitda_proxy`: `0.83x` (`validated`, proxy)
  - `capex_to_da`: `0.46x` (`validated`) · `accruals_to_assets`: `-6.24%` (`validated`)
  - `cash_flow_pattern`: `(+, -, -) operating_self_funded_reinvesting_and_returning` (`validated`)
  - `dividend_payout_to_cfo`: `56.84%` (`provisional`) · `dividend_payout_to_fcf`: `60.64%` (`provisional`; `dividends_paid` not in visual reference CSV)
- **Correctly unavailable:** `operating_working_capital` (`inventories` unconfirmed), `dio`, `dpo`, `cash_conversion_cycle` (`cost_of_sales` absent).

## Quality checks

- **Tests:** `rtk uv run --locked python -m pytest -q` → **`151 passed in 8.90s`** (`142` baseline + `9` new Stage 3D tests in `tests/unit/test_working_capital.py`).
- **Ruff:** `uv run --locked ruff check` passed on all five new Stage 3D Python files (`All checks passed!`).
- Two bugs caught and fixed during testing: `cash_conversion_cycle` now passes `value=ccc_val` when `status="COMPUTED"`, and day-turnover metrics (`dso`, `dio`, `dpo`) multiply by `period_days` before dividing to eliminate intermediate rounding error.

Stage 3E awaits explicit review and approval.
