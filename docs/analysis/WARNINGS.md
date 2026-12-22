# Stage 3F · Financial warnings and risk signals engine

Stage 3F consumes immutable Stage 3B (`validation_results.json`), Stage 3C (`ratios.json`), Stage 3D (`working_capital.json`), and Stage 3E (`trends.json`) snapshots read-only to emit deterministic, explainable, deduplicated screening signals. Every signal explicitly distinguishes **genuine financial risk** (`signal_kind="financial_risk"`) from **extraction/data-quality issues** (`signal_kind="data_quality"`).

> **Disclaimer:** Screening thresholds in [`config/warning_thresholds.yaml`](../../config/warning_thresholds.yaml) are illustrative, analyst-configurable review triggers only. They are **not** JPMorgan credit policies, regulatory limits, default probabilities, credit ratings, or lending decisions.

## Rules and severity classification

Severities: `informational`, `low`, `moderate`, `high`, `critical`. Statuses: `TRIGGERED`, `CLEAR`, `INSUFFICIENT_DATA`, `REVIEW_REQUIRED`. Missing inputs **never** collapse to `CLEAR` or `0`.

| Rule ID | Category | Kind | Context-aware logic (no isolated-ratio flagging) |
|---|---|---|---|
| `LIQ-001` | `liquidity` | `financial_risk` | `current_ratio` level + consecutive YoY decline + negative `net_working_capital` (single dip = `low`, persistent `< 0.75x` = `critical`) |
| `LEV-001` | `leverage` | `financial_risk` | `debt_to_equity` + `debt_growth_exceeds_asset_growth` + `equity_ratio` (high level alone = `informational`; negative equity = `critical`) |
| `PROF-001` | `profitability` | `financial_risk` | `net_profit_margin` level + bps compression persistence + `loss_outcome` (single dip = `low`, persistent expanding losses = `critical`) |
| `PROF-002` | `profitability` | `financial_risk` | `employee_cost_ratio` **never** flagged standalone; requires multi-year/severe YoY bps rise **plus** margin compression or supplied peer-median context |
| `CFW-001` | `cash_conversion` | `financial_risk` | `cfo_to_pat` + `accruals_to_assets` + `free_cash_flow` + CFO trend |
| `CFW-002` | `cash_conversion` | `financial_risk` | Trailing consecutive `profit_outpaced_cfo` / `sign_divergence` years (1 yr = `informational`, 2 yrs = `moderate`, 3+ yrs = `high`) |
| `WC-001` | `working_capital` | `financial_risk` | `dso` YoY stretch + consecutive stretch years + `cfo_to_pat` context |
| `COV-001` | `debt_servicing` | `financial_risk` | Accrual `interest_coverage_proxy` + `cfo_to_cash_interest_paid` + `debt_to_ebitda_proxy` (explicit proxy limitation) |
| `HIST-001` | `historical_deterioration` | `financial_risk` | `consecutive_deterioration_years >= 2` on `revenue_operations` / `cash_flow_operations` |
| `DQ-001` | `data_quality` | `data_quality` | Stage 3B accounting validation `FAIL` counts (`1` = `moderate`, `>= 2` = `high`) |
| `DQ-002` | `data_quality` | `data_quality` | Stage 3E `ConsistencyIssue` records + unconfirmed `basis.standard is None` (`informational` once per basis) |
| `DQ-003` | `data_quality` | `data_quality` | Elevated `REVIEW_REQUIRED` / `INSUFFICIENT_DATA` share across Stage 3C ratios |

## Configurable thresholds and rationale

[`config/warning_thresholds.yaml`](../../config/warning_thresholds.yaml) (`version: "1.0"`) holds all thresholds as exact `Decimal` strings (or integer year counts). Examples:
- Liquidity `1.25x` watch / `1.00x` low / `0.75x` critical (working-capital buffer convention).
- Margin compression `-100 bps` watch / `-250 bps` severe; employee cost rise `+100 bps` / `+200 bps` (services-sector cost-drift context).
- Cash conversion `0.80x` watch / `0.70x` low; accruals/assets `0.05`; profit-vs-CFO gap `0.10` (`10 pp`).
- Deduplication uses canonical `dedup_key = (company, scope, standard, currency, rule_id, period_end, root_metric)`, retaining the highest severity if collided and counting `suppressed_duplicates`.

## Running Stage 3F

```powershell
rtk uv run --locked python -m scripts.detect_warnings --output data/analysis/stage3f
```

Outputs (`warnings.json`, `warnings.csv`, `summary.json`) remain local under ignored `data/analysis/stage3f/`. All four upstream snapshot SHA-256 hashes are verified before and after execution.

## Measured corpus results (20 PDFs)

- **`total_signals`:** `330` (`5` duplicates suppressed)
- **`statuses`:** `45 TRIGGERED`, `158 CLEAR`, `108 INSUFFICIENT_DATA`, `19 REVIEW_REQUIRED`
- **`triggered_by_kind`:** **`14 financial_risk`**, **`31 data_quality`**
- **`triggered_by_severity`:** `15 informational`, `14 low`, `9 moderate`, `7 high`, `0 critical`
- **`triggered_by_category`:** `31 data_quality`, `7 profitability`, `6 cash_conversion`, `1 working_capital`
- **`inputs_unchanged: true`**

### Real-data sanity verification (`14` triggered `financial_risk` signals)

- **Wipro (`IND AS`, FY2022–FY2023):** `PROF-001` escalated from `low` (`-207 bps`) to `high` (`-292 bps`, 2 consecutive years); `PROF-002` escalated from `low` (`+325 bps` with margin compression) to `moderate` (`+251 bps`, 2 consecutive years).
- **Infosys (FY2022–FY2023, FY2025, FY2026):** `PROF-001` `low` (`-113 bps`, FY22) → `moderate` (`-178 bps`, FY23); `CFW-002` `informational` (FY22) → `moderate` (FY23, 2 yrs) and `informational` (FY26); `WC-001` `moderate` (FY25, 2 consecutive rising DSO years, `+2.5 days` latest). Structurally high ~53% employee cost ratio was **never** flagged standalone.
- **TCS (FY2022, FY2025, FY2026):** High `REVIEW_REQUIRED` ratio shares (`50%–90%`) surfaced accurately as **`high` `data_quality` (`DQ-003`)**, **never** mislabelled as financial distress.

## Quality checks

- **Tests:** `rtk uv run --locked python -m pytest -q` → **`165 passed in 10.83s`** (`159` baseline + `6` new Stage 3F tests in `tests/unit/test_warnings.py` covering healthy false-positive checks, employee-cost context gating, temporary vs persistent liquidity, leverage/cash conversion/divergence/DSO/coverage/historical deterioration, data-quality separation, missing-not-clear, deduplication, determinism, and immutability).
- **Ruff:** `uv run --locked ruff check` passed on all four new Stage 3F Python files (`All checks passed!`).

Stage 3G awaits explicit review and approval.
