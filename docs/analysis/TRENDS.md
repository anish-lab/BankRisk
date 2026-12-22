# Stage 3E · Multi-period trends and growth analysis

Stage 3E consumes immutable Stage 3A (`prepared_fields.json`), Stage 3C (`ratios.json`), and Stage 3D (`working_capital.json`) snapshots read-only to compute multi-year trends, YoY changes, exact `Decimal` CAGRs, profit-vs-cash growth comparisons, loss narrowing/expansion tracking, deterioration indicators, and reporting consistency checks.

## Metrics and methodology

- **Series tracked (`19` metrics across `6` categories):**
  - *Reported (`origin="reported"`):* `revenue_operations`, `profit_before_tax`, `profit_after_tax`, `total_assets`, `total_equity`, `cash_flow_operations`, `cash_flow_investing`, `cash_flow_financing`.
  - *Calculated (`origin="calculated"`):* `total_liabilities_effective` (reported `total_liabilities`, or `current + non_current` only when `insufficient_data`), `gross_debt_excl_leases` (`current + non_current` borrowings; gated on `current_debt_maturities` ambiguity), `net_profit_margin`, `pbt_margin`, `ebit_proxy_margin`, `ebitda_proxy_margin`, `employee_cost_ratio`, `current_ratio`, `roe_total_equity`, `free_cash_flow`, `dso`.
- **YoY growth & negative/zero/sign-flip guards:**
  - `percent_change = (current - prior) / prior` **only** when `prior > 0` and `current >= 0`.
  - Negative starting values never produce misleading percentage growth (`percent_status="NOT_APPLICABLE"`). Instead, `absolute_change` is preserved and `loss_outcome` reports `loss_narrowed`, `loss_expanded`, `loss_unchanged`, `turned_profitable`, or `turned_loss` for P&L / operating cash flow lines.
  - Negative outflows on `cash_flow_investing` and `cash_flow_financing` are **not** mislabelled as `"loss_expansion"` (`loss_outcome="not_applicable"`).
  - Margin and ratio movements are reported in **basis points** (`bps_change = (current - prior) * 10000`), not % growth of percentages.
- **Exact `Decimal` CAGR:** Computed via `Decimal.ln()` / `Decimal.exp()` (`exp(ln(end/start) / years) - 1`, 50-digit precision, zero floats). Uses exact integer years on anniversary dates (e.g., `5` for `2021-03-31 → 2026-03-31`), otherwise `days / 365.2425`. Rejects non-positive start, non-positive end, and horizons `< 1` year (`NOT_APPLICABLE`). Flags `missing_intermediate_year` when a gap exists inside the window.
- **Period length & accounting consistency:**
  - Computes actual `period_days = (end - start).days + 1` (e.g., `366` for leap year FY2024, `365` for normal years). Consecutive periods differing by `> 1` day return `REVIEW_REQUIRED` (`period_length_mismatch`).
  - Strictly isolates companies, `consolidated` vs `standalone`, `IND AS` vs `IFRS` vs `None`, and currencies, emitting explicit `ConsistencyIssue` records (`multiple_standards`, `multiple_scopes`, `multiple_currencies`, `non_consecutive_period`, `missing_intermediate_year`, `restatement_conflict`).
- **Profit vs cash generation:** Compares YoY `profit_after_tax` vs `cash_flow_operations` growth (`cfo_outpaced_profit`, `profit_outpaced_cfo` when gap `> 10 pp`, `aligned`, or `sign_divergence` on non-positive bases).
- **Objective deterioration indicators (not credit scores):** `revenue_contraction`, `profit_contraction`, `loss_expansion`, `turned_loss`, `margin_compression` (`< -100 bps`), `cost_ratio_deterioration` (`> +100 bps`), `liabilities_growth_exceeds_asset_growth`, `debt_growth_exceeds_asset_growth`, `cfo_contraction`, `cfo_turned_negative`, `fcf_contraction`, `dso_stretch`, `liquidity_ratio_decline`, plus `consecutive_deterioration_years`.

## Running Stage 3E

```powershell
rtk uv run --locked python -m scripts.analyze_trends --output data/analysis/stage3e
rtk uv run --locked python -m scripts.benchmark_trends --trends data/analysis/stage3e/trends.json --expected data/analysis/stage3e/infosys_expected_trends.csv --output data/analysis/stage3e/benchmark.json
```

Outputs (`trends.json`, `yoy_changes.csv`, `cagrs.csv`, `summary.json`, `benchmark.json`) stay local under ignored `data/analysis/stage3e/`.

## Measured results

### Full corpus run (20 PDFs)

- **`series_count`:** `138` · **`yoy_count`:** `533` (`290 COMPUTED`, `193 INSUFFICIENT_DATA`, `50 REVIEW_REQUIRED`)
- **`cagr_count`:** `49` (`49 COMPUTED`) · **`profit_vs_cash_count`:** `24` (`6 profit_outpaced_cfo`, `4 aligned`, `3 cfo_outpaced_profit`, `11 unavailable`)
- **`consistency_issue_counts`:** `7 restatement_conflict`, `3 multiple_scopes`, `1 multiple_standards` (Wipro `IFRS` vs `IND AS`), `3 missing_intermediate_year`
- `inputs_unchanged: true`.

### Selected 5-year consolidated CAGRs (`2021-03-31 → 2026-03-31`, `provisional`)

| Company | Standard | Revenue | PAT | Total Assets | Total Equity | Total Liabilities (eff.) | CFO |
|---|---|---:|---:|---:|---:|---:|---:|
| Infosys | `None` | `12.20%` | `8.70%` | `7.55%` | `3.97%` | `14.67%` | `7.91%` |
| HCLTech | `None` | `11.54%` | — | `6.17%` | `4.59%` | `9.48%` | — |
| Wipro | `IND AS` | `8.38%` | `4.07%` | `11.32%` | `9.90%` | — | — |

*(All `None` standards carry `accounting_standard_unconfirmed`; Wipro `IFRS` and `IND AS` remain strictly separated. HCLTech `gross_debt_excl_leases` 5-year CAGR is `-47.29%` (`provisional`).)*

### Unresolved accounting-standard classifications

| Company | Scope(s) | Extracted `standard` | Status |
|---|---|---|---|
| Infosys Limited | `consolidated`, `standalone` | `None` | Unresolved (`accounting_standard_unconfirmed` on all YoY/CAGR records) |
| HCL Technologies Limited | `consolidated`, `standalone` | `None` | Unresolved (`accounting_standard_unconfirmed` on all YoY/CAGR records) |
| Tata Consultancy Services Limited | `consolidated`, `standalone` | `None` | Unresolved (`accounting_standard_unconfirmed` on all YoY/CAGR records) |
| Wipro Limited | `consolidated` | `IND AS`, `IFRS` | Explicit; kept strictly separated in distinct series |

Extraction did not emit an explicit accounting-standard token for Infosys, HCLTech, or TCS in the current Stage 2/3A snapshots. Stage 3E never assumes `IND AS` for `standard=None`; future cross-company comparisons (Stage 3G) must enforce explicit standard verification before pooling these companies with Wipro's `IND AS` or `IFRS` series.

### Why TCS is absent from most 5-year CAGR rows

TCS has **one** 5-year consolidated CAGR (`total_liabilities_effective`: `2021-03-31 → 2026-03-31`, `11.10%`, `provisional`, summed from `total_current_liabilities + total_non_current_liabilities` which are `provisional` for all 6 years). All other selected metrics have shorter windows due to upstream Stage 2/3A data gaps:

- **`revenue_operations`, `profit_before_tax`, `profit_after_tax`, `cash_flow_operations`:** Stage 3A lacks selected primary consolidated IS/CF inputs for TCS FY2022 (`2021-03-31` comparative absent), FY2025, and FY2026. Only `2022-03-31 → 2024-03-31` (**2-year** CAGR, `is_five_year_window=False`) is computable.
- **`total_assets`:** `2021-03-31` is `insufficient_data` and `2026-03-31` is `review_required`, yielding only `2022-03-31 → 2025-03-31` (**3-year** CAGR).
- **`total_equity`:** `2021-03-31` is `insufficient_data` and both `2025-03-31` and `2026-03-31` are `review_required` (PDF text corruption noted in M2/M2.1), yielding only `2022-03-31 → 2024-03-31` (**2-year** CAGR).

No values were interpolated or fabricated to fill missing TCS periods.

### Independent Infosys FY2024→FY2025 benchmark

Built directly from `data/analysis/stage3a/infosys_visual_reference.csv`: **`8/8 match`** (`revenue_operations`, `profit_before_tax`, `profit_after_tax`, `total_assets`, `total_equity`, `cash_flow_operations`, `net_profit_margin` in `bps`, `total_liabilities_effective`).

## Quality checks

- **Tests:** `rtk uv run --locked python -m pytest -q` → **`159 passed in 8.84s`** (`151` baseline + `8` new Stage 3E tests in `tests/unit/test_trends.py`).
- **Ruff:** `uv run --locked ruff check` passed on all five new Stage 3E Python files (`All checks passed!`).
- **Real-data refinement caught:** Initial output tagged negative `cash_flow_investing` / `cash_flow_financing` increases as `loss_expansion`. Updated to exclude investing/financing outflows from P&L loss classification (covered by `test_cfi_cff_negative_outflows_not_labeled_loss_expansion`).

Stage 3F awaits explicit review and approval.
